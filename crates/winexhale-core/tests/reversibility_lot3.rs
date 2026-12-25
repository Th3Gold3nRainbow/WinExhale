use std::collections::HashSet;
use std::fs;
use std::path::Path;
use std::process::Command;
use tempfile::TempDir;

use winexhale_core::backup::{
    atomic_write_json, count_missing_backups_in, ensure_secure_backup_dir_with,
    is_taskbarda_protected_failure, load_system_backup_readonly_with,
    record_power_plan_backup_in, record_registry_backup_in, record_service_backup_in,
    restore_registry_with, restore_service_with, validate_registry_restore_entry,
    validate_service_restore_entry, verify_security_info, RestoreOutcome, SystemBackup,
    ADMIN_OWNER_SID,
};
use winexhale_core::catalog::{
    windows_default_registry, windows_default_services, RegBackupEntry, ServiceBackupEntry,
    ALLOWED_SERVICE_STARTUPS, ALLOWED_SERVICE_STATUSES, BALANCED_GUID, HIGH_PERF_GUID,
};
use winexhale_core::sys_paths::{get_current_user_sid, get_windows_dir};
use winexhale_core::win_native::{get_path_security_info, read_service_state, PathSecurityInfo};

fn create_ntfs_junction(link: &Path, target: &Path) {
    let status = Command::new("cmd.exe")
        .args([
            "/C",
            "mklink",
            "/J",
            &link.to_string_lossy(),
            &target.to_string_lossy(),
        ])
        .status()
        .expect("mklink /J failed");
    assert!(status.success());
}

#[test]
fn test_verify_security_info_enforces_admin_owner_and_no_non_admin_writers() {
    let p = Path::new(r"C:\ProgramData\WinExhale");

    // Valid: owned by BUILTIN\Administrators, writable only by SYSTEM & Administrators
    let ok_info = PathSecurityInfo {
        owner_sid: ADMIN_OWNER_SID.to_string(),
        write_sids: HashSet::from(["S-1-5-18".to_string(), ADMIN_OWNER_SID.to_string()]),
        has_null_dacl: false,
    };
    assert!(verify_security_info(p, &ok_info).is_ok());

    // Invalid: NULL DACL
    let null_dacl = PathSecurityInfo {
        has_null_dacl: true,
        ..ok_info.clone()
    };
    assert!(verify_security_info(p, &null_dacl).is_err());

    // Invalid: non-Administrators owner (even SYSTEM or regular user)
    let user_owner = PathSecurityInfo {
        owner_sid: "S-1-5-21-12345-1001".to_string(),
        ..ok_info.clone()
    };
    assert!(verify_security_info(p, &user_owner).is_err());

    // Invalid: writable by BUILTIN\Users (S-1-5-32-545)
    let user_writer = PathSecurityInfo {
        owner_sid: ADMIN_OWNER_SID.to_string(),
        write_sids: HashSet::from([ADMIN_OWNER_SID.to_string(), "S-1-5-32-545".to_string()]),
        has_null_dacl: false,
    };
    assert!(verify_security_info(p, &user_writer).is_err());
}

#[test]
fn test_ensure_secure_backup_dir_rolls_back_fresh_dir_on_acl_failure_and_refuses_junction() {
    let tmp = TempDir::new().unwrap();
    let pd = tmp.path().join("ProgramData");
    fs::create_dir_all(&pd).unwrap();

    // 1. If icacls fails right after mkdir, freshly created empty dir MUST be removed
    let err = ensure_secure_backup_dir_with(
        &pd,
        |_| Ok(()),
        |_| Err("icacls failed".to_string()),
    );
    assert!(err.is_err());
    assert!(
        !pd.join("WinExhale").exists(),
        "Freshly created empty dir must be rolled back on icacls failure"
    );

    // 2. If verify fails right after mkdir, freshly created empty dir MUST be removed
    let err2 = ensure_secure_backup_dir_with(
        &pd,
        |_| Err("owner not Administrators".to_string()),
        |_| Ok(()),
    );
    assert!(err2.is_err());
    assert!(!pd.join("WinExhale").exists());

    // 3. Success creates WinExhale directory
    let (bdir, bfile) = ensure_secure_backup_dir_with(&pd, |_| Ok(()), |_| Ok(())).unwrap();
    assert!(bdir.is_dir());
    assert_eq!(bfile, bdir.join("backup.json"));

    // 4. Pre-existing junction at ProgramData\WinExhale MUST be refused
    let pd2 = tmp.path().join("ProgramData2");
    let evil = tmp.path().join("evil_target");
    fs::create_dir_all(&pd2).unwrap();
    fs::create_dir_all(&evil).unwrap();
    create_ntfs_junction(&pd2.join("WinExhale"), &evil);
    assert!(ensure_secure_backup_dir_with(&pd2, |_| Ok(()), |_| Ok(())).is_err());
}

