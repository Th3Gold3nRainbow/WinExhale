use std::io::{BufRead, BufReader, Read};
use std::os::windows::process::CommandExt;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::sys_paths::{decode_oem_bytes, system_exe};
use crate::win_native::{check_msi_execute_mutex, JobObjectGuard};

pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub const PS_UTF8_PREAMBLE: &str = concat!(
    "[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false); ",
    "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); ",
    "$OutputEncoding = New-Object System.Text.UTF8Encoding($false)\n"
);

/// Official Microsoft winget return codes (AppInstallerErrors.h / returnCodes.md).
/// Note: 0x8A15004A (INVALID_MSIEXEC_ARGUMENT) is intentionally NOT included (it is a failure).
pub const WINGET_ALREADY_INSTALLED_CODES: &[u32] = &[
    0x8A15_002B, // APPINSTALLER_CLI_ERROR_UPDATE_NOT_APPLICABLE
    0x8A15_0061, // APPINSTALLER_CLI_ERROR_PACKAGE_ALREADY_INSTALLED
];

const WINGET_ALREADY_INSTALLED_PHRASES: &[&str] = &[
    "already installed",
    "no available upgrade found",
    "no newer package versions are available",
    "déjà installé",
    "aucune mise à jour disponible",
    "aucune version plus récente",
];

#[derive(Debug, Clone)]
pub struct CmdOutput {
    pub code: i32,
    pub output: String,
    pub timed_out: bool,
}

#[derive(Debug, Clone)]
pub struct WingetResult {
    pub code: Option<i32>,
    pub timed_out: bool,
    pub output_lines: Vec<String>,
}

/// Kill an entire process tree via taskkill.exe /PID <pid> /T /F (fallback alongside Job Object).
pub fn kill_process_tree(pid: u32) -> CmdOutput {
    let Ok(taskkill) = system_exe("taskkill.exe") else {
        return CmdOutput {
            code: 1,
            output: "Failed to resolve taskkill.exe".to_string(),
            timed_out: false,
        };
    };
    run_simple(&taskkill, &["/PID", &pid.to_string(), "/T", "/F"], 15, true)
}

/// Execute a native command with CREATE_NO_WINDOW, stdin=null, hard timeout, and OEM/UTF-8 decoding.
pub fn run_simple(program: &Path, args: &[&str], timeout_secs: u64, use_oem: bool) -> CmdOutput {
    let mut child = match Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
    {
        Ok(c) => c,
        Err(e) => {
            return CmdOutput {
                code: 1,
                output: e.to_string(),
                timed_out: false,
            };
        }
    };

    let pid = child.id();
    let job = JobObjectGuard::create_and_assign(pid).ok();

    let mut stdout_pipe = child.stdout.take();
    let mut stderr_pipe = child.stderr.take();

    let out_handle = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(ref mut p) = stdout_pipe {
            let _ = p.read_to_end(&mut buf);
        }
        buf
    });
    let err_handle = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(ref mut p) = stderr_pipe {
            let _ = p.read_to_end(&mut buf);
        }
        buf
    });

    let deadline = Instant::now() + Duration::from_secs(timeout_secs);
    let mut timed_out = false;
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break Some(st),
            Ok(None) => {
                if Instant::now() >= deadline {
                    timed_out = true;
                    if let Some(ref j) = job {
                        j.terminate_tree(1);
                    }
                    let _ = kill_process_tree(pid);
                    let _ = child.kill();
                    let _ = child.wait();
                    break None;
                }
                std::thread::sleep(Duration::from_millis(25));
            }
            Err(_) => break None,
        }
    };

    let raw_out = out_handle.join().unwrap_or_default();
    let raw_err = err_handle.join().unwrap_or_default();

    let decode = |b: &[u8]| -> String {
        if use_oem {
            decode_oem_bytes(b)
        } else {
            String::from_utf8_lossy(b).into_owned()
        }
    };

    if timed_out {
        return CmdOutput {
            code: 124,
            output: "Timeout".to_string(),
            timed_out: true,
        };
    }

    let stdout_s = decode(&raw_out);
    let stderr_s = decode(&raw_err);
    let merged = if stderr_s.is_empty() {
        stdout_s
    } else if stdout_s.is_empty() {
        stderr_s
    } else {
        format!("{stdout_s}\n{stderr_s}")
    };

    CmdOutput {
        code: status.and_then(|s| s.code()).unwrap_or(1),
        output: merged,
        timed_out: false,
    }
}

