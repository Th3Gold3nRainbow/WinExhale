use chrono::Local;
use serde::{Deserialize, Serialize};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, State, WebviewUrl, WebviewWindowBuilder};

use winexhale_core::backup::{
    backup_registry_initial, backup_service_initial, count_missing_backups,
    is_taskbarda_protected_failure, load_system_backup_readonly, restore_registry_from_backup,
    restore_service_from_backup, RestoreOutcome,
};
use winexhale_core::catalog::{
    ANNOYANCE_ITEMS, APP_NAME, APP_PACKAGES, APP_VERSION, BALANCED_GUID, BLOAT_APPS, DNS_SERVERS,
    HIGH_PERF_GUID, PRIVACY_ITEMS,
};
use winexhale_core::cleaner::{
    clean_directory, get_junk_temp_targets, scan_directory, shader_cache_dirs,
    TEMP_MIN_AGE_SECONDS,
};
use winexhale_core::network::{
    apply_dns_for_adapter, flush_dns_cache, get_active_network_adapter, measure_dns_latency,
    reset_dns_for_adapter,
};
use winexhale_core::runner::{
    is_msi_service_running, is_winget_already_installed, run_powershell, run_winget_install,
};
use winexhale_core::startup::{
    scan_startup_items, startup_toggle_folder, startup_toggle_registry, StartupItem,
};
use winexhale_core::sys_paths::{fmt_bytes, is_admin, resolve_winget};
use winexhale_core::system_ops::{
    backup_power_plan_initial, load_config, parse_appx_output, parse_restore_point_output,
    ps_remove_appx, ps_restore_point, restart_explorer, save_config, set_power_plan, AppConfig,
    AppxRemoveStatus, RestorePointStatus,
};
use winexhale_core::win_native::{apply_registry_value, configure_service_native};

#[derive(Default)]
struct AppState {
    task_lock: Arc<Mutex<()>>,
}

#[derive(Clone, Serialize)]
struct LogEvent {
    ts: String,
    level: String,
    msg: String,
}

#[derive(Clone, Serialize)]
struct TaskStateEvent {
    busy: bool,
}

#[derive(Clone, Serialize)]
struct DnsProgressEvent {
    key: String,
    ms: Option<f64>,
}

#[derive(Serialize)]
struct BootstrapPayload {
    app_name: &'static str,
    version: &'static str,
    is_admin: bool,
    config: AppConfig,
    bloat_apps: &'static [winexhale_core::catalog::BloatApp],
    privacy_items: &'static [winexhale_core::catalog::PrivacyItem],
    annoyance_items: &'static [winexhale_core::catalog::AnnoyanceItem],
    dns_servers: &'static [winexhale_core::catalog::DnsServer],
    app_packages: &'static [winexhale_core::catalog::AppCategory],
}

#[derive(Serialize)]
struct MissingBackupInfo {
    missing: usize,
    total: usize,
}

#[derive(Serialize)]
struct DnsBenchItem {
    key: String,
    name: String,
    primary: String,
    ms: Option<f64>,
}

#[derive(Serialize)]
struct DnsBenchResult {
    results: Vec<DnsBenchItem>,
    fastest_key: Option<String>,
}

#[derive(Serialize)]
struct ActionResult {
    ok: bool,
    detail: String,
}

#[derive(Serialize)]
struct JunkScanResult {
    bytes: u64,
    formatted: String,
}

#[derive(Serialize)]
struct JunkCleanResult {
    freed_bytes: u64,
    formatted: String,
    removed_files: u64,
    failed_files: u64,
}

#[derive(Deserialize)]
struct RestoreCheckRequest {
    section: String,
    keys: Vec<String>,
}

fn emit_log(app: &AppHandle, level: &str, msg: impl Into<String>) {
    let payload = LogEvent {
        ts: Local::now().format("%H:%M:%S").to_string(),
        level: level.to_string(),
        msg: msg.into(),
    };
    let _ = app.emit("console-log", payload);
}

