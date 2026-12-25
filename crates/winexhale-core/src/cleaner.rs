use serde::Serialize;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

use crate::sys_paths::{
    get_known_local_appdata, get_windows_dir, is_reparse_or_link_meta,
};

pub const TEMP_MIN_AGE_SECONDS: u64 = 24 * 3600;

#[derive(Debug, Clone, Default, Serialize)]
pub struct CleanStats {
    pub freed_bytes: u64,
    pub removed_files: u64,
    pub failed_files: u64,
}

/// Return `<KnownLocalAppData>\Temp` via SHGetKnownFolderPath (never TEMP/TMP/TMPDIR env vars).
pub fn get_user_temp_dir_from(local_appdata: Option<&Path>) -> Option<PathBuf> {
    local_appdata.map(|p| p.join("Temp"))
}

pub fn get_user_temp_dir() -> Option<PathBuf> {
    get_known_local_appdata().map(|p| p.join("Temp"))
}

/// Return trusted temporary directories for scan/clean (never TEMP/TMP/TMPDIR env vars).
pub fn get_junk_temp_targets(include_user: bool, include_win: bool) -> Vec<PathBuf> {
    let mut targets = Vec::new();
    if include_user {
        if let Some(user_temp) = get_user_temp_dir() {
            if user_temp.is_dir() {
                targets.push(user_temp);
            }
        }
    }
    if include_win {
        if let Ok(win_dir) = get_windows_dir() {
            let win_temp = win_dir.join("Temp");
            if win_temp.is_dir() {
                targets.push(win_temp);
            }
        }
    }
    targets
}

/// Return trusted shader cache directories under `<KnownLocalAppData>`.
pub fn shader_cache_dirs() -> Vec<PathBuf> {
    let Some(local) = get_known_local_appdata() else {
        return Vec::new();
    };
    let candidates = [
        local.join("D3DSCache"),
        local.join("NVIDIA").join("DXCache"),
        local.join("NVIDIA").join("GLCache"),
        local.join("AMD").join("DxCache"),
        local.join("Intel").join("ShaderCache"),
    ];
    candidates.into_iter().filter(|p| p.is_dir()).collect()
}

fn norm_path_key(p: &Path) -> String {
    p.to_string_lossy()
        .replace('/', "\\")
        .trim_end_matches('\\')
        .to_ascii_lowercase()
}

fn temp_dir_norms() -> HashSet<String> {
    let mut norms = HashSet::new();
    let mut add = |p: PathBuf| {
        norms.insert(norm_path_key(&p));
        if let Ok(canon) = fs::canonicalize(&p) {
            norms.insert(norm_path_key(&canon));
        }
    };
    if let Some(u) = get_user_temp_dir() {
        add(u);
    }
    for var in ["TEMP", "TMP", "TMPDIR"] {
        if let Ok(v) = std::env::var(var) {
            if !v.is_empty() {
                add(PathBuf::from(v));
            }
        }
    }
    norms
}

/// Exclude `_MEI*` directories inside temp roots (and optional explicit excluded dir).
pub fn is_excluded_clean_dir(
    path: &Path,
    temp_norms: &HashSet<String>,
    is_temp_root: bool,
    extra_excluded: Option<&Path>,
) -> bool {
    let norm = norm_path_key(path);
    if let Some(ex) = extra_excluded {
        if norm == norm_path_key(ex) {
            return true;
        }
        if let (Ok(a), Ok(b)) = (fs::canonicalize(path), fs::canonicalize(ex)) {
            if norm_path_key(&a) == norm_path_key(&b) {
                return true;
            }
        }
    }
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    if name.starts_with("_mei") {
        if is_temp_root {
            return true;
        }
        if let Some(parent) = path.parent() {
            if temp_norms.contains(&norm_path_key(parent)) {
                return true;
            }
            if let Ok(pcanon) = fs::canonicalize(parent) {
                if temp_norms.contains(&norm_path_key(&pcanon)) {
                    return true;
                }
            }
        }
    }
    false
}

fn is_newer_than_cutoff(meta: &fs::Metadata, cutoff: Option<SystemTime>) -> bool {
    let Some(cut) = cutoff else {
        return false;
    };
    match meta.modified() {
        Ok(mtime) => mtime > cut,
        Err(_) => true, // Fail safe: keep file if mtime cannot be read
    }
}

