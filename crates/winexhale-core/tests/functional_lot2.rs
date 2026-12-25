use std::fs;
use std::time::Duration;
use tempfile::TempDir;

use winexhale_core::catalog::{BALANCED_GUID, HIGH_PERF_GUID};
use winexhale_core::network::{
    parse_ping_latency_ms, ps_active_network_adapter, ps_reset_dns, ps_set_dns,
};
use winexhale_core::runner::{
    is_winget_already_installed, run_powershell, run_simple, run_streaming_with_timeout,
    WINGET_ALREADY_INSTALLED_CODES,
};
use winexhale_core::sys_paths::system_exe;
use winexhale_core::system_ops::{
    parse_appx_output, parse_power_plan_guid, parse_restore_point_output, ps_remove_appx,
    ps_restore_point, AppxRemoveStatus, RestorePointStatus,
};
use winexhale_core::win_native::check_msi_execute_mutex;

#[test]
fn test_balanced_and_high_perf_guids_are_valid() {
    assert_eq!(BALANCED_GUID, "381b4222-f694-41f0-9685-ff5bb260df2e");
    assert_eq!(
        uuid::Uuid::parse_str(BALANCED_GUID).unwrap().to_string(),
        BALANCED_GUID
    );
    assert_eq!(
        uuid::Uuid::parse_str(HIGH_PERF_GUID).unwrap().to_string(),
        HIGH_PERF_GUID
    );
}

#[test]
fn test_dns_adapter_script_uses_default_route_metric_and_no_ethernet_fallback() {
    let script = ps_active_network_adapter();
    assert!(script.contains("0.0.0.0/0"));
    assert!(script.contains("::/0"));
    assert!(script.contains("RouteMetric"));
    assert!(script.contains("InterfaceMetric"));
    assert!(!script.contains("LinkSpeed"));
    assert!(!script.contains("Ethernet"));

    let set_cmd = ps_set_dns("Wi-Fi '5G'", "1.1.1.1", "1.0.0.1");
    assert!(set_cmd.contains("Set-DnsClientServerAddress"));
    assert!(set_cmd.contains("'Wi-Fi ''5G'''"));

    let reset_cmd = ps_reset_dns("Wi-Fi '5G'");
    assert!(reset_cmd.contains("-ResetServerAddresses"));
    assert!(reset_cmd.contains("'Wi-Fi ''5G'''"));
}

#[test]
fn test_parse_ping_latency_en_and_fr_variants() {
    assert_eq!(parse_ping_latency_ms("Minimum = 10ms, Maximum = 14ms, Average = 12ms"), Some(12.0));
    assert_eq!(parse_ping_latency_ms("Minimum = 10 ms, Maximum = 14 ms, Average = 12 ms"), Some(12.0));
    assert_eq!(parse_ping_latency_ms("Minimum = 0ms, Maximum = 0ms, Average = <1ms"), Some(0.5));
    assert_eq!(parse_ping_latency_ms("Minimum = 0 ms, Maximum = 0 ms, Average = < 1 ms"), Some(0.5));
    assert_eq!(parse_ping_latency_ms("Minimum = 15ms, Maximum = 22ms, Moyenne = 18ms"), Some(18.0));
    assert_eq!(parse_ping_latency_ms("Minimum = 15 ms, Maximum = 22 ms, Moyenne = 18 ms"), Some(18.0));
    assert_eq!(parse_ping_latency_ms("Minimum = 0ms, Maximum = 0ms, Moyenne = <1ms"), Some(0.5));
    assert_eq!(parse_ping_latency_ms("Request timed out."), None);
    assert_eq!(parse_ping_latency_ms(""), None);
}

#[test]
fn test_run_powershell_utf8_and_run_simple_oem() {
    let res = run_powershell("Write-Output 'Réseau éàùç — OK'", 15);
    assert_eq!(res.code, 0);
    assert!(res.output.contains("Réseau éàùç — OK"), "Got: {}", res.output);

    let ping = system_exe("ping.exe").unwrap();
    let res2 = run_simple(&ping, &["-n", "1", "127.0.0.1"], 10, true);
    assert_eq!(res2.code, 0);
    assert!(!res2.output.is_empty());
}