fn emit_busy(app: &AppHandle, busy: bool) {
    let _ = app.emit("task-state", TaskStateEvent { busy });
}

async fn run_blocking_task<T, F>(
    app: AppHandle,
    state: State<'_, AppState>,
    work: F,
) -> Result<T, String>
where
    T: Send + 'static,
    F: FnOnce(AppHandle) -> Result<T, String> + Send + 'static,
{
    let lock = Arc::clone(&state.task_lock);
    let handle = tauri::async_runtime::spawn_blocking(move || {
        let _guard = lock.try_lock().map_err(|_| "BUSY".to_string())?;
        emit_busy(&app, true);
        let res = work(app.clone());
        emit_busy(&app, false);
        res
    });
    handle.await.map_err(|e| format!("Task join error: {e}"))?
}

fn apply_reg_with_backup(app: &AppHandle, key: &str, value: &str, rtype: &str, data: &str) -> bool {
    if let Err(err) = backup_registry_initial(key, value, Some((rtype, data))) {
        emit_log(
            app,
            "error",
            format!("Backup failed for {key}\\{value} ({err}) — change aborted for safety."),
        );
        return false;
    }
    let val = if rtype == "REG_DWORD" {
        serde_json::Value::from(data.parse::<u64>().unwrap_or(0))
    } else {
        serde_json::Value::from(data)
    };
    match apply_registry_value(key, value, rtype, &val) {
        Ok(()) => {
            emit_log(app, "info", format!("Registry: {key} -> {value} = {data}"));
            true
        }
        Err(err) => {
            if is_taskbarda_protected_failure(value, false) {
                emit_log(
                    app,
                    "warn",
                    "TaskbarDa was refused by Windows 11 protection (access denied). Disable Taskbar Widgets manually in Settings > Personalization > Taskbar.",
                );
            } else {
                emit_log(app, "error", format!("Registry failed ({key}\\{value}): {err}"));
            }
            false
        }
    }
}

fn restore_reg_logged(app: &AppHandle, key: &str, value: &str, use_defaults: bool) -> bool {
    match restore_registry_from_backup(key, value, use_defaults) {
        Ok(RestoreOutcome::Restored(val)) => {
            emit_log(app, "info", format!("Registry restored: {key} -> {value} = {val}"));
            true
        }
        Ok(RestoreOutcome::Deleted) => {
            emit_log(app, "info", format!("Registry restored (removed): {key}\\{value}"));
            true
        }
        Ok(RestoreOutcome::NoBackup) => {
            emit_log(app, "warn", format!("No saved backup for {key}\\{value} — skipped."));
            false
        }
        Ok(RestoreOutcome::Invalid(err)) => {
            emit_log(app, "error", format!("Invalid backup entry for {key}\\{value} ({err}) — skipped."));
            false
        }
        Ok(RestoreOutcome::Error(err)) => {
            if is_taskbarda_protected_failure(value, false) {
                emit_log(
                    app,
                    "warn",
                    "TaskbarDa was refused by Windows 11 protection (access denied). Change Taskbar Widgets manually in Settings > Personalization > Taskbar.",
                );
            } else {
                emit_log(app, "error", format!("Registry failed ({key}\\{value}): {err}"));
            }
            false
        }
        Err(err) => {
            emit_log(app, "error", format!("Backup error for {key}\\{value}: {err}"));
            false
        }
    }
}

fn disable_service_with_backup(app: &AppHandle, svc: &str) -> bool {
    if let Err(err) = backup_service_initial(svc) {
        emit_log(
            app,
            "error",
            format!("Backup failed for {svc} ({err}) — change aborted for safety."),
        );
        return false;
    }
    match configure_service_native(svc, "Disabled", "Stopped") {
        Ok(()) => {
            emit_log(app, "info", format!("Service configured (native SCM): {svc} -> Disabled/Stopped"));
            true
        }
        Err(err) => {
            emit_log(app, "error", format!("Service failed ({svc}): {err}"));
            false
        }
    }
}

