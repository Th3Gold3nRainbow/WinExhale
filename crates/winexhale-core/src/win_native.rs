use std::collections::HashSet;
use std::io;
use std::path::Path;
use std::time::{Duration, Instant};

use windows_sys::Win32::Foundation::{
    CloseHandle, GetLastError, LocalFree, ERROR_ACCESS_DENIED, ERROR_FILE_NOT_FOUND,
    ERROR_INSUFFICIENT_BUFFER, ERROR_MORE_DATA, ERROR_NO_MORE_ITEMS, ERROR_SERVICE_DOES_NOT_EXIST,
    ERROR_SUCCESS, HANDLE,
};
use windows_sys::Win32::Security::Authorization::{GetNamedSecurityInfoW, SE_FILE_OBJECT};
use windows_sys::Win32::Security::{
    AclSizeInformation, GetAce, GetAclInformation, ACCESS_ALLOWED_ACE, ACE_HEADER,
    ACL_SIZE_INFORMATION, DACL_SECURITY_INFORMATION, OWNER_SECURITY_INFORMATION, PSECURITY_DESCRIPTOR,
};
use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
    SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows_sys::Win32::System::Registry::{
    RegCloseKey, RegCreateKeyExW, RegDeleteValueW, RegEnumValueW, RegOpenKeyExW, RegQueryValueExW,
    RegSetValueExW, HKEY, HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_QUERY_VALUE, KEY_READ,
    KEY_SET_VALUE, REG_BINARY, REG_DWORD, REG_EXPAND_SZ, REG_MULTI_SZ, REG_OPTION_NON_VOLATILE,
    REG_QWORD, REG_SZ,
};
use windows_sys::Win32::System::Services::{
    ChangeServiceConfig2W, ChangeServiceConfigW, CloseServiceHandle, ControlService,
    OpenSCManagerW, OpenServiceW, QueryServiceConfig2W, QueryServiceConfigW,
    QueryServiceStatusEx, StartServiceW, QUERY_SERVICE_CONFIGW, SC_HANDLE, SC_MANAGER_CONNECT,
    SC_STATUS_PROCESS_INFO, SERVICE_AUTO_START, SERVICE_CHANGE_CONFIG,
    SERVICE_CONFIG_DELAYED_AUTO_START_INFO, SERVICE_CONTROL_STOP, SERVICE_DELAYED_AUTO_START_INFO,
    SERVICE_DEMAND_START, SERVICE_DISABLED, SERVICE_NO_CHANGE, SERVICE_QUERY_CONFIG,
    SERVICE_QUERY_STATUS, SERVICE_RUNNING, SERVICE_START, SERVICE_STATUS, SERVICE_STATUS_PROCESS,
    SERVICE_STOP, SERVICE_STOPPED,
};
use windows_sys::Win32::System::Threading::{
    OpenMutexW, OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE,
};

const MUTEX_SYNCHRONIZE: u32 = 0x0010_0000;

use crate::catalog::{canonical_service_name, RegBackupEntry, ServiceBackupEntry};
use crate::sys_paths::{path_to_wide, sid_ptr_to_string, to_wide};

/// Any write, modify, delete, or ACL/owner-change permission bit on a file/directory ACE.
pub const WRITE_ACCESS_MASK: u32 = 0x1000_0000 // GENERIC_ALL
    | 0x4000_0000 // GENERIC_WRITE
    | 0x0001_0000 // DELETE
    | 0x0004_0000 // WRITE_DAC
    | 0x0008_0000 // WRITE_OWNER
    | 0x0000_0002 // FILE_WRITE_DATA / FILE_ADD_FILE
    | 0x0000_0004 // FILE_APPEND_DATA / FILE_ADD_SUBDIRECTORY
    | 0x0000_0010 // FILE_WRITE_EA
    | 0x0000_0040 // FILE_DELETE_CHILD
    | 0x0000_0100; // FILE_WRITE_ATTRIBUTES

#[derive(Debug, Clone)]
pub struct PathSecurityInfo {
    pub owner_sid: String,
    pub write_sids: HashSet<String>,
    pub has_null_dacl: bool,
}