#[test]
fn test_load_system_backup_readonly_does_not_create_dir_when_absent() {
    let tmp = TempDir::new().unwrap();
    let pd = tmp.path().join("ProgramDataRO");
    fs::create_dir_all(&pd).unwrap();

    let backup = load_system_backup_readonly_with(&pd, |_| Ok(())).unwrap();
    assert_eq!(backup.version, 1);
    assert!(backup.registry.is_empty());
    assert!(!pd.join("WinExhale").exists());
}

#[test]
fn test_atomic_write_json_and_python_v131_backup_format_compatibility() {
    let tmp = TempDir::new().unwrap();
    let target = tmp.path().join("backup.json");

    // Exact JSON written by Python WinExhale v1.3.1
    let python_v131_json = r#"{
  "version": 1,
  "registry": {
    "HKLM\\SOFTWARE\\Microsoft\\Windows\\Windows Error Reporting": {
      "Disabled": { "exists": true, "type": "REG_DWORD", "data": 0 },
      "DontShowUI": { "exists": false }
    }
  },
  "hkcu": {
    "S-1-5-21-100-200-300-1001": {
      "HKCU\\Control Panel\\Accessibility\\StickyKeys": {
        "Flags": { "exists": true, "type": "REG_SZ", "data": "510" }
      }
    }
  },
  "services": {
    "DiagTrack": { "exists": true, "startup_type": "Automatic", "status": "Running" }
  },
  "power_plan": {
    "active_guid": "381b4222-f694-41f0-9685-ff5bb260df2e"
  }
}"#;

    let parsed: SystemBackup = serde_json::from_str(python_v131_json).unwrap();
    atomic_write_json(&target, &parsed).unwrap();

    // Verify no lingering .tmp files
    let tmp_files: Vec<_> = fs::read_dir(tmp.path())
        .unwrap()
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().ends_with(".tmp"))
        .collect();
    assert!(tmp_files.is_empty());

    // Round-trip reload
    let reloaded: SystemBackup =
        serde_json::from_str(&fs::read_to_string(&target).unwrap()).unwrap();
    assert_eq!(reloaded.version, 1);
    assert_eq!(
        reloaded.power_plan.active_guid.as_deref(),
        Some(BALANCED_GUID)
    );
    assert_eq!(
        reloaded.services.get("DiagTrack").unwrap().startup_type.as_deref(),
        Some("Automatic")
    );
    assert_eq!(
        reloaded.hkcu["S-1-5-21-100-200-300-1001"][r"HKCU\Control Panel\Accessibility\StickyKeys"]
            ["Flags"]
            .data
            .as_ref()
            .and_then(|v| v.as_str()),
        Some("510")
    );
}

#[test]
fn test_backup_recording_sid_isolation_no_overwrite_and_skip_already_applied() {
    let mut backup = SystemBackup::default();
    let key = r"HKCU\Control Panel\Accessibility\StickyKeys";

    // Already in WinExhale applied state ("506") -> MUST NOT record as original!
    let skipped = record_registry_backup_in(
        &mut backup,
        "S-1-5-21-1-1001",
        key,
        "Flags",
        RegBackupEntry {
            exists: true,
            reg_type: Some("REG_SZ".to_string()),
            data: Some(serde_json::Value::from("506")),
        },
        None,
    )
    .unwrap();
    assert!(!skipped);
    assert!(backup.hkcu.is_empty());

    // Genuine original value ("510") -> recorded under user SID
    let saved = record_registry_backup_in(
        &mut backup,
        "S-1-5-21-1-1001",
        key,
        "Flags",
        RegBackupEntry {
            exists: true,
            reg_type: Some("REG_SZ".to_string()),
            data: Some(serde_json::Value::from("510")),
        },
        None,
    )
    .unwrap();
    assert!(saved);

    // Second write with different value -> MUST NOT overwrite original!
    let overwrite = record_registry_backup_in(
        &mut backup,
        "S-1-5-21-1-1001",
        key,
        "Flags",
        RegBackupEntry {
            exists: true,
            reg_type: Some("REG_SZ".to_string()),
            data: Some(serde_json::Value::from("999")),
        },
        None,
    )
    .unwrap();
    assert!(!overwrite);
    assert_eq!(
        backup.hkcu["S-1-5-21-1-1001"][key]["Flags"]
            .data
            .as_ref()
            .and_then(|v| v.as_str()),
        Some("510")
    );

    // Different SID gets its own isolated HKCU backup
    let saved_sid2 = record_registry_backup_in(
        &mut backup,
        "S-1-5-21-1-1002",
        key,
        "Flags",
        RegBackupEntry { exists: false, reg_type: None, data: None },
        None,
    )
    .unwrap();
    assert!(saved_sid2);
    assert!(!backup.hkcu["S-1-5-21-1-1002"][key]["Flags"].exists);

    // Service already Disabled/Stopped -> MUST NOT record as original
    assert!(!record_service_backup_in(
        &mut backup,
        "SysMain",
        ServiceBackupEntry {
            exists: true,
            startup_type: Some("Disabled".to_string()),
            status: Some("Stopped".to_string()),
        }
    )
    .unwrap());

    // Power plan already HIGH_PERF_GUID -> MUST NOT record as original
    assert!(!record_power_plan_backup_in(&mut backup, HIGH_PERF_GUID).unwrap());
    assert!(record_power_plan_backup_in(&mut backup, BALANCED_GUID).unwrap());
    // Never overwrite existing power plan backup
    assert!(!record_power_plan_backup_in(&mut backup, "a1841308-3541-4fab-bc81-f71556f20b4a").unwrap());
}

