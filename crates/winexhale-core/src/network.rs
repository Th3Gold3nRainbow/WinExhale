use regex::Regex;
use std::net::{IpAddr, SocketAddr, TcpStream};
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use crate::runner::{run_powershell, run_simple};
use crate::sys_paths::{ps_quote, system_exe};

/// Parse average latency (ms) from EN/FR Windows ping output: `12ms`, `12 ms`, `<1ms`, `< 1 ms`.
pub fn parse_ping_latency_ms(output: &str) -> Option<f64> {
    static RE: OnceLock<Regex> = OnceLock::new();
    let re = RE.get_or_init(|| {
        Regex::new(r"(?i)(?:Average|Moyenne)\s*=\s*(<\s*)?(\d+)\s*ms").expect("valid ping regex")
    });
    let caps = re.captures(output)?;
    let is_lt = caps.get(1).is_some();
    let num: u64 = caps.get(2)?.as_str().parse().ok()?;
    if is_lt && num <= 1 {
        Some(0.5)
    } else {
        Some(num as f64)
    }
}

/// Measure average TCP port 53 connection latency across `iterations`, with ICMP ping.exe fallback.
pub fn measure_dns_latency(ip: &str, port: u16, timeout_ms: u64, iterations: usize) -> Option<f64> {
    let parsed_ip: IpAddr = ip.parse().ok()?;
    let addr = SocketAddr::new(parsed_ip, port);
    let timeout = Duration::from_millis(timeout_ms);
    let mut latencies = Vec::with_capacity(iterations);

    for _ in 0..iterations {
        let t0 = Instant::now();
        if let Ok(stream) = TcpStream::connect_timeout(&addr, timeout) {
            let elapsed = t0.elapsed().as_secs_f64() * 1000.0;
            drop(stream);
            latencies.push(elapsed);
        }
        std::thread::sleep(Duration::from_millis(40));
    }

    if !latencies.is_empty() {
        return Some(latencies.iter().sum::<f64>() / latencies.len() as f64);
    }

    // Fallback to ICMP ping.exe
    let ping = system_exe("ping.exe").ok()?;
    let res = run_simple(&ping, &["-n", "2", "-w", "1000", ip], 5, true);
    parse_ping_latency_ms(&res.output)
}

/// Build the single adapter-detection PowerShell script (default route 0.0.0.0/0 -> ::/0,
/// sorted by RouteMetric + InterfaceMetric on Up adapters; zero LinkSpeed string sort or "Ethernet" fallback).
pub fn ps_active_network_adapter() -> &'static str {
    concat!(
        "$up = @{}\n",
        "Get-NetAdapter | Where-Object { $_.Status -eq 'Up' } | ForEach-Object { $up[$_.ifIndex] = $_.Name }\n",
        "$best = $null\n",
        "foreach ($pair in @(@('0.0.0.0/0', 'IPv4'), @('::/0', 'IPv6'))) {\n",
        "    $ifMetrics = @{}\n",
        "    Get-NetIPInterface -AddressFamily $pair[1] -ErrorAction SilentlyContinue | ",
        "ForEach-Object { $ifMetrics[$_.InterfaceIndex] = [int]$_.InterfaceMetric }\n",
        "    $best = Get-NetRoute -DestinationPrefix $pair[0] -ErrorAction SilentlyContinue | ",
        "Where-Object { $up.ContainsKey($_.InterfaceIndex) } | ",
        "Sort-Object { [int]$_.RouteMetric + $(if ($ifMetrics.ContainsKey($_.InterfaceIndex)) { $ifMetrics[$_.InterfaceIndex] } else { 0 }) } | ",
        "Select-Object -First 1\n",
        "    if ($best) { break }\n",
        "}\n",
        "if ($best) { Write-Output $up[$best.InterfaceIndex] }\n",
    )
}

/// Detect the active network adapter via default route metric (single source of truth for tab & widget).
pub fn get_active_network_adapter() -> Option<String> {
    let res = run_powershell(ps_active_network_adapter(), 15);
    if res.code != 0 {
        return None;
    }
    res.output
        .lines()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .map(ToString::to_string)
}

pub fn ps_set_dns(adapter: &str, primary: &str, secondary: &str) -> String {
    format!(
        "Set-DnsClientServerAddress -InterfaceAlias {} -ServerAddresses @({}, {}) -ErrorAction Stop",
        ps_quote(adapter),
        ps_quote(primary),
        ps_quote(secondary)
    )
}

pub fn ps_reset_dns(adapter: &str) -> String {
    format!(
        "Set-DnsClientServerAddress -InterfaceAlias {} -ResetServerAddresses -ErrorAction Stop",
        ps_quote(adapter)
    )
}

pub fn flush_dns_cache() -> Result<(), String> {
    let ipconfig = system_exe("ipconfig.exe").map_err(|e| e.to_string())?;
    let res = run_simple(&ipconfig, &["/flushdns"], 15, true);
    if res.code == 0 {
        Ok(())
    } else {
        Err(res.output.trim().to_string())
    }
}

/// Apply static DNS servers via Set-DnsClientServerAddress, check return code, and flush DNS cache.
pub fn apply_dns_for_adapter(adapter: &str, primary: &str, secondary: &str) -> Result<(), String> {
    if adapter.trim().is_empty() {
        return Err("No active network adapter".to_string());
    }
    let res = run_powershell(&ps_set_dns(adapter, primary, secondary), 30);
    if res.code != 0 {
        let msg = res.output.trim();
        return Err(if msg.is_empty() {
            format!("exit code {}", res.code)
        } else {
            msg.to_string()
        });
    }
    let _ = flush_dns_cache();
    Ok(())
}

/// Reset adapter DNS to DHCP via Set-DnsClientServerAddress, check return code, and flush DNS cache.
pub fn reset_dns_for_adapter(adapter: &str) -> Result<(), String> {
    if adapter.trim().is_empty() {
        return Err("No active network adapter".to_string());
    }
    let res = run_powershell(&ps_reset_dns(adapter), 30);
    if res.code != 0 {
        let msg = res.output.trim();
        return Err(if msg.is_empty() {
            format!("exit code {}", res.code)
        } else {
            msg.to_string()
        });
    }
    let _ = flush_dns_cache();
    Ok(())
}