/// Native Win32 ACL inspection via GetNamedSecurityInfoW (read-only).
pub fn get_path_security_info(path: &Path) -> io::Result<PathSecurityInfo> {
    let wide = path_to_wide(path);
    let mut owner_sid_ptr: *mut std::ffi::c_void = std::ptr::null_mut();
    let mut dacl_ptr: *mut windows_sys::Win32::Security::ACL = std::ptr::null_mut();
    let mut sd_ptr: PSECURITY_DESCRIPTOR = std::ptr::null_mut();

    let res = unsafe {
        GetNamedSecurityInfoW(
            wide.as_ptr(),
            SE_FILE_OBJECT,
            OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
            &mut owner_sid_ptr,
            std::ptr::null_mut(),
            &mut dacl_ptr,
            std::ptr::null_mut(),
            &mut sd_ptr,
        )
    };
    if res != ERROR_SUCCESS {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!("GetNamedSecurityInfoW failed ({res}) for {}", path.display()),
        ));
    }

    let result = (|| -> io::Result<PathSecurityInfo> {
        let owner_sid = unsafe { sid_ptr_to_string(owner_sid_ptr)? };
        if dacl_ptr.is_null() {
            return Ok(PathSecurityInfo {
                owner_sid,
                write_sids: HashSet::new(),
                has_null_dacl: true,
            });
        }
        let mut acl_info = ACL_SIZE_INFORMATION {
            AceCount: 0,
            AclBytesInUse: 0,
            AclBytesFree: 0,
        };
        let ok = unsafe {
            GetAclInformation(
                dacl_ptr as *const _,
                &mut acl_info as *mut _ as *mut _,
                std::mem::size_of::<ACL_SIZE_INFORMATION>() as u32,
                AclSizeInformation,
            )
        };
        if ok == 0 {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                format!("GetAclInformation failed for {}", path.display()),
            ));
        }

        let mut write_sids = HashSet::new();
        for i in 0..acl_info.AceCount {
            let mut ace_ptr: *mut std::ffi::c_void = std::ptr::null_mut();
            if unsafe { GetAce(dacl_ptr as *const _, i, &mut ace_ptr) } == 0 || ace_ptr.is_null() {
                return Err(io::Error::new(
                    io::ErrorKind::PermissionDenied,
                    format!("GetAce failed for {}", path.display()),
                ));
            }
            let hdr = unsafe { &*(ace_ptr as *const ACE_HEADER) };
            if hdr.AceType == 0 {
                // ACCESS_ALLOWED_ACE_TYPE
                let ace = unsafe { &*(ace_ptr as *const ACCESS_ALLOWED_ACE) };
                if (ace.Mask & WRITE_ACCESS_MASK) != 0 {
                    let sid_offset = std::mem::offset_of!(ACCESS_ALLOWED_ACE, SidStart);
                    let ace_sid_ptr = unsafe { (ace_ptr as *mut u8).add(sid_offset) as *mut _ };
                    write_sids.insert(unsafe { sid_ptr_to_string(ace_sid_ptr)? });
                }
            }
        }
        Ok(PathSecurityInfo {
            owner_sid,
            write_sids,
            has_null_dacl: false,
        })
    })();

    if !sd_ptr.is_null() {
        unsafe { LocalFree(sd_ptr as _) };
    }
    result
}

// ------------------------------------------------ Native Win32 Registry ----

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RegHive {
    Hkcu,
    Hklm,
}

impl RegHive {
    fn as_hkey(self) -> HKEY {
        match self {
            RegHive::Hkcu => HKEY_CURRENT_USER,
            RegHive::Hklm => HKEY_LOCAL_MACHINE,
        }
    }
}

pub fn parse_reg_key(full_key: &str) -> Result<(HKEY, &'static str, &str), String> {
    let (hive, subkey) = full_key
        .split_once('\\')
        .ok_or_else(|| format!("Invalid registry key: {full_key:?}"))?;
    match hive.to_ascii_uppercase().as_str() {
        "HKCU" => Ok((HKEY_CURRENT_USER, "HKCU", subkey)),
        "HKLM" => Ok((HKEY_LOCAL_MACHINE, "HKLM", subkey)),
        _ => Err(format!("Unsupported registry hive: {hive:?}")),
    }
}