fn restore_service_logged(app: &AppHandle, svc: &str, use_defaults: bool) -> bool {
    match restore_service_from_backup(svc, use_defaults) {
        Ok(RestoreOutcome::Restored(detail)) => {
            emit_log(app, "info", format!("Service restored (native SCM): {svc} -> {detail}"));
            true
        }
        Ok(RestoreOutcome::NoBackup) => {
            emit_log(app, "warn", format!("No saved backup for {svc} — skipped."));
            false
        }
        Ok(RestoreOutcome::Invalid(err)) => {
            emit_log(app, "error", format!("Invalid backup entry for {svc} ({err}) — skipped."));
            false
        }
        Ok(RestoreOutcome::Error(err)) => {
            emit_log(app, "error", format!("Service restore failed ({svc}): {err}"));
            false
        }
        Ok(RestoreOutcome::Deleted) => true,
        Err(err) => {
            emit_log(app, "error", format!("Backup error for {svc}: {err}"));
            false
        }
    }
}

// ------------------------------------------------------------ IPC Commands --

#[tauri::command]
fn get_bootstrap() -> BootstrapPayload {
    BootstrapPayload {
        app_name: APP_NAME,
        version: APP_VERSION,
        is_admin: is_admin(),
        config: load_config(),
        bloat_apps: BLOAT_APPS,
        privacy_items: PRIVACY_ITEMS,
        annoyance_items: ANNOYANCE_ITEMS,
        dns_servers: DNS_SERVERS,
        app_packages: APP_PACKAGES,
    }
}

#[tauri::command]
fn set_language(app: AppHandle, lang: String) -> Result<(), String> {
    if lang != "en" && lang != "fr" {
        return Err(format!("Unsupported language: {lang}"));
    }
    let cfg = AppConfig {
        language: Some(lang.clone()),
    };
    save_config(&cfg);
    let _ = app.emit("lang-changed", lang);
    Ok(())
}

#[tauri::command]
async fn open_widget(app: AppHandle, kind: String) -> Result<(), String> {
    let (label, title, w, h) = match kind.as_str() {
        "junk" => ("widget-junk", "WinExhale — Junk Cleaner", 344.0, 256.0),
        "dns" => ("widget-dns", "WinExhale — DNS Optimizer", 360.0, 368.0),
        other => return Err(format!("Unknown widget kind: {other}")),
    };

    if let Some(existing) = app.get_webview_window(label) {
        let _ = existing.unminimize();
        let _ = existing.show();
        let _ = existing.set_focus();
        return Ok(());
    }

    // Must run in an async command (off the main Win32/WebView2 STA thread) to prevent
    // CreateCoreWebView2Controller deadlock on Windows.
    let win = WebviewWindowBuilder::new(&app, label, WebviewUrl::App("widget.html".into()))
        .title(title)
        .inner_size(w, h)
        .resizable(false)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .center()
        .focused(true)
        .visible(true)
        .background_color(tauri::window::Color(0, 0, 0, 255))
        .build()
        .map_err(|e| e.to_string())?;

    let _ = win.set_focus();
    Ok(())
}

#[tauri::command]
async fn create_restore_point(app: AppHandle, state: State<'_, AppState>) -> Result<ActionResult, String> {
    run_blocking_task(app, state, |app| {
        emit_log(&app, "info", "Creating system restore point (can take up to a minute)...");
        let res = run_powershell(ps_restore_point(), 300);
        let (status, raw) = parse_restore_point_output(res.code, &res.output);
        for line in raw {
            emit_log(&app, "raw", line);
        }
        match status {
            RestorePointStatus::Ok(seq) => {
                emit_log(&app, "success", format!("System restore point created (#{seq})."));
                Ok(ActionResult { ok: true, detail: seq })
            }
            RestorePointStatus::Skipped(reason) => {
                emit_log(&app, "warn", format!("Restore point not created: {reason}"));
                Ok(ActionResult { ok: false, detail: reason })
            }
            RestorePointStatus::Error(err) => {
                emit_log(&app, "error", format!("Restore point failed: {err}"));
                Ok(ActionResult { ok: false, detail: err })
            }
        }
    })
    .await
}

