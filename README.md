<div align="center">

<img src="src-tauri/icons/128x128.png" alt="WinExhale Logo" width="88" />

# WinExhale v2.0

**Open-Source Windows 10/11 Debloater, Privacy Engine, DNS Optimizer & Safe Maintenance Suite**  
*Rebuilt from the ground up in native Rust + Tauri 2 with GPU-accelerated OLED Crimson Blue UI*

[![Version](https://img.shields.io/badge/Version-v2.0.0-F43F5E?style=for-the-badge&logo=rust&logoColor=white)](https://github.com/Th3Gold3nRainbow/WinExhale/releases)
[![Built With](https://img.shields.io/badge/Engine-Rust%20%2B%20Tauri%202-7C3AED?style=for-the-badge&logo=tauri&logoColor=white)](https://tauri.app/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011%20(x64)-2563EB?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/Th3Gold3nRainbow/WinExhale)
[![Downloads](https://img.shields.io/github/downloads/Th3Gold3nRainbow/WinExhale/total?style=for-the-badge&color=8B5CF6&logo=github)](https://github.com/Th3Gold3nRainbow/WinExhale/releases)
[![Tests](https://img.shields.io/badge/Tests-34%2F34%20Passing-10B981?style=for-the-badge&logo=checkmarx&logoColor=white)](#testing--verification)
[![License: MIT](https://img.shields.io/badge/License-MIT-0EA5E9?style=for-the-badge)](LICENSE)

<p align="center">
  <a href="#interface-overview">Overview</a> •
  <a href="#whats-new-in-v20">What's New in v2.0</a> •
  <a href="#modules--visual-guide">Modules &amp; Visual Guide</a> •
  <a href="#security--reversibility-architecture">Security &amp; Reversibility</a> •
  <a href="#building-from-source">Build from Source</a> •
  <a href="#smartscreen--antivirus-transparency">Transparency</a>
</p>

</div>

---

## Interface Overview

<div align="center">
  <img src="docs/images/overview_annotated.png" alt="WinExhale v2.0 Interface Architecture & Safety Overview" width="100%" />
</div>

**WinExhale v2.0** gives power users, gamers, and privacy-conscious Windows users full, transparent control over their system without opaque scripts or irreversible registry hacks. Every module runs asynchronously in native Rust (`winexhale-core`) while streaming timestamped, color-coded logs to the built-in Live Console.

> **Safety-First Design**  
> WinExhale provides a dedicated one-click **Restore Point** button (verified via `Get-ComputerRestorePoint`) and automatically backs up every modified registry value, Windows service state, and active power plan before writing changes.  
> *Note: UWP app removals are not automatically backed up — create a Windows System Restore Point before removing preinstalled apps.*

---

## What's New in v2.0

WinExhale v2.0 is a full native rewrite migrating from Python/CustomTkinter to **Rust + Tauri 2 (WebView2)** while keeping **100% backward compatibility** with existing v1.3.1 backup files (`%ProgramData%\WinExhale\backup.json` and `%APPDATA%\WinExhale\StartupBackup`).

| Area | WinExhale v1.x (Python / CustomTkinter) | WinExhale v2.0 (Rust + Tauri 2) |
| :--- | :--- | :--- |
| **Window Fluidity** | ~200+ Win32 child HWNDs (drag lag on high-Hz mice) | **Single native HWND** + GPU-accelerated WebView2 (**60–144 FPS** instant drag) |
| **Visual Design** | Static Tk widgets | **OLED Crimson Blue** (`#000000` / `#0C0D12` / `#F43F5E` / `#7C3AED` / `#2563EB`) |
| **DPI Scaling** | Manual Tkinter scaling workaround | **Native Per-Monitor V2 DPI** awareness across multi-monitor setups |
| **Win32 System Engine** | `ctypes` + shell wrappers | Direct typed **`windows-sys`** bindings (Registry, SCM, ACLs, KnownFolders, Job Objects) |
| **Binary Packaging** | PyInstaller self-extracting (`%TEMP%\_MEI*`) | Single native PE executable — **zero temp extraction**, embedded VersionInfo & UAC manifest |
| **Frontend Toolchain** | Tk runtime | Zero-bundler vanilla ES modules (no `node_modules` needed to build) |

---

## Modules & Visual Guide

### 1. Privacy, Telemetry & True Backup / Restore

<div align="center">
  <img src="docs/images/privacy_reversibility.png" alt="WinExhale v2.0 Privacy Engine and True Backup Restore" width="100%" />
</div>

- **Privacy & Telemetry (6 tweaks)** — Disable `DiagTrack`, `dmwappushservice`, Advertising ID, Windows Error Reporting (WER), Cortana/cloud search, and diagnostic telemetry policies.
- **Performance (3 tweaks, OFF by default)** — Toggle `SysMain` (Superfetch), `WSearch` (Windows Search indexing) via native Win32 Service Control Manager, and switch to Windows High Performance power plan (`8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c`) with verified Balanced restore (`381b4222-f694-41f0-9685-ff5bb260df2e`).
- **Windows Annoyances (5 tweaks, OFF by default)** — Disable Sticky Keys prompt (`Shift` 5×), Start Menu Bing web search (with Explorer restart confirmation), Lock Screen tips/ads, Taskbar Widgets (`TaskbarDa` — cleanly detects and reports Windows 11 protection refusal without bypassing it), and enable file extensions + hidden files.
- **True Reversibility** — Clicking **Restore** restores your exact backed-up values (removing values that did not previously exist). If no user backup exists for an item, WinExhale explicitly asks before offering documented Windows defaults (and never touches `AcceptedPrivacyPolicy` without a backup).

---

### 2. DNS Latency Benchmark & Detached Floating Widgets

<div align="center">
  <img src="docs/images/dns_and_widgets.png" alt="WinExhale v2.0 DNS Latency Benchmark and Floating Desktop Widgets" width="100%" />
</div>

- **Accurate Adapter Detection** — Identifies the active network interface from the system default route (`0.0.0.0/0` / `::/0`) ordered by `RouteMetric + InterfaceMetric`, shared by both the main tab and floating widget (no hardcoded `"Ethernet"` fallback).
- **Live 3-Pass Resolver Benchmark** — Measures **TCP port 53** connection latency (with **ICMP `ping.exe` fallback**, supporting English & French outputs including `<1ms`) across **Cloudflare** (`1.1.1.1`), **Google** (`8.8.8.8`), **Quad9** (`9.9.9.9`), and **AdGuard** (`94.140.14.14`).
- **Safe DNS Application & DHCP Reset** — Uses PowerShell `Set-DnsClientServerAddress` with strict single-quote escaping (ASCII `'` and Unicode `U+2018`–`U+201B`), checks return codes, and flushes the resolver cache (`ipconfig /flushdns`).
- **Always-On-Top Floating Overlays** — Detach compact **DNS Optimizer** or **Junk Cleaner** widgets directly from the sidebar or module header. Widgets run in independent async WebView2 windows, synchronize language & busy state live, share the backend task lock, and close cleanly with the main window.

---

### 3. Hardened Deep Junk Cleaner & Winget App Installer

<div align="center">
  <img src="docs/images/cleaner_and_apps.png" alt="WinExhale v2.0 Safe Deep Junk Cleaner and Winget App Installer" width="100%" />
</div>

- **Hardened Junk & Shader Cleaner**:
  - Resolves user temp (`%LOCALAPPDATA%\Temp`) via Win32 `SHGetKnownFolderPath` and Windows temp via `GetSystemWindowsDirectoryW` — never trusts spoofable `TEMP`, `TMP`, `TMPDIR`, or `SystemRoot` environment variables.
  - Inspects `FILE_ATTRIBUTE_REPARSE_POINT` before descending and **never traverses or deletes through NTFS junctions or symbolic links**.
  - Strictly preserves temporary files modified within the **last 24 hours**, skips `_MEI*` directories, and supports DirectX / NVIDIA / AMD / Intel shader caches plus DNS cache flushing.
- **Winget Multi-App Installer (15 Curated Packages)**:
  - Organized across **Web Browsers**, **Utilities & Tools**, **Media & Audio**, **Gaming & Communication**, and **Developer Tools**.
  - Resolves `winget.exe` strictly from `LocalAppData\Microsoft\WindowsApps` (no `PATH` hijacking), streams live UTF-8 output to the console, treats "already installed / no upgrade available" codes (`0x8A15002B`, `0x8A150061`) as informational, and terminates hung installer process trees via **Win32 Job Objects** (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) with MSI mutex (`_MSIExecute`) conflict checks.

---

### 4. UWP Debloater & Non-Destructive Startup Manager

- **UWP Debloater (21 Preinstalled Apps)** — Clean batch removal for the current user via `Remove-AppxPackage` with explicit modal confirmation before execution.
- **Safe Startup Manager** — Scans `HKCU\...\Run`, `HKLM\...\Run`, and the user Startup folder. Disabling an entry moves registry entries to `Run\WinExhale_Disabled` and Startup shortcuts to `%APPDATA%\WinExhale\StartupBackup` (with reparse-point refusal, path-traversal validation, and no-overwrite protection) so every item can be re-enabled cleanly.
- **Bilingual EN / FR Interface** — Switch between **English** and **Français** at any time with instant UI and widget updates.

---

## Security & Reversibility Architecture

WinExhale runs with Administrator privileges in release builds (`requireAdministrator` manifest), so every filesystem, process, registry, and IPC boundary is defensively engineered:

| Security Control | Implementation in `winexhale-core` |
| :--- | :--- |
| **Junction & Symlink Defense** | Reparse-point check (`FILE_ATTRIBUTE_REPARSE_POINT`) on temp cleaning, backup directory, and startup folder operations. |
| **Trusted Executable Resolution** | System tools (`powershell.exe`, `reg.exe`, `powercfg.exe`, `ipconfig.exe`, `ping.exe`, `netsh.exe`, `icacls.exe`, `taskkill.exe`) resolved exclusively under `GetSystemWindowsDirectoryW()`. |
| **Hardened Backup ACL** | `%ProgramData%\WinExhale\backup.json` directory verified for `Administrators` (`S-1-5-32-544`) ownership, no non-admin write ACEs, atomic `MoveFileExW` writes, and empty-dir rollback on ACL failure. |
| **Restore Allowlist & SID Isolation** | Restore engine rejects unknown registry keys, services, or mismatched value types from tampered backups; `HKCU` entries are isolated per Windows user SID. |
| **PowerShell Quote Hardening** | `ps_quote()` escapes ASCII `'` as well as Unicode smart quotes (`U+2018`, `U+2019`, `U+201A`, `U+201B`), verified against the real PowerShell `PSParser::Tokenize` parser. |
| **Shared Concurrency Lock** | Single `Arc<Mutex<()>>` task lock prevents concurrent system mutations across main tabs and floating widgets. |

### Data & Configuration Paths

| Path | Purpose |
| :--- | :--- |
| `%ProgramData%\WinExhale\backup.json` | Admin-protected backup of initial Registry values (per user SID), Services, and Power Plan GUID |
| `%APPDATA%\WinExhale\StartupBackup\` | Non-destructive backup of disabled Startup folder shortcuts + `startup_backups.json` |
| `%APPDATA%\WinExhale\config.json` | UI preferences (selected language: `en` / `fr`) |

---

## Requirements

- **OS**: Windows 10 (1809+) or Windows 11 (64-bit)
- **Runtime**: Microsoft Edge WebView2 Runtime *(preinstalled on Windows 11 and modern Windows 10)*
- **Privileges**: Administrator rights for registry, service, DNS, and Windows Temp modifications *(release binary requests UAC elevation automatically)*
- **Optional**: Windows Package Manager (`winget`) for the App Installer module

---

## Building from Source

WinExhale v2.0 requires **only the Rust toolchain** — no Node.js, npm, or frontend bundler is required (`dist/` is embedded directly into the binary by `tauri-build`).

### Prerequisites
- [Rust](https://rustup.rs/) (2021 edition, `rustc` 1.85+ recommended) with a Windows x64 target (`x86_64-pc-windows-msvc` or `x86_64-pc-windows-gnu`)

### Build Commands

```powershell
# Clone the repository
git clone https://github.com/Th3Gold3nRainbow/WinExhale.git
cd WinExhale

# Run debug build (asInvoker — runs without UAC for UI testing)
cargo build -p winexhale
.\target\debug\winexhale.exe

# Build optimized release executable (embeds PE VersionInfo, icon & UAC requireAdministrator manifest)
cargo build --release -p winexhale
# Output: .\target\release\winexhale.exe
```

### Testing & Verification

All 34 integration tests operate strictly on isolated temporary directories, mocks, or read-only Win32 queries — **zero destructive writes** are ever performed against the host system.

```powershell
# Run the full test suite (34 tests: security, functional, reversibility, catalog & i18n parity)
cargo test --workspace

# Run Clippy with strict warnings-as-errors
cargo clippy --workspace --all-targets -- -D warnings
```

---

## Project Structure

```text
WinExhale/
├── Cargo.toml                  # Workspace manifest (v2.0.0, size-optimized release profile)
├── crates/
│   └── winexhale-core/         # Pure Rust + native Win32 (windows-sys) engine
│       ├── src/
│       │   ├── backup.rs       # Admin-ACL backup store, atomic JSON, allowlist restore
│       │   ├── catalog.rs      # Apps, privacy/annoyance tweaks, DNS resolvers, Windows defaults
│       │   ├── cleaner.rs      # Junction-safe >24h temp & shader cleaner
│       │   ├── network.rs      # Default-route adapter detection, TCP:53/ICMP benchmark, DNS ops
│       │   ├── runner.rs       # UTF-8/OEM process runner, Win32 Job Object winget timeout
│       │   ├── startup.rs      # Non-destructive HKCU/HKLM/Folder startup manager
│       │   ├── sys_paths.rs    # KnownFolders, GetSystemWindowsDirectoryW, ps_quote, SID
│       │   ├── system_ops.rs   # Restore points, UWP removal, power plans, Explorer restart
│       │   └── win_native.rs   # Direct Win32 Registry, SCM, ACL & Job Object bindings
│       └── tests/              # 34 integration tests (LOT 1–3 security & parity suites)
├── src-tauri/                  # Tauri 2 desktop shell, IPC commands, UAC & PE VersionInfo build.rs
├── dist/                       # Zero-bundler frontend (OLED Crimson Blue CSS, EN/FR i18n, widget UI)
└── docs/
    └── images/                 # Annotated UI & architecture visuals
```

---

## SmartScreen & Antivirus Transparency

Because WinExhale is an unsigned open-source community binary that legitimately modifies Windows services, registry keys, and DNS settings with Administrator privileges, Windows SmartScreen or heuristic scanners may display a warning on first run:

- **100% Open Source & Auditable** — Every Win32 API call lives in `crates/winexhale-core/src/` with zero obfuscation, zero UPX packing, and zero telemetry.
- **Native PE Metadata** — Release builds embed proper Windows VersionInfo (`ProductName`, `FileVersion`, `CompanyName`, `LegalCopyright`), icon resources, and an explicit UAC `requireAdministrator` manifest without PyInstaller self-extraction.
- **Verify Locally** — You can audit the source and compile the exact binary yourself with `cargo build --release -p winexhale`.

---

## License

Released under the [MIT License](LICENSE).  
*Use responsibly — always create a Windows System Restore Point before making major system changes.*