struct HkeyGuard(HKEY);
impl Drop for HkeyGuard {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe { RegCloseKey(self.0) };
        }
    }
}

/// Read a registry value natively via RegOpenKeyExW + RegQueryValueExW.
pub fn read_registry_state(full_key: &str, value_name: &str) -> Result<RegBackupEntry, String> {
    let (root, _hive, subkey) = parse_reg_key(full_key)?;
    let subkey_w = to_wide(subkey);
    let val_w = to_wide(value_name);

    let mut hkey: HKEY = std::ptr::null_mut();
    let rc = unsafe { RegOpenKeyExW(root, subkey_w.as_ptr(), 0, KEY_READ, &mut hkey) };
    if rc == ERROR_FILE_NOT_FOUND {
        return Ok(RegBackupEntry { exists: false, reg_type: None, data: None });
    }
    if rc != ERROR_SUCCESS {
        return Err(format!("RegOpenKeyExW failed ({rc}) for {full_key}"));
    }
    let _guard = HkeyGuard(hkey);

    let mut vtype: u32 = 0;
    let mut size: u32 = 0;
    let rc = unsafe {
        RegQueryValueExW(
            hkey,
            val_w.as_ptr(),
            std::ptr::null_mut(),
            &mut vtype,
            std::ptr::null_mut(),
            &mut size,
        )
    };
    if rc == ERROR_FILE_NOT_FOUND {
        return Ok(RegBackupEntry { exists: false, reg_type: None, data: None });
    }
    if rc != ERROR_SUCCESS && rc != ERROR_MORE_DATA {
        return Err(format!("RegQueryValueExW failed ({rc}) for {full_key}\\{value_name}"));
    }

    let mut buf = vec![0u8; size as usize];
    let rc = unsafe {
        RegQueryValueExW(
            hkey,
            val_w.as_ptr(),
            std::ptr::null_mut(),
            &mut vtype,
            buf.as_mut_ptr(),
            &mut size,
        )
    };
    if rc != ERROR_SUCCESS {
        return Err(format!("RegQueryValueExW read failed ({rc}) for {full_key}\\{value_name}"));
    }
    buf.truncate(size as usize);

    match vtype {
        REG_DWORD => {
            if buf.len() < 4 {
                return Err(format!("Truncated REG_DWORD for {full_key}\\{value_name}"));
            }
            let num = u32::from_le_bytes([buf[0], buf[1], buf[2], buf[3]]) as u64;
            Ok(RegBackupEntry {
                exists: true,
                reg_type: Some("REG_DWORD".to_string()),
                data: Some(serde_json::Value::from(num)),
            })
        }
        REG_QWORD => {
            if buf.len() < 8 {
                return Err(format!("Truncated REG_QWORD for {full_key}\\{value_name}"));
            }
            let num = u64::from_le_bytes([
                buf[0], buf[1], buf[2], buf[3], buf[4], buf[5], buf[6], buf[7],
            ]);
            Ok(RegBackupEntry {
                exists: true,
                reg_type: Some("REG_QWORD".to_string()),
                data: Some(serde_json::Value::from(num)),
            })
        }
        REG_SZ | REG_EXPAND_SZ => {
            let type_name = if vtype == REG_SZ { "REG_SZ" } else { "REG_EXPAND_SZ" };
            let wide: Vec<u16> = buf
                .as_chunks::<2>()
                .0
                .iter()
                .map(|c| u16::from_le_bytes(*c))
                .collect();
            let trimmed_len = wide.iter().position(|&c| c == 0).unwrap_or(wide.len());
            let text = String::from_utf16_lossy(&wide[..trimmed_len]);
            Ok(RegBackupEntry {
                exists: true,
                reg_type: Some(type_name.to_string()),
                data: Some(serde_json::Value::from(text)),
            })
        }
        REG_BINARY => {
            let hex: String = buf.iter().map(|b| format!("{b:02x}")).collect();
            Ok(RegBackupEntry {
                exists: true,
                reg_type: Some("REG_BINARY".to_string()),
                data: Some(serde_json::Value::from(hex)),
            })
        }
        REG_MULTI_SZ => {
            let wide: Vec<u16> = buf
                .as_chunks::<2>()
                .0
                .iter()
                .map(|c| u16::from_le_bytes(*c))
                .collect();
            let parts: Vec<String> = wide
                .split(|&c| c == 0)
                .filter(|s| !s.is_empty())
                .map(String::from_utf16_lossy)
                .collect();
            Ok(RegBackupEntry {
                exists: true,
                reg_type: Some("REG_MULTI_SZ".to_string()),
                data: Some(serde_json::json!(parts)),
            })
        }
        other => Err(format!(
            "Unsupported registry value type {other} for {full_key}\\{value_name}"
        )),
    }
}