#[test]
fn test_tampered_backup_cannot_write_unknown_targets_or_wrong_types() {
    // Unknown registry key
    let unknown_entry = RegBackupEntry {
        exists: true,
        reg_type: Some("REG_SZ".to_string()),
        data: Some(serde_json::Value::from("evil.exe")),
    };
    assert!(validate_registry_restore_entry(
        r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
        "Backdoor",
        &unknown_entry
    )
    .is_err());

    // Known key, wrong type (REG_SZ instead of REG_DWORD)
    let wrong_type = RegBackupEntry {
        exists: true,
        reg_type: Some("REG_SZ".to_string()),
        data: Some(serde_json::Value::from("0")),
    };
    assert!(validate_registry_restore_entry(
        r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting",
        "Disabled",
        &wrong_type
    )
    .is_err());

    // Known key, DWORD out of u32 range
    let huge_dword = RegBackupEntry {
        exists: true,
        reg_type: Some("REG_DWORD".to_string()),
        data: Some(serde_json::Value::from(u64::MAX)),
    };
    assert!(validate_registry_restore_entry(
        r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting",
        "Disabled",
        &huge_dword
    )
    .is_err());

    // Unknown service
    let svc_entry = ServiceBackupEntry {
        exists: true,
        startup_type: Some("Automatic".to_string()),
        status: Some("Running".to_string()),
    };
    assert!(validate_service_restore_entry("WinDefend", &svc_entry).is_err());

    // Known service, invalid startup type
    let bad_svc = ServiceBackupEntry {
        exists: true,
        startup_type: Some("Boot".to_string()),
        status: Some("Running".to_string()),
    };
    assert!(validate_service_restore_entry("DiagTrack", &bad_svc).is_err());
}

