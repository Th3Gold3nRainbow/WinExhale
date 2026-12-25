# Changelog

All notable changes to **WinExhale** are documented in this file.  
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

---

## [2.0.0] - 2026-12-25

### Major Rewrite — Native Rust + Tauri 2 Engine

WinExhale v2.0.0 is a complete native rewrite from Python/CustomTkinter to **Rust + Tauri 2 (WebView2)** with direct `windows-sys` Win32 bindings, keeping **100% backward compatibility** with existing v1.x backup files.

#### Highlights vs v1.3.0
| Metric | v1.3.0 (Python / PyInstaller) | v2.0.0 (Rust + Tauri 2) |
| :--- | :---: | :---: |
| **Portable Executable** | 18.18 MB (self-extracting `_MEI*`) | **8.14 MB** (single native PE, zero temp extraction) |
| **Setup Installer** | 20.04 MB | **3.88 MB** *(5× smaller)* |
| **Window Rendering** | ~200+ Tk child HWNDs | **1 native HWND** + GPU-accelerated WebView2 (60–144 FPS) |
| **Win32 Integration** | `ctypes` + shell wrappers | Direct typed `windows-sys` (Registry, SCM, ACL, KnownFolders, Job Objects) |

#### Added
- **OLED Crimson Blue UI**: New GPU-accelerated frameless interface (`#000000` / `#0C0D12` / `#F43F5E` / `#7C3AED` / `#2563EB`) with native Per-Monitor V2 DPI scaling, real-time async console, and live English / Français switching.
- **New WinExhale Icon**: Vector breathing-window emblem across all Windows resolutions (`16×16` to `256×256` in `icon.ico`), embedded in the PE binary, desktop/Start Menu shortcuts, titlebar, and Inno Setup installer.
- **Non-Blocking Detached Floating Widgets**: Async WebView2 always-on-top overlays for **DNS Optimizer** and **Junk Cleaner** with smooth dragging, shared backend task lock, live language/status sync, and automatic cleanup on main window close.
- **Native Win32 Backup & Reversibility Engine**:
  - Atomic (`MoveFileExW`) initial state backup of Registry keys (isolated per user SID), Windows services, and active power plan GUID into `%ProgramData%\WinExhale\backup.json`.
  - Admin-hardened backup directory ACL (`Administrators` ownership, no non-admin write ACEs, reparse-point refusal, empty-directory rollback on ACL failure).
  - Strict allowlist and value-type validation during restoration; values that did not exist prior to modification are cleanly deleted on restore.
  - Missing-backup flow offers documented Windows defaults only after explicit user confirmation (never modifying `AcceptedPrivacyPolicy` without a user backup).
- **Explicit Modal Confirmations**: Added confirmation dialogs before UWP app removals, temp/cache cleanup, and Explorer restarts (`bing_search`).
- **SHA-256 Release Verification**: Published `SHA256SUMS.txt` alongside Portable and Setup binaries.

#### Security & Reliability Improvements
- **NTFS Junction & Symlink Defense**: Refuses traversing or mutating `FILE_ATTRIBUTE_REPARSE_POINT` targets across temp cleanup, backup storage, and startup folder management.
- **Zero-Trust Path Resolution**: Resolves system executables exclusively via `GetSystemWindowsDirectoryW()`, user temp via `SHGetKnownFolderPath(LocalAppData)`, ProgramData via `SHGetKnownFolderPath(ProgramData)`, and `winget.exe` strictly inside `LocalAppData\Microsoft\WindowsApps`.
- **24-Hour Temp Safety Cutoff**: Only deletes temporary files unmodified for more than 24 hours; skips locked files and `_MEI*` directories.
- **PowerShell Quote Hardening**: Escapes both ASCII `'` and Unicode smart quotes (`U+2018`–`U+201B`), validated against the real PowerShell `PSParser::Tokenize` parser.
- **DNS Engine Fixes**: Single default-route adapter detector (`RouteMetric + InterfaceMetric`, no hardcoded `"Ethernet"` fallback), 3-pass TCP port 53 benchmark with EN/FR ICMP fallback (`<1ms` supported), verified return codes in both main tab and floating widget.
- **Winget Process-Tree Timeout**: Enforces hard timeouts using Win32 Job Objects (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) with `taskkill /T /F` fallback and `_MSIExecute` mutex conflict detection; classifies already-installed codes (`0x8A15002B`, `0x8A150061`) as informational.
- **Verified System Restore Point**: Confirms creation via `Get-ComputerRestorePoint` `SequenceNumber` rather than assuming success on 24 h cooldown warnings.
- **Windows 11 `TaskbarDa` Handling**: Cleanly detects and reports Windows 11 protection refusal without bypassing OS safeguards.
- **Fixed Power Plan GUID**: Corrected `BALANCED_GUID` to `381b4222-f694-41f0-9685-ff5bb260df2e`.

#### Upgrade & Compatibility
- **Seamless In-Place Upgrade**: `WinExhale_v2.0.0_Setup.exe` preserves the v1.x Inno Setup `AppId`, upgrading cleanly without duplicate Add/Remove Programs entries.
- **Backup Compatibility**: Reads and restores existing v1.3.1 `%ProgramData%\WinExhale\backup.json` and `%APPDATA%\WinExhale\StartupBackup\startup_backups.json` files without migration.
- **Legacy Archive**: The Python v1.x codebase (including v1.3.1 security audit fixes) remains archived on the [`legacy/v1-python`](https://github.com/Th3Gold3nRainbow/WinExhale/tree/legacy/v1-python) branch.

---

## [1.3.0] - Previous Python Release

- Added detachable floating widgets for Junk Cleaner and DNS Optimizer.
- Built with Python and CustomTkinter. See [`legacy/v1-python`](https://github.com/Th3Gold3nRainbow/WinExhale/tree/legacy/v1-python) for full v1.x history.