/// Write a registry value natively via RegCreateKeyExW + RegSetValueExW (zero reg.exe spawn).
pub fn apply_registry_value(
    full_key: &str,
    value_name: &str,
    reg_type: &str,
    data: &serde_json::Value,
) -> Result<(), String> {
    let (root, _hive, subkey) = parse_reg_key(full_key)?;
    let subkey_w = to_wide(subkey);
    let val_w = to_wide(value_name);

    let mut hkey: HKEY = std::ptr::null_mut();
    let rc = unsafe {
        RegCreateKeyExW(
            root,
            subkey_w.as_ptr(),
            0,
            std::ptr::null_mut(),
            REG_OPTION_NON_VOLATILE,
            KEY_SET_VALUE,
            std::ptr::null(),
            &mut hkey,
            std::ptr::null_mut(),
        )
    };
    if rc != ERROR_SUCCESS {
        return Err(format!("RegCreateKeyExW failed (code {rc}) for {full_key}"));
    }
    let _guard = HkeyGuard(hkey);

    let (vtype, raw_bytes): (u32, Vec<u8>) = match reg_type {
        "REG_DWORD" => {
            let num: u32 = if let Some(u) = data.as_u64() {
                u32::try_from(u).map_err(|_| format!("REG_DWORD out of range: {u}"))?
            } else if let Some(s) = data.as_str() {
                s.parse::<u32>()
                    .map_err(|_| format!("Invalid REG_DWORD string: {s:?}"))?
            } else {
                return Err(format!("Invalid REG_DWORD value: {data}"));
            };
            (REG_DWORD, num.to_le_bytes().to_vec())
        }
        "REG_SZ" | "REG_EXPAND_SZ" => {
            let s = data
                .as_str()
                .ok_or_else(|| format!("Expected string for {reg_type}, got {data}"))?;
            let wide = to_wide(s);
            let bytes: Vec<u8> = wide.iter().flat_map(|w| w.to_le_bytes()).collect();
            let t = if reg_type == "REG_SZ" { REG_SZ } else { REG_EXPAND_SZ };
            (t, bytes)
        }
        other => return Err(format!("Unsupported registry write type: {other}")),
    };

    let rc = unsafe {
        RegSetValueExW(
            hkey,
            val_w.as_ptr(),
            0,
            vtype,
            raw_bytes.as_ptr(),
            raw_bytes.len() as u32,
        )
    };
    if rc != ERROR_SUCCESS {
        return Err(format!("RegSetValueExW failed (code {rc}) for {full_key}\\{value_name}"));
    }
    Ok(())
}