/// Run a PowerShell script via absolute system_exe("powershell.exe") with forced UTF-8 I/O.
pub fn run_powershell(script: &str, timeout_secs: u64) -> CmdOutput {
    let Ok(ps) = system_exe("powershell.exe") else {
        return CmdOutput {
            code: 1,
            output: "Failed to resolve powershell.exe".to_string(),
            timed_out: false,
        };
    };
    let full = format!("{PS_UTF8_PREAMBLE}{script}");
    run_simple(
        &ps,
        &[
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            &full,
        ],
        timeout_secs,
        false,
    )
}

/// Return true if winget exit code or output lines indicate package is already up to date.
pub fn is_winget_already_installed(rc: Option<i32>, output_lines: &[String]) -> bool {
    if let Some(code) = rc {
        let u = code as u32;
        if WINGET_ALREADY_INSTALLED_CODES.contains(&u) {
            return true;
        }
    }
    let merged = output_lines.join("\n").to_lowercase();
    WINGET_ALREADY_INSTALLED_PHRASES
        .iter()
        .any(|phrase| merged.contains(phrase))
}

/// Return true if a Windows Installer (MSI) transaction is currently active.
/// If OpenMutexW(_MSIExecute) fails with ERROR_FILE_NOT_FOUND (2), returns false immediately
/// without querying msiserver.
pub fn is_msi_service_running() -> bool {
    if let Some(active) = check_msi_execute_mutex() {
        return active;
    }
    let res = run_powershell(
        "(Get-Service -Name 'msiserver' -ErrorAction SilentlyContinue).Status",
        10,
    );
    res.code == 0
        && res.output.lines().any(|l| {
            let t = l.trim().to_ascii_lowercase();
            t == "running" || t == "startpending"
        })
}

/// Run a command with live UTF-8 line streaming and a hard timeout that kills the entire
/// process tree via a Win32 Job Object (+ taskkill /T /F fallback).
pub fn run_streaming_with_timeout<F>(
    program: &Path,
    args: &[&str],
    mut on_line: F,
    timeout: Duration,
) -> Result<WingetResult, String>
where
    F: FnMut(&str) + Send + 'static,
{
    let mut child = Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| e.to_string())?;

    let pid = child.id();
    let job = JobObjectGuard::create_and_assign(pid).ok();

    let lines = Arc::new(Mutex::new(Vec::<String>::new()));
    let lines_out = Arc::clone(&lines);
    let lines_err = Arc::clone(&lines);

    let stdout_pipe = child.stdout.take();
    let stderr_pipe = child.stderr.take();

    let out_reader = std::thread::spawn(move || {
        if let Some(pipe) = stdout_pipe {
            let mut reader = BufReader::new(pipe);
            let mut buf = Vec::new();
            loop {
                buf.clear();
                match reader.read_until(b'\n', &mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {
                        let s = String::from_utf8_lossy(&buf).trim().to_string();
                        if !s.is_empty() {
                            if let Ok(mut g) = lines_out.lock() {
                                g.push(s.clone());
                            }
                            on_line(&s);
                        }
                    }
                }
            }
        }
    });

    let err_reader = std::thread::spawn(move || {
        if let Some(pipe) = stderr_pipe {
            let mut reader = BufReader::new(pipe);
            let mut buf = Vec::new();
            loop {
                buf.clear();
                match reader.read_until(b'\n', &mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {
                        let s = String::from_utf8_lossy(&buf).trim().to_string();
                        if !s.is_empty() {
                            if let Ok(mut g) = lines_err.lock() {
                                g.push(s);
                            }
                        }
                    }
                }
            }
        }
    });

    let deadline = Instant::now() + timeout;
    let mut timed_out = false;
    let code = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st.code(),
            Ok(None) => {
                if Instant::now() >= deadline {
                    timed_out = true;
                    if let Some(ref j) = job {
                        j.terminate_tree(1);
                    }
                    let _ = kill_process_tree(pid);
                    let _ = child.kill();
                    let _ = child.wait();
                    break None;
                }
                std::thread::sleep(Duration::from_millis(30));
            }
            Err(_) => break None,
        }
    };

    let _ = out_reader.join();
    let _ = err_reader.join();
    drop(job);

    let collected = lines.lock().map(|g| g.clone()).unwrap_or_default();
    Ok(WingetResult {
        code,
        timed_out,
        output_lines: collected,
    })
}

/// Run winget install with enforced hard timeout & Job Object tree termination.
pub fn run_winget_install<F>(
    winget_path: &Path,
    pkg_id: &str,
    on_line: F,
    timeout: Duration,
) -> Result<WingetResult, String>
where
    F: FnMut(&str) + Send + 'static,
{
    let args = [
        "install",
        "--id",
        pkg_id,
        "--exact",
        "--silent",
        "--accept-package-agreements",
        "--accept-source-agreements",
    ];
    run_streaming_with_timeout(winget_path, &args, on_line, timeout)
}