/// Sum size of eligible files without ever crossing junctions, symlinks, or NTFS reparse points.
pub fn scan_directory_with(
    path: &Path,
    min_age_seconds: u64,
    is_temp: bool,
    extra_excluded: Option<&Path>,
) -> u64 {
    let Ok(root_meta) = fs::symlink_metadata(path) else {
        return 0;
    };
    if is_reparse_or_link_meta(&root_meta) || !root_meta.is_dir() {
        return 0;
    }
    let temp_norms = temp_dir_norms();
    if is_excluded_clean_dir(path, &temp_norms, false, extra_excluded) {
        return 0;
    }

    let cutoff = if min_age_seconds > 0 {
        SystemTime::now().checked_sub(Duration::from_secs(min_age_seconds))
    } else {
        None
    };

    let mut total: u64 = 0;
    let mut stack = vec![(path.to_path_buf(), is_temp)];

    while let Some((cur_dir, cur_is_temp_root)) = stack.pop() {
        let Ok(read_dir) = fs::read_dir(&cur_dir) else {
            continue;
        };
        for entry in read_dir.flatten() {
            let entry_path = entry.path();
            let Ok(meta) = fs::symlink_metadata(&entry_path) else {
                continue;
            };
            if is_reparse_or_link_meta(&meta) {
                continue;
            }
            if meta.is_dir() {
                if is_excluded_clean_dir(&entry_path, &temp_norms, cur_is_temp_root, extra_excluded) {
                    continue;
                }
                stack.push((entry_path, false));
            } else if meta.is_file() {
                if is_newer_than_cutoff(&meta, cutoff) {
                    continue;
                }
                total = total.saturating_add(meta.len());
            }
        }
    }

    total
}

pub fn scan_directory(path: &Path, min_age_seconds: u64, is_temp: bool) -> u64 {
    scan_directory_with(path, min_age_seconds, is_temp, None)
}

/// Safely delete eligible files inside a directory without ever crossing junctions, symlinks,
/// or NTFS reparse points, and without deleting `_MEI*` directories or recent (<24 h) temp files.
pub fn clean_directory_with(
    path: &Path,
    min_age_seconds: u64,
    is_temp: bool,
    extra_excluded: Option<&Path>,
) -> CleanStats {
    let mut stats = CleanStats::default();
    let Ok(root_meta) = fs::symlink_metadata(path) else {
        return stats;
    };
    if is_reparse_or_link_meta(&root_meta) || !root_meta.is_dir() {
        return stats;
    }
    let temp_norms = temp_dir_norms();
    if is_excluded_clean_dir(path, &temp_norms, false, extra_excluded) {
        return stats;
    }

    let cutoff = if min_age_seconds > 0 {
        SystemTime::now().checked_sub(Duration::from_secs(min_age_seconds))
    } else {
        None
    };

    let mut stack = vec![(path.to_path_buf(), is_temp)];
    let mut dirs_to_prune: Vec<(PathBuf, Option<SystemTime>)> = Vec::new();

    while let Some((cur_dir, cur_is_temp_root)) = stack.pop() {
        let Ok(read_dir) = fs::read_dir(&cur_dir) else {
            continue;
        };
        for entry in read_dir.flatten() {
            let entry_path = entry.path();
            let meta = match fs::symlink_metadata(&entry_path) {
                Ok(m) => m,
                Err(_) => {
                    stats.failed_files += 1;
                    continue;
                }
            };
            if is_reparse_or_link_meta(&meta) {
                continue;
            }
            if meta.is_dir() {
                if is_excluded_clean_dir(&entry_path, &temp_norms, cur_is_temp_root, extra_excluded) {
                    continue;
                }
                dirs_to_prune.push((entry_path.clone(), meta.modified().ok()));
                stack.push((entry_path, false));
            } else if meta.is_file() {
                if is_newer_than_cutoff(&meta, cutoff) {
                    continue;
                }
                let size = meta.len();
                match fs::remove_file(&entry_path) {
                    Ok(()) => {
                        stats.freed_bytes = stats.freed_bytes.saturating_add(size);
                        stats.removed_files += 1;
                    }
                    Err(_) => {
                        stats.failed_files += 1;
                    }
                }
            }
        }
    }

    for (dpath, dmtime) in dirs_to_prune.into_iter().rev() {
        if let (Some(cut), Some(mt)) = (cutoff, dmtime) {
            if mt > cut {
                continue;
            }
        }
        if let Ok(meta) = fs::symlink_metadata(&dpath) {
            if is_reparse_or_link_meta(&meta) {
                continue;
            }
            let _ = fs::remove_dir(&dpath); // only removes empty directories
        }
    }

    stats
}

pub fn clean_directory(path: &Path, min_age_seconds: u64, is_temp: bool) -> CleanStats {
    clean_directory_with(path, min_age_seconds, is_temp, None)
}