/// Delete a registry value natively via RegOpenKeyExW + RegDeleteValueW.
pub fn delete_registry_value(full_key: &str, value_name: &str) -> Result<(), String> {
    let (root, _hive, subkey) = parse_reg_key(full_key)?;
    let subkey_w = to_wide(subkey);
    let val_w = to_wide(value_name);

    let mut hkey: HKEY = std::ptr::null_mut();
    let rc = unsafe { RegOpenKeyExW(root, subkey_w.as_ptr(), 0, KEY_SET_VALUE, &mut hkey) };
    if rc == ERROR_FILE_NOT_FOUND {
        return Ok(());
    }
    if rc != ERROR_SUCCESS {
        return Err(format!("RegOpenKeyExW failed (code {rc}) for {full_key}"));
    }
    let _guard = HkeyGuard(hkey);

    let rc = unsafe { RegDeleteValueW(hkey, val_w.as_ptr()) };
    if rc == ERROR_SUCCESS || rc == ERROR_FILE_NOT_FOUND {
        Ok(())
    } else {
        Err(format!("RegDeleteValueW failed (code {rc}) for {full_key}\\{value_name}"))
    }
}

/// Enumerate string values (REG_SZ / REG_EXPAND_SZ) of a registry key (used by Startup Manager).
pub fn enum_registry_string_values(
    hive: RegHive,
    subkey: &str,
) -> Vec<(String, String, u32)> {
    let root = hive.as_hkey();
    let subkey_w = to_wide(subkey);
    let mut hkey: HKEY = std::ptr::null_mut();
    let rc = unsafe { RegOpenKeyExW(root, subkey_w.as_ptr(), 0, KEY_READ, &mut hkey) };
    if rc != ERROR_SUCCESS {
        return Vec::new();
    }
    let _guard = HkeyGuard(hkey);

    let mut out = Vec::new();
    let mut idx: u32 = 0;
    loop {
        let mut name_buf = vec![0u16; 512];
        let mut name_len: u32 = name_buf.len() as u32;
        let mut vtype: u32 = 0;
        let mut data_buf = vec![0u8; 4096];
        let mut data_len: u32 = data_buf.len() as u32;

        let rc = unsafe {
            RegEnumValueW(
                hkey,
                idx,
                name_buf.as_mut_ptr(),
                &mut name_len,
                std::ptr::null_mut(),
                &mut vtype,
                data_buf.as_mut_ptr(),
                &mut data_len,
            )
        };
        if rc == ERROR_NO_MORE_ITEMS {
            break;
        }
        idx += 1;
        if rc != ERROR_SUCCESS {
            continue;
        }
        if vtype == REG_SZ || vtype == REG_EXPAND_SZ {
            let name = String::from_utf16_lossy(&name_buf[..name_len as usize]);
            let wide: Vec<u16> = data_buf[..data_len as usize]
                .as_chunks::<2>()
                .0
                .iter()
                .map(|c| u16::from_le_bytes(*c))
                .collect();
            let tlen = wide.iter().position(|&c| c == 0).unwrap_or(wide.len());
            let data = String::from_utf16_lossy(&wide[..tlen]);
            out.push((name, data, vtype));
        }
    }
    out
}