#[test]
fn test_winget_already_installed_codes_and_0x8a15004a_is_failure() {
    assert!(!WINGET_ALREADY_INSTALLED_CODES.contains(&0x8A15_004A));
    assert!(is_winget_already_installed(Some(0x8A15_002B_u32 as i32), &[]));
    assert!(is_winget_already_installed(Some(0x8A15_0061_u32 as i32), &[]));
    // 0x8A15004A = INVALID_MSIEXEC_ARGUMENT -> MUST be treated as failure!
    assert!(!is_winget_already_installed(Some(0x8A15_004A_u32 as i32), &[]));
    assert!(is_winget_already_installed(
        Some(1),
        &["Found an existing package already installed.".to_string()]
    ));
    assert!(is_winget_already_installed(
        Some(1),
        &["Aucune mise à jour disponible.".to_string()]
    ));
    assert!(!is_winget_already_installed(
        Some(1),
        &["Installer hash does not match".to_string()]
    ));
}

#[test]
fn test_streaming_timeout_kills_parent_and_child_process_tree() {
    let tmp = TempDir::new().unwrap();
    let pid_file = tmp.path().join("child_pid.txt");
    let ps = system_exe("powershell.exe").unwrap();

    let script = format!(
        "$p = Start-Process -FilePath '{}' -ArgumentList '-NoProfile','-Command','Start-Sleep -Seconds 60' -PassThru -WindowStyle Hidden; \
         Set-Content -Path '{}' -Value $p.Id; \
         Write-Output 'SPAWNED'; \
         Start-Sleep -Seconds 60",
        ps.to_string_lossy(),
        pid_file.to_string_lossy()
    );

    let res = run_streaming_with_timeout(
        &ps,
        &["-NoProfile", "-NonInteractive", "-Command", &script],
        |_| {},
        Duration::from_secs(2),
    )
    .unwrap();

    assert!(res.timed_out, "Process should have timed out");

    // Wait briefly and verify child PID (if spawned in time) is also dead via Job Object / taskkill
    std::thread::sleep(Duration::from_millis(300));
    if let Ok(text) = fs::read_to_string(&pid_file) {
        if let Ok(child_pid) = text.trim().parse::<u32>() {
            let check = run_powershell(
                &format!(
                    "if (Get-Process -Id {child_pid} -ErrorAction SilentlyContinue) {{ 'ALIVE' }} else {{ 'DEAD' }}"
                ),
                10,
            );
            assert!(
                check.output.contains("DEAD"),
                "Child process {child_pid} survived timeout! Output: {}",
                check.output
            );
        }
    }
}

#[test]
fn test_msi_mutex_readonly_check_succeeds() {
    // Strictly read-only OpenMutexW check: must return Some(bool) on Windows
    let res = check_msi_execute_mutex();
    assert!(res.is_some(), "OpenMutexW check should return Some(false) or Some(true)");
}

#[test]
fn test_restore_point_script_and_parser() {
    let script = ps_restore_point();
    assert!(script.contains("Get-ComputerRestorePoint"));
    assert!(script.contains("Checkpoint-Computer"));
    assert!(script.contains("SequenceNumber"));

    let (st, raw) = parse_restore_point_output(0, "info line\nRP_OK:42\n");
    assert_eq!(st, RestorePointStatus::Ok("42".to_string()));
    assert_eq!(raw, vec!["info line".to_string()]);

    let (st2, _) = parse_restore_point_output(0, "RP_SKIPPED:24-hour frequency limit\n");
    assert_eq!(
        st2,
        RestorePointStatus::Skipped("24-hour frequency limit".to_string())
    );

    let (st3, _) = parse_restore_point_output(1, "RP_ERR:Access denied\n");
    assert_eq!(st3, RestorePointStatus::Error("Access denied".to_string()));
}

#[test]
fn test_appx_and_power_plan_parsers() {
    let script = ps_remove_appx("Microsoft.BingNews");
    assert!(script.contains("Get-AppxPackage"));
    assert!(script.contains("Remove-AppxPackage"));

    assert_eq!(
        parse_appx_output("RESULT_REMOVED\n").0,
        AppxRemoveStatus::Removed
    );
    assert_eq!(
        parse_appx_output("RESULT_NOT_FOUND\n").0,
        AppxRemoveStatus::NotFound
    );
    assert_eq!(
        parse_appx_output("warn\nRESULT_PARTIAL:2\n"),
        (AppxRemoveStatus::Partial("2".to_string()), vec!["warn".to_string()])
    );

    let guid = parse_power_plan_guid(
        "Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)",
    );
    assert_eq!(guid.as_deref(), Some(BALANCED_GUID));
}
