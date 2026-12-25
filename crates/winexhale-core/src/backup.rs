use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

use windows_sys::Win32::Storage::FileSystem::{MoveFileExW, MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH};

use crate::catalog::{
    applied_registry_targets, canonical_service_name, known_registry_specs, parse_typed_reg_json,
    windows_default_registry, windows_default_services, RegBackupEntry, ServiceBackupEntry,
    ALLOWED_SERVICE_STARTUPS, ALLOWED_SERVICE_STATUSES, APP_NAME, HIGH_PERF_GUID,
};
use crate::runner::run_simple;
use crate::sys_paths::{
    get_current_user_sid, get_known_program_data, is_path_reparse_point, path_to_wide, system_exe,
};
use crate::win_native::{
    apply_registry_value, configure_service_native, delete_registry_value, get_path_security_info,
    parse_reg_key, read_registry_state, read_service_state, PathSecurityInfo,
};

pub const ADMIN_OWNER_SID: &str = "S-1-5-32-544"; // BUILTIN\Administrators
pub const TRUSTED_ADMIN_SIDS: &[&str] = &[
    "S-1-5-18",     // NT AUTHORITY\SYSTEM
    "S-1-5-32-544", // BUILTIN\Administrators
];

/// Exact 100%-compatible schema with WinExhale v1.3.1 `%ProgramData%\WinExhale\backup.json`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SystemBackup {
    #[serde(default = "default_backup_version")]
    pub version: u32,
    #[serde(default)]
    pub registry: BTreeMap<String, BTreeMap<String, RegBackupEntry>>,
    #[serde(default)]
    pub hkcu: BTreeMap<String, BTreeMap<String, BTreeMap<String, RegBackupEntry>>>,
    #[serde(default)]
    pub services: BTreeMap<String, ServiceBackupEntry>,
    #[serde(default)]
    pub power_plan: PowerPlanBackup,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PowerPlanBackup {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub active_guid: Option<String>,
}

fn default_backup_version() -> u32 {
    1
}