/// Move a registry startup value between `src_subkey` and `dst_subkey` natively.
pub fn move_registry_startup_value(
    hive: RegHive,
    src_subkey: &str,
    dst_subkey: &str,
    value_name: &str,
) -> Result<(), String> {
    let root = hive.as_hkey();
    let src_w = to_wide(src_subkey);
    let dst_w = to_wide(dst_subkey);
    let val_w = to_wide(value_name);

    // 1. Read value from source
    let (vtype, raw) = {
        let mut hsrc: HKEY = std::ptr::null_mut();
        let rc = unsafe { RegOpenKeyExW(root, src_w.as_ptr(), 0, KEY_QUERY_VALUE, &mut hsrc) };
        if rc != ERROR_SUCCESS {
            return Err(format!("Open source key failed (code {rc})"));
        }
        let _g = HkeyGuard(hsrc);
        let mut vt: u32 = 0;
        let mut sz: u32 = 0;
        let rc = unsafe {
            RegQueryValueExW(
                hsrc,
                val_w.as_ptr(),
                std::ptr::null_mut(),
                &mut vt,
                std::ptr::null_mut(),
                &mut sz,
            )
        };
        if rc != ERROR_SUCCESS && rc != ERROR_MORE_DATA {
            return Err(format!("Query source value failed (code {rc})"));
        }
        let mut buf = vec![0u8; sz as usize];
        let rc = unsafe {
            RegQueryValueExW(
                hsrc,
                val_w.as_ptr(),
                std::ptr::null_mut(),
                &mut vt,
                buf.as_mut_ptr(),
                &mut sz,
            )
        };
        if rc != ERROR_SUCCESS {
            return Err(format!("Read source value failed (code {rc})"));
        }
        buf.truncate(sz as usize);
        (vt, buf)
    };

    // 2. Write to destination
    {
        let mut hdst: HKEY = std::ptr::null_mut();
        let rc = unsafe {
            RegCreateKeyExW(
                root,
                dst_w.as_ptr(),
                0,
                std::ptr::null_mut(),
                REG_OPTION_NON_VOLATILE,
                KEY_SET_VALUE,
                std::ptr::null(),
                &mut hdst,
                std::ptr::null_mut(),
            )
        };
        if rc != ERROR_SUCCESS {
            return Err(format!("Create destination key failed (code {rc})"));
        }
        let _g = HkeyGuard(hdst);
        let rc = unsafe {
            RegSetValueExW(hdst, val_w.as_ptr(), 0, vtype, raw.as_ptr(), raw.len() as u32)
        };
        if rc != ERROR_SUCCESS {
            return Err(format!("Write destination value failed (code {rc})"));
        }
    }

    // 3. Delete from source
    {
        let mut hsrc: HKEY = std::ptr::null_mut();
        let rc = unsafe { RegOpenKeyExW(root, src_w.as_ptr(), 0, KEY_SET_VALUE, &mut hsrc) };
        if rc != ERROR_SUCCESS {
            return Err(format!("Open source key for delete failed (code {rc})"));
        }
        let _g = HkeyGuard(hsrc);
        let rc = unsafe { RegDeleteValueW(hsrc, val_w.as_ptr()) };
        if rc != ERROR_SUCCESS {
            return Err(format!("Delete source value failed (code {rc})"));
        }
    }
    Ok(())
}

// ------------------------------------------------ Native Win32 Services ----

struct ScGuard(SC_HANDLE);
impl Drop for ScGuard {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe { CloseServiceHandle(self.0) };
        }
    }
}

