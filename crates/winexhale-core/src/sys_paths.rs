use std::ffi::OsString;
use std::io;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::fs::MetadataExt;
use std::path::{Path, PathBuf};

use windows_sys::core::{GUID, PWSTR};
use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, LocalFree, HANDLE, INVALID_HANDLE_VALUE};
use windows_sys::Win32::Globalization::{MultiByteToWideChar, CP_OEMCP};
use windows_sys::Win32::Security::Authorization::ConvertSidToStringSidW;
use windows_sys::Win32::Security::{GetTokenInformation, TokenUser, TOKEN_QUERY, TOKEN_USER};
use windows_sys::Win32::Storage::FileSystem::{GetFileAttributesW, FILE_ATTRIBUTE_REPARSE_POINT, INVALID_FILE_ATTRIBUTES};
use windows_sys::Win32::System::Com::CoTaskMemFree;
use windows_sys::Win32::System::SystemInformation::GetSystemWindowsDirectoryW;
use windows_sys::Win32::System::Threading::{GetCurrentProcess, OpenProcessToken};
use windows_sys::Win32::UI::Shell::{
    FOLDERID_LocalAppData, FOLDERID_ProgramData, FOLDERID_RoamingAppData, FOLDERID_Startup,
    IsUserAnAdmin, SHGetKnownFolderPath,
};

/// Convert a Rust &str into a null-terminated UTF-16 Vec<u16>.
pub fn to_wide(s: &str) -> Vec<u16> {
    std::ffi::OsStr::new(s)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect()
}

/// Convert a Rust &Path into a null-terminated UTF-16 Vec<u16>.
pub fn path_to_wide(p: &Path) -> Vec<u16> {
    p.as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect()
}

/// Convert a null-terminated UTF-16 pointer into a Rust String.
///
/// # Safety
/// `ptr` must be a valid non-null pointer to a null-terminated UTF-16 string.
pub unsafe fn pwstr_to_string(ptr: *const u16) -> String {
    if ptr.is_null() {
        return String::new();
    }
    let mut len = 0usize;
    while *ptr.add(len) != 0 {
        len += 1;
    }
    let slice = std::slice::from_raw_parts(ptr, len);
    OsString::from_wide(slice).to_string_lossy().into_owned()
}

/// Decode raw OEM-codepage bytes from native Windows CLI tools (reg/ping/ipconfig/powercfg)
/// using Win32 MultiByteToWideChar(CP_OEMCP), with lossy UTF-8 fallback.
pub fn decode_oem_bytes(bytes: &[u8]) -> String {
    if bytes.is_empty() {
        return String::new();
    }
    unsafe {
        let needed = MultiByteToWideChar(
            CP_OEMCP,
            0,
            bytes.as_ptr(),
            bytes.len() as i32,
            std::ptr::null_mut(),
            0,
        );
        if needed <= 0 {
            return String::from_utf8_lossy(bytes).into_owned();
        }
        let mut wide = vec![0u16; needed as usize];
        let written = MultiByteToWideChar(
            CP_OEMCP,
            0,
            bytes.as_ptr(),
            bytes.len() as i32,
            wide.as_mut_ptr(),
            needed,
        );
        if written <= 0 {
            return String::from_utf8_lossy(bytes).into_owned();
        }
        String::from_utf16_lossy(&wide[..written as usize])
    }
}

/// Return the Windows directory via GetSystemWindowsDirectoryW (never SystemRoot/WINDIR env vars).
pub fn get_windows_dir() -> io::Result<PathBuf> {
    let mut size: u32 = 260;
    loop {
        let mut buf = vec![0u16; size as usize];
        let n = unsafe { GetSystemWindowsDirectoryW(buf.as_mut_ptr(), size) };
        if n == 0 {
            return Err(io::Error::last_os_error());
        }
        if n < size {
            let os = OsString::from_wide(&buf[..n as usize]);
            return Ok(PathBuf::from(os));
        }
        size = n + 1;
    }
}

fn get_known_folder(folder_id: &GUID) -> Option<PathBuf> {
    let mut raw: PWSTR = std::ptr::null_mut();
    let hr = unsafe { SHGetKnownFolderPath(folder_id, 0, std::ptr::null_mut(), &mut raw) };
    if hr != 0 || raw.is_null() {
        if !raw.is_null() {
            unsafe { CoTaskMemFree(raw as *const _) };
        }
        return None;
    }
    let s = unsafe { pwstr_to_string(raw) };
    unsafe { CoTaskMemFree(raw as *const _) };
    if s.is_empty() {
        None
    } else {
        Some(PathBuf::from(s))
    }
}

/// Return LocalAppData via SHGetKnownFolderPath (never env vars).
pub fn get_known_local_appdata() -> Option<PathBuf> {
    get_known_folder(&FOLDERID_LocalAppData)
}

/// Return ProgramData via SHGetKnownFolderPath (never env vars).
pub fn get_known_program_data() -> Option<PathBuf> {
    get_known_folder(&FOLDERID_ProgramData)
}

/// Return Roaming AppData via SHGetKnownFolderPath (never env vars).
pub fn get_known_roaming_appdata() -> Option<PathBuf> {
    get_known_folder(&FOLDERID_RoamingAppData)
}

/// Return per-user Startup folder via SHGetKnownFolderPath (never env vars).
pub fn get_known_startup_dir() -> Option<PathBuf> {
    get_known_folder(&FOLDERID_Startup)
}