#[tauri::command]
async fn run_debloat(
    app: AppHandle,
    state: State<'_, AppState>,
    patterns: Vec<String>,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        emit_log(&app, "info", format!("Removing {} selected app(s)...", patterns.len()));
        let mut removed = 0usize;
        for pat in &patterns {
            let label = BLOAT_APPS
                .iter()
                .find(|b| b.pattern == pat)
                .map(|b| b.en)
                .unwrap_or(pat.as_str());
            let res = run_powershell(&ps_remove_appx(pat), 300);
            let (st, raw) = parse_appx_output(&res.output);
            for line in raw {
                emit_log(&app, "raw", format!("  {label}: {line}"));
            }
            match st {
                AppxRemoveStatus::Removed => {
                    removed += 1;
                    emit_log(&app, "success", format!("Removed: {label}"));
                }
                AppxRemoveStatus::NotFound => {
                    emit_log(&app, "dim", format!("Not installed: {label}"));
                }
                AppxRemoveStatus::Partial(rem) => {
                    emit_log(&app, "warn", format!("Partially removed: {label} ({rem} package(s) remain)"));
                }
            }
        }
        emit_log(&app, "success", "Debloat complete.");
        Ok(ActionResult {
            ok: true,
            detail: format!("{removed}"),
        })
    })
    .await
}

#[tauri::command]
fn check_missing_backups(req: RestoreCheckRequest) -> Result<MissingBackupInfo, String> {
    let mut reg_targets: Vec<(&'static str, &'static str)> = Vec::new();
    let mut svc_targets: Vec<&'static str> = Vec::new();
    let mut check_power = false;

    match req.section.as_str() {
        "privacy" => {
            for item in PRIVACY_ITEMS {
                if req.keys.iter().any(|k| k == item.key) {
                    if let Some(svc) = item.service {
                        svc_targets.push(svc);
                    }
                    for r in item.regs {
                        reg_targets.push((r.key, r.value));
                    }
                }
            }
        }
        "annoyances" => {
            for item in ANNOYANCE_ITEMS {
                if req.keys.iter().any(|k| k == item.key) {
                    for r in item.tweak_regs {
                        reg_targets.push((r.key, r.value));
                    }
                }
            }
        }
        "perf" => {
            svc_targets.push("SysMain");
            svc_targets.push("WSearch");
            check_power = true;
        }
        other => return Err(format!("Unknown section: {other}")),
    }

    let (missing, total) = count_missing_backups(&reg_targets, &svc_targets, check_power)?;
    Ok(MissingBackupInfo { missing, total })
}

#[tauri::command]
async fn apply_privacy(
    app: AppHandle,
    state: State<'_, AppState>,
    keys: Vec<String>,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        emit_log(&app, "info", format!("Applying {} privacy setting(s)...", keys.len()));
        for item in PRIVACY_ITEMS {
            if !keys.iter().any(|k| k == item.key) {
                continue;
            }
            if let Some(svc) = item.service {
                disable_service_with_backup(&app, svc);
            }
            for r in item.regs {
                apply_reg_with_backup(&app, r.key, r.value, r.reg_type, r.data);
            }
        }
        emit_log(&app, "success", "Privacy settings applied.");
        Ok(ActionResult { ok: true, detail: String::new() })
    })
    .await
}

#[tauri::command]
async fn restore_privacy(
    app: AppHandle,
    state: State<'_, AppState>,
    keys: Vec<String>,
    use_windows_defaults: bool,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        emit_log(&app, "info", format!("Restoring {} privacy setting(s)...", keys.len()));
        for item in PRIVACY_ITEMS {
            if !keys.iter().any(|k| k == item.key) {
                continue;
            }
            if let Some(svc) = item.service {
                restore_service_logged(&app, svc, use_windows_defaults);
            }
            for r in item.regs {
                restore_reg_logged(&app, r.key, r.value, use_windows_defaults);
            }
        }
        emit_log(&app, "success", "Privacy settings restored.");
        Ok(ActionResult { ok: true, detail: String::new() })
    })
    .await
}