/// Query startup type & running/stopped status of a known Windows service natively via SCM
/// (zero PowerShell spawn, read-only).
pub fn read_service_state(service_name: &str) -> Result<ServiceBackupEntry, String> {
    let canonical = canonical_service_name(service_name)
        .ok_or_else(|| format!("Unknown service: {service_name:?}"))?;

    let scm = unsafe { OpenSCManagerW(std::ptr::null(), std::ptr::null(), SC_MANAGER_CONNECT) };
    if scm.is_null() {
        return Err(format!("OpenSCManagerW failed: {}", io::Error::last_os_error()));
    }
    let _scm_guard = ScGuard(scm);

    let name_w = to_wide(canonical);
    let svc = unsafe {
        OpenServiceW(scm, name_w.as_ptr(), SERVICE_QUERY_CONFIG | SERVICE_QUERY_STATUS)
    };
    if svc.is_null() {
        let err = unsafe { GetLastError() };
        if err == ERROR_SERVICE_DOES_NOT_EXIST {
            return Ok(ServiceBackupEntry {
                exists: false,
                startup_type: None,
                status: None,
            });
        }
        return Err(format!("OpenServiceW({canonical}) failed (code {err})"));
    }
    let _svc_guard = ScGuard(svc);

    // 1. Query start type
    let mut needed: u32 = 0;
    unsafe { QueryServiceConfigW(svc, std::ptr::null_mut(), 0, &mut needed) };
    if needed == 0 {
        return Err(format!(
            "QueryServiceConfigW size failed for {canonical}: {}",
            io::Error::last_os_error()
        ));
    }
    let mut cfg_buf = vec![0u8; needed as usize];
    if unsafe {
        QueryServiceConfigW(svc, cfg_buf.as_mut_ptr() as *mut QUERY_SERVICE_CONFIGW, needed, &mut needed)
    } == 0
    {
        return Err(format!(
            "QueryServiceConfigW failed for {canonical}: {}",
            io::Error::last_os_error()
        ));
    }
    let cfg = unsafe { &*(cfg_buf.as_ptr() as *const QUERY_SERVICE_CONFIGW) };

    let startup_type = match cfg.dwStartType {
        SERVICE_AUTO_START => {
            // Check DelayedAutoStart flag
            let mut d_needed: u32 = 0;
            let mut info = SERVICE_DELAYED_AUTO_START_INFO { fDelayedAutostart: 0 };
            let ok = unsafe {
                QueryServiceConfig2W(
                    svc,
                    SERVICE_CONFIG_DELAYED_AUTO_START_INFO,
                    &mut info as *mut _ as *mut u8,
                    std::mem::size_of::<SERVICE_DELAYED_AUTO_START_INFO>() as u32,
                    &mut d_needed,
                )
            };
            if ok != 0 && info.fDelayedAutostart != 0 {
                "AutomaticDelayedStart"
            } else {
                "Automatic"
            }
        }
        SERVICE_DEMAND_START => "Manual",
        SERVICE_DISABLED => "Disabled",
        other => {
            return Err(format!("Unexpected StartType {other} for {canonical}"));
        }
    };

    // 2. Query live running/stopped status
    let mut ssp: SERVICE_STATUS_PROCESS = unsafe { std::mem::zeroed() };
    let mut st_needed: u32 = 0;
    let ok = unsafe {
        QueryServiceStatusEx(
            svc,
            SC_STATUS_PROCESS_INFO,
            &mut ssp as *mut _ as *mut u8,
            std::mem::size_of::<SERVICE_STATUS_PROCESS>() as u32,
            &mut st_needed,
        )
    };
    if ok == 0 {
        let err = unsafe { GetLastError() };
        if err != ERROR_INSUFFICIENT_BUFFER {
            return Err(format!("QueryServiceStatusEx({canonical}) failed (code {err})"));
        }
    }
    let status = if ssp.dwCurrentState == SERVICE_RUNNING {
        "Running"
    } else {
        "Stopped"
    };

    Ok(ServiceBackupEntry {
        exists: true,
        startup_type: Some(startup_type.to_string()),
        status: Some(status.to_string()),
    })
}

/// Configure a known Windows service's startup type and running/stopped state natively via Win32 SCM
/// (zero PowerShell / sc.exe spawn -> lowers Defender behavioral alerts).
pub fn configure_service_native(
    service_name: &str,
    startup_type: &str,
    desired_status: &str,
) -> Result<(), String> {
    let canonical = canonical_service_name(service_name)
        .ok_or_else(|| format!("Unknown service: {service_name:?}"))?;

    let (win_start_type, delayed_flag): (u32, Option<i32>) = match startup_type {
        "Automatic" => (SERVICE_AUTO_START, Some(0)),
        "AutomaticDelayedStart" => (SERVICE_AUTO_START, Some(1)),
        "Manual" => (SERVICE_DEMAND_START, None),
        "Disabled" => (SERVICE_DISABLED, None),
        other => return Err(format!("Invalid startup_type {other:?}")),
    };

    let scm = unsafe { OpenSCManagerW(std::ptr::null(), std::ptr::null(), SC_MANAGER_CONNECT) };
    if scm.is_null() {
        return Err(format!("OpenSCManagerW failed: {}", io::Error::last_os_error()));
    }
    let _scm_guard = ScGuard(scm);

    let name_w = to_wide(canonical);
    let access = SERVICE_CHANGE_CONFIG | SERVICE_QUERY_STATUS | SERVICE_START | SERVICE_STOP;
    let svc = unsafe { OpenServiceW(scm, name_w.as_ptr(), access) };
    if svc.is_null() {
        return Err(format!(
            "OpenServiceW({canonical}) failed: {}",
            io::Error::last_os_error()
        ));
    }
    let _svc_guard = ScGuard(svc);

    // 1. Update startup type
    let ok = unsafe {
        ChangeServiceConfigW(
            svc,
            SERVICE_NO_CHANGE,
            win_start_type,
            SERVICE_NO_CHANGE,
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null_mut(),
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
            std::ptr::null(),
        )
    };
    if ok == 0 {
        return Err(format!(
            "ChangeServiceConfigW({canonical}) failed: {}",
            io::Error::last_os_error()
        ));
    }

    if let Some(delayed) = delayed_flag {
        let mut info = SERVICE_DELAYED_AUTO_START_INFO {
            fDelayedAutostart: delayed,
        };
        unsafe {
            ChangeServiceConfig2W(
                svc,
                SERVICE_CONFIG_DELAYED_AUTO_START_INFO,
                &mut info as *mut _ as *const _,
            );
        }
    }

    // 2. Apply desired Running/Stopped state (best-effort wait up to 8 s)
    if desired_status == "Stopped" {
        let mut st: SERVICE_STATUS = unsafe { std::mem::zeroed() };
        unsafe { ControlService(svc, SERVICE_CONTROL_STOP, &mut st) };
        let deadline = Instant::now() + Duration::from_secs(8);
        while Instant::now() < deadline {
            let mut ssp: SERVICE_STATUS_PROCESS = unsafe { std::mem::zeroed() };
            let mut needed: u32 = 0;
            if unsafe {
                QueryServiceStatusEx(
                    svc,
                    SC_STATUS_PROCESS_INFO,
                    &mut ssp as *mut _ as *mut u8,
                    std::mem::size_of::<SERVICE_STATUS_PROCESS>() as u32,
                    &mut needed,
                )
            } != 0
                && ssp.dwCurrentState == SERVICE_STOPPED
            {
                break;
            }
            std::thread::sleep(Duration::from_millis(120));
        }
    } else if desired_status == "Running" {
        unsafe { StartServiceW(svc, 0, std::ptr::null()) };
    }

    Ok(())
}