/// Resolve a Windows system executable strictly under GetSystemWindowsDirectoryW().
pub fn system_exe(name: &str) -> io::Result<PathBuf> {
    let win_dir = get_windows_dir()?;
    let mut key = name.to_ascii_lowercase();
    if !key.ends_with(".exe") {
        key.push_str(".exe");
    }
    let rel: PathBuf = match key.as_str() {
        "powershell.exe" => PathBuf::from(r"System32\WindowsPowerShell\v1.0\powershell.exe"),
        "reg.exe" => PathBuf::from(r"System32\reg.exe"),
        "powercfg.exe" => PathBuf::from(r"System32\powercfg.exe"),
        "ipconfig.exe" => PathBuf::from(r"System32\ipconfig.exe"),
        "ping.exe" => PathBuf::from(r"System32\ping.exe"),
        "netsh.exe" => PathBuf::from(r"System32\netsh.exe"),
        "taskkill.exe" => PathBuf::from(r"System32\taskkill.exe"),
        "icacls.exe" => PathBuf::from(r"System32\icacls.exe"),
        "sc.exe" => PathBuf::from(r"System32\sc.exe"),
        other => PathBuf::from("System32").join(other),
    };
    Ok(win_dir.join(rel))
}

/// Locate winget.exe exclusively inside <KnownLocalAppData>\Microsoft\WindowsApps\winget.exe.
/// Never searches PATH or the application directory.
pub fn resolve_winget_in(local_appdata: Option<&Path>) -> Option<PathBuf> {
    let base = local_appdata?;
    let candidate = base.join("Microsoft").join("WindowsApps").join("winget.exe");
    if candidate.is_file() {
        Some(candidate)
    } else {
        None
    }
}

pub fn resolve_winget() -> Option<PathBuf> {
    let local = get_known_local_appdata()?;
    resolve_winget_in(Some(&local))
}

/// PowerShell single-quote variants recognized by PowerShell's lexer:
/// ASCII `'`, U+2018, U+2019, U+201A, U+201B. Each is doubled by itself.
const PS_SINGLE_QUOTES: [char; 5] = ['\'', '\u{2018}', '\u{2019}', '\u{201A}', '\u{201B}'];

/// Safely wrap a string as a PowerShell single-quoted literal.
pub fn ps_quote(value: &str) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    out.push('\'');
    for ch in value.chars() {
        out.push(ch);
        if PS_SINGLE_QUOTES.contains(&ch) {
            out.push(ch);
        }
    }
    out.push('\'');
    out
}

/// Return true if the current process has Administrator privileges.
pub fn is_admin() -> bool {
    unsafe { IsUserAnAdmin() != 0 }
}

/// Convert a raw Win32 PSID pointer to its string representation (e.g. "S-1-5-21-...").
///
/// # Safety
/// `sid_ptr` must be a valid non-null Win32 PSID pointer.
pub unsafe fn sid_ptr_to_string(sid_ptr: *mut std::ffi::c_void) -> io::Result<String> {
    if sid_ptr.is_null() {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "null SID pointer"));
    }
    let mut str_ptr: PWSTR = std::ptr::null_mut();
    let ok = ConvertSidToStringSidW(sid_ptr, &mut str_ptr);
    if ok == 0 || str_ptr.is_null() {
        return Err(io::Error::last_os_error());
    }
    let s = pwstr_to_string(str_ptr);
    LocalFree(str_ptr as _);
    Ok(s)
}

/// Return the current process user's Windows SID string via OpenProcessToken + GetTokenInformation.
pub fn get_current_user_sid() -> io::Result<String> {
    unsafe {
        let mut token: HANDLE = std::ptr::null_mut();
        if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) == 0
            || token.is_null()
            || token == INVALID_HANDLE_VALUE
        {
            return Err(io::Error::last_os_error());
        }
        let mut needed: u32 = 0;
        GetTokenInformation(token, TokenUser, std::ptr::null_mut(), 0, &mut needed);
        if needed == 0 {
            let err = io::Error::from_raw_os_error(GetLastError() as i32);
            CloseHandle(token);
            return Err(err);
        }
        let mut buf = vec![0u8; needed as usize];
        let ok = GetTokenInformation(
            token,
            TokenUser,
            buf.as_mut_ptr() as *mut _,
            needed,
            &mut needed,
        );
        CloseHandle(token);
        if ok == 0 {
            return Err(io::Error::last_os_error());
        }
        let tu = &*(buf.as_ptr() as *const TOKEN_USER);
        sid_ptr_to_string(tu.User.Sid)
    }
}

/// Return true if metadata indicates a symlink, junction, or any NTFS reparse point.
pub fn is_reparse_or_link_meta(meta: &std::fs::Metadata) -> bool {
    if meta.file_type().is_symlink() {
        return true;
    }
    (meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT) != 0
}

/// Return true if path exists and is a symlink, NTFS junction, or reparse point.
pub fn is_path_reparse_point(path: &Path) -> bool {
    let wide = path_to_wide(path);
    let attrs = unsafe { GetFileAttributesW(wide.as_ptr()) };
    if attrs == INVALID_FILE_ATTRIBUTES {
        let err = unsafe { GetLastError() };
        // ERROR_FILE_NOT_FOUND (2) / ERROR_PATH_NOT_FOUND (3) -> absent, not a reparse point
        if err == 2 || err == 3 {
            return false;
        }
        // Any other error (e.g. access denied) -> fail closed
        return true;
    }
    (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0
}

/// Format byte sizes cleanly for UI/logs (e.g. "12.4 MB").
pub fn fmt_bytes(bytes: u64) -> String {
    const UNITS: [&str; 5] = ["B", "KB", "MB", "GB", "TB"];
    let mut val = bytes as f64;
    for unit in UNITS {
        if val < 1024.0 || unit == "TB" {
            if unit == "B" {
                return format!("{bytes} B");
            }
            return format!("{val:.1} {unit}");
        }
        val /= 1024.0;
    }
    format!("{bytes} B")
}