impl Default for SystemBackup {
    fn default() -> Self {
        Self {
            version: 1,
            registry: BTreeMap::new(),
            hkcu: BTreeMap::new(),
            services: BTreeMap::new(),
            power_plan: PowerPlanBackup::default(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RestoreOutcome {
    Restored(String),
    Deleted,
    NoBackup,
    Invalid(String),
    Error(String),
}

/// Pure security policy check on PathSecurityInfo (unit-testable without touching host ACLs).
pub fn verify_security_info(path: &Path, info: &PathSecurityInfo) -> Result<(), String> {
    if info.has_null_dacl {
        return Err(format!(
            "Refusing backup path with NULL DACL ({})",
            path.display()
        ));
    }
    if info.owner_sid != ADMIN_OWNER_SID {
        return Err(format!(
            "Refusing backup path not owned by Administrators ({ADMIN_OWNER_SID}): owner={} ({})",
            info.owner_sid,
            path.display()
        ));
    }
    let mut untrusted: Vec<&str> = info
        .write_sids
        .iter()
        .map(String::as_str)
        .filter(|sid| !TRUSTED_ADMIN_SIDS.contains(sid))
        .collect();
    if !untrusted.is_empty() {
        untrusted.sort_unstable();
        return Err(format!(
            "Refusing backup path writable by non-admin SID(s) {untrusted:?} ({})",
            path.display()
        ));
    }
    Ok(())
}

/// Verify an on-disk path is not a reparse point, is owned by Administrators, and has no non-admin write ACEs.
pub fn verify_secure_backup_path(path: &Path) -> Result<(), String> {
    if is_path_reparse_point(path) {
        return Err(format!(
            "Refusing backup path: reparse point detected ({})",
            path.display()
        ));
    }
    let info = get_path_security_info(path).map_err(|e| e.to_string())?;
    verify_security_info(path, &info)
}

/// Ensure `<program_data>\WinExhale` exists and is hardened with admin-only write ACL.
/// On failure right after creating the directory, removes the freshly created empty directory.
pub fn ensure_secure_backup_dir_with<FSec, FIcacls>(
    program_data: &Path,
    mut verify_fn: FSec,
    mut icacls_fn: FIcacls,
) -> Result<(PathBuf, PathBuf), String>
where
    FSec: FnMut(&Path) -> Result<(), String>,
    FIcacls: FnMut(&Path) -> Result<(), String>,
{
    if is_path_reparse_point(program_data) {
        return Err(format!(
            "ProgramData is a reparse point: {}",
            program_data.display()
        ));
    }

    let backup_dir = program_data.join(APP_NAME);
    let backup_file = backup_dir.join("backup.json");

    if fs::symlink_metadata(&backup_dir).is_err() {
        fs::create_dir(&backup_dir).map_err(|e| e.to_string())?;
        if let Err(err) = icacls_fn(&backup_dir).and_then(|_| verify_fn(&backup_dir)) {
            if !is_path_reparse_point(&backup_dir) {
                let _ = fs::remove_dir(&backup_dir);
            }
            return Err(err);
        }
    } else {
        if is_path_reparse_point(&backup_dir) {
            return Err(format!(
                "Backup directory is a reparse point: {}",
                backup_dir.display()
            ));
        }
        let meta = fs::symlink_metadata(&backup_dir).map_err(|e| e.to_string())?;
        if !meta.is_dir() {
            return Err(format!(
                "Backup path is not a directory: {}",
                backup_dir.display()
            ));
        }
        verify_fn(&backup_dir)?;
    }

    if let Ok(meta) = fs::symlink_metadata(&backup_file) {
        if is_path_reparse_point(&backup_file) {
            return Err(format!(
                "Backup file is a reparse point: {}",
                backup_file.display()
            ));
        }
        if !meta.is_file() {
            return Err(format!(
                "Backup file is not a regular file: {}",
                backup_file.display()
            ));
        }
        verify_fn(&backup_file)?;
    }

    Ok((backup_dir, backup_file))
}

fn run_icacls_harden(dir: &Path) -> Result<(), String> {
    let icacls = system_exe("icacls.exe").map_err(|e| e.to_string())?;
    let dir_str = dir.to_string_lossy();
    let res = run_simple(
        &icacls,
        &[
            &dir_str,
            "/inheritance:r",
            "/grant:r",
            "*S-1-5-18:(OI)(CI)F",
            "/grant:r",
            "*S-1-5-32-544:(OI)(CI)F",
            "/grant:r",
            "*S-1-5-32-545:(OI)(CI)RX",
        ],
        30,
        true,
    );
    if res.code != 0 {
        return Err(format!(
            "Failed to harden ACL on {}: {}",
            dir.display(),
            res.output.trim()
        ));
    }
    Ok(())
}

pub fn ensure_secure_backup_dir() -> Result<(PathBuf, PathBuf), String> {
    let pd = get_known_program_data()
        .ok_or_else(|| "SHGetKnownFolderPath(ProgramData) returned no path".to_string())?;
    ensure_secure_backup_dir_with(&pd, verify_secure_backup_path, run_icacls_harden)
}

/// Atomically write JSON via exclusive temp file + sync_all + MoveFileExW(REPLACE_EXISTING | WRITE_THROUGH).
pub fn atomic_write_json<T: Serialize>(path: &Path, data: &T) -> Result<(), String> {
    let parent = path
        .parent()
        .ok_or_else(|| format!("Path has no parent: {}", path.display()))?;
    if is_path_reparse_point(parent)
        || (fs::symlink_metadata(path).is_ok() && is_path_reparse_point(path))
    {
        return Err(format!(
            "Refusing atomic write through reparse point: {}",
            path.display()
        ));
    }

    let payload = serde_json::to_string_pretty(data).map_err(|e| e.to_string())?;
    let tmp_name = format!(
        ".backup.{}.{}.tmp",
        std::process::id(),
        uuid::Uuid::new_v4().simple()
    );
    let tmp_path = parent.join(tmp_name);

    let write_res = (|| -> Result<(), String> {
        let mut f = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&tmp_path)
            .map_err(|e| e.to_string())?;
        f.write_all(payload.as_bytes()).map_err(|e| e.to_string())?;
        f.sync_all().map_err(|e| e.to_string())?;
        drop(f);

        let src_w = path_to_wide(&tmp_path);
        let dst_w = path_to_wide(path);
        let ok = unsafe {
            MoveFileExW(
                src_w.as_ptr(),
                dst_w.as_ptr(),
                MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
            )
        };
        if ok == 0 {
            return Err(format!(
                "MoveFileExW failed: {}",
                std::io::Error::last_os_error()
            ));
        }
        Ok(())
    })();

    if write_res.is_err() {
        let _ = fs::remove_file(&tmp_path);
    }
    write_res
}

/// Load backup.json without creating ProgramData\WinExhale if absent; verifies existing paths.
pub fn load_system_backup_readonly_with<FSec>(
    program_data: &Path,
    mut verify_fn: FSec,
) -> Result<SystemBackup, String>
where
    FSec: FnMut(&Path) -> Result<(), String>,
{
    if is_path_reparse_point(program_data) {
        return Err(format!(
            "ProgramData is a reparse point: {}",
            program_data.display()
        ));
    }
    let backup_dir = program_data.join(APP_NAME);
    let backup_file = backup_dir.join("backup.json");

    if fs::symlink_metadata(&backup_dir).is_err() {
        return Ok(SystemBackup::default());
    }
    if is_path_reparse_point(&backup_dir) {
        return Err(format!(
            "Backup directory is a reparse point: {}",
            backup_dir.display()
        ));
    }
    let meta = fs::symlink_metadata(&backup_dir).map_err(|e| e.to_string())?;
    if !meta.is_dir() {
        return Err(format!(
            "Backup path is not a directory: {}",
            backup_dir.display()
        ));
    }
    verify_fn(&backup_dir)?;

    if fs::symlink_metadata(&backup_file).is_err() {
        return Ok(SystemBackup::default());
    }
    if is_path_reparse_point(&backup_file) {
        return Err(format!(
            "Backup file is a reparse point: {}",
            backup_file.display()
        ));
    }
    let fmeta = fs::symlink_metadata(&backup_file).map_err(|e| e.to_string())?;
    if !fmeta.is_file() {
        return Err(format!(
            "Backup file is not a regular file: {}",
            backup_file.display()
        ));
    }
    verify_fn(&backup_file)?;

    let text = fs::read_to_string(&backup_file).map_err(|e| e.to_string())?;
    let val: serde_json::Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    if !val.is_object() {
        return Err("backup.json root must be a JSON object".to_string());
    }
    serde_json::from_value(val).map_err(|e| e.to_string())
}

pub fn load_system_backup_readonly() -> Result<SystemBackup, String> {
    let pd = get_known_program_data()
        .ok_or_else(|| "SHGetKnownFolderPath(ProgramData) returned no path".to_string())?;
    load_system_backup_readonly_with(&pd, verify_secure_backup_path)
}

pub fn load_system_backup() -> Result<SystemBackup, String> {
    let (_dir, file) = ensure_secure_backup_dir()?;
    if fs::symlink_metadata(&file).is_err() {
        return Ok(SystemBackup::default());
    }
    let text = fs::read_to_string(&file).map_err(|e| e.to_string())?;
    let val: serde_json::Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    if !val.is_object() {
        return Err("backup.json root must be a JSON object".to_string());
    }
    serde_json::from_value(val).map_err(|e| e.to_string())
}

pub fn save_system_backup(data: &SystemBackup) -> Result<(), String> {
    let (_dir, file) = ensure_secure_backup_dir()?;
    atomic_write_json(&file, data)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ValidatedRegRestore {
    pub canonical_key: &'static str,
    pub canonical_val: &'static str,
    pub exists: bool,
    pub reg_type: Option<String>,
    pub data: Option<serde_json::Value>,
}

/// Strictly validate a backup.json registry entry against KNOWN_REGISTRY_SPECS and allowed types.
pub fn validate_registry_restore_entry(
    full_key: &str,
    value_name: &str,
    entry: &RegBackupEntry,
) -> Result<ValidatedRegRestore, String> {
    let specs = known_registry_specs();
    let norm = (full_key.to_ascii_lowercase(), value_name.to_ascii_lowercase());
    let spec = specs.get(&norm).ok_or_else(|| {
        format!("Unknown registry target not in application allowlist: {full_key}\\{value_name}")
    })?;

    if !entry.exists {
        return Ok(ValidatedRegRestore {
            canonical_key: spec.canonical_key,
            canonical_val: spec.canonical_val,
            exists: false,
            reg_type: None,
            data: None,
        });
    }

    let rtype = entry.reg_type.as_deref().ok_or_else(|| {
        format!(
            "Missing registry type for {}\\{}",
            spec.canonical_key, spec.canonical_val
        )
    })?;
    if !spec.allowed_types.contains(rtype) {
        return Err(format!(
            "Disallowed registry type {rtype:?} for {}\\{}",
            spec.canonical_key, spec.canonical_val
        ));
    }

    let data = entry.data.as_ref().ok_or_else(|| {
        format!(
            "Missing registry data for {}\\{}",
            spec.canonical_key, spec.canonical_val
        )
    })?;

    match rtype {
        "REG_DWORD" => {
            if data.is_boolean() {
                return Err(format!(
                    "Invalid boolean REG_DWORD data for {}\\{}",
                    spec.canonical_key, spec.canonical_val
                ));
            }
            let num = data.as_u64().ok_or_else(|| {
                format!(
                    "Invalid REG_DWORD data {data} for {}\\{}",
                    spec.canonical_key, spec.canonical_val
                )
            })?;
            if num > u32::MAX as u64 {
                return Err(format!(
                    "REG_DWORD out of range ({num}) for {}\\{}",
                    spec.canonical_key, spec.canonical_val
                ));
            }
        }
        "REG_SZ" | "REG_EXPAND_SZ" => {
            let s = data.as_str().ok_or_else(|| {
                format!(
                    "Invalid {rtype} data {data} for {}\\{}",
                    spec.canonical_key, spec.canonical_val
                )
            })?;
            if s.contains('\0') || s.len() > 1024 {
                return Err(format!(
                    "Invalid {rtype} content/length for {}\\{}",
                    spec.canonical_key, spec.canonical_val
                ));
            }
        }
        other => {
            return Err(format!("Unsupported restore type {other:?}"));
        }
    }

    Ok(ValidatedRegRestore {
        canonical_key: spec.canonical_key,
        canonical_val: spec.canonical_val,
        exists: true,
        reg_type: Some(rtype.to_string()),
        data: Some(data.clone()),
    })
}

/// Strictly validate a backup.json service entry against KNOWN_SERVICES and allowed enums.
pub fn validate_service_restore_entry(
    service_name: &str,
    entry: &ServiceBackupEntry,
) -> Result<(&'static str, String, String), String> {
    let canonical = canonical_service_name(service_name)
        .ok_or_else(|| format!("Unknown service not in application allowlist: {service_name:?}"))?;
    if !entry.exists {
        return Err(format!("Service entry missing or absent for {canonical}"));
    }
    let startup_type = entry
        .startup_type
        .as_deref()
        .filter(|s| ALLOWED_SERVICE_STARTUPS.contains(s))
        .ok_or_else(|| {
            format!(
                "Invalid service startup_type {:?} for {canonical}",
                entry.startup_type
            )
        })?;
    let status = entry
        .status
        .as_deref()
        .filter(|s| ALLOWED_SERVICE_STATUSES.contains(s))
        .ok_or_else(|| format!("Invalid service status {:?} for {canonical}", entry.status))?;
    Ok((canonical, startup_type.to_string(), status.to_string()))
}

/// Core testable backup-recording logic for a known registry value.
/// Never overwrites an existing original backup, and never records a value already in WinExhale's applied state.
pub fn record_registry_backup_in(
    backup: &mut SystemBackup,
    sid: &str,
    full_key: &str,
    value_name: &str,
    current_state: RegBackupEntry,
    target_override: Option<(&str, &str)>,
) -> Result<bool, String> {
    let specs = known_registry_specs();
    let norm = (full_key.to_ascii_lowercase(), value_name.to_ascii_lowercase());
    let spec = specs
        .get(&norm)
        .ok_or_else(|| format!("Unknown registry target: {full_key}\\{value_name}"))?;
    let (_root, hive, _sub) = parse_reg_key(spec.canonical_key)?;

    let already_backed_up = if hive == "HKCU" {
        backup
            .hkcu
            .get(sid)
            .and_then(|u| u.get(spec.canonical_key))
            .is_some_and(|k| k.contains_key(spec.canonical_val))
    } else {
        backup
            .registry
            .get(spec.canonical_key)
            .is_some_and(|k| k.contains_key(spec.canonical_val))
    };

    if already_backed_up {
        return Ok(false); // Never overwrite original backup
    }

    let applied_map = applied_registry_targets();
    let applied_target: Option<(String, serde_json::Value)> =
        if let Some((ttype, tdata)) = target_override {
            Some((ttype.to_string(), parse_typed_reg_json(ttype, tdata)))
        } else {
            applied_map
                .get(&norm)
                .map(|(t, v)| ((*t).to_string(), v.clone()))
        };

    if let Some((at, av)) = applied_target {
        if current_state.exists
            && current_state.reg_type.as_deref() == Some(at.as_str())
            && current_state.data.as_ref() == Some(&av)
        {
            return Ok(false); // Already in WinExhale's applied state; do not record as original
        }
    }

    let key_map = if hive == "HKCU" {
        backup
            .hkcu
            .entry(sid.to_string())
            .or_default()
            .entry(spec.canonical_key.to_string())
            .or_default()
    } else {
        backup
            .registry
            .entry(spec.canonical_key.to_string())
            .or_default()
    };
    key_map.insert(spec.canonical_val.to_string(), current_state);
    Ok(true)
}

pub fn backup_registry_initial(
    full_key: &str,
    value_name: &str,
    target_override: Option<(&str, &str)>,
) -> Result<bool, String> {
    let (_root, hive, _sub) = parse_reg_key(full_key)?;
    let sid = if hive == "HKCU" {
        get_current_user_sid().map_err(|e| e.to_string())?
    } else {
        String::new()
    };
    let mut backup = load_system_backup()?;
    let current = read_registry_state(full_key, value_name)?;
    let changed = record_registry_backup_in(
        &mut backup,
        &sid,
        full_key,
        value_name,
        current,
        target_override,
    )?;
    if changed {
        save_system_backup(&backup)?;
    }
    Ok(changed)
}

/// Core testable backup-recording logic for a known service.
pub fn record_service_backup_in(
    backup: &mut SystemBackup,
    service_name: &str,
    current_state: ServiceBackupEntry,
) -> Result<bool, String> {
    let canonical = canonical_service_name(service_name)
        .ok_or_else(|| format!("Unknown service: {service_name:?}"))?;
    if backup.services.contains_key(canonical) {
        return Ok(false); // Never overwrite original backup
    }
    if current_state.exists
        && current_state.startup_type.as_deref() == Some("Disabled")
        && current_state.status.as_deref() == Some("Stopped")
    {
        return Ok(false); // Already in WinExhale's applied state
    }
    backup.services.insert(canonical.to_string(), current_state);
    Ok(true)
}

pub fn backup_service_initial(service_name: &str) -> Result<bool, String> {
    let mut backup = load_system_backup()?;
    let current = read_service_state(service_name)?;
    let changed = record_service_backup_in(&mut backup, service_name, current)?;
    if changed {
        save_system_backup(&backup)?;
    }
    Ok(changed)
}

/// Core testable backup-recording logic for active power plan GUID.
pub fn record_power_plan_backup_in(backup: &mut SystemBackup, active_guid: &str) -> Result<bool, String> {
    if backup.power_plan.active_guid.is_some() {
        return Ok(false);
    }
    let parsed = uuid::Uuid::parse_str(active_guid)
        .map_err(|_| format!("Invalid power plan GUID: {active_guid:?}"))?
        .to_string();
    if parsed.eq_ignore_ascii_case(HIGH_PERF_GUID) {
        return Ok(false); // Already in WinExhale's applied state
    }
    backup.power_plan.active_guid = Some(parsed);
    Ok(true)
}

pub fn is_taskbarda_protected_failure(value_name: &str, ok: bool) -> bool {
    !ok && value_name.eq_ignore_ascii_case("taskbarda")
}

/// Count how many requested targets are absent from backup.json (read-only, never creates ProgramData\WinExhale).
pub fn count_missing_backups_in(
    backup: &SystemBackup,
    sid: Option<&str>,
    reg_targets: &[(&str, &str)],
    service_targets: &[&str],
    check_power: bool,
) -> (usize, usize) {
    let specs = known_registry_specs();
    let mut missing = 0usize;
    let mut total = 0usize;

    for &(full_key, val_name) in reg_targets {
        let norm = (full_key.to_ascii_lowercase(), val_name.to_ascii_lowercase());
        let Some(spec) = specs.get(&norm) else {
            continue;
        };
        total += 1;
        let entry = if spec.canonical_key.to_ascii_uppercase().starts_with("HKCU\\") {
            sid.and_then(|s| backup.hkcu.get(s))
                .and_then(|u| u.get(spec.canonical_key))
                .and_then(|k| k.get(spec.canonical_val))
        } else {
            backup
                .registry
                .get(spec.canonical_key)
                .and_then(|k| k.get(spec.canonical_val))
        };
        if entry.is_none() {
            missing += 1;
        }
    }

    for &svc in service_targets {
        let Some(cname) = canonical_service_name(svc) else {
            continue;
        };
        total += 1;
        let present = backup
            .services
            .get(cname)
            .map(|e| e.exists)
            .unwrap_or(false);
        if !present {
            missing += 1;
        }
    }

    if check_power {
        total += 1;
        if backup.power_plan.active_guid.is_none() {
            missing += 1;
        }
    }

    (missing, total)
}

pub fn count_missing_backups(
    reg_targets: &[(&str, &str)],
    service_targets: &[&str],
    check_power: bool,
) -> Result<(usize, usize), String> {
    let backup = load_system_backup_readonly()?;
    let needs_sid = reg_targets
        .iter()
        .any(|(k, _)| k.to_ascii_uppercase().starts_with("HKCU\\"));
    let sid = if needs_sid {
        Some(get_current_user_sid().map_err(|e| e.to_string())?)
    } else {
        None
    };
    Ok(count_missing_backups_in(
        &backup,
        sid.as_deref(),
        reg_targets,
        service_targets,
        check_power,
    ))
}

/// Resolve and execute a registry restore strictly from `backup` (or explicit Windows defaults if confirmed).
pub fn restore_registry_with<FApply, FDel>(
    backup: &SystemBackup,
    sid: Option<&str>,
    full_key: &str,
    value_name: &str,
    use_windows_defaults: bool,
    mut apply_fn: FApply,
    mut delete_fn: FDel,
) -> RestoreOutcome
where
    FApply: FnMut(&str, &str, &str, &serde_json::Value) -> Result<(), String>,
    FDel: FnMut(&str, &str) -> Result<(), String>,
{
    let specs = known_registry_specs();
    let norm = (full_key.to_ascii_lowercase(), value_name.to_ascii_lowercase());
    let Some(spec) = specs.get(&norm) else {
        return RestoreOutcome::Invalid(format!("Unknown registry target: {full_key}\\{value_name}"));
    };

    let saved = if spec.canonical_key.to_ascii_uppercase().starts_with("HKCU\\") {
        sid.and_then(|s| backup.hkcu.get(s))
            .and_then(|u| u.get(spec.canonical_key))
            .and_then(|k| k.get(spec.canonical_val))
            .cloned()
    } else {
        backup
            .registry
            .get(spec.canonical_key)
            .and_then(|k| k.get(spec.canonical_val))
            .cloned()
    };

    let entry = match saved {
        Some(e) => e,
        None => {
            if !use_windows_defaults {
                return RestoreOutcome::NoBackup;
            }
            match windows_default_registry().get(&norm).cloned() {
                Some(def) => def,
                None => return RestoreOutcome::NoBackup,
            }
        }
    };

    let validated =
        match validate_registry_restore_entry(spec.canonical_key, spec.canonical_val, &entry) {
            Ok(v) => v,
            Err(e) => return RestoreOutcome::Invalid(e),
        };

    if !validated.exists {
        return match delete_fn(validated.canonical_key, validated.canonical_val) {
            Ok(()) => RestoreOutcome::Deleted,
            Err(e) => RestoreOutcome::Error(e),
        };
    }

    let rt = validated.reg_type.unwrap_or_default();
    let dt = validated.data.unwrap_or(serde_json::Value::Null);
    match apply_fn(validated.canonical_key, validated.canonical_val, &rt, &dt) {
        Ok(()) => {
            let shown = if let Some(s) = dt.as_str() {
                s.to_string()
            } else {
                dt.to_string()
            };
            RestoreOutcome::Restored(shown)
        }
        Err(e) => RestoreOutcome::Error(e),
    }
}

pub fn restore_registry_from_backup(
    full_key: &str,
    value_name: &str,
    use_windows_defaults: bool,
) -> Result<RestoreOutcome, String> {
    let backup = load_system_backup_readonly()?;
    let sid = if full_key.to_ascii_uppercase().starts_with("HKCU\\") {
        Some(get_current_user_sid().map_err(|e| e.to_string())?)
    } else {
        None
    };
    Ok(restore_registry_with(
        &backup,
        sid.as_deref(),
        full_key,
        value_name,
        use_windows_defaults,
        apply_registry_value,
        delete_registry_value,
    ))
}

/// Resolve and execute a service restore strictly from `backup` (or explicit Windows defaults if confirmed).
pub fn restore_service_with<FConfig>(
    backup: &SystemBackup,
    service_name: &str,
    use_windows_defaults: bool,
    mut config_fn: FConfig,
) -> RestoreOutcome
where
    FConfig: FnMut(&str, &str, &str) -> Result<(), String>,
{
    let Some(cname) = canonical_service_name(service_name) else {
        return RestoreOutcome::Invalid(format!("Unknown service: {service_name:?}"));
    };

    let saved = backup.services.get(cname).filter(|e| e.exists).cloned();
    let entry = match saved {
        Some(e) => e,
        None => {
            if !use_windows_defaults {
                return RestoreOutcome::NoBackup;
            }
            match windows_default_services().get(cname).cloned() {
                Some(def) => def,
                None => return RestoreOutcome::NoBackup,
            }
        }
    };

    let (canonical, startup_type, status) = match validate_service_restore_entry(cname, &entry) {
        Ok(v) => v,
        Err(e) => return RestoreOutcome::Invalid(e),
    };

    match config_fn(canonical, &startup_type, &status) {
        Ok(()) => RestoreOutcome::Restored(format!("{startup_type}/{status}")),
        Err(e) => RestoreOutcome::Error(e),
    }
}

pub fn restore_service_from_backup(
    service_name: &str,
    use_windows_defaults: bool,
) -> Result<RestoreOutcome, String> {
    let backup = load_system_backup_readonly()?;
    Ok(restore_service_with(
        &backup,
        service_name,
        use_windows_defaults,
        configure_service_native,
    ))
}