// ----------------------------------------- Native Win32 MSI Mutex check ----

/// Query Global\_MSIExecute mutex directly via OpenMutexW.
/// - Returns `Some(true)` if mutex exists (handle opened or ERROR_ACCESS_DENIED=5)
/// - Returns `Some(false)` immediately on ERROR_FILE_NOT_FOUND=2 (no msiserver fallback needed!)
/// - Returns `None` on unexpected error.
pub fn check_msi_execute_mutex() -> Option<bool> {
    let name_w = to_wide(r"Global\_MSIExecute");
    let handle = unsafe { OpenMutexW(MUTEX_SYNCHRONIZE, 0, name_w.as_ptr()) };
    if !handle.is_null() {
        unsafe { CloseHandle(handle) };
        return Some(true);
    }
    let err = unsafe { GetLastError() };
    if err == ERROR_FILE_NOT_FOUND {
        return Some(false);
    }
    if err == ERROR_ACCESS_DENIED {
        return Some(true);
    }
    None
}

// ----------------------------------------- Native Win32 Job Object Guard ---

/// Win32 Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` for guaranteed process-tree termination.
pub struct JobObjectGuard {
    handle: HANDLE,
}

impl JobObjectGuard {
    pub fn create_and_assign(pid: u32) -> io::Result<Self> {
        unsafe {
            let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if job.is_null() {
                return Err(io::Error::last_os_error());
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const _,
                std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            ) == 0
            {
                let err = io::Error::last_os_error();
                CloseHandle(job);
                return Err(err);
            }

            let proc_handle = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid);
            if proc_handle.is_null() {
                let err = io::Error::last_os_error();
                CloseHandle(job);
                return Err(err);
            }
            let assigned = AssignProcessToJobObject(job, proc_handle);
            CloseHandle(proc_handle);
            if assigned == 0 {
                let err = io::Error::last_os_error();
                CloseHandle(job);
                return Err(err);
            }
            Ok(Self { handle: job })
        }
    }

    pub fn terminate_tree(&self, exit_code: u32) {
        if !self.handle.is_null() {
            unsafe { TerminateJobObject(self.handle, exit_code) };
        }
    }
}

impl Drop for JobObjectGuard {
    fn drop(&mut self) {
        if !self.handle.is_null() {
            unsafe { CloseHandle(self.handle) };
            self.handle = std::ptr::null_mut();
        }
    }
}
