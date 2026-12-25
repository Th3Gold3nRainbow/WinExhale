use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, SystemTime};
use tempfile::TempDir;

static ENV_LOCK: Mutex<()> = Mutex::new(());
static BASE_TEMP: OnceLock<PathBuf> = OnceLock::new();

/// Create an isolated TempDir rooted in the process's initial temp directory so
/// parallel tests that temporarily spoof `TEMP`/`TMP` can never hijack or delete
/// another test's `TempDir`.
fn isolated_tempdir() -> TempDir {
    let base = BASE_TEMP.get_or_init(|| {
        let _g = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        std::env::temp_dir()
    });
    tempfile::tempdir_in(base).unwrap()
}

use winexhale_core::cleaner::{
    clean_directory_with, get_junk_temp_targets, is_excluded_clean_dir, scan_directory_with,
    TEMP_MIN_AGE_SECONDS,
};
use winexhale_core::runner::run_powershell;
use winexhale_core::startup::{
    is_safe_startup_filename, move_no_overwrite, scan_startup_folder_items,
    startup_toggle_folder_with, validate_direct_child, StartupBackupEntry, StartupItem,
    StartupPaths,
};
use winexhale_core::sys_paths::{
    get_windows_dir, is_path_reparse_point, ps_quote, resolve_winget_in, system_exe,
};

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
        .expect("mklink /J failed to spawn");
    assert!(status.success(), "mklink /J failed");
}

fn set_file_mtime_old(path: &Path, hours_ago: u64) {
    let old = SystemTime::now() - Duration::from_secs(hours_ago * 3600);
    let f = fs::OpenOptions::new().write(true).open(path).unwrap();
    f.set_modified(old).unwrap();
}

#[test]
fn test_junction_target_remains_intact_on_scan_and_clean() {
    let tmp = isolated_tempdir();
    let root = tmp.path().join("temp_root");
    let witness_dir = tmp.path().join("witness_target");
    fs::create_dir_all(&root).unwrap();
    fs::create_dir_all(&witness_dir).unwrap();

    let witness_file = witness_dir.join("precious.txt");
    fs::write(&witness_file, b"DO NOT DELETE THIS WITNESS FILE").unwrap();
    set_file_mtime_old(&witness_file, 48);

    let old_file = root.join("stale.tmp");
    fs::write(&old_file, b"stale_junk_12345").unwrap();
    set_file_mtime_old(&old_file, 48);

    let junction = root.join("evil_junction");
    create_ntfs_junction(&junction, &witness_dir);
    assert!(is_path_reparse_point(&junction));

    let scanned = scan_directory_with(&root, TEMP_MIN_AGE_SECONDS, true, None);
    assert_eq!(scanned, b"stale_junk_12345".len() as u64);

    let stats = clean_directory_with(&root, TEMP_MIN_AGE_SECONDS, true, None);
    assert_eq!(stats.removed_files, 1);
    assert!(!old_file.exists(), "Old temp file should be removed");
    assert!(
        witness_file.exists(),
        "Witness file inside junction target MUST remain intact!"
    );
    assert_eq!(
        fs::read(&witness_file).unwrap(),
        b"DO NOT DELETE THIS WITNESS FILE"
    );
}

#[test]
fn test_excludes_mei_dirs_and_explicit_meipass() {
    let tmp = isolated_tempdir();
    let root = tmp.path().join("fake_temp");
    let mei = root.join("_MEI987654");
    let meipass = root.join("custom_runtime_dir");
    let normal_sub = root.join("old_cache");
    fs::create_dir_all(&mei).unwrap();
    fs::create_dir_all(&meipass).unwrap();
    fs::create_dir_all(&normal_sub).unwrap();

    let mei_file = mei.join("python314.dll");
    let mp_file = meipass.join("app.dat");
    let junk_file = normal_sub.join("junk.bin");

    for f in [&mei_file, &mp_file, &junk_file] {
        fs::write(f, b"0123456789").unwrap();
        set_file_mtime_old(f, 72);
    }

    let scanned = scan_directory_with(&root, TEMP_MIN_AGE_SECONDS, true, Some(&meipass));
    assert_eq!(scanned, 10);

    let stats = clean_directory_with(&root, TEMP_MIN_AGE_SECONDS, true, Some(&meipass));
    assert_eq!(stats.removed_files, 1);
    assert!(mei_file.exists(), "_MEI* dir MUST be preserved");
    assert!(mp_file.exists(), "Explicit excluded dir MUST be preserved");
    assert!(!junk_file.exists(), "Regular old temp file should be removed");

    // Also verify is_excluded_clean_dir when parent is in temp_norms even if is_temp_root=false
    let mut norms = HashSet::new();
    norms.insert(root.to_string_lossy().to_ascii_lowercase());
    assert!(is_excluded_clean_dir(&mei, &norms, false, None));
}