#[tauri::command]
async fn apply_perf(
    app: AppHandle,
    state: State<'_, AppState>,
    keys: Vec<String>,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        emit_log(&app, "info", "Applying performance optimizations...");
        if keys.iter().any(|k| k == "sysmain") {
            disable_service_with_backup(&app, "SysMain");
        }
        if keys.iter().any(|k| k == "wsearch") {
            disable_service_with_backup(&app, "WSearch");
        }
        if keys.iter().any(|k| k == "power") {
            match backup_power_plan_initial() {
                Ok(_) => {
                    if set_power_plan(HIGH_PERF_GUID) {
                        emit_log(&app, "success", "Power plan set to High Performance.");
                    } else {
                        emit_log(&app, "error", "Could not change the power plan.");
                    }
                }
                Err(err) => {
                    emit_log(&app, "error", format!("Backup failed for power_plan ({err}) — aborted."));
                }
            }
        }
        emit_log(&app, "success", "Performance optimizations applied.");
        Ok(ActionResult { ok: true, detail: String::new() })
    })
    .await
}

#[tauri::command]
async fn restore_perf(
    app: AppHandle,
    state: State<'_, AppState>,
    use_windows_defaults: bool,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        emit_log(&app, "info", "Restoring performance settings...");
        restore_service_logged(&app, "SysMain", use_windows_defaults);
        restore_service_logged(&app, "WSearch", use_windows_defaults);

        match load_system_backup_readonly() {
            Ok(bk) => {
                let target_guid = if let Some(saved) = bk.power_plan.active_guid {
                    match uuid::Uuid::parse_str(&saved) {
                        Ok(u) => Some(u.to_string()),
                        Err(_) => {
                            emit_log(&app, "error", format!("Invalid backup power plan GUID: {saved}"));
                            None
                        }
                    }
                } else if use_windows_defaults {
                    Some(BALANCED_GUID.to_string())
                } else {
                    emit_log(&app, "warn", "No saved backup for power_plan — skipped.");
                    None
                };
                if let Some(guid) = target_guid {
                    if set_power_plan(&guid) {
                        emit_log(&app, "success", format!("Power plan restored ({guid})."));
                    } else {
                        emit_log(&app, "error", "Could not restore power plan.");
                    }
                }
            }
            Err(err) => {
                emit_log(&app, "error", format!("Backup read error for power_plan: {err}"));
            }
        }
        emit_log(&app, "success", "Performance defaults restored.");
        Ok(ActionResult { ok: true, detail: String::new() })
    })
    .await
}

#[tauri::command]
async fn apply_annoyances(
    app: AppHandle,
    state: State<'_, AppState>,
    keys: Vec<String>,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        emit_log(&app, "info", format!("Applying {} Windows QoL tweak(s)...", keys.len()));
        let mut bing_changed = false;
        for item in ANNOYANCE_ITEMS {
            if !keys.iter().any(|k| k == item.key) {
                continue;
            }
            for r in item.tweak_regs {
                if apply_reg_with_backup(&app, r.key, r.value, r.reg_type, r.data)
                    && item.key == "bing_search"
                {
                    bing_changed = true;
                }
            }
        }
        if bing_changed {
            restart_explorer();
        }
        emit_log(&app, "success", "Windows QoL tweaks applied.");
        Ok(ActionResult { ok: true, detail: String::new() })
    })
    .await
}

#[tauri::command]
async fn restore_annoyances(
    app: AppHandle,
    state: State<'_, AppState>,
    keys: Vec<String>,
    use_windows_defaults: bool,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        emit_log(&app, "info", format!("Restoring {} Windows QoL tweak(s)...", keys.len()));
        let mut bing_changed = false;
        for item in ANNOYANCE_ITEMS {
            if !keys.iter().any(|k| k == item.key) {
                continue;
            }
            for r in item.tweak_regs {
                if restore_reg_logged(&app, r.key, r.value, use_windows_defaults)
                    && item.key == "bing_search"
                {
                    bing_changed = true;
                }
            }
        }
        if bing_changed {
            restart_explorer();
        }
        emit_log(&app, "success", "Windows QoL defaults restored.");
        Ok(ActionResult { ok: true, detail: String::new() })
    })
    .await
}

