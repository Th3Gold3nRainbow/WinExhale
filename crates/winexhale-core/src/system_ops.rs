use regex::Regex;
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::sync::OnceLock;

use crate::backup::{load_system_backup, record_power_plan_backup_in, save_system_backup};
use crate::catalog::APP_NAME;
use crate::runner::{run_powershell, run_simple};
use crate::sys_paths::{get_known_roaming_appdata, ps_quote, system_exe};

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct AppConfig {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub language: Option<String>,
}

pub fn config_path() -> Option<PathBuf> {
    let dir = get_known_roaming_appdata()?.join(APP_NAME);
    let _ = fs::create_dir_all(&dir);
    Some(dir.join("winexhale_config.json"))
}

pub fn load_config() -> AppConfig {
    let Some(path) = config_path() else {
        return AppConfig::default();
    };
    let Ok(text) = fs::read_to_string(&path) else {
        return AppConfig::default();
    };
    serde_json::from_str(&text).unwrap_or_default()
}

pub fn save_config(cfg: &AppConfig) -> bool {
    let Some(path) = config_path() else {
        return false;
    };
    let Ok(json) = serde_json::to_string_pretty(cfg) else {
        return false;
    };
    fs::write(path, json).is_ok()
}

// ------------------------------------------------------------ Appx Debloat --

pub fn ps_remove_appx(pattern: &str) -> String {
    let quoted = ps_quote(&format!("*{pattern}*"));
    format!(
        "$ErrorActionPreference = 'Continue'\n\
         $pkgs = Get-AppxPackage -Name {quoted} -ErrorAction SilentlyContinue\n\
         if (-not $pkgs) {{ Write-Output 'RESULT_NOT_FOUND'; exit 0 }}\n\
         $pkgs | Remove-AppxPackage -ErrorAction Continue\n\
         $remaining = @(Get-AppxPackage -Name {quoted} -ErrorAction SilentlyContinue).Count\n\
         if ($remaining -eq 0) {{ Write-Output 'RESULT_REMOVED' }}\n\
         else {{ Write-Output ('RESULT_PARTIAL:' + $remaining) }}\n"
    )
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum AppxRemoveStatus {
    Removed,
    NotFound,
    Partial(String),
}

pub fn parse_appx_output(out: &str) -> (AppxRemoveStatus, Vec<String>) {
    let mut status_line = "";
    let mut raw = Vec::new();
    for line in out.lines().map(str::trim).filter(|l| !l.is_empty()) {
        if line.starts_with("RESULT_") {
            status_line = line;
        } else {
            raw.push(line.to_string());
        }
    }
    let status = if status_line.starts_with("RESULT_REMOVED") {
        AppxRemoveStatus::Removed
    } else if status_line.starts_with("RESULT_NOT_FOUND") {
        AppxRemoveStatus::NotFound
    } else {
        let rem = status_line
            .split_once(':')
            .map(|(_, r)| r.to_string())
            .unwrap_or_else(|| "?".to_string());
        AppxRemoveStatus::Partial(rem)
    };
    (status, raw)
}

// ----------------------------------------------------------- Restore Point --

pub fn ps_restore_point() -> &'static str {
    concat!(
        "$ErrorActionPreference = 'Stop'\n",
        "try {\n",
        "    Enable-ComputerRestore -Drive ($env:SystemDrive + '\\') -ErrorAction SilentlyContinue\n",
        "    $before = @(Get-ComputerRestorePoint -ErrorAction SilentlyContinue | Select-Object -ExpandProperty SequenceNumber)\n",
        "    $maxBefore = if ($before.Count -gt 0) { ($before | Measure-Object -Maximum).Maximum } else { 0 }\n",
        "    $warn = $null\n",
        "    Checkpoint-Computer -Description 'WinExhale restore point' -RestorePointType 'MODIFY_SETTINGS' -WarningVariable warn -WarningAction SilentlyContinue\n",
        "    $after = @(Get-ComputerRestorePoint -ErrorAction SilentlyContinue | Select-Object -ExpandProperty SequenceNumber)\n",
        "    $maxAfter = if ($after.Count -gt 0) { ($after | Measure-Object -Maximum).Maximum } else { 0 }\n",
        "    if ($maxAfter -gt $maxBefore) {\n",
        "        Write-Output ('RP_OK:' + $maxAfter)\n",
        "    } else {\n",
        "        $msg = if ($warn) { ($warn -join ' ') } else { 'No new restore point created (24-hour frequency limit or System Restore disabled).' }\n",
        "        Write-Output ('RP_SKIPPED:' + $msg)\n",
        "    }\n",
        "} catch { Write-Output ('RP_ERR:' + $_.Exception.Message) }\n",
    )
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RestorePointStatus {
    Ok(String),
    Skipped(String),
    Error(String),
}

pub fn parse_restore_point_output(rc: i32, out: &str) -> (RestorePointStatus, Vec<String>) {
    let mut parsed: Option<RestorePointStatus> = None;
    let mut raw = Vec::new();
    for line in out.lines().map(str::trim).filter(|l| !l.is_empty()) {
        if let Some(rest) = line.strip_prefix("RP_OK") {
            let seq = rest.strip_prefix(':').unwrap_or("").trim().to_string();
            parsed = Some(RestorePointStatus::Ok(seq));
        } else if let Some(rest) = line.strip_prefix("RP_SKIPPED:") {
            parsed = Some(RestorePointStatus::Skipped(rest.trim().to_string()));
        } else if let Some(rest) = line.strip_prefix("RP_ERR:") {
            parsed = Some(RestorePointStatus::Error(rest.trim().to_string()));
        } else {
            raw.push(line.to_string());
        }
    }
    let status = parsed.unwrap_or_else(|| {
        let detail = out.trim();
        RestorePointStatus::Error(if detail.is_empty() {
            format!("exit code {rc}")
        } else {
            detail.to_string()
        })
    });
    (status, raw)
}

// -------------------------------------------------------------- Power Plan --

pub fn parse_power_plan_guid(output: &str) -> Option<String> {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| {
        Regex::new(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
            .expect("valid guid regex")
    });
    re.captures(output)
        .and_then(|c| c.get(1))
        .map(|m| m.as_str().to_ascii_lowercase())
}

pub fn get_active_power_plan_guid() -> Option<String> {
    let powercfg = system_exe("powercfg.exe").ok()?;
    let res = run_simple(&powercfg, &["/getactivescheme"], 15, true);
    if res.code != 0 {
        return None;
    }
    parse_power_plan_guid(&res.output)
}

pub fn backup_power_plan_initial() -> Result<bool, String> {
    let mut backup = load_system_backup()?;
    let guid = get_active_power_plan_guid()
        .ok_or_else(|| "Could not read active power plan GUID".to_string())?;
    let changed = record_power_plan_backup_in(&mut backup, &guid)?;
    if changed {
        save_system_backup(&backup)?;
    }
    Ok(changed)
}

pub fn set_power_plan(guid: &str) -> bool {
    let Ok(powercfg) = system_exe("powercfg.exe") else {
        return false;
    };
    let res = run_simple(&powercfg, &["/setactive", guid], 15, true);
    if res.code == 0 {
        return true;
    }
    let dup = run_simple(&powercfg, &["-duplicatescheme", guid], 15, true);
    if let Some(new_guid) = parse_power_plan_guid(&dup.output) {
        let res3 = run_simple(&powercfg, &["/setactive", &new_guid], 15, true);
        return res3.code == 0;
    }
    false
}

pub fn restart_explorer() {
    let _ = run_powershell("Stop-Process -Name explorer -Force", 15);
}