#[test]
fn test_temp_files_younger_than_24h_are_kept() {
    let tmp = isolated_tempdir();
    let root = tmp.path().join("temp_age");
    fs::create_dir_all(&root).unwrap();

    let fresh = root.join("recent.tmp");
    let old = root.join("old.tmp");
    fs::write(&fresh, b"fresh_data").unwrap();
    fs::write(&old, b"old_data_123").unwrap();
    set_file_mtime_old(&old, 26);

    let scanned = scan_directory_with(&root, TEMP_MIN_AGE_SECONDS, true, None);
    assert_eq!(scanned, b"old_data_123".len() as u64);

    let stats = clean_directory_with(&root, TEMP_MIN_AGE_SECONDS, true, None);
    assert_eq!(stats.removed_files, 1);
    assert!(fresh.exists(), "File younger than 24h MUST be kept");
    assert!(!old.exists(), "File older than 24h should be deleted");
}

#[test]
fn test_falsified_temp_env_is_ignored_by_temp_targets() {
    let tmp = isolated_tempdir();
    let witness_dir = tmp.path().join("fake_temp_env");
    fs::create_dir_all(&witness_dir).unwrap();
    let witness_file = witness_dir.join("witness.txt");
    fs::write(&witness_file, b"keep_me").unwrap();
    set_file_mtime_old(&witness_file, 72);

    let _env_guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let orig_temp = std::env::var_os("TEMP");
    let orig_tmp = std::env::var_os("TMP");
    unsafe {
        std::env::set_var("TEMP", &witness_dir);
        std::env::set_var("TMP", &witness_dir);
    }
    let targets = get_junk_temp_targets(true, true);
    unsafe {
        match orig_temp {
            Some(v) => std::env::set_var("TEMP", v),
            None => std::env::remove_var("TEMP"),
        }
        match orig_tmp {
            Some(v) => std::env::set_var("TMP", v),
            None => std::env::remove_var("TMP"),
        }
    }

    let witness_low = witness_dir.to_string_lossy().to_ascii_lowercase();
    for t in &targets {
        assert_ne!(
            t.to_string_lossy().to_ascii_lowercase(),
            witness_low,
            "TEMP/TMP env var must NEVER be returned as a cleaning target"
        );
    }
    assert!(witness_file.exists());
}

#[test]
fn test_get_windows_dir_and_system_exe_ignore_falsified_systemroot() {
    let tmp = isolated_tempdir();
    let _env_guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let orig = std::env::var_os("SystemRoot");
    unsafe {
        std::env::set_var("SystemRoot", tmp.path());
    }
    let win_dir = get_windows_dir().unwrap();
    let ps = system_exe("powershell.exe").unwrap();
    let reg = system_exe("reg.exe").unwrap();
    let netsh = system_exe("netsh.exe").unwrap();
    unsafe {
        if let Some(v) = orig {
            std::env::set_var("SystemRoot", v);
        }
    }

    let fake_low = tmp.path().to_string_lossy().to_ascii_lowercase();
    assert!(!win_dir.to_string_lossy().to_ascii_lowercase().starts_with(&fake_low));
    assert!(ps.is_absolute());
    assert!(ps.starts_with(&win_dir));
    assert!(reg.starts_with(&win_dir));
    assert!(netsh.starts_with(&win_dir));
    assert!(ps.is_file());
    assert!(reg.is_file());
}

#[test]
fn test_resolve_winget_uses_known_folder_only_and_ignores_path() {
    let tmp = isolated_tempdir();
    let fake_path_dir = tmp.path().join("evil_path");
    fs::create_dir_all(&fake_path_dir).unwrap();
    fs::write(fake_path_dir.join("winget.exe"), b"evil").unwrap();

    // Known local appdata without WindowsApps\winget.exe -> None even if evil PATH exists
    let fake_local = tmp.path().join("local_appdata");
    fs::create_dir_all(&fake_local).unwrap();
    assert_eq!(resolve_winget_in(Some(&fake_local)), None);

    // Create legitimate <LocalAppData>\Microsoft\WindowsApps\winget.exe
    let win_apps = fake_local.join("Microsoft").join("WindowsApps");
    fs::create_dir_all(&win_apps).unwrap();
    let legit = win_apps.join("winget.exe");
    fs::write(&legit, b"legit").unwrap();
    assert_eq!(resolve_winget_in(Some(&fake_local)), Some(legit));
}