#[tauri::command]
async fn detect_dns_adapter() -> Option<String> {
    tauri::async_runtime::spawn_blocking(get_active_network_adapter)
        .await
        .ok()
        .flatten()
}

#[tauri::command]
async fn benchmark_dns(app: AppHandle) -> Result<DnsBenchResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        emit_log(&app, "info", "Benchmarking DNS resolvers (TCP port 53, 3 passes + ICMP fallback)...");
        let mut results = Vec::with_capacity(DNS_SERVERS.len());
        let mut fastest_key: Option<String> = None;
        let mut fastest_ms = f64::INFINITY;

        for srv in DNS_SERVERS {
            let ms = measure_dns_latency(srv.primary, 53, 1500, 3);
            let _ = app.emit(
                "dns-bench-progress",
                DnsProgressEvent {
                    key: srv.key.to_string(),
                    ms,
                },
            );
            if let Some(v) = ms {
                emit_log(&app, "info", format!("{} ({}) -> {:.1} ms", srv.name, srv.primary, v));
                if v < fastest_ms {
                    fastest_ms = v;
                    fastest_key = Some(srv.key.to_string());
                }
            } else {
                emit_log(&app, "warn", format!("{} ({}) -> Timeout / unreachable", srv.name, srv.primary));
            }
            results.push(DnsBenchItem {
                key: srv.key.to_string(),
                name: srv.name.to_string(),
                primary: srv.primary.to_string(),
                ms,
            });
        }
        if let Some(ref fk) = fastest_key {
            if let Some(srv) = DNS_SERVERS.iter().find(|s| s.key == fk) {
                emit_log(
                    &app,
                    "success",
                    format!("Benchmark complete. Fastest resolver: {} ({:.1} ms).", srv.name, fastest_ms),
                );
            }
        }
        Ok(DnsBenchResult { results, fastest_key })
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn apply_dns(
    app: AppHandle,
    state: State<'_, AppState>,
    key: String,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        let Some(adapter) = get_active_network_adapter() else {
            emit_log(&app, "error", "Error: No active network adapter available.");
            return Ok(ActionResult {
                ok: false,
                detail: "NO_ADAPTER".to_string(),
            });
        };
        let srv = DNS_SERVERS
            .iter()
            .find(|s| s.key == key)
            .unwrap_or(&DNS_SERVERS[0]);
        emit_log(
            &app,
            "info",
            format!(
                "Setting DNS for '{adapter}' to {} ({}, {})...",
                srv.name, srv.primary, srv.secondary
            ),
        );
        match apply_dns_for_adapter(&adapter, srv.primary, srv.secondary) {
            Ok(()) => {
                emit_log(&app, "success", "DNS applied successfully & resolver cache flushed.");
                Ok(ActionResult {
                    ok: true,
                    detail: format!("{} ({adapter})", srv.name),
                })
            }
            Err(err) => {
                emit_log(&app, "error", format!("DNS configuration failed: {err}"));
                Ok(ActionResult { ok: false, detail: err })
            }
        }
    })
    .await
}

#[tauri::command]
async fn reset_dns(app: AppHandle, state: State<'_, AppState>) -> Result<ActionResult, String> {
    run_blocking_task(app, state, |app| {
        let Some(adapter) = get_active_network_adapter() else {
            emit_log(&app, "error", "Error: No active network adapter available.");
            return Ok(ActionResult {
                ok: false,
                detail: "NO_ADAPTER".to_string(),
            });
        };
        emit_log(&app, "info", format!("Resetting DNS for '{adapter}' to DHCP..."));
        match reset_dns_for_adapter(&adapter) {
            Ok(()) => {
                emit_log(&app, "success", "DNS reset to DHCP (Automatic) & cache flushed.");
                Ok(ActionResult { ok: true, detail: adapter })
            }
            Err(err) => {
                emit_log(&app, "error", format!("DNS reset failed: {err}"));
                Ok(ActionResult { ok: false, detail: err })
            }
        }
    })
    .await
}

