use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io;
use std::path::{Component, Path, PathBuf};

use crate::catalog::APP_NAME;
use crate::sys_paths::{
    get_known_roaming_appdata, get_known_startup_dir, is_path_reparse_point,
    is_reparse_or_link_meta,
};
use crate::win_native::{enum_registry_string_values, move_registry_startup_value, RegHive};

pub const RUN_KEY_HKCU: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
pub const RUN_KEY_HKLM: &str = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run";
pub const DISABLED_SUBKEY: &str = "WinExhale_Disabled";
pub const FOLDER_EXTS: &[&str] = &[".lnk", ".exe", ".bat", ".cmd", ".vbs", ".js", ".ps1", ".com"];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StartupItem {
    pub source: String, // "HKCU" | "HKLM" | "Folder"
    pub name: String,
    pub command: String,
    pub disabled: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StartupBackupEntry {
    pub file: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub from: Option<String>,
}

#[derive(Debug, Clone)]
pub struct StartupPaths {
    pub startup_folder: PathBuf,
    pub appdata_dir: PathBuf,
    pub backup_dir: PathBuf,
    pub backup_index_path: PathBuf,
}

impl StartupPaths {
    pub fn default_system() -> Result<Self, String> {
        let roaming = get_known_roaming_appdata()
            .ok_or_else(|| "SHGetKnownFolderPath(RoamingAppData) returned no path".to_string())?;
        let startup_folder = get_known_startup_dir().unwrap_or_else(|| {
            roaming.join(r"Microsoft\Windows\Start Menu\Programs\Startup")
        });
        let appdata_dir = roaming.join(APP_NAME);
        let backup_dir = appdata_dir.join("StartupBackup");
        let backup_index_path = appdata_dir.join("startup_backups.json");
        Ok(Self {
            startup_folder,
            appdata_dir,
            backup_dir,
            backup_index_path,
        })
    }
}

/// Return true iff `name` is a plain filename with no path separators, drive prefix, NUL, or traversal.
pub fn is_safe_startup_filename(name: &str) -> bool {
    if name.is_empty() || name == "." || name == ".." {
        return false;
    }
    if name.contains('\0') || name.contains('/') || name.contains('\\') || name.contains(':') {
        return false;
    }
    let p = Path::new(name);
    let mut comps = p.components();
    matches!((comps.next(), comps.next()), (Some(Component::Normal(_)), None))
}

fn norm_abs_lexical(path: &Path) -> PathBuf {
    let abs = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir().unwrap_or_default().join(path)
    };
    let mut out = PathBuf::new();
    for comp in abs.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Ensure `candidate` is strictly a direct child of `parent_dir` with no traversal segments.
pub fn validate_direct_child(parent_dir: &Path, candidate: &Path) -> Option<PathBuf> {
    let raw = candidate.to_string_lossy();
    if raw.is_empty() || raw.contains('\0') {
        return None;
    }
    if raw.replace('/', "\\").split('\\').any(|part| part == "..") {
        return None;
    }
    let parent_abs = norm_abs_lexical(parent_dir);
    let cand_abs = norm_abs_lexical(candidate);
    let cand_parent = cand_abs.parent()?;
    if cand_parent.to_string_lossy().to_ascii_lowercase()
        != parent_abs.to_string_lossy().to_ascii_lowercase()
    {
        return None;
    }
    let fname = cand_abs.file_name()?.to_string_lossy();
    if !is_safe_startup_filename(&fname) {
        return None;
    }
    Some(cand_abs)
}

/// Refuse operation if STARTUP_FOLDER, BACKUP_DIR, `%APPDATA%\WinExhale`, or `startup_backups.json`
/// is an NTFS junction, symlink, or reparse point.
pub fn assert_safe_startup_dirs(paths: &StartupPaths) -> Result<(), String> {
    let mut dirs_to_check: Vec<(&str, PathBuf)> = vec![
        ("STARTUP_FOLDER", paths.startup_folder.clone()),
        ("BACKUP_DIR", paths.backup_dir.clone()),
        ("APPDATA_DIR", paths.appdata_dir.clone()),
    ];
    if let Some(p) = paths.backup_dir.parent() {
        dirs_to_check.push(("APPDATA_PARENT", p.to_path_buf()));
    }
    if let Some(p) = paths.backup_index_path.parent() {
        dirs_to_check.push(("INDEX_PARENT", p.to_path_buf()));
    }

    let mut seen = HashSet::new();
    for (label, dpath) in dirs_to_check {
        let key = norm_abs_lexical(&dpath)
            .to_string_lossy()
            .to_ascii_lowercase();
        if !seen.insert(key) {
            continue;
        }
        if is_path_reparse_point(&dpath) {
            return Err(format!(
                "Refusing to operate on reparse point ({label}): {}",
                dpath.display()
            ));
        }
    }
    if is_path_reparse_point(&paths.backup_index_path) {
        return Err(format!(
            "Refusing to operate on reparse point (BACKUP_INDEX_PATH): {}",
            paths.backup_index_path.display()
        ));
    }
    Ok(())
}

/// Move `src` to `dst` without EVER overwriting an existing destination file.
pub fn move_no_overwrite(src: &Path, dst: &Path) -> io::Result<()> {
    if fs::symlink_metadata(dst).is_ok() {
        return Err(io::Error::new(
            io::ErrorKind::AlreadyExists,
            format!("Destination already exists: {}", dst.display()),
        ));
    }
    match fs::rename(src, dst) {
        Ok(()) => Ok(()),
        Err(e) => {
            // Cross-device fallback (EXDEV / ERROR_NOT_SAME_DEVICE = 17)
            if e.raw_os_error() == Some(17) {
                let mut rf = fs::File::open(src)?;
                let mut wf = OpenOptions::new().write(true).create_new(true).open(dst)?;
                io::copy(&mut rf, &mut wf)?;
                drop(wf);
                drop(rf);
                fs::remove_file(src)?;
                Ok(())
            } else {
                Err(e)
            }
        }
    }
}

pub fn load_backup_index(paths: &StartupPaths) -> Vec<StartupBackupEntry> {
    let Ok(text) = fs::read_to_string(&paths.backup_index_path) else {
        return Vec::new();
    };
    serde_json::from_str::<Vec<StartupBackupEntry>>(&text).unwrap_or_default()
}

pub fn save_backup_index(paths: &StartupPaths, entries: &[StartupBackupEntry]) -> Result<(), String> {
    if let Some(parent) = paths.backup_index_path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let json = serde_json::to_string_pretty(entries).map_err(|e| e.to_string())?;
    fs::write(&paths.backup_index_path, json).map_err(|e| e.to_string())
}

/// Scan folder-based startup entries (active + backed-up disabled) with strict path & reparse checks.
pub fn scan_startup_folder_items(paths: &StartupPaths) -> Result<Vec<StartupItem>, String> {
    assert_safe_startup_dirs(paths)?;
    let mut items = Vec::new();

    if paths.startup_folder.is_dir() {
        if let Ok(rd) = fs::read_dir(&paths.startup_folder) {
            let mut entries: Vec<PathBuf> = rd.flatten().map(|e| e.path()).collect();
            entries.sort();
            for fpath in entries {
                let Ok(meta) = fs::symlink_metadata(&fpath) else {
                    continue;
                };
                if is_reparse_or_link_meta(&meta) || !meta.is_file() {
                    continue;
                }
                let Some(fname) = fpath.file_name().map(|n| n.to_string_lossy().into_owned()) else {
                    continue;
                };
                let low = fname.to_ascii_lowercase();
                if FOLDER_EXTS.iter().any(|ext| low.ends_with(ext)) {
                    items.push(StartupItem {
                        source: "Folder".to_string(),
                        name: fname,
                        command: fpath.to_string_lossy().into_owned(),
                        disabled: false,
                    });
                }
            }
        }
    }

    for entry in load_backup_index(paths) {
        if !is_safe_startup_filename(&entry.file) {
            continue;
        }
        let Some(backup_path) =
            validate_direct_child(&paths.backup_dir, &paths.backup_dir.join(&entry.file))
        else {
            continue;
        };
        if !backup_path.is_file() {
            continue;
        }
        let display_cmd = if let Some(ref raw_from) = entry.from {
            let Some(valid_from) = validate_direct_child(&paths.startup_folder, Path::new(raw_from))
            else {
                continue;
            };
            valid_from.to_string_lossy().into_owned()
        } else {
            paths
                .startup_folder
                .join(&entry.file)
                .to_string_lossy()
                .into_owned()
        };
        items.push(StartupItem {
            source: "Folder".to_string(),
            name: entry.file,
            command: display_cmd,
            disabled: true,
        });
    }

    Ok(items)
}

/// Scan all startup entries: HKCU, HKLM, and Startup folder (active & disabled).
pub fn scan_startup_items_with(paths: &StartupPaths) -> Result<Vec<StartupItem>, String> {
    assert_safe_startup_dirs(paths)?;
    let mut items = Vec::new();

    for (label, hive, subkey) in [
        ("HKCU", RegHive::Hkcu, RUN_KEY_HKCU),
        ("HKLM", RegHive::Hklm, RUN_KEY_HKLM),
    ] {
        let disabled_key = format!("{subkey}\\{DISABLED_SUBKEY}");
        for (path, disabled) in [(subkey, false), (disabled_key.as_str(), true)] {
            for (name, data, _vtype) in enum_registry_string_values(hive, path) {
                items.push(StartupItem {
                    source: label.to_string(),
                    name,
                    command: data,
                    disabled,
                });
            }
        }
    }

    items.extend(scan_startup_folder_items(paths)?);
    Ok(items)
}

pub fn scan_startup_items() -> Result<Vec<StartupItem>, String> {
    let paths = StartupPaths::default_system()?;
    scan_startup_items_with(&paths)
}

pub fn startup_toggle_registry(item: &StartupItem, disable: bool) -> Result<(), String> {
    let (hive, subkey) = if item.source == "HKCU" {
        (RegHive::Hkcu, RUN_KEY_HKCU)
    } else {
        (RegHive::Hklm, RUN_KEY_HKLM)
    };
    let disabled_subkey = format!("{subkey}\\{DISABLED_SUBKEY}");
    let (src_path, dst_path) = if disable {
        (subkey, disabled_subkey.as_str())
    } else {
        (disabled_subkey.as_str(), subkey)
    };
    move_registry_startup_value(hive, src_path, dst_path, &item.name)
}

pub fn startup_toggle_folder_with(
    paths: &StartupPaths,
    item: &StartupItem,
    disable: bool,
) -> Result<(), String> {
    assert_safe_startup_dirs(paths)?;
    fs::create_dir_all(&paths.backup_dir).map_err(|e| e.to_string())?;
    assert_safe_startup_dirs(paths)?;

    if !is_safe_startup_filename(&item.name) {
        return Err(format!("Invalid startup item name: {:?}", item.name));
    }

    let mut index = load_backup_index(paths);

    if disable {
        let src = validate_direct_child(
            &paths.startup_folder,
            &paths.startup_folder.join(&item.name),
        )
        .ok_or_else(|| format!("Invalid startup source path: {:?}", item.name))?;
        let src_meta = fs::symlink_metadata(&src).map_err(|e| e.to_string())?;
        if is_reparse_or_link_meta(&src_meta) || !src_meta.is_file() {
            return Err(format!(
                "Refusing to disable non-regular startup file: {:?}",
                item.name
            ));
        }

        let mut dst =
            validate_direct_child(&paths.backup_dir, &paths.backup_dir.join(&item.name))
                .ok_or_else(|| format!("Invalid backup destination path: {:?}", item.name))?;
        let mut counter = 1u32;
        while fs::symlink_metadata(&dst).is_ok() {
            let stem = Path::new(&item.name)
                .file_stem()
                .map(|s| s.to_string_lossy().into_owned())
                .unwrap_or_else(|| item.name.clone());
            let ext = Path::new(&item.name)
                .extension()
                .map(|e| format!(".{}", e.to_string_lossy()))
                .unwrap_or_default();
            dst = paths.backup_dir.join(format!("{stem}_{counter}{ext}"));
            counter += 1;
        }

        move_no_overwrite(&src, &dst).map_err(|e| e.to_string())?;
        let saved_name = dst
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| item.name.clone());
        index.push(StartupBackupEntry {
            file: saved_name,
            from: Some(src.to_string_lossy().into_owned()),
        });
    } else {
        let pos = index
            .iter()
            .position(|e| e.file == item.name)
            .ok_or_else(|| format!("Backup entry not found: {}", item.name))?;
        let entry = index[pos].clone();
        if !is_safe_startup_filename(&entry.file) {
            return Err(format!("Invalid backup filename in index: {:?}", entry.file));
        }
        let src = validate_direct_child(&paths.backup_dir, &paths.backup_dir.join(&entry.file))
            .ok_or_else(|| format!("Invalid backup source path: {:?}", entry.file))?;
        let src_meta = fs::symlink_metadata(&src).map_err(|e| e.to_string())?;
        if is_reparse_or_link_meta(&src_meta) || !src_meta.is_file() {
            return Err(format!(
                "Refusing to restore non-regular backup file: {:?}",
                entry.file
            ));
        }
        let raw_dst = entry
            .from
            .as_deref()
            .map(PathBuf::from)
            .unwrap_or_else(|| paths.startup_folder.join(&entry.file));
        let dst = validate_direct_child(&paths.startup_folder, &raw_dst)
            .ok_or_else(|| format!("Refusing to restore outside startup folder: {:?}", raw_dst))?;

        fs::create_dir_all(&paths.startup_folder).map_err(|e| e.to_string())?;
        assert_safe_startup_dirs(paths)?;
        move_no_overwrite(&src, &dst).map_err(|e| e.to_string())?;
        index.remove(pos);
    }

    save_backup_index(paths, &index)?;
    Ok(())
}

pub fn startup_toggle_folder(item: &StartupItem, disable: bool) -> Result<(), String> {
    let paths = StartupPaths::default_system()?;
    startup_toggle_folder_with(&paths, item, disable)
}