#[test]
fn test_restore_deletes_absent_restores_exact_and_windows_defaults_exclude_accepted_privacy_policy() {
    let mut backup = SystemBackup::default();
    let sid = "S-1-5-21-100-1001";
    let pol_key = r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection";
    let sticky_key = r"HKCU\Control Panel\Accessibility\StickyKeys";

    record_registry_backup_in(
        &mut backup,
        sid,
        pol_key,
        "AllowTelemetry",
        RegBackupEntry { exists: false, reg_type: None, data: None },
        None,
    )
    .unwrap();
    record_registry_backup_in(
        &mut backup,
        sid,
        sticky_key,
        "Flags",
        RegBackupEntry {
            exists: true,
            reg_type: Some("REG_SZ".to_string()),
            data: Some(serde_json::Value::from("510")),
        },
        None,
    )
    .unwrap();

    // 1. Originally absent -> deleted on restore
    let mut deleted = Vec::new();
    let mut applied = Vec::new();
    let out1 = restore_registry_with(
        &backup,
        Some(sid),
        pol_key,
        "AllowTelemetry",
        false,
        |k, v, t, d| {
            applied.push((k.to_string(), v.to_string(), t.to_string(), d.clone()));
            Ok(())
        },
        |k, v| {
            deleted.push((k.to_string(), v.to_string()));
            Ok(())
        },
    );
    assert_eq!(out1, RestoreOutcome::Deleted);
    assert_eq!(deleted.len(), 1);

    // 2. Originally "510" -> restored to "510"
    let out2 = restore_registry_with(
        &backup,
        Some(sid),
        sticky_key,
        "Flags",
        false,
        |k, v, t, d| {
            applied.push((k.to_string(), v.to_string(), t.to_string(), d.clone()));
            Ok(())
        },
        |_, _| Ok(()),
    );
    assert_eq!(out2, RestoreOutcome::Restored("510".to_string()));
    assert_eq!(applied.len(), 1);

    // 3. AcceptedPrivacyPolicy MUST NOT be in WINDOWS_DEFAULT_REGISTRY (untouched without backup!)
    let defaults = windows_default_registry();
    assert!(!defaults.contains_key(&(
        r"hkcu\software\microsoft\personalization\settings".to_string(),
        "acceptedprivacypolicy".to_string()
    )));
    let empty_backup = SystemBackup::default();
    let out_ap = restore_registry_with(
        &empty_backup,
        Some(sid),
        r"HKCU\SOFTWARE\Microsoft\Personalization\Settings",
        "AcceptedPrivacyPolicy",
        true,
        |_, _, _, _| panic!("AcceptedPrivacyPolicy must NOT be written without backup!"),
        |_, _| panic!("AcceptedPrivacyPolicy must NOT be deleted without backup!"),
    );
    assert_eq!(out_ap, RestoreOutcome::NoBackup);

    // 4. Policy keys default to Deleted when use_windows_defaults = true
    let out_pol = restore_registry_with(
        &empty_backup,
        Some(sid),
        pol_key,
        "AllowTelemetry",
        true,
        |_, _, _, _| panic!("Policy key should be deleted, not written"),
        |_, _| Ok(()),
    );
    assert_eq!(out_pol, RestoreOutcome::Deleted);

    // 5. Services defaults table check
    let svc_defs = windows_default_services();
    assert_eq!(svc_defs["dmwappushservice"].startup_type.as_deref(), Some("Manual"));
    assert_eq!(svc_defs["dmwappushservice"].status.as_deref(), Some("Stopped"));
    assert_eq!(svc_defs["WSearch"].startup_type.as_deref(), Some("AutomaticDelayedStart"));
    let out_svc = restore_service_with(&empty_backup, "dmwappushservice", true, |n, st, s| {
        assert_eq!(n, "dmwappushservice");
        assert_eq!(st, "Manual");
        assert_eq!(s, "Stopped");
        Ok(())
    });
    assert_eq!(out_svc, RestoreOutcome::Restored("Manual/Stopped".to_string()));

    // 6. count_missing_backups_in + TaskbarDa detection
    let (missing, total) = count_missing_backups_in(
        &backup,
        Some(sid),
        &[(sticky_key, "Flags"), (r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting", "Disabled")],
        &["DiagTrack"],
        true,
    );
    assert_eq!((missing, total), (3, 4));
    assert!(is_taskbarda_protected_failure("TaskbarDa", false));
    assert!(is_taskbarda_protected_failure("taskbarda", false));
    assert!(!is_taskbarda_protected_failure("TaskbarDa", true));
    assert!(!is_taskbarda_protected_failure("HideFileExt", false));
}

// ---------- Strictly READ-ONLY, unmocked real Windows API tests ------------

#[test]
fn test_real_readonly_get_current_user_sid() {
    let sid = get_current_user_sid().unwrap();
    assert!(sid.starts_with("S-1-5-"), "Unexpected SID: {sid}");
}

#[test]
fn test_real_readonly_get_path_security_info_temp_and_windows_dir() {
    let win_dir = get_windows_dir().unwrap();
    let info = get_path_security_info(&win_dir).unwrap();
    assert!(!info.has_null_dacl);
    assert!(info.owner_sid.starts_with("S-1-"));
    assert!(
        !info.write_sids.contains("S-1-5-32-545"),
        "BUILTIN\\Users must not have write access to Windows dir"
    );

    let tmp = TempDir::new().unwrap();
    let tinfo = get_path_security_info(tmp.path()).unwrap();
    assert!(!tinfo.has_null_dacl);
    assert!(tinfo.owner_sid.starts_with("S-1-"));
    assert!(!tinfo.write_sids.is_empty());
}

#[test]
fn test_real_readonly_read_service_state_via_native_scm() {
    let state = read_service_state("WSearch").unwrap();
    if state.exists {
        let st = state.startup_type.as_deref().unwrap();
        let status = state.status.as_deref().unwrap();
        assert!(ALLOWED_SERVICE_STARTUPS.contains(&st), "Unexpected startup: {st}");
        assert!(ALLOWED_SERVICE_STATUSES.contains(&status), "Unexpected status: {status}");
    }
}