#[tauri::command]
async fn install_apps(
    app: AppHandle,
    state: State<'_, AppState>,
    ids: Vec<String>,
) -> Result<ActionResult, String> {
    run_blocking_task(app, state, move |app| {
        let Some(winget_path) = resolve_winget() else {
            emit_log(
                &app,
                "error",
                "Error: winget.exe not found in LocalAppData\\Microsoft\\WindowsApps.",
            );
            return Ok(ActionResult {
                ok: false,
                detail: "WINGET_MISSING".to_string(),
            });
        };
        emit_log(&app, "info", format!("Installing {} application(s) via winget...", ids.len()));

        for pkg_id in &ids {
            let display = APP_PACKAGES
                .iter()
                .flat_map(|c| c.apps.iter())
                .find(|a| a.id == pkg_id)
                .map(|a| a.name)
                .unwrap_or(pkg_id.as_str())
                .to_string();
            emit_log(&app, "info", format!("Installing {display} ({pkg_id})..."));

            let app_stream = app.clone();
            let disp_stream = display.clone();
            match run_winget_install(
                &winget_path,
                pkg_id,
                move |line| {
                    emit_log(&app_stream, "raw", format!("  [{disp_stream}] {line}"));
                },
                Duration::from_secs(600),
            ) {
                Ok(res) => {
                    if res.timed_out {
                        emit_log(
                            &app,
                            "warn",
                            format!("Installation timed out for {display} — process tree terminated, but installer may still be running."),
                        );
                        if is_msi_service_running() {
                            emit_log(
                                &app,
                                "error",
                                "Windows Installer (MSI) is still active — aborting remaining queue to avoid conflicts.",
                            );
                            return Ok(ActionResult {
                                ok: false,
                                detail: "MSI_ACTIVE".to_string(),
                            });
                        }
                    } else if res.code == Some(0) {
                        emit_log(&app, "success", format!("Successfully installed {display}."));
                    } else if is_winget_already_installed(res.code, &res.output_lines) {
                        emit_log(
                            &app,
                            "info",
                            format!("{display} is already installed (no update available)."),
                        );
                    } else {
                        emit_log(
                            &app,
                            "warn",
                            format!("Installation finished with code {:?}: {display}", res.code),
                        );
                    }
                }
                Err(err) => {
                    emit_log(&app, "error", format!("  [{display}] Error: {err}"));
                }
            }
        }
        emit_log(&app, "success", "All selected applications processed.");
        Ok(ActionResult { ok: true, detail: String::new() })
    })
    .await
}

#[tauri::command]
async fn scan_startup(app: AppHandle) -> Result<Vec<StartupItem>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        emit_log(&app, "info", "Scanning startup entries...");
        let items = scan_startup_items()?;
        emit_log(&app, "dim", format!("Found {} startup item(s).", items.len()));
        Ok(items)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn toggle_startup(
    app: AppHandle,
    state: State<'_, AppState>,
    item: StartupItem,
    disable: bool,
) -> Result<Vec<StartupItem>, String> {
    run_blocking_task(app, state, move |app| {
        let res = if item.source == "Folder" {
            startup_toggle_folder(&item, disable)
        } else {
            startup_toggle_registry(&item, disable)
        };
        match res {
            Ok(()) => {
                if disable {
                    emit_log(&app, "success", format!("Disabled: {} ({}) — backed up safely.", item.name, item.source));
                } else {
                    emit_log(&app, "success", format!("Enabled: {} ({}).", item.name, item.source));
                }
            }
            Err(err) => {
                emit_log(&app, "error", format!("Failed: {} — {err}", item.name));
                return Err(err);
            }
        }
        scan_startup_items()
    })
    .await
}