#[test]
fn test_ps_quote_doubles_ascii_and_unicode_single_quotes() {
    assert_eq!(ps_quote("Ethernet"), "'Ethernet'");
    assert_eq!(ps_quote("O'Brien"), "'O''Brien'");
    assert_eq!(ps_quote("a\u{2018}b"), "'a\u{2018}\u{2018}b'");
    assert_eq!(ps_quote("a\u{2019}b"), "'a\u{2019}\u{2019}b'");
    assert_eq!(ps_quote("a\u{201A}b"), "'a\u{201A}\u{201A}b'");
    assert_eq!(ps_quote("a\u{201B}b"), "'a\u{201B}\u{201B}b'");
}

#[test]
fn test_real_powershell_tokenizer_treats_ascii_and_u2019_payloads_as_single_literal() {
    let _env_guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    for payload in [
        "Wi-Fi'; calc.exe; 'x",
        "Wi-Fi\u{2019}; Start-Process calc.exe; \u{2019}x",
        "Net\u{2018}; whoami; \u{201A}; dir; \u{201B}",
    ] {
        let quoted = ps_quote(payload);
        let cmd = format!("Write-Output {quoted}");
        // Tokenize using the real PowerShell PSParser
        let script = format!(
            "$code = @'\n{cmd}\n'@\n\
             $errs = $null\n\
             $toks = [System.Management.Automation.PSParser]::Tokenize($code, [ref]$errs)\n\
             Write-Output ('ERRS=' + $errs.Count)\n\
             Write-Output ('COUNT=' + $toks.Count)\n\
             foreach ($t in $toks) {{ Write-Output ('TOK=' + $t.Type + ':' + $t.Content) }}\n"
        );
        let res = run_powershell(&script, 20);
        assert_eq!(res.code, 0, "PSParser failed: {}", res.output);
        assert!(res.output.contains("ERRS=0"), "Parser errors: {}", res.output);
        assert!(
            res.output.contains("COUNT=2"),
            "Payload broke out of single string literal! Output:\n{}",
            res.output
        );
        assert!(
            res.output.contains(&format!("TOK=String:{payload}")),
            "String literal content mismatch! Output:\n{}",
            res.output
        );
    }
}

#[test]
fn test_malicious_startup_backup_json_rejected_and_no_overwrite() {
    let tmp = isolated_tempdir();
    let startup = tmp.path().join("Startup");
    let appdata = tmp.path().join("WinExhale");
    let backup = appdata.join("StartupBackup");
    let outside = tmp.path().join("outside_victim.txt");
    fs::create_dir_all(&startup).unwrap();
    fs::create_dir_all(&backup).unwrap();
    fs::write(&outside, b"ORIGINAL_VICTIM").unwrap();

    // Bad filenames rejected
    for bad in ["", ".", "..", "../evil.lnk", r"sub\a.lnk", "C:a.lnk", "a\0b.lnk"] {
        assert!(!is_safe_startup_filename(bad), "Should reject {bad:?}");
    }
    assert!(is_safe_startup_filename("Discord.lnk"));
    assert!(validate_direct_child(&startup, &outside).is_none());

    let paths = StartupPaths {
        startup_folder: startup.clone(),
        appdata_dir: appdata.clone(),
        backup_dir: backup.clone(),
        backup_index_path: appdata.join("startup_backups.json"),
    };

    // Malicious startup_backups.json attempting path escape to outside_victim.txt
    fs::write(backup.join("evil.lnk"), b"PAYLOAD").unwrap();
    let malicious_index = vec![StartupBackupEntry {
        file: "evil.lnk".to_string(),
        from: Some(outside.to_string_lossy().into_owned()),
    }];
    fs::write(
        &paths.backup_index_path,
        serde_json::to_string(&malicious_index).unwrap(),
    )
    .unwrap();

    // Scan must ignore entries pointing outside STARTUP_FOLDER
    let items = scan_startup_folder_items(&paths).unwrap();
    assert!(items.is_empty());

    // Attempting to restore must fail and leave outside_victim untouched
    let item = StartupItem {
        source: "Folder".to_string(),
        name: "evil.lnk".to_string(),
        command: String::new(),
        disabled: true,
    };
    assert!(startup_toggle_folder_with(&paths, &item, false).is_err());
    assert_eq!(fs::read(&outside).unwrap(), b"ORIGINAL_VICTIM");

    // move_no_overwrite must NEVER overwrite an existing file
    let existing = startup.join("already.lnk");
    fs::write(&existing, b"EXISTING").unwrap();
    let src = backup.join("new.lnk");
    fs::write(&src, b"NEW").unwrap();
    assert!(move_no_overwrite(&src, &existing).is_err());
    assert_eq!(fs::read(&existing).unwrap(), b"EXISTING");
}