#[tauri::command]
async fn scan_junk() -> Result<JunkScanResult, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let mut total = 0u64;
        for d in get_junk_temp_targets(true, true) {
            total = total.saturating_add(scan_directory(&d, TEMP_MIN_AGE_SECONDS, true));
        }
        for d in shader_cache_dirs() {
            total = total.saturating_add(scan_directory(&d, 0, false));
        }
        Ok(JunkScanResult {
            bytes: total,
            formatted: fmt_bytes(total),
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn clean_junk(
    app: AppHandle,
    state: State<'_, AppState>,
    targets: Vec<String>,
) -> Result<JunkCleanResult, String> {
    run_blocking_task(app, state, move |app| {
        emit_log(&app, "info", "Scanning and cleaning selected targets...");
        let mut total_freed = 0u64;
        let mut total_removed = 0u64;
        let mut total_failed = 0u64;

        let mut run_group = |label: &str, dirs: Vec<std::path::PathBuf>, min_age: u64, is_temp: bool| {
            emit_log(&app, "info", format!("Cleaning {label}..."));
            for dir in dirs {
                let st = clean_directory(&dir, min_age, is_temp);
                total_freed = total_freed.saturating_add(st.freed_bytes);
                total_removed += st.removed_files;
                total_failed += st.failed_files;
                emit_log(
                    &app,
                    if st.freed_bytes > 0 { "success" } else { "dim" },
                    format!(
                        "{} -> {} freed ({} files deleted, {} skipped)",
                        dir.display(),
                        fmt_bytes(st.freed_bytes),
                        st.removed_files,
                        st.failed_files
                    ),
                );
            }
        };

        if targets.iter().any(|t| t == "user_temp") {
            let dirs = get_junk_temp_targets(true, false);
            if !dirs.is_empty() {
                run_group("user temp (>24h)", dirs, TEMP_MIN_AGE_SECONDS, true);
            }
        }
        if targets.iter().any(|t| t == "win_temp") {
            let dirs = get_junk_temp_targets(false, true);
            if !dirs.is_empty() {
                run_group("Windows temp (>24h)", dirs, TEMP_MIN_AGE_SECONDS, true);
            }
        }
        if targets.iter().any(|t| t == "shader") {
            let dirs = shader_cache_dirs();
            if dirs.is_empty() {
                emit_log(&app, "dim", "No shader caches found.");
            } else {
                run_group("shader caches", dirs, 0, false);
            }
        }
        if targets.iter().any(|t| t == "dns") {
            match flush_dns_cache() {
                Ok(()) => emit_log(&app, "success", "DNS cache flushed."),
                Err(err) => emit_log(&app, "error", format!("ipconfig /flushdns failed: {err}")),
            }
        }

        let formatted = fmt_bytes(total_freed);
        emit_log(&app, "success", format!("Cleanup finished — total freed: {formatted}"));
        Ok(JunkCleanResult {
            freed_bytes: total_freed,
            formatted,
            removed_files: total_removed,
            failed_files: total_failed,
        })
    })
    .await
}

pub fn run() {
    tauri::Builder::default()
        .manage(AppState::default())
        .on_window_event(|window, event| {
            if window.label() == "main" {
                if let tauri::WindowEvent::CloseRequested { .. } = event {
                    let app = window.app_handle();
                    for wlabel in ["widget-junk", "widget-dns"] {
                        if let Some(w) = app.get_webview_window(wlabel) {
                            let _ = w.destroy();
                        }
                    }
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            get_bootstrap,
            set_language,
            open_widget,
            create_restore_point,
            run_debloat,
            check_missing_backups,
            apply_privacy,
            restore_privacy,
            apply_perf,
            restore_perf,
            apply_annoyances,
            restore_annoyances,
            detect_dns_adapter,
            benchmark_dns,
            apply_dns,
            reset_dns,
            install_apps,
            scan_startup,
            toggle_startup,
            scan_junk,
            clean_junk,
        ])
        .run(tauri::generate_context!())
        .expect("error while running WinExhale");
}