#[test]
fn test_startup_refuses_real_ntfs_junctions_on_startup_backup_or_appdata() {
    let tmp = isolated_tempdir();
    let real_target = tmp.path().join("real_target");
    fs::create_dir_all(&real_target).unwrap();
    fs::write(real_target.join("app.lnk"), b"data").unwrap();

    // Case 1: STARTUP_FOLDER is a junction
    let startup_j = tmp.path().join("startup_junction");
    create_ntfs_junction(&startup_j, &real_target);
    let paths1 = StartupPaths {
        startup_folder: startup_j,
        appdata_dir: tmp.path().join("ad1"),
        backup_dir: tmp.path().join("ad1").join("StartupBackup"),
        backup_index_path: tmp.path().join("ad1").join("startup_backups.json"),
    };
    assert!(scan_startup_folder_items(&paths1).is_err());
    let dummy = StartupItem {
        source: "Folder".to_string(),
        name: "app.lnk".to_string(),
        command: String::new(),
        disabled: false,
    };
    assert!(startup_toggle_folder_with(&paths1, &dummy, true).is_err());

    // Case 2: BACKUP_DIR is a junction
    let startup2 = tmp.path().join("startup2");
    let ad2 = tmp.path().join("ad2");
    fs::create_dir_all(&startup2).unwrap();
    fs::create_dir_all(&ad2).unwrap();
    fs::write(startup2.join("app.lnk"), b"data").unwrap();
    let backup_j = ad2.join("StartupBackup");
    create_ntfs_junction(&backup_j, &real_target);
    let paths2 = StartupPaths {
        startup_folder: startup2,
        appdata_dir: ad2.clone(),
        backup_dir: backup_j,
        backup_index_path: ad2.join("startup_backups.json"),
    };
    assert!(scan_startup_folder_items(&paths2).is_err());
    assert!(startup_toggle_folder_with(&paths2, &dummy, true).is_err());

    // Case 3: APPDATA_DIR is a junction
    let startup3 = tmp.path().join("startup3");
    fs::create_dir_all(&startup3).unwrap();
    fs::write(startup3.join("app.lnk"), b"data").unwrap();
    let ad3_j = tmp.path().join("ad3_junction");
    create_ntfs_junction(&ad3_j, &real_target);
    let paths3 = StartupPaths {
        startup_folder: startup3,
        appdata_dir: ad3_j.clone(),
        backup_dir: ad3_j.join("StartupBackup"),
        backup_index_path: ad3_j.join("startup_backups.json"),
    };
    assert!(scan_startup_folder_items(&paths3).is_err());
    assert!(startup_toggle_folder_with(&paths3, &dummy, true).is_err());
}

#[test]
fn test_startup_folder_disable_and_reenable_roundtrip() {
    let tmp = isolated_tempdir();
    let startup = tmp.path().join("Startup");
    let appdata = tmp.path().join("WinExhale");
    let backup = appdata.join("StartupBackup");
    fs::create_dir_all(&startup).unwrap();
    fs::write(startup.join("MyApp.lnk"), b"SHORTCUT_BYTES").unwrap();

    let paths = StartupPaths {
        startup_folder: startup.clone(),
        appdata_dir: appdata.clone(),
        backup_dir: backup.clone(),
        backup_index_path: appdata.join("startup_backups.json"),
    };

    let items = scan_startup_folder_items(&paths).unwrap();
    assert_eq!(items.len(), 1);
    assert!(!items[0].disabled);

    // Disable -> moved into StartupBackup
    startup_toggle_folder_with(&paths, &items[0], true).unwrap();
    assert!(!startup.join("MyApp.lnk").exists());
    assert!(backup.join("MyApp.lnk").exists());

    let items2 = scan_startup_folder_items(&paths).unwrap();
    assert_eq!(items2.len(), 1);
    assert!(items2[0].disabled);

    // Re-enable -> restored to Startup
    startup_toggle_folder_with(&paths, &items2[0], false).unwrap();
    assert!(startup.join("MyApp.lnk").exists());
    assert_eq!(fs::read(startup.join("MyApp.lnk")).unwrap(), b"SHORTCUT_BYTES");
}
