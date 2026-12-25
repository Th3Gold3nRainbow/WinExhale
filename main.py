"""
WinExhale — Windows Debloater, Privacy & Performance Suite (v1.3.1)

Features
  * English / French UI, chosen on first launch, stored in winexhale_config.json
  * Dark theme with cyan accents (customtkinter)
  * Auto elevation to Administrator via ShellExecuteW
  * Modules:
      1. UWP Debloater
      2. Privacy & Telemetry Hardening
      3. Performance & Game Mode
      4. Windows Annoyances & QoL Registry Tweaks
      5. DNS Optimizer & Live Latency Benchmarking
      6. App Installer (Winget integration)
      7. Startup Manager (non-destructive registry/folder backup)
      8. Deep Junk & Cache Cleaner
  * Timestamped live console, all system work in background threads

Runtime requirements:  pip install -r requirements.txt
"""

import ctypes
import errno
import json
import os
import queue
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import winreg
from datetime import datetime

import customtkinter as ctk


class CyberButton(ctk.CTkButton):
    def __init__(self, *args, btn_type="primary", **kwargs):
        if btn_type == "primary":
            kwargs.update({
                "fg_color": "#00E5FF",
                "hover_color": "#38F0FF",
                "text_color": "#041019",
                "border_width": 0,
                "corner_radius": 8,
            })
            if "font" not in kwargs:
                kwargs["font"] = (FONT_FAMILY, 12, "bold")
        elif btn_type in ("nav", "secondary"):
            kwargs.update({
                "fg_color": "#121A2E",
                "hover_color": "#1A2744",
                "text_color": "#E2E8F0",
                "border_width": 1,
                "border_color": "#233556",
                "corner_radius": 8,
            })
        elif btn_type == "accent_outline":
            kwargs.update({
                "fg_color": "#0A2233",
                "hover_color": "#10324A",
                "text_color": "#00E5FF",
                "border_width": 1,
                "border_color": "#00B8D4",
                "corner_radius": 8,
            })
            if "font" not in kwargs:
                kwargs["font"] = (FONT_FAMILY, 12, "bold")
        elif btn_type == "purple":
            kwargs.update({
                "fg_color": "#7C3AED",
                "hover_color": "#9333EA",
                "text_color": "#FFFFFF",
                "border_width": 1,
                "border_color": "#A855F7",
                "corner_radius": 8,
            })
            if "font" not in kwargs:
                kwargs["font"] = (FONT_FAMILY, 12, "bold")
        elif btn_type == "danger":
            kwargs.update({
                "fg_color": "#260D1A",
                "hover_color": "#E11D48",
                "text_color": "#FDA4AF",
                "border_width": 1,
                "border_color": "#9F1239",
                "corner_radius": 8,
            })

        super().__init__(*args, **kwargs)

        if btn_type == "danger":
            self.bind("<Enter>", lambda e: self.configure(text_color="#FFFFFF"))
            self.bind("<Leave>", lambda e: self.configure(text_color="#FDA4AF"))


try:
    from PIL import Image
except ImportError:          # logo is optional; the app still runs without Pillow
    Image = None

# --windowed PyInstaller builds have no console: stdout/stderr are None and the
# underlying handles are invalid. Anything that prints (e.g. tkinter's callback
# exception reporter) then dies with OSError [WinError 6], so patch them first.
if getattr(sys, "frozen", False):
    for _name in ("stdout", "stderr", "__stdout__", "__stderr__"):
        if getattr(sys, _name, None) is None:
            setattr(sys, _name, open(os.devnull, "w"))

APP_NAME = "WinExhale"
APP_VERSION = "1.3.1"

# (Win32 drag declarations removed — widgets use pure-Tkinter coordinate drag)

# ---------------------------------------------------------------- palette ---
COL_BG = "#06080F"
COL_SIDEBAR = "#090D18"
COL_CARD = "#0D1322"
COL_CARD_2 = "#121A2E"
COL_CARD_HOVER = "#17223B"
COL_BORDER = "#1B2945"
COL_BORDER_NEON = "#00E5FF"
COL_ACCENT = "#00E5FF"
COL_ACCENT_HOVER = "#38F0FF"
COL_ACCENT_DARK = "#0891B2"
COL_ACCENT_SOFT = "#0A2233"
COL_NEON_PURPLE = "#A855F7"
COL_NEON_PURPLE_HOVER = "#C084FC"
COL_NEON_PURPLE_SOFT = "#1E1136"
COL_TEXT = "#F1F5F9"
COL_TEXT_DIM = "#7C8EA8"
COL_SUCCESS = "#00F5A0"
COL_WARN = "#FBBF24"
COL_ERROR = "#FF3B6B"
COL_DANGER = "#FF3B6B"   # alias used by widget close-button hover
COL_DANGER_BG = "#260D1A"
COL_CONSOLE_BG = "#05070D"
COL_ON_ACCENT = "#041019"

FONT_FAMILY = "Segoe UI"
FONT_MONO = "Consolas"

HIGH_PERF_GUID = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
BALANCED_GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"

CREATE_NO_WINDOW = 0x08000000

# ------------------------------------------------------------ paths/config ---

def base_dir():
    """Writable directory for config.json (exe dir when frozen)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def find_resource(rel):
    """Locate a bundled resource (PyInstaller _MEIPASS first, then app dir)."""
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            candidates.append(os.path.join(meipass, rel))
    candidates.append(os.path.join(base_dir(), rel))
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return None


def appdata_dir():
    """Per-user state directory (%APPDATA%\\WinExhale), always writable."""
    base = os.path.join(os.environ.get("APPDATA", base_dir()), APP_NAME)
    os.makedirs(base, exist_ok=True)
    return base


CONFIG_PATH = os.path.join(appdata_dir(), "winexhale_config.json")


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        pass
    legacy = os.path.join(base_dir(), "config.json")     # WinPurify-era config
    try:
        with open(legacy, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2, ensure_ascii=False)
        return True
    except OSError:
        return False

# --------------------------------------------------------- startup manager --

RUN_KEY_HKCU = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_KEY_HKLM = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"
DISABLED_SUBKEY = "WinExhale_Disabled"
STARTUP_FOLDER = os.path.join(
    os.environ.get("APPDATA", ""),
    r"Microsoft\Windows\Start Menu\Programs\Startup")
APPDATA_DIR = appdata_dir()
BACKUP_DIR = os.path.join(APPDATA_DIR, "StartupBackup")
BACKUP_INDEX_PATH = os.path.join(APPDATA_DIR, "startup_backups.json")
FOLDER_EXTS = (".lnk", ".exe", ".bat", ".cmd", ".vbs", ".js", ".ps1", ".com")

# ------------------------------------------------------------- elevation ----

def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def relaunch_elevated():
    """Relaunch the current process with a UAC 'runas' prompt."""
    if getattr(sys, "frozen", False):
        target = sys.executable
        params = subprocess.list2cmdline(sys.argv[1:])
    else:
        target = sys.executable
        params = subprocess.list2cmdline([os.path.abspath(__file__)] + list(sys.argv[1:]))
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", target, params, base_dir(), 1)
        return rc > 32
    except Exception:
        return False

# ------------------------------------------------------------ subprocess -----

class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# FOLDERID_LocalAppData = {F1B32785-6FBA-4FCF-9D55-7B8E7F157091}
_FOLDERID_LOCAL_APPDATA = _GUID(
    0xF1B32785, 0x6FBA, 0x4FCF,
    (ctypes.c_ubyte * 8)(0x9D, 0x55, 0x7B, 0x8E, 0x7F, 0x15, 0x70, 0x91),
)
# FOLDERID_ProgramData = {62AB5D82-FDC1-4DC3-A9DD-070D1D495D97}
_FOLDERID_PROGRAM_DATA = _GUID(
    0x62AB5D82, 0xFDC1, 0x4DC3,
    (ctypes.c_ubyte * 8)(0xA9, 0xDD, 0x07, 0x0D, 0x1D, 0x49, 0x5D, 0x97),
)

_SYSTEM_EXE_RELPATHS = {
    "powershell.exe": os.path.join("System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
    "reg.exe": os.path.join("System32", "reg.exe"),
    "powercfg.exe": os.path.join("System32", "powercfg.exe"),
    "ipconfig.exe": os.path.join("System32", "ipconfig.exe"),
    "ping.exe": os.path.join("System32", "ping.exe"),
    "netsh.exe": os.path.join("System32", "netsh.exe"),
    "taskkill.exe": os.path.join("System32", "taskkill.exe"),
    "icacls.exe": os.path.join("System32", "icacls.exe"),
    "sc.exe": os.path.join("System32", "sc.exe"),
}


def get_windows_dir():
    """Return the Windows directory via GetSystemWindowsDirectoryW (never env vars)."""
    kernel32 = ctypes.windll.kernel32
    fn = kernel32.GetSystemWindowsDirectoryW
    fn.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    fn.restype = ctypes.c_uint
    size = 260
    while True:
        buf = ctypes.create_unicode_buffer(size)
        n = fn(buf, size)
        if n == 0:
            raise OSError("GetSystemWindowsDirectoryW failed")
        if n < size:
            return buf.value
        size = n + 1


def _get_known_folder_path(folder_id):
    """Resolve a Windows Known Folder GUID via SHGetKnownFolderPath (never env vars)."""
    shell32 = ctypes.windll.shell32
    ole32 = ctypes.windll.ole32
    sh_fn = shell32.SHGetKnownFolderPath
    sh_fn.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    sh_fn.restype = ctypes.c_long
    free_fn = ole32.CoTaskMemFree
    free_fn.argtypes = [ctypes.c_void_p]
    free_fn.restype = None

    path_ptr = ctypes.c_void_p()
    hr = sh_fn(ctypes.byref(folder_id), 0, None, ctypes.byref(path_ptr))
    try:
        if hr != 0 or not path_ptr.value:
            return None
        return ctypes.wstring_at(path_ptr.value)
    finally:
        if path_ptr.value:
            free_fn(path_ptr)


def get_known_local_appdata():
    """Return LocalAppData via SHGetKnownFolderPath (never env vars)."""
    return _get_known_folder_path(_FOLDERID_LOCAL_APPDATA)


def get_known_program_data():
    """Return ProgramData via SHGetKnownFolderPath (never env vars)."""
    return _get_known_folder_path(_FOLDERID_PROGRAM_DATA)


def system_exe(name):
    """Resolve a Windows system executable to its absolute path under the Windows directory."""
    sys_root = get_windows_dir()
    key = name.lower()
    if not key.endswith(".exe"):
        key += ".exe"
    rel = _SYSTEM_EXE_RELPATHS.get(key, os.path.join("System32", key))
    return os.path.join(sys_root, rel)


def resolve_winget():
    """Locate winget.exe exclusively inside <LocalAppData>\\Microsoft\\WindowsApps."""
    local_appdata = get_known_local_appdata()
    if not local_appdata:
        return None
    exe_path = os.path.join(local_appdata, "Microsoft", "WindowsApps", "winget.exe")
    if os.path.isfile(exe_path):
        return os.path.abspath(exe_path)
    return None


_PS_SINGLE_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")


def ps_quote(value):
    """Quote a string safely as a PowerShell single-quoted literal.

    Doubles ASCII apostrophe and Unicode single-quote variants recognized by
    PowerShell's lexer (U+2018, U+2019, U+201A, U+201B).
    """
    text = str(value)
    for ch in _PS_SINGLE_QUOTES:
        text = text.replace(ch, ch * 2)
    return "'" + text + "'"


_PS_UTF8_PREAMBLE = (
    "[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false); "
    "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); "
    "$OutputEncoding = New-Object System.Text.UTF8Encoding($false)\n"
)


def run_powershell(script, timeout=600):
    """Run a PowerShell snippet with forced UTF-8 I/O, return (returncode, merged_output)."""
    full_script = _PS_UTF8_PREAMBLE + script
    cmd = [system_exe("powershell.exe"), "-NoProfile", "-NonInteractive",
           "-ExecutionPolicy", "Bypass", "-Command", full_script]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        return 124, "Timeout"
    except OSError as exc:
        return 1, str(exc)


def run_simple(args, timeout=120, encoding="oem"):
    """Run an external native command (reg/powercfg/ipconfig/ping...), return (rc, output)."""
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding=encoding,
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        return 124, "Timeout"
    except OSError as exc:
        return 1, str(exc)


# Official Microsoft winget return codes (AppInstallerErrors.h / returnCodes.md)
_WINGET_ALREADY_INSTALLED_CODES = frozenset({
    0x8A15002B,  # APPINSTALLER_CLI_ERROR_UPDATE_NOT_APPLICABLE: No applicable update found (-1978335189)
    0x8A150061,  # APPINSTALLER_CLI_ERROR_PACKAGE_ALREADY_INSTALLED: Found at least one version installed (-1978335135)
})

_WINGET_ALREADY_INSTALLED_PHRASES = (
    "already installed",
    "no available upgrade found",
    "no newer package versions are available",
    "déjà installé",
    "aucune mise à jour disponible",
    "aucune version plus récente",
)


def is_winget_already_installed(rc, output_lines):
    """Return True if winget exit code or output indicates package is already up to date."""
    if rc is not None and (rc & 0xFFFFFFFF) in _WINGET_ALREADY_INSTALLED_CODES:
        return True
    merged = "\n".join(output_lines or ()).lower()
    return any(phrase in merged for phrase in _WINGET_ALREADY_INSTALLED_PHRASES)


def _kill_process_tree(pid):
    """Terminate a process and all its child processes via taskkill /T /F."""
    return run_simple(
        [system_exe("taskkill.exe"), "/PID", str(pid), "/T", "/F"],
        timeout=15,
    )


def is_msi_service_running():
    """Return True if the Windows Installer (msiserver) service or _MSIExecute mutex is active."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.OpenMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        handle = kernel32.OpenMutexW(0x00100000, False, r"Global\_MSIExecute")
        if handle:
            kernel32.CloseHandle(handle)
            return True
        err = ctypes.get_last_error()
        if err == 2:  # ERROR_FILE_NOT_FOUND -> mutex absent, no MSI transaction running
            return False
        if err == 5:  # ERROR_ACCESS_DENIED -> mutex exists
            return True
    except Exception:
        pass
    rc, out = run_powershell(
        "(Get-Service -Name 'msiserver' -ErrorAction SilentlyContinue).Status",
        timeout=10,
    )
    if rc == 0 and any(
        line.strip().lower() in ("running", "startpending")
        for line in (out or "").splitlines()
    ):
        return True
    return False


def run_winget_install(winget_path, pkg_id, on_line=None, timeout=600):
    """Run winget install with UTF-8 decoding and an enforced hard timeout that kills the process tree.

    Returns (returncode, timed_out, output_lines).
    """
    cmd = [
        winget_path, "install",
        "--id", pkg_id,
        "--exact",
        "--silent",
        "--accept-package-agreements",
        "--accept-source-agreements",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=CREATE_NO_WINDOW,
    )
    lines = []

    def _reader():
        if not proc.stdout:
            return
        try:
            for line in iter(proc.stdout.readline, ""):
                if not line:
                    break
                clean = line.strip()
                if clean:
                    lines.append(clean)
                    if on_line is not None:
                        on_line(clean)
        except (OSError, ValueError):
            pass
        finally:
            try:
                proc.stdout.close()
            except OSError:
                pass

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()
    timed_out = False
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        rc = 124
        _kill_process_tree(proc.pid)
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
    reader_thread.join(timeout=2 if timed_out else 5)
    return rc, timed_out, lines


def fmt_bytes(num):
    num = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024.0 or unit == "TB":
            return f"{int(num)} B" if unit == "B" else f"{num:,.1f} {unit}"
        num /= 1024.0

# --------------------------------------------------------- translations -----

TRANSLATIONS = {
    "en": {
        "subtitle": "Windows Debloater, Privacy & Performance Suite",
        "lang_label": "Language",
        "btn_restore_point": "Create System Restore Point",
        "console_title": "Live Console",
        "btn_clear": "Clear",
        "console_collapse": "Hide",
        "console_expand": "Show",
        "nav_group_system": "SYSTEM",
        "nav_group_network": "NETWORK & APPS",
        "nav_group_maintenance": "MAINTENANCE",
        "nav_group_widgets": "QUICK WIDGETS",
        "badge_admin": "ADMIN",
        "status_ready": "READY",
        "status_busy": "RUNNING...",
        "selected_count": "{n} / {total} selected",
        "btn_widget_junk_short": "Junk",
        "btn_widget_dns_short": "DNS",
        "badge_service": "SERVICE",
        "badge_registry": "REGISTRY",
        "badge_explorer_restart": "RESTARTS EXPLORER",
        "badge_win11_protected": "WIN 11 PROTECTED",
        "perf_sysmain_desc": "Reduces background disk preloading on SSD/NVMe drives.",
        "perf_wsearch_desc": "Stops background file indexing to lower CPU and disk usage.",
        "perf_powerplan_desc": "Activates Windows High Performance scheme for lower latency.",
        "clean_user_temp_desc": "Safe cleanup of %LOCALAPPDATA%\\Temp files older than 24 h.",
        "clean_win_temp_desc": "Safe cleanup of Windows\\Temp files older than 24 h.",
        "clean_dns_desc": "Clears the local Windows DNS resolver cache (ipconfig /flushdns).",
        "clean_shader_desc": "Removes obsolete DirectX, NVIDIA, and AMD shader caches.",

        # Tabs
        "tab_debloat": "Debloat",
        "tab_privacy": "Privacy",
        "tab_perf": "Performance",
        "tab_annoyances": "Annoyances",
        "tab_dns": "DNS Optimizer",
        "tab_apps": "App Installer",
        "tab_startup": "Startup",
        "tab_clean": "Junk Cleaner",

        # Widgets
        "btn_detach_widget": "Detach widget",
        "widget_junk_title": "Junk Cleaner",
        "widget_dns_title": "DNS Optimizer",
        "widget_scan": "Scan",
        "widget_clean": "Clean",
        "widget_retest": "Retest",
        "widget_apply": "Apply Best",
        "widget_reset": "Reset (DHCP)",
        "widget_analyzing": "Scanning...",
        "widget_complete": "Complete",
        "widget_freed": "Freed: {size}",
        "widget_timeout": "Timeout",
        "widget_applied": "Applied {name} on {adapter}",
        "widget_reset_done": "Reset {adapter} to DHCP",
        "widget_busy": "Another task is running...",
        "widget_no_adapter": "No active network adapter.",
        "widget_dns_err": "DNS failed: {err}",

        # Common buttons
        "btn_select_all": "Select all",
        "btn_deselect_all": "Deselect all",
        "btn_confirm": "Confirm",
        "btn_cancel": "Cancel",

        # Confirmations
        "confirm_debloat_title": "Confirm app removal",
        "confirm_debloat_msg": "You are about to remove {n} preinstalled application(s) for the current user.\n\nDo you want to continue?",
        "confirm_clean_title": "Confirm cleanup",
        "confirm_clean_msg": "WinExhale will delete eligible temporary and cache files (temp files older than 24 h).\n\nDo you want to continue?",
        "confirm_explorer_title": "Confirm Explorer restart",
        "confirm_explorer_msg": "Applying or restoring the Start Menu Bing search tweak requires restarting Windows Explorer (explorer.exe), which will briefly close open Explorer windows.\n\nDo you want to continue?",
        "confirm_win_defaults_title": "No backup found — Apply Windows defaults?",
        "confirm_win_defaults_msg": "No saved user backup was found for one or more selected items.\n\nWinExhale can apply standard Windows default values instead, but these are NOT your previous personal settings.\n\nDo you want to apply Windows defaults for items without a backup?",

        # Debloat Tab
        "debloat_desc": "Select the preinstalled applications you want to remove, then click the button. "
                        "UWP apps are removed cleanly for the current user.",
        "btn_apply_debloat": "Remove selected apps",

        # Privacy Tab
        "privacy_desc": "Apply safe, reversible privacy tweaks to reduce telemetry and data collection. "
                        "Original values are backed up before changes so you can restore them.",
        "btn_apply_privacy": "Apply privacy settings",
        "btn_restore_privacy": "Restore defaults",

        # Performance Tab
        "perf_desc": "One-click optimizations: disable unneeded background services and switch to the "
                     "High Performance power plan. 'Restore defaults' reverts these changes.",
        "switch_sysmain": "Disable SysMain (Superfetch)",
        "switch_wsearch": "Disable search indexing",
        "switch_powerplan": "High Performance power plan",
        "btn_apply_perf": "Optimize now",
        "btn_restore_perf": "Restore defaults",

        # Annoyances Tab
        "annoyances_desc": "Disable common Windows irritations, advertisements, and unwanted background suggestions. "
                           "Toggles can be applied or reverted at any time.",
        "btn_apply_annoyances": "Apply selected tweaks",
        "btn_restore_annoyances": "Restore defaults",

        # DNS Tab
        "dns_desc": "Benchmark public DNS resolvers for lowest latency and apply the fastest server to your active network adapter.",
        "dns_adapter_label": "Active Network Adapter:",
        "dns_adapter_detecting": "Detecting active network adapter...",
        "dns_adapter_none": "No active network adapter detected.",
        "btn_benchmark_dns": "Benchmark DNS",
        "btn_apply_dns": "Apply Selected DNS",
        "btn_reset_dns": "Reset to DHCP (Default)",
        "dns_latency_measuring": "Testing...",
        "dns_fastest_badge": "FASTEST",

        # App Installer Tab
        "apps_desc": "Select popular open-source and freeware software to install automatically via Windows Package Manager (winget).",
        "btn_install_apps": "Install Selected Apps",
        "cat_browsers": "🌐 Web Browsers",
        "cat_utilities": "🛠️ Utilities & Tools",
        "cat_media": "🎬 Media & Audio",
        "cat_gaming": "🎮 Gaming & Communication",
        "cat_dev": "💻 Developer Tools",

        # Clean Tab
        "clean_desc": "Clean temporary files, the DNS cache and GPU shader caches. "
                      "Locked files are skipped automatically.",
        "switch_user_temp": "User temporary files",
        "switch_win_temp": "Windows temporary files",
        "switch_dns": "Flush DNS cache",
        "switch_shader": "DirectX / GPU shader caches",
        "btn_clean": "Clean now",
        "label_freed": "Freed: {size}",
        "clean_user_temp": "user temp",
        "clean_win_temp": "Windows temp",
        "clean_shader": "shader caches",

        # Startup Tab
        "startup_desc": "Manage the programs that start automatically with Windows. Disabling an item moves it to a "
                        "safe backup (the Run\\WinExhale_Disabled registry subkey, or the WinExhale backup folder) "
                        "so it can always be re-enabled.",
        "btn_refresh": "Refresh list",
        "startup_status": "{n} item(s), {d} disabled",
        "startup_empty": "No startup items found.",
        "src_folder": "Folder",

        # Logs
        "log_startup_scan": "Scanning startup entries...",
        "log_startup_scan_done": "Found {n} startup item(s).",
        "log_startup_disable": "Disabled: {name} ({source}) — backed up safely.",
        "log_startup_enable": "Enabled: {name} ({source})",
        "log_startup_err": "Failed: {name} — {err}",
        "log_welcome": "Welcome to {app} v{v} — running with administrator privileges. "
                       "It is recommended to create a restore point before making changes.",
        "log_lang_changed": "Language switched. Interface rebuilt.",
        "log_busy": "A task is already running — please wait for it to finish.",
        "log_none_selected": "Nothing is selected.",
        "log_rp_start": "Creating system restore point (can take up to a minute)...",
        "log_rp_ok": "System restore point created.",
        "log_rp_skipped": "Restore point was not created: {reason}",
        "log_rp_err": "Restore point failed: {err}",
        "log_deb_start": "Removing {n} selected app(s)...",
        "log_deb_removed": "Removed: {name}",
        "log_deb_notfound": "Not installed: {name}",
        "log_deb_partial": "Partially removed: {name} ({n} package(s) remain)",
        "log_deb_done": "Debloat complete.",
        "log_priv_start": "Applying {n} privacy setting(s)...",
        "log_priv_restore": "Restoring {n} privacy setting(s) from backup...",
        "log_reg_ok": "Registry: {reg_key} -> {value} = {data}",
        "log_reg_deleted": "Registry restored (removed): {reg_key}\\{value}",
        "log_reg_err": "Registry failed ({reg_key}\\{value}): {err}",
        "log_taskbarda_blocked": "TaskbarDa was refused by Windows 11 protection (access denied). Please disable Taskbar Widgets manually in Settings > Personalization > Taskbar.",
        "log_backup_err": "Backup failed for {target} ({err}) — change aborted for safety.",
        "log_restore_no_backup": "No saved backup for {target} — skipped.",
        "log_restore_invalid": "Invalid backup entry for {target} ({err}) — skipped.",
        "log_svc_ok": "Service configured: {name}",
        "log_svc_err": "Service failed ({name}): {err}",
        "log_priv_done": "Privacy settings applied.",
        "log_priv_restored": "Privacy settings restored.",
        "log_perf_start": "Applying performance optimizations...",
        "log_perf_restore": "Restoring default performance settings...",
        "log_pp_high": "Power plan set to High Performance.",
        "log_pp_balanced": "Power plan set to Balanced.",
        "log_pp_err": "Could not change the power plan.",
        "log_perf_done": "Performance optimizations applied.",
        "log_perf_restored": "Defaults restored.",

        # Annoyances Logs
        "log_annoy_start": "Applying {n} Windows Quality-of-Life tweak(s)...",
        "log_annoy_restore": "Restoring defaults for {n} tweak(s)...",
        "log_annoy_done": "Windows Quality-of-Life tweaks applied.",
        "log_annoy_restored": "Default settings restored.",

        # DNS Logs
        "log_dns_bench_start": "Benchmarking DNS resolvers (3 iterations each)...",
        "log_dns_bench_res": "{name} ({ip}) -> Latency: {ms} ms",
        "log_dns_bench_fail": "{name} ({ip}) -> Timeout / unreachable",
        "log_dns_bench_done": "Benchmark complete. Fastest resolver: {name} ({ms} ms).",
        "log_dns_applying": "Setting DNS for adapter '{adapter}' to {name} ({p}, {s})...",
        "log_dns_applied": "DNS applied successfully. Flushing DNS resolver cache...",
        "log_dns_resetting": "Resetting DNS for adapter '{adapter}' to DHCP...",
        "log_dns_reset": "DNS reset to DHCP (Automatic). Flushing DNS resolver cache...",
        "log_dns_err": "DNS configuration failed: {err}",
        "log_dns_no_adapter": "Error: No active network adapter available.",

        # App Installer Logs
        "log_winget_missing": "Error: winget (Windows Package Manager) was not found in PATH. Please install it from Microsoft Store.",
        "log_apps_start": "Starting automated installation of {n} application(s)...",
        "log_app_start": "Installing {name} ({id})...",
        "log_app_ok": "Successfully installed {name}.",
        "log_app_already": "{name} is already installed (no update available).",
        "log_app_timeout": "Installation timed out for {name} — process tree terminated, but the installation may still be running in the background.",
        "log_apps_msi_abort": "Windows Installer (MSI) service is still running — aborting remaining installations to avoid conflicts.",
        "log_app_warn": "Installation finished with code {rc}: {name}",
        "log_apps_done": "All selected applications processed.",

        # Clean Logs
        "log_clean_start": "Scanning and cleaning selected targets...",
        "log_clean_target": "Cleaning {name}...",
        "log_clean_result": "{path} -> {size} freed ({files} files deleted, {failed} skipped)",
        "log_shader_none": "No shader caches found.",
        "log_dns_ok": "DNS cache flushed.",
        "log_clean_done": "Cleanup finished — total freed: {size}",
        "log_task_error": "Task error: {err}",
        "log_done": "Task finished.",
    },
    "fr": {
        "subtitle": "Suite de déblocage, confidentialité et performance pour Windows",
        "lang_label": "Langue",
        "btn_restore_point": "Créer un point de restauration",
        "console_title": "Journal en direct",
        "btn_clear": "Effacer",
        "console_collapse": "Masquer",
        "console_expand": "Afficher",
        "nav_group_system": "SYSTÈME",
        "nav_group_network": "RÉSEAU & APPS",
        "nav_group_maintenance": "MAINTENANCE",
        "nav_group_widgets": "WIDGETS RAPIDES",
        "badge_admin": "ADMIN",
        "status_ready": "PRÊT",
        "status_busy": "EN COURS...",
        "selected_count": "{n} / {total} sélectionné(s)",
        "btn_widget_junk_short": "Nettoyage",
        "btn_widget_dns_short": "DNS",
        "badge_service": "SERVICE",
        "badge_registry": "REGISTRE",
        "badge_explorer_restart": "REDÉMARRE EXPLORER",
        "badge_win11_protected": "PROTÉGÉ WIN 11",
        "perf_sysmain_desc": "Réduit le préchargement disque en arrière-plan sur SSD/NVMe.",
        "perf_wsearch_desc": "Arrête l'indexation en arrière-plan pour réduire l'usage CPU et disque.",
        "perf_powerplan_desc": "Active le mode Haute performance Windows pour réduire la latence.",
        "clean_user_temp_desc": "Nettoyage sûr de %LOCALAPPDATA%\\Temp (fichiers > 24 h).",
        "clean_win_temp_desc": "Nettoyage sûr de Windows\\Temp (fichiers > 24 h).",
        "clean_dns_desc": "Vide le cache local du résolveur DNS Windows (ipconfig /flushdns).",
        "clean_shader_desc": "Supprime les caches de shaders DirectX, NVIDIA et AMD obsolètes.",

        # Tabs
        "tab_debloat": "Débloat",
        "tab_privacy": "Confidentialité",
        "tab_perf": "Performance",
        "tab_annoyances": "Confort Windows",
        "tab_dns": "Optimiseur DNS",
        "tab_apps": "Installateur d'apps",
        "tab_startup": "Démarrage",
        "tab_clean": "Nettoyage",

        # Widgets
        "btn_detach_widget": "Détacher le widget",
        "widget_junk_title": "Nettoyeur de Fichiers",
        "widget_dns_title": "Optimiseur DNS",
        "widget_scan": "Scanner",
        "widget_clean": "Nettoyer",
        "widget_retest": "Retester",
        "widget_apply": "Appliquer le meilleur",
        "widget_reset": "Réinitialiser (DHCP)",
        "widget_analyzing": "Analyse...",
        "widget_complete": "Terminé",
        "widget_freed": "Libéré : {size}",
        "widget_timeout": "Délai dépassé",
        "widget_applied": "DNS {name} appliqué sur {adapter}",
        "widget_reset_done": "Réseau {adapter} rétabli en DHCP",
        "widget_busy": "Une autre tâche est en cours...",
        "widget_no_adapter": "Aucune carte réseau active.",
        "widget_dns_err": "Échec DNS : {err}",

        # Common buttons
        "btn_select_all": "Tout sélectionner",
        "btn_deselect_all": "Tout désélectionner",
        "btn_confirm": "Confirmer",
        "btn_cancel": "Annuler",

        # Confirmations
        "confirm_debloat_title": "Confirmer la suppression",
        "confirm_debloat_msg": "Vous allez supprimer {n} application(s) préinstallée(s) pour l'utilisateur actuel.\n\nVoulez-vous continuer ?",
        "confirm_clean_title": "Confirmer le nettoyage",
        "confirm_clean_msg": "WinExhale va supprimer les fichiers temporaires (de plus de 24 h) et caches sélectionnés.\n\nVoulez-vous continuer ?",
        "confirm_explorer_title": "Confirmer le redémarrage d'Explorer",
        "confirm_explorer_msg": "Appliquer ou restaurer le réglage de recherche Bing nécessite de redémarrer l'Explorateur Windows (explorer.exe), ce qui fermera brièvement vos fenêtres d'explorateur.\n\nVoulez-vous continuer ?",
        "confirm_win_defaults_title": "Aucune sauvegarde — Appliquer les défauts Windows ?",
        "confirm_win_defaults_msg": "Aucune sauvegarde initiale n'a été trouvée pour un ou plusieurs éléments sélectionnés.\n\nWinExhale peut appliquer les valeurs par défaut standard de Windows à la place, mais ce ne sont PAS vos anciennes valeurs personnelles.\n\nVoulez-vous appliquer les défauts Windows pour les éléments sans sauvegarde ?",

        # Debloat Tab
        "debloat_desc": "Sélectionnez les applications préinstallées à supprimer, puis cliquez sur le bouton. "
                        "Les applications UWP sont retirées proprement pour l'utilisateur actuel.",
        "btn_apply_debloat": "Supprimer les apps sélectionnées",

        # Privacy Tab
        "privacy_desc": "Applique des réglages sûrs et réversibles pour réduire la télémétrie. "
                        "Les valeurs initiales sont sauvegardées avant modification pour pouvoir les restaurer.",
        "btn_apply_privacy": "Appliquer les réglages",
        "btn_restore_privacy": "Rétablir les défauts",

        # Performance Tab
        "perf_desc": "Optimisation en un clic : désactive les services inutiles en arrière-plan et active le plan "
                     "d'alimentation Haute performance. « Rétablir les défauts » annule ces changements.",
        "switch_sysmain": "Désactiver SysMain (Superfetch)",
        "switch_wsearch": "Désactiver l'indexation de la recherche",
        "switch_powerplan": "Plan d'alimentation Haute performance",
        "btn_apply_perf": "Optimiser maintenant",
        "btn_restore_perf": "Rétablir les défauts",

        # Annoyances Tab
        "annoyances_desc": "Désactivez les irritations courantes, publicités et suggestions indésirables de Windows. "
                           "Les réglages peuvent être appliqués ou annulés à tout moment.",
        "btn_apply_annoyances": "Appliquer les réglages",
        "btn_restore_annoyances": "Rétablir les défauts",

        # DNS Tab
        "dns_desc": "Mesurez la latence des serveurs DNS publics et appliquez le plus rapide à votre carte réseau active.",
        "dns_adapter_label": "Carte réseau active :",
        "dns_adapter_detecting": "Détection de la carte réseau active...",
        "dns_adapter_none": "Aucune carte réseau active détectée.",
        "btn_benchmark_dns": "Tester la latence DNS",
        "btn_apply_dns": "Appliquer le DNS sélectionné",
        "btn_reset_dns": "Rétablir DHCP (Par défaut)",
        "dns_latency_measuring": "Mesure...",
        "dns_fastest_badge": "PLUS RAPIDE",

        # App Installer Tab
        "apps_desc": "Sélectionnez les logiciels open-source et gratuits à installer automatiquement via Windows Package Manager (winget).",
        "btn_install_apps": "Installer les apps sélectionnées",
        "cat_browsers": "🌐 Navigateurs Web",
        "cat_utilities": "🛠️ Utilitaires & Outils",
        "cat_media": "🎬 Multimédia & Audio",
        "cat_gaming": "🎮 Jeux & Communication",
        "cat_dev": "💻 Outils Développeur",

        # Clean Tab
        "clean_desc": "Nettoie les fichiers temporaires, le cache DNS et les caches de shaders GPU. "
                      "Les fichiers verrouillés sont ignorés automatiquement.",
        "switch_user_temp": "Fichiers temporaires utilisateur",
        "switch_win_temp": "Fichiers temporaires de Windows",
        "switch_dns": "Vider le cache DNS",
        "switch_shader": "Caches de shaders DirectX / GPU",
        "btn_clean": "Nettoyer maintenant",
        "label_freed": "Libéré : {size}",
        "clean_user_temp": "temp utilisateur",
        "clean_win_temp": "temp Windows",
        "clean_shader": "caches de shaders",

        # Startup Tab
        "startup_desc": "Gérez les programmes lancés automatiquement avec Windows. La désactivation déplace "
                        "l'élément vers une sauvegarde sûre (sous-clé de registre Run\\WinExhale_Disabled ou "
                        "dossier de sauvegarde WinExhale) pour pouvoir le réactiver à tout moment.",
        "btn_refresh": "Actualiser la liste",
        "startup_status": "{n} élément(s), {d} désactivé(s)",
        "startup_empty": "Aucun élément de démarrage trouvé.",
        "src_folder": "Dossier",

        # Logs
        "log_startup_scan": "Analyse des programmes au démarrage...",
        "log_startup_scan_done": "{n} élément(s) de démarrage trouvé(s).",
        "log_startup_disable": "Désactivé : {name} ({source}) — sauvegardé en sécurité.",
        "log_startup_enable": "Activé : {name} ({source})",
        "log_startup_err": "Échec : {name} — {err}",
        "log_welcome": "Bienvenue dans {app} v{v} — exécution avec privilèges administrateur. "
                       "Il est recommandé de créer un point de restauration avant toute modification.",
        "log_lang_changed": "Langue changée. Interface reconstruite.",
        "log_busy": "Une tâche est déjà en cours — veuillez attendre la fin.",
        "log_none_selected": "Aucune sélection.",
        "log_rp_start": "Création du point de restauration (peut prendre une minute)...",
        "log_rp_ok": "Point de restauration créé.",
        "log_rp_skipped": "Point de restauration non créé : {reason}",
        "log_rp_err": "Échec du point de restauration : {err}",
        "log_deb_start": "Suppression de {n} application(s)...",
        "log_deb_removed": "Supprimé : {name}",
        "log_deb_notfound": "Non installé : {name}",
        "log_deb_partial": "Suppression partielle : {name} ({n} paquet(s) restant(s))",
        "log_deb_done": "Déblocage terminé.",
        "log_priv_start": "Application de {n} réglage(s)...",
        "log_priv_restore": "Restauration de {n} réglage(s) de confidentialité depuis la sauvegarde...",
        "log_reg_ok": "Registre : {reg_key} -> {value} = {data}",
        "log_reg_deleted": "Registre restauré (supprimé) : {reg_key}\\{value}",
        "log_reg_err": "Échec registre ({reg_key}\\{value}) : {err}",
        "log_taskbarda_blocked": "La modification de TaskbarDa a été refusée par la protection de Windows 11 (accès refusé). Désactivez les widgets manuellement dans Paramètres > Personnalisation > Barre des tâches.",
        "log_backup_err": "Échec de la sauvegarde pour {target} ({err}) — modification annulée par sécurité.",
        "log_restore_no_backup": "Aucune sauvegarde enregistrée pour {target} — ignoré.",
        "log_restore_invalid": "Entrée de sauvegarde invalide pour {target} ({err}) — ignoré.",
        "log_svc_ok": "Service configuré : {name}",
        "log_svc_err": "Échec service ({name}) : {err}",
        "log_priv_done": "Réglages de confidentialité appliqués.",
        "log_priv_restored": "Réglages de confidentialité restaurés.",
        "log_perf_start": "Application des optimisations...",
        "log_perf_restore": "Rétablissement des réglages par défaut...",
        "log_pp_high": "Plan haute performance activé.",
        "log_pp_balanced": "Plan équilibré rétabli.",
        "log_pp_err": "Impossible de changer de plan d'alimentation.",
        "log_perf_done": "Optimisations appliquées.",
        "log_perf_restored": "Défauts rétablis.",

        # Annoyances Logs
        "log_annoy_start": "Application de {n} réglage(s) de confort Windows...",
        "log_annoy_restore": "Rétablissement des réglages par défaut pour {n} élément(s)...",
        "log_annoy_done": "Réglages de confort Windows appliqués.",
        "log_annoy_restored": "Réglages par défaut rétablis.",

        # DNS Logs
        "log_dns_bench_start": "Test de latence des serveurs DNS (3 passes)...",
        "log_dns_bench_res": "{name} ({ip}) -> Latence : {ms} ms",
        "log_dns_bench_fail": "{name} ({ip}) -> Délai dépassé / inaccessible",
        "log_dns_bench_done": "Test terminé. Résolveur le plus rapide : {name} ({ms} ms).",
        "log_dns_applying": "Configuration du DNS pour '{adapter}' : {name} ({p}, {s})...",
        "log_dns_applied": "DNS configuré avec succès. Vidage du cache DNS...",
        "log_dns_resetting": "Rétablissement du DNS en DHCP pour la carte '{adapter}'...",
        "log_dns_reset": "DNS rétabli en DHCP (Automatique). Vidage du cache DNS...",
        "log_dns_err": "Échec de la configuration DNS : {err}",
        "log_dns_no_adapter": "Erreur : Aucune carte réseau active disponible.",

        # App Installer Logs
        "log_winget_missing": "Erreur : winget (Windows Package Manager) est introuvable. Veuillez l'installer depuis le Microsoft Store.",
        "log_apps_start": "Démarrage de l'installation automatisée de {n} application(s)...",
        "log_app_start": "Installation de {name} ({id})...",
        "log_app_ok": "Installation réussie de {name}.",
        "log_app_already": "{name} est déjà installé (aucune mise à jour disponible).",
        "log_app_timeout": "Délai d'installation dépassé pour {name} — arbre de processus arrêté, mais l'installation peut encore être en cours en arrière-plan.",
        "log_apps_msi_abort": "Le service Windows Installer (MSI) est encore actif — arrêt de la file d'installation pour éviter tout conflit.",
        "log_app_warn": "Installation terminée avec le code {rc} : {name}",
        "log_apps_done": "Toutes les applications sélectionnées ont été traitées.",

        # Clean Logs
        "log_clean_start": "Analyse et nettoyage des cibles sélectionnées...",
        "log_clean_target": "Nettoyage de {name}...",
        "log_clean_result": "{path} -> {size} libérés ({files} fichiers supprimés, {failed} ignorés)",
        "log_shader_none": "Aucun cache de shaders trouvé.",
        "log_dns_ok": "Cache DNS vidé.",
        "log_clean_done": "Nettoyage terminé — total libéré : {size}",
        "log_task_error": "Erreur de tâche : {err}",
        "log_done": "Tâche terminée.",
    },
}

# ------------------------------------------------------------------ data ----

# {"en": display, "fr": display, "pattern": Appx package name pattern}
BLOAT_APPS = [
    {"en": "Cortana",                        "fr": "Cortana",                            "pattern": "Microsoft.549981C3F5F10"},
    {"en": "Bing News",                      "fr": "Actualités Bing",                    "pattern": "Microsoft.BingNews"},
    {"en": "Bing Weather",                   "fr": "Météo Bing",                         "pattern": "Microsoft.BingWeather"},
    {"en": "Feedback Hub",                   "fr": "Hub de commentaires",                "pattern": "Microsoft.WindowsFeedbackHub"},
    {"en": "Get Help",                       "fr": "Obtenir de l'aide",                  "pattern": "Microsoft.GetHelp"},
    {"en": "Tips (Get Started)",             "fr": "Astuces (Prise en main)",            "pattern": "Microsoft.Getstarted"},
    {"en": "Office Hub (Get Office)",        "fr": "Hub Office",                         "pattern": "Microsoft.MicrosoftOfficeHub"},
    {"en": "Xbox Console Companion",         "fr": "Compagnon Xbox",                     "pattern": "Microsoft.XboxApp"},
    {"en": "Xbox Game Bar (Win+G)",          "fr": "Barre de jeu Xbox (Win+G)",          "pattern": "Microsoft.XboxGamingOverlay"},
    {"en": "Xbox Speech-to-Text Overlay",    "fr": "Superposition vocale Xbox",          "pattern": "Microsoft.XboxSpeechToTextOverlay"},
    {"en": "Solitaire Collection",           "fr": "Solitaire Microsoft",                "pattern": "Microsoft.MicrosoftSolitaireCollection"},
    {"en": "3D Viewer",                      "fr": "Visionneuse 3D",                     "pattern": "Microsoft.Microsoft3DViewer"},
    {"en": "Print 3D",                       "fr": "Print 3D",                           "pattern": "Microsoft.Print3D"},
    {"en": "Candy Crush Saga",               "fr": "Candy Crush Saga",                   "pattern": "king.com.CandyCrushSaga"},
    {"en": "Candy Crush Soda Saga",          "fr": "Candy Crush Soda Saga",              "pattern": "king.com.CandyCrushSodaSaga"},
    {"en": "Bubble Witch 3 Saga",            "fr": "Bubble Witch 3 Saga",                "pattern": "king.com.BubbleWitch3Saga"},
    {"en": "Skype",                          "fr": "Skype",                              "pattern": "Microsoft.SkypeApp"},
    {"en": "Spotify",                        "fr": "Spotify",                            "pattern": "SpotifyAB.SpotifyMusic"},
    {"en": "Microsoft Teams (personal)",     "fr": "Microsoft Teams (personnel)",        "pattern": "MSTeams"},
    {"en": "Clipchamp",                      "fr": "Clipchamp",                          "pattern": "Clipchamp.Clipchamp"},
    {"en": "Your Phone",                     "fr": "Votre téléphone (Your Phone)",       "pattern": "Microsoft.YourPhone"},
]

PRIVACY_ITEMS = [
    {
        "key": "diagtrack",
        "title": {"en": "Disable the Diagnostics Tracking service (DiagTrack)",
                  "fr": "Désactiver le service de suivi de diagnostic (DiagTrack)"},
        "desc": {"en": "Stops the Connected User Experiences and Telemetry service.",
                 "fr": "Arrête le service « Expériences des utilisateurs connectés et télémétrie »."},
        "service": "DiagTrack",
    },
    {
        "key": "dmwappush",
        "title": {"en": "Disable the WAP Push service (dmwappushservice)",
                  "fr": "Désactiver le service WAP Push (dmwappushservice)"},
        "desc": {"en": "Legacy device-management channel, unused on most PCs.",
                 "fr": "Canal de gestion hérité, inutilisé sur la plupart des PC."},
        "service": "dmwappushservice",
    },
    {
        "key": "adid",
        "title": {"en": "Disable the Advertising ID",
                  "fr": "Désactiver l'identifiant publicitaire"},
        "desc": {"en": "Prevents apps from using a unique ID for personalized ads.",
                 "fr": "Empêche les apps d'utiliser un identifiant unique pour les publicités personnalisées."},
        "regs": [
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", "REG_DWORD", "0"),
            (r"HKLM\SOFTWARE\Policies\Microsoft\Windows\AdvertisingInfo", "DisabledByPolicy", "REG_DWORD", "1"),
        ],
    },
    {
        "key": "wer",
        "title": {"en": "Disable Windows Error Reporting",
                  "fr": "Désactiver le rapport d'erreurs Windows"},
        "desc": {"en": "Stops crash reports from being sent to Microsoft.",
                 "fr": "Empêche l'envoi des rapports de plantage à Microsoft."},
        "regs": [
            (r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting", "Disabled", "REG_DWORD", "1"),
            (r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting", "DontShowUI", "REG_DWORD", "1"),
        ],
    },
    {
        "key": "cortana",
        "title": {"en": "Disable Cortana and cloud search",
                  "fr": "Désactiver Cortana et la recherche cloud"},
        "desc": {"en": "Disables Cortana policies and background cloud synchronization.",
                 "fr": "Désactive les stratégies Cortana et la synchronisation cloud en arrière-plan."},
        "regs": [
            (r"HKLM\SOFTWARE\Policies\Microsoft\Windows\Windows Search", "AllowCortana", "REG_DWORD", "0"),
            (r"HKLM\SOFTWARE\Policies\Microsoft\Windows\Windows Search", "AllowCloudSearch", "REG_DWORD", "0"),
            (r"HKCU\SOFTWARE\Microsoft\Personalization\Settings", "AcceptedPrivacyPolicy", "REG_DWORD", "0"),
        ],
    },
    {
        "key": "telemetry",
        "title": {"en": "Set diagnostic data to the minimum level",
                  "fr": "Données de diagnostic au niveau minimal"},
        "desc": {"en": "Sets AllowTelemetry to Basic (required data only).",
                 "fr": "Définit AllowTelemetry sur Basique (données requises uniquement)."},
        "regs": [
            (r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry", "REG_DWORD", "1"),
            (r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\DataCollection", "AllowTelemetry", "REG_DWORD", "1"),
        ],
    },
]

# -------------------------------------------------- Windows Annoyances Tweaks -

ANNOYANCE_ITEMS = [
    {
        "key": "sticky_keys",
        "title": {"en": "Disable Sticky Keys prompt (Shift 5 times)",
                  "fr": "Désactiver le raccourci des touches rémanentes (Maj 5x)"},
        "desc": {"en": "Prevents popup prompts when pressing Shift 5 times in games.",
                 "fr": "Empêche l'apparition de la boîte de dialogue lors de frappes répétées sur Maj."},
        "tweak_regs": [
            (r"HKCU\Control Panel\Accessibility\StickyKeys", "Flags", "REG_SZ", "506"),
        ],
        "default_regs": [
            (r"HKCU\Control Panel\Accessibility\StickyKeys", "Flags", "REG_SZ", "510"),
        ],
    },
    {
        "key": "bing_search",
        "title": {"en": "Disable Bing web search in Start Menu",
                  "fr": "Désactiver la recherche web Bing dans le menu Démarrer"},
        "desc": {"en": "Restricts search to local files and apps without querying Bing servers.",
                 "fr": "Limite la recherche aux fichiers locaux sans interroger les serveurs Bing."},
        "tweak_regs": [
            (r"HKCU\Software\Policies\Microsoft\Windows\Explorer", "DisableSearchBoxSuggestions", "REG_DWORD", "1"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Search", "BingSearchEnabled", "REG_DWORD", "0"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Search", "CortanaConsent", "REG_DWORD", "0"),
        ],
        "default_regs": [
            (r"HKCU\Software\Policies\Microsoft\Windows\Explorer", "DisableSearchBoxSuggestions", "REG_DWORD", "0"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Search", "BingSearchEnabled", "REG_DWORD", "1"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Search", "CortanaConsent", "REG_DWORD", "1"),
        ],
    },
    {
        "key": "lock_screen_ads",
        "title": {"en": "Disable Lock Screen ads, tips & suggestions",
                  "fr": "Désactiver les pubs et astuces sur l'écran de verrouillage"},
        "desc": {"en": "Removes promotional content, trivia, and marketing suggestions on the lock screen.",
                 "fr": "Supprime les suggestions promotionnelles et astuces sur l'écran de verrouillage."},
        "tweak_regs": [
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-338387Enabled", "REG_DWORD", "0"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "RotatingLockScreenOverlayEnabled", "REG_DWORD", "0"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-310093Enabled", "REG_DWORD", "0"),
        ],
        "default_regs": [
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-338387Enabled", "REG_DWORD", "1"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "RotatingLockScreenOverlayEnabled", "REG_DWORD", "1"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-310093Enabled", "REG_DWORD", "1"),
        ],
    },
    {
        "key": "taskbar_widgets",
        "title": {"en": "Disable Taskbar Widgets / News & Interests",
                  "fr": "Désactiver les widgets et actualités de la barre des tâches"},
        "desc": {"en": "Hides the widgets feed button and news ticker from the Windows taskbar.",
                 "fr": "Masque le bouton des widgets et les actualités de la barre des tâches."},
        "tweak_regs": [
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "TaskbarDa", "REG_DWORD", "0"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Feeds", "ShellFeedsTaskbarViewMode", "REG_DWORD", "2"),
        ],
        "default_regs": [
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "TaskbarDa", "REG_DWORD", "1"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Feeds", "ShellFeedsTaskbarViewMode", "REG_DWORD", "0"),
        ],
    },
    {
        "key": "show_hidden_ext",
        "title": {"en": "Show hidden files & file extensions by default",
                  "fr": "Afficher les fichiers cachés et extensions de fichiers"},
        "desc": {"en": "Always display file extensions (.exe, .txt) and hidden system folders in Explorer.",
                 "fr": "Affiche toujours les extensions de fichiers et éléments masqués dans l'Explorateur."},
        "tweak_regs": [
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "HideFileExt", "REG_DWORD", "0"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "Hidden", "REG_DWORD", "1"),
        ],
        "default_regs": [
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "HideFileExt", "REG_DWORD", "1"),
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "Hidden", "REG_DWORD", "2"),
        ],
    },
]

# ------------------------------------------------------------- DNS Servers ---

DNS_SERVERS = [
    {
        "key": "cloudflare",
        "name": "Cloudflare",
        "primary": "1.1.1.1",
        "secondary": "1.0.0.1",
        "desc": {"en": "Fastest public resolver & privacy focused (1.1.1.1 / 1.0.0.1)",
                 "fr": "Résolveur ultra-rapide et respectueux de la vie privée (1.1.1.1 / 1.0.0.1)"}
    },
    {
        "key": "google",
        "name": "Google Public DNS",
        "primary": "8.8.8.8",
        "secondary": "8.8.4.4",
        "desc": {"en": "Reliable global infrastructure & speed (8.8.8.8 / 8.8.4.4)",
                 "fr": "Infrastructure mondiale ultra-fiable et rapide (8.8.8.8 / 8.8.4.4)"}
    },
    {
        "key": "quad9",
        "name": "Quad9 (Security)",
        "primary": "9.9.9.9",
        "secondary": "149.112.112.112",
        "desc": {"en": "Blocks malicious domains, phishing & malware (9.9.9.9 / 149.112.112.112)",
                 "fr": "Bloque les domaines malveillants, phishing et malwares (9.9.9.9 / 149.112.112.112)"}
    },
    {
        "key": "adguard",
        "name": "AdGuard (Ad-blocking)",
        "primary": "94.140.14.14",
        "secondary": "94.140.15.15",
        "desc": {"en": "Blocks ads, trackers, and malicious domains (94.140.14.14 / 94.140.15.15)",
                 "fr": "Bloque publicités, traceurs et domaines malveillants (94.140.14.14 / 94.140.15.15)"}
    },
]

# ----------------------------------------------------- App Packages (Winget) -

APP_PACKAGES = [
    {
        "category": "cat_browsers",
        "apps": [
            {"name": "Brave Browser", "id": "Brave.Brave", "desc": "Fast & private browser with adblock"},
            {"name": "Mozilla Firefox", "id": "Mozilla.Firefox", "desc": "Fast, customizable open-source browser"},
            {"name": "Google Chrome", "id": "Google.Chrome", "desc": "Google's popular web browser"},
        ]
    },
    {
        "category": "cat_utilities",
        "apps": [
            {"name": "7-Zip", "id": "7zip.7zip", "desc": "High-compression file archiver"},
            {"name": "Notepad++", "id": "Notepad++.Notepad++", "desc": "Lightweight code & text editor"},
            {"name": "Microsoft PowerToys", "id": "Microsoft.PowerToys", "desc": "System utilities for power users"},
        ]
    },
    {
        "category": "cat_media",
        "apps": [
            {"name": "VLC Media Player", "id": "VideoLAN.VLC", "desc": "Universal multimedia player"},
            {"name": "OBS Studio", "id": "OBSProject.OBSStudio", "desc": "Live streaming & video recording"},
            {"name": "Spotify", "id": "Spotify.Spotify", "desc": "Digital music streaming service"},
        ]
    },
    {
        "category": "cat_gaming",
        "apps": [
            {"name": "Steam", "id": "Valve.Steam", "desc": "Digital gaming distribution platform"},
            {"name": "Discord", "id": "Discord.Discord", "desc": "Voice, video, and text communication"},
            {"name": "Epic Games Launcher", "id": "EpicGames.EpicGamesLauncher", "desc": "Gaming store & Unreal hub"},
        ]
    },
    {
        "category": "cat_dev",
        "apps": [
            {"name": "Visual Studio Code", "id": "Microsoft.VisualStudioCode", "desc": "Code editing redefined"},
            {"name": "Git", "id": "Git.Git", "desc": "Distributed version control system"},
            {"name": "Python 3.12", "id": "Python.Python.3.12", "desc": "Python programming language runtime"},
        ]
    },
]

# ----------------------------------------- system backup & reversibility ----

_ADMIN_OWNER_SID = "S-1-5-32-544"  # BUILTIN\Administrators
_TRUSTED_ADMIN_SIDS = frozenset({
    "S-1-5-18",      # NT AUTHORITY\SYSTEM
    "S-1-5-32-544",  # BUILTIN\Administrators
})

# Any write, modify, delete, or ACL/owner-change permission bit on a file/directory ACE
_WRITE_ACCESS_MASK = (
    0x10000000  # GENERIC_ALL
    | 0x40000000  # GENERIC_WRITE
    | 0x00010000  # DELETE
    | 0x00040000  # WRITE_DAC
    | 0x00080000  # WRITE_OWNER
    | 0x00000002  # FILE_WRITE_DATA / FILE_ADD_FILE
    | 0x00000004  # FILE_APPEND_DATA / FILE_ADD_SUBDIRECTORY
    | 0x00000010  # FILE_WRITE_EA
    | 0x00000040  # FILE_DELETE_CHILD
    | 0x00000100  # FILE_WRITE_ATTRIBUTES
)

_ALLOWED_SERVICE_STARTUPS = frozenset({"Automatic", "Manual", "Disabled", "AutomaticDelayedStart"})
_ALLOWED_SERVICE_STATUSES = frozenset({"Running", "Stopped"})

_WINREG_TYPE_TO_NAME = {
    winreg.REG_SZ: "REG_SZ",
    winreg.REG_EXPAND_SZ: "REG_EXPAND_SZ",
    winreg.REG_DWORD: "REG_DWORD",
    winreg.REG_QWORD: "REG_QWORD",
    winreg.REG_BINARY: "REG_BINARY",
    winreg.REG_MULTI_SZ: "REG_MULTI_SZ",
}


def _parse_typed_reg_data(reg_type, raw_data):
    if reg_type == "REG_DWORD":
        return int(raw_data)
    return str(raw_data)


def _is_policy_reg_key(full_key):
    return "\\policies\\" in f"\\{full_key.lower()}\\"


def _build_known_registry_specs():
    """Build strict allowlist of (norm_key, norm_val) -> (canonical_key, canonical_val, allowed_types)."""
    specs = {}
    applied = {}
    all_tuples = []
    for item in PRIVACY_ITEMS:
        for t in item.get("regs", ()):
            all_tuples.append(t)
            applied[(t[0].lower(), t[1].lower())] = (t[2], _parse_typed_reg_data(t[2], t[3]))
    for item in ANNOYANCE_ITEMS:
        for t in item.get("tweak_regs", ()):
            all_tuples.append(t)
            applied[(t[0].lower(), t[1].lower())] = (t[2], _parse_typed_reg_data(t[2], t[3]))
        all_tuples.extend(item.get("default_regs", ()))
    for full_key, val_name, reg_type, _data in all_tuples:
        norm = (full_key.lower(), val_name.lower())
        if norm not in specs:
            specs[norm] = (full_key, val_name, {reg_type})
        else:
            specs[norm][2].add(reg_type)
    return specs, applied


KNOWN_REGISTRY_SPECS, _APPLIED_REGISTRY_TARGETS = _build_known_registry_specs()
KNOWN_SERVICES = frozenset(
    [item["service"] for item in PRIVACY_ITEMS if item.get("service")]
    + ["SysMain", "WSearch"]
)
_KNOWN_SERVICES_BY_LOWER = {svc.lower(): svc for svc in KNOWN_SERVICES}


def _build_windows_default_registry():
    """Explicit Windows 10/11 default registry states (used only after explicit user confirmation when no backup exists).

    - Any Policies key (\\Policies\\) is deleted (absent on a clean Windows installation).
    - Annoyance non-policy keys use ANNOYANCE_ITEMS[*]['default_regs'].
    - Privacy non-policy keys use documented Windows defaults:
      * AdvertisingInfo\\Enabled = 1 (DWORD)
      * Windows Error Reporting\\Disabled = 0 (DWORD)
      * Windows Error Reporting\\DontShowUI = 0 (DWORD)
      (Personalization\\Settings\\AcceptedPrivacyPolicy is intentionally omitted:
      without a user backup, it is left untouched.)
    """
    defaults = {}
    # 1. Privacy non-policy explicit defaults
    privacy_non_policy = {
        (r"HKCU\Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled"): (
            {"exists": True, "type": "REG_DWORD", "data": 1}
        ),
        (r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting", "Disabled"): (
            {"exists": True, "type": "REG_DWORD", "data": 0}
        ),
        (r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting", "DontShowUI"): (
            {"exists": True, "type": "REG_DWORD", "data": 0}
        ),
    }
    for (k, v), state in privacy_non_policy.items():
        defaults[(k.lower(), v.lower())] = state

    # 2. Annoyances default_regs (with Policies keys mapped to delete)
    for item in ANNOYANCE_ITEMS:
        for full_key, val_name, reg_type, raw_data in item.get("default_regs", ()):
            norm = (full_key.lower(), val_name.lower())
            if _is_policy_reg_key(full_key):
                defaults[norm] = {"exists": False}
            else:
                defaults[norm] = {
                    "exists": True,
                    "type": reg_type,
                    "data": _parse_typed_reg_data(reg_type, raw_data),
                }

    # 3. All remaining Policies keys in PRIVACY_ITEMS / ANNOYANCE_ITEMS -> delete value
    for norm, (canonical_key, _canonical_val, _allowed) in KNOWN_REGISTRY_SPECS.items():
        if norm not in defaults and _is_policy_reg_key(canonical_key):
            defaults[norm] = {"exists": False}

    return defaults


WINDOWS_DEFAULT_REGISTRY = _build_windows_default_registry()

# Explicit Windows 10/11 default service states (to be verified on a fresh Windows VM):
# - DiagTrack: Automatic, Running
# - dmwappushservice: Manual (Trigger Start since Win10 1511 / Win11), Stopped
# - SysMain: Automatic, Running
# - WSearch: AutomaticDelayedStart, Running
WINDOWS_DEFAULT_SERVICES = {
    "DiagTrack": {"exists": True, "startup_type": "Automatic", "status": "Running"},
    "dmwappushservice": {"exists": True, "startup_type": "Manual", "status": "Stopped"},
    "SysMain": {"exists": True, "startup_type": "Automatic", "status": "Running"},
    "WSearch": {"exists": True, "startup_type": "AutomaticDelayedStart", "status": "Running"},
}


class _ACL_SIZE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("AceCount", ctypes.c_uint32),
        ("AclBytesInUse", ctypes.c_uint32),
        ("AclBytesFree", ctypes.c_uint32),
    ]


class _ACE_HEADER(ctypes.Structure):
    _fields_ = [
        ("AceType", ctypes.c_ubyte),
        ("AceFlags", ctypes.c_ubyte),
        ("AceSize", ctypes.c_uint16),
    ]


class _ACCESS_ALLOWED_ACE(ctypes.Structure):
    _fields_ = [
        ("Header", _ACE_HEADER),
        ("Mask", ctypes.c_uint32),
        ("SidStart", ctypes.c_uint32),
    ]


def _sid_ptr_to_string(advapi32, kernel32, sid_ptr):
    str_ptr = ctypes.c_void_p()
    if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(str_ptr)) or not str_ptr.value:
        raise OSError("ConvertSidToStringSidW failed")
    try:
        return ctypes.wstring_at(str_ptr.value)
    finally:
        kernel32.LocalFree(str_ptr)


def get_current_user_sid():
    """Return the current process user's Windows SID string (e.g. 'S-1-5-21-...')."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetTokenInformation.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)
    ]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]

    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise OSError(f"OpenProcessToken failed: {ctypes.get_last_error()}")
    try:
        needed = ctypes.c_uint32(0)
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
        if needed.value == 0:
            raise OSError(f"GetTokenInformation size query failed: {ctypes.get_last_error()}")
        buf = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, 1, buf, needed.value, ctypes.byref(needed)):
            raise OSError(f"GetTokenInformation failed: {ctypes.get_last_error()}")
        sid_ptr = ctypes.c_void_p.from_buffer(buf).value
        return _sid_ptr_to_string(advapi32, kernel32, sid_ptr)
    finally:
        kernel32.CloseHandle(token)


def get_path_security_info(path):
    """Return (owner_sid, write_sids_set, has_null_dacl) for an NTFS path."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetNamedSecurityInfoW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = ctypes.c_uint32
    advapi32.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    advapi32.GetAce.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]

    owner_sid_ptr = ctypes.c_void_p()
    dacl_ptr = ctypes.c_void_p()
    sd_ptr = ctypes.c_void_p()
    # SE_FILE_OBJECT = 1, OWNER_SECURITY_INFORMATION (1) | DACL_SECURITY_INFORMATION (4)
    res = advapi32.GetNamedSecurityInfoW(
        path, 1, 0x1 | 0x4,
        ctypes.byref(owner_sid_ptr), None, ctypes.byref(dacl_ptr), None, ctypes.byref(sd_ptr),
    )
    if res != 0:
        raise PermissionError(f"GetNamedSecurityInfoW failed ({res}) for {path}")
    try:
        owner_sid = _sid_ptr_to_string(advapi32, kernel32, owner_sid_ptr)
        if not dacl_ptr.value:
            return owner_sid, set(), True
        acl_info = _ACL_SIZE_INFORMATION()
        if not advapi32.GetAclInformation(dacl_ptr, ctypes.byref(acl_info), ctypes.sizeof(acl_info), 2):
            raise PermissionError(f"GetAclInformation failed for {path}")
        write_sids = set()
        for i in range(acl_info.AceCount):
            ace_ptr = ctypes.c_void_p()
            if not advapi32.GetAce(dacl_ptr, i, ctypes.byref(ace_ptr)):
                raise PermissionError(f"GetAce failed for {path}")
            hdr = _ACE_HEADER.from_address(ace_ptr.value)
            if hdr.AceType == 0:  # ACCESS_ALLOWED_ACE_TYPE
                ace = _ACCESS_ALLOWED_ACE.from_address(ace_ptr.value)
                if ace.Mask & _WRITE_ACCESS_MASK:
                    ace_sid_ptr = ace_ptr.value + _ACCESS_ALLOWED_ACE.SidStart.offset
                    write_sids.add(_sid_ptr_to_string(advapi32, kernel32, ace_sid_ptr))
        return owner_sid, write_sids, False
    finally:
        if sd_ptr.value:
            kernel32.LocalFree(sd_ptr)


def verify_secure_backup_path(path):
    """Refuse reparse points, non-Administrators owner, NULL DACLs, or non-admin write ACEs."""
    if _is_path_reparse_point(path):
        raise PermissionError(f"Refusing backup path: reparse point detected ({path})")
    owner_sid, write_sids, has_null_dacl = get_path_security_info(path)
    if has_null_dacl:
        raise PermissionError(f"Refusing backup path with NULL DACL ({path})")
    if owner_sid != _ADMIN_OWNER_SID:
        raise PermissionError(
            f"Refusing backup path not owned by Administrators ({_ADMIN_OWNER_SID}): owner={owner_sid} ({path})"
        )
    untrusted_writers = write_sids - _TRUSTED_ADMIN_SIDS
    if untrusted_writers:
        raise PermissionError(
            f"Refusing backup path writable by non-admin SID(s) {sorted(untrusted_writers)} ({path})"
        )


def ensure_secure_backup_dir():
    """Return (backup_dir, backup_file) inside <ProgramData>\\WinExhale after strict security verification."""
    program_data = get_known_program_data()
    if not program_data:
        raise PermissionError("SHGetKnownFolderPath(ProgramData) returned no path")
    if _is_path_reparse_point(program_data):
        raise PermissionError(f"ProgramData is a reparse point: {program_data}")

    backup_dir = os.path.join(program_data, APP_NAME)
    backup_file = os.path.join(backup_dir, "backup.json")

    if not os.path.lexists(backup_dir):
        os.mkdir(backup_dir)
        try:
            rc, out = run_simple([
                system_exe("icacls.exe"),
                backup_dir,
                "/inheritance:r",
                "/grant:r", "*S-1-5-18:(OI)(CI)F",
                "/grant:r", "*S-1-5-32-544:(OI)(CI)F",
                "/grant:r", "*S-1-5-32-545:(OI)(CI)RX",
            ], timeout=30)
            if rc != 0:
                raise PermissionError(f"Failed to harden ACL on {backup_dir}: {(out or '').strip()}")
            verify_secure_backup_path(backup_dir)
        except Exception:
            try:
                if not _is_path_reparse_point(backup_dir):
                    os.rmdir(backup_dir)  # only removes the empty directory we just created
            except OSError:
                pass
            raise
    else:
        if _is_path_reparse_point(backup_dir):
            raise PermissionError(f"Backup directory is a reparse point: {backup_dir}")
        st = os.lstat(backup_dir)
        if not stat.S_ISDIR(st.st_mode):
            raise PermissionError(f"Backup path is not a directory: {backup_dir}")
        verify_secure_backup_path(backup_dir)

    if os.path.lexists(backup_file):
        if _is_path_reparse_point(backup_file):
            raise PermissionError(f"Backup file is a reparse point: {backup_file}")
        st = os.lstat(backup_file)
        if not stat.S_ISREG(st.st_mode):
            raise PermissionError(f"Backup file is not a regular file: {backup_file}")
        verify_secure_backup_path(backup_file)

    return backup_dir, backup_file


def load_system_backup_readonly():
    """Load backup.json without creating ProgramData\\WinExhale if absent; still verifies existing paths."""
    program_data = get_known_program_data()
    if not program_data:
        raise PermissionError("SHGetKnownFolderPath(ProgramData) returned no path")
    if _is_path_reparse_point(program_data):
        raise PermissionError(f"ProgramData is a reparse point: {program_data}")
    backup_dir = os.path.join(program_data, APP_NAME)
    backup_file = os.path.join(backup_dir, "backup.json")
    empty = {"version": 1, "registry": {}, "hkcu": {}, "services": {}, "power_plan": {}}
    if not os.path.lexists(backup_dir):
        return empty
    if _is_path_reparse_point(backup_dir):
        raise PermissionError(f"Backup directory is a reparse point: {backup_dir}")
    st = os.lstat(backup_dir)
    if not stat.S_ISDIR(st.st_mode):
        raise PermissionError(f"Backup path is not a directory: {backup_dir}")
    verify_secure_backup_path(backup_dir)
    if not os.path.lexists(backup_file):
        return empty
    if _is_path_reparse_point(backup_file):
        raise PermissionError(f"Backup file is a reparse point: {backup_file}")
    st_f = os.lstat(backup_file)
    if not stat.S_ISREG(st_f.st_mode):
        raise PermissionError(f"Backup file is not a regular file: {backup_file}")
    verify_secure_backup_path(backup_file)
    with open(backup_file, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("backup.json root must be a JSON object")
    data.setdefault("version", 1)
    data.setdefault("registry", {})
    data.setdefault("hkcu", {})
    data.setdefault("services", {})
    data.setdefault("power_plan", {})
    return data


def atomic_write_json(path, data):
    """Write JSON atomically to path using an exclusive temp file + fsync + os.replace."""
    parent = os.path.dirname(os.path.abspath(path))
    if _is_path_reparse_point(parent) or (os.path.lexists(path) and _is_path_reparse_point(path)):
        raise PermissionError(f"Refusing atomic write through reparse point: {path}")
    payload = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
    tmp_path = os.path.join(parent, f".backup.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_system_backup():
    """Load %ProgramData%\\WinExhale\\backup.json after verifying directory/file security."""
    _backup_dir, backup_file = ensure_secure_backup_dir()
    if not os.path.lexists(backup_file):
        return {"version": 1, "registry": {}, "hkcu": {}, "services": {}, "power_plan": {}}
    with open(backup_file, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("backup.json root must be a JSON object")
    data.setdefault("version", 1)
    data.setdefault("registry", {})
    data.setdefault("hkcu", {})
    data.setdefault("services", {})
    data.setdefault("power_plan", {})
    return data


def save_system_backup(data):
    """Atomically save backup.json after verifying directory/file security."""
    _backup_dir, backup_file = ensure_secure_backup_dir()
    atomic_write_json(backup_file, data)


def _parse_reg_key(full_key):
    """Split 'HKCU\\...' or 'HKLM\\...' into (winreg_root, hive_name, subkey)."""
    if not isinstance(full_key, str) or "\\" not in full_key:
        raise ValueError(f"Invalid registry key: {full_key!r}")
    hive, subkey = full_key.split("\\", 1)
    hive_upper = hive.upper()
    if hive_upper == "HKCU":
        return winreg.HKEY_CURRENT_USER, "HKCU", subkey
    if hive_upper == "HKLM":
        return winreg.HKEY_LOCAL_MACHINE, "HKLM", subkey
    raise ValueError(f"Unsupported registry hive: {hive!r}")


def read_registry_state(full_key, value_name):
    """Read initial state of a registry value: {'exists': False} or {'exists': True, 'type': ..., 'data': ...}."""
    root, _hive, subkey = _parse_reg_key(full_key)
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as key:
            data, vtype = winreg.QueryValueEx(key, value_name)
    except FileNotFoundError:
        return {"exists": False}
    type_name = _WINREG_TYPE_TO_NAME.get(vtype)
    if not type_name:
        raise ValueError(f"Unsupported registry value type {vtype} for {full_key}\\{value_name}")
    if type_name == "REG_BINARY" and isinstance(data, bytes):
        data = data.hex()
    return {"exists": True, "type": type_name, "data": data}


def validate_registry_restore_entry(full_key, value_name, entry):
    """Strictly validate a backup.json registry entry against KNOWN_REGISTRY_SPECS and expected types."""
    norm = (str(full_key).lower(), str(value_name).lower())
    spec = KNOWN_REGISTRY_SPECS.get(norm)
    if spec is None:
        raise ValueError(f"Unknown registry target not in application allowlist: {full_key}\\{value_name}")
    canonical_key, canonical_val, allowed_types = spec
    if not isinstance(entry, dict) or not isinstance(entry.get("exists"), bool):
        raise ValueError(f"Malformed backup entry for {canonical_key}\\{canonical_val}")
    if not entry["exists"]:
        return canonical_key, canonical_val, False, None, None
    rtype = entry.get("type")
    if not isinstance(rtype, str) or rtype not in allowed_types:
        raise ValueError(f"Disallowed registry type {rtype!r} for {canonical_key}\\{canonical_val}")
    data = entry.get("data")
    if rtype == "REG_DWORD":
        if not isinstance(data, int) or isinstance(data, bool) or not (0 <= data <= 0xFFFFFFFF):
            raise ValueError(f"Invalid REG_DWORD data {data!r} for {canonical_key}\\{canonical_val}")
    elif rtype in ("REG_SZ", "REG_EXPAND_SZ"):
        if not isinstance(data, str) or "\x00" in data or len(data) > 1024:
            raise ValueError(f"Invalid {rtype} data for {canonical_key}\\{canonical_val}")
    else:
        raise ValueError(f"Unsupported restore type {rtype!r}")
    return canonical_key, canonical_val, True, rtype, data


def validate_service_restore_entry(service_name, entry):
    """Strictly validate a backup.json service entry against KNOWN_SERVICES and allowed enums."""
    canonical_name = _KNOWN_SERVICES_BY_LOWER.get(str(service_name).lower())
    if canonical_name is None:
        raise ValueError(f"Unknown service not in application allowlist: {service_name!r}")
    if not isinstance(entry, dict) or entry.get("exists") is False:
        raise ValueError(f"Service entry missing or absent for {canonical_name}")
    startup_type = entry.get("startup_type")
    status = entry.get("status")
    if startup_type not in _ALLOWED_SERVICE_STARTUPS:
        raise ValueError(f"Invalid service startup_type {startup_type!r} for {canonical_name}")
    if status not in _ALLOWED_SERVICE_STATUSES:
        raise ValueError(f"Invalid service status {status!r} for {canonical_name}")
    return canonical_name, startup_type, status


def backup_registry_initial(full_key, value_name, target_type=None, target_data=None):
    """Save initial state of a known registry value to backup.json.

    Never overwrites an existing original backup, and never records a value
    that is already in WinExhale's applied state as the 'original' state.
    """
    norm = (full_key.lower(), value_name.lower())
    spec = KNOWN_REGISTRY_SPECS.get(norm)
    if spec is None:
        raise ValueError(f"Unknown registry target: {full_key}\\{value_name}")
    canonical_key, canonical_val, _allowed = spec
    _root, hive, _subkey = _parse_reg_key(canonical_key)

    backup = load_system_backup()
    if hive == "HKCU":
        sid = get_current_user_sid()
        hkcu_map = backup.setdefault("hkcu", {})
        user_map = hkcu_map.setdefault(sid, {})
        key_map = user_map.setdefault(canonical_key, {})
    else:
        reg_map = backup.setdefault("registry", {})
        key_map = reg_map.setdefault(canonical_key, {})

    if canonical_val in key_map:
        return False  # Never overwrite original backup

    current_state = read_registry_state(canonical_key, canonical_val)
    applied_spec = _APPLIED_REGISTRY_TARGETS.get(norm)
    if target_type is not None and target_data is not None:
        applied_type = target_type
        applied_val = _parse_typed_reg_data(target_type, target_data)
    elif applied_spec is not None:
        applied_type, applied_val = applied_spec
    else:
        applied_type, applied_val = None, None

    if (
        applied_type is not None
        and current_state.get("exists") is True
        and current_state.get("type") == applied_type
        and current_state.get("data") == applied_val
    ):
        return False  # Already in WinExhale's applied state; do not record as original

    key_map[canonical_val] = current_state
    save_system_backup(backup)
    return True


def read_service_state(service_name):
    """Query initial StartupType and Running/Stopped status of a known service."""
    canonical_name = _KNOWN_SERVICES_BY_LOWER.get(service_name.lower())
    if canonical_name is None:
        raise ValueError(f"Unknown service: {service_name!r}")
    qname = ps_quote(canonical_name)
    script = (
        f"$target = {qname}\n"
        "$svc = Get-Service -Name $target -ErrorAction SilentlyContinue\n"
        "if (-not $svc) { Write-Output 'SVC_MISSING'; exit 0 }\n"
        "$cim = Get-CimInstance -ClassName Win32_Service -ErrorAction SilentlyContinue | "
        "Where-Object { $_.Name -ieq $target } | Select-Object -First 1\n"
        "$mode = if ($cim) { [string]$cim.StartMode } else { [string]$svc.StartType }\n"
        "$delayed = if ($cim -and $cim.DelayedAutoStart) { '1' } else { '0' }\n"
        "$state = if ($svc.Status -eq 'Running') { 'Running' } else { 'Stopped' }\n"
        "Write-Output ('SVC_STATE:' + $mode + ':' + $delayed + ':' + $state)\n"
    )
    rc, out = run_powershell(script, timeout=30)
    if rc != 0:
        raise RuntimeError(f"Failed to query service {canonical_name}: {(out or '').strip()}")
    for line in (l.strip() for l in (out or "").splitlines()):
        if line == "SVC_MISSING":
            return {"exists": False}
        if line.startswith("SVC_STATE:"):
            parts = line.split(":")
            if len(parts) != 4:
                break
            mode_raw, delayed_flag, state = parts[1], parts[2], parts[3]
            mode_low = mode_raw.lower()
            if mode_low in ("auto", "automatic"):
                startup = "AutomaticDelayedStart" if delayed_flag == "1" else "Automatic"
            elif mode_low == "manual":
                startup = "Manual"
            elif mode_low == "disabled":
                startup = "Disabled"
            else:
                raise ValueError(f"Unexpected StartMode {mode_raw!r} for {canonical_name}")
            if state not in _ALLOWED_SERVICE_STATUSES:
                state = "Stopped"
            return {"exists": True, "startup_type": startup, "status": state}
    raise RuntimeError(f"Could not parse service state for {canonical_name}: {(out or '').strip()}")


def backup_service_initial(service_name):
    """Save initial startup type and status of a known service.

    Never overwrites an existing original backup, and never records a service
    already in WinExhale's applied state (Disabled + Stopped) as 'original'.
    """
    canonical_name = _KNOWN_SERVICES_BY_LOWER.get(service_name.lower())
    if canonical_name is None:
        raise ValueError(f"Unknown service: {service_name!r}")
    backup = load_system_backup()
    services_map = backup.setdefault("services", {})
    if canonical_name in services_map:
        return False  # Never overwrite original backup
    current_state = read_service_state(canonical_name)
    if (
        current_state.get("exists") is True
        and current_state.get("startup_type") == "Disabled"
        and current_state.get("status") == "Stopped"
    ):
        return False  # Already in WinExhale's applied state; do not record as original
    services_map[canonical_name] = current_state
    save_system_backup(backup)
    return True


def get_active_power_plan_guid():
    """Return the active Windows power plan GUID via powercfg /getactivescheme."""
    rc, out = run_simple([system_exe("powercfg.exe"), "/getactivescheme"], timeout=15)
    if rc != 0:
        return None
    m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", out or "")
    return m.group(1).lower() if m else None


def backup_power_plan_initial():
    """Save initial active power plan GUID to backup.json (never overwriting original or saving HIGH_PERF)."""
    backup = load_system_backup()
    pp_map = backup.setdefault("power_plan", {})
    if pp_map.get("active_guid"):
        return False
    guid = get_active_power_plan_guid()
    if not guid:
        raise RuntimeError("Could not read active power plan GUID")
    if guid.lower() == HIGH_PERF_GUID.lower():
        return False  # Already in WinExhale's applied state
    pp_map["active_guid"] = guid
    save_system_backup(backup)
    return True


def apply_registry_value(full_key, value_name, reg_type, data):
    """Write a registry value via reg.exe and return (ok, err_text)."""
    rc, out = run_simple([
        system_exe("reg.exe"), "add", full_key,
        "/v", value_name, "/t", reg_type, "/d", str(data), "/f",
    ])
    if rc == 0:
        return True, ""
    return False, (out or f"exit code {rc}").strip()


def delete_registry_value(full_key, value_name):
    """Delete a registry value if present via reg.exe and return (ok, err_text)."""
    state = read_registry_state(full_key, value_name)
    if not state.get("exists"):
        return True, ""
    rc, out = run_simple([system_exe("reg.exe"), "delete", full_key, "/v", value_name, "/f"])
    if rc == 0:
        return True, ""
    return False, (out or f"exit code {rc}").strip()


def is_taskbarda_protected_failure(value_name, ok):
    """Return True when writing/restoring TaskbarDa failed (blocked by Windows 11 protection)."""
    return (not ok) and str(value_name).lower() == "taskbarda"


def count_missing_backups(reg_targets=(), service_targets=(), check_power=False):
    """Return (missing_count, total_count) of targets absent from backup.json without creating dirs."""
    backup = load_system_backup_readonly()
    sid = None
    missing = 0
    total = 0
    for full_key, val_name in reg_targets:
        spec = KNOWN_REGISTRY_SPECS.get((full_key.lower(), val_name.lower()))
        if spec is None:
            continue
        total += 1
        canonical_key, canonical_val, _allowed = spec
        _root, hive, _subkey = _parse_reg_key(canonical_key)
        if hive == "HKCU":
            if sid is None:
                sid = get_current_user_sid()
            entry = (backup.get("hkcu") or {}).get(sid, {}).get(canonical_key, {}).get(canonical_val)
        else:
            entry = (backup.get("registry") or {}).get(canonical_key, {}).get(canonical_val)
        if entry is None:
            missing += 1
    for svc_name in service_targets:
        cname = _KNOWN_SERVICES_BY_LOWER.get(svc_name.lower())
        if cname is None:
            continue
        total += 1
        entry = (backup.get("services") or {}).get(cname)
        if entry is None or (isinstance(entry, dict) and entry.get("exists") is False):
            missing += 1
    if check_power:
        total += 1
        if not (backup.get("power_plan") or {}).get("active_guid"):
            missing += 1
    return missing, total


def restore_registry_from_backup(full_key, value_name, use_windows_defaults=False):
    """Restore a known registry value strictly from backup.json (or explicit Windows defaults if confirmed).

    Returns (action, detail) where action is 'restored', 'deleted', 'no_backup', 'invalid', or 'error'.
    """
    norm = (full_key.lower(), value_name.lower())
    spec = KNOWN_REGISTRY_SPECS.get(norm)
    if spec is None:
        return "invalid", f"Unknown registry target: {full_key}\\{value_name}"
    canonical_key, canonical_val, _allowed = spec
    _root, hive, _subkey = _parse_reg_key(canonical_key)

    backup = load_system_backup_readonly()
    if hive == "HKCU":
        sid = get_current_user_sid()
        entry = (backup.get("hkcu") or {}).get(sid, {}).get(canonical_key, {}).get(canonical_val)
    else:
        entry = (backup.get("registry") or {}).get(canonical_key, {}).get(canonical_val)

    if entry is None:
        if not use_windows_defaults:
            return "no_backup", ""
        entry = WINDOWS_DEFAULT_REGISTRY.get(norm)
        if entry is None:
            return "no_backup", ""

    try:
        ckey, cval, exists, rtype, data = validate_registry_restore_entry(canonical_key, canonical_val, entry)
    except ValueError as exc:
        return "invalid", str(exc)

    if not exists:
        ok, err = delete_registry_value(ckey, cval)
        return ("deleted", "") if ok else ("error", err)

    ok, err = apply_registry_value(ckey, cval, rtype, data)
    return ("restored", str(data)) if ok else ("error", err)


def ps_restore_service(name, startup_type, status):
    """Build PowerShell script to restore a known service's startup type and running/stopped status."""
    qname = ps_quote(name)
    qok = ps_quote(f"SVC_OK:{name}")
    qerr_prefix = ps_quote(f"SVC_ERR:{name}:")
    if startup_type == "AutomaticDelayedStart":
        sc_exe = ps_quote(system_exe("sc.exe"))
        config_line = (
            f"& {sc_exe} config {qname} start= delayed-auto | Out-Null\n"
            "if ($LASTEXITCODE -ne 0) { throw ('sc.exe config failed with code ' + $LASTEXITCODE) }\n"
        )
    else:
        config_line = f"Set-Service -Name {qname} -StartupType {startup_type} -ErrorAction Stop\n"
    state_line = (
        f"try {{ Start-Service -Name {qname} -ErrorAction SilentlyContinue }} catch {{}}\n"
        if status == "Running"
        else f"try {{ Stop-Service -Name {qname} -Force -ErrorAction SilentlyContinue }} catch {{}}\n"
    )
    return (
        "try {\n"
        f"    {config_line}"
        f"    {state_line}"
        f"    Write-Output {qok}\n"
        "} catch {\n"
        f"    Write-Output ({qerr_prefix} + $_.Exception.Message)\n"
        "}\n"
    )


def restore_service_from_backup(service_name, use_windows_defaults=False):
    """Restore a known service strictly from backup.json (or explicit Windows defaults if confirmed).

    Returns (action, detail) where action is 'restored', 'no_backup', 'invalid', or 'error'.
    """
    canonical_name = _KNOWN_SERVICES_BY_LOWER.get(service_name.lower())
    if canonical_name is None:
        return "invalid", f"Unknown service: {service_name!r}"

    backup = load_system_backup_readonly()
    entry = (backup.get("services") or {}).get(canonical_name)
    if entry is None or (isinstance(entry, dict) and entry.get("exists") is False):
        if not use_windows_defaults:
            return "no_backup", ""
        entry = WINDOWS_DEFAULT_SERVICES.get(canonical_name)
        if entry is None:
            return "no_backup", ""

    try:
        cname, startup_type, status = validate_service_restore_entry(canonical_name, entry)
    except ValueError as exc:
        return "invalid", str(exc)

    _rc, out = run_powershell(ps_restore_service(cname, startup_type, status), timeout=60)
    if any(line.strip().startswith(f"SVC_OK:{cname}") for line in (out or "").splitlines()):
        return "restored", out
    return "error", out


# ------------------------------------------------------- script builders ----

def ps_remove_appx(pattern):
    quoted = ps_quote(f"*{pattern}*")
    return (
        "$ErrorActionPreference = 'Continue'\n"
        f"$pkgs = Get-AppxPackage -Name {quoted} -ErrorAction SilentlyContinue\n"
        "if (-not $pkgs) { Write-Output 'RESULT_NOT_FOUND'; exit 0 }\n"
        "$pkgs | Remove-AppxPackage -ErrorAction Continue\n"
        f"$remaining = @(Get-AppxPackage -Name {quoted} -ErrorAction SilentlyContinue).Count\n"
        "if ($remaining -eq 0) { Write-Output 'RESULT_REMOVED' }\n"
        "else { Write-Output ('RESULT_PARTIAL:' + $remaining) }\n"
    )


def ps_service(name, disable=True):
    startup = "Disabled" if disable else "Automatic"
    qname = ps_quote(name)
    qok = ps_quote(f"SVC_OK:{name}")
    qerr_prefix = ps_quote(f"SVC_ERR:{name}:")
    stop_line = f"try {{ Stop-Service -Name {qname} -Force -ErrorAction SilentlyContinue }} catch {{}}\n"
    start_line = f"try {{ Start-Service -Name {qname} -ErrorAction SilentlyContinue }} catch {{}}\n"
    return (
        (stop_line if disable else "")
        + f"try {{ Set-Service -Name {qname} -StartupType {startup} -ErrorAction Stop; "
        f"Write-Output {qok} }}\n"
        f"catch {{ Write-Output ({qerr_prefix} + $_.Exception.Message) }}\n"
        + ("" if disable else start_line)
    )


def ps_set_dns(adapter, primary, secondary):
    return (
        f"Set-DnsClientServerAddress -InterfaceAlias {ps_quote(adapter)} "
        f"-ServerAddresses @({ps_quote(primary)}, {ps_quote(secondary)}) -ErrorAction Stop"
    )


def ps_reset_dns(adapter):
    return f"Set-DnsClientServerAddress -InterfaceAlias {ps_quote(adapter)} -ResetServerAddresses -ErrorAction Stop"


def ps_restore_point():
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "try {\n"
        "    Enable-ComputerRestore -Drive ($env:SystemDrive + '\\') -ErrorAction SilentlyContinue\n"
        "    $before = @(Get-ComputerRestorePoint -ErrorAction SilentlyContinue | Select-Object -ExpandProperty SequenceNumber)\n"
        "    $maxBefore = if ($before.Count -gt 0) { ($before | Measure-Object -Maximum).Maximum } else { 0 }\n"
        "    $warn = $null\n"
        "    Checkpoint-Computer -Description 'WinExhale restore point' -RestorePointType 'MODIFY_SETTINGS' -WarningVariable warn -WarningAction SilentlyContinue\n"
        "    $after = @(Get-ComputerRestorePoint -ErrorAction SilentlyContinue | Select-Object -ExpandProperty SequenceNumber)\n"
        "    $maxAfter = if ($after.Count -gt 0) { ($after | Measure-Object -Maximum).Maximum } else { 0 }\n"
        "    if ($maxAfter -gt $maxBefore) {\n"
        "        Write-Output ('RP_OK:' + $maxAfter)\n"
        "    } else {\n"
        "        $msg = if ($warn) { ($warn -join ' ') } else { 'No new restore point created (24-hour frequency limit or System Restore disabled).' }\n"
        "        Write-Output ('RP_SKIPPED:' + $msg)\n"
        "    }\n"
        "} catch { Write-Output ('RP_ERR:' + $_.Exception.Message) }\n"
    )


def parse_restore_point_output(rc, out):
    """Parse ps_restore_point() output into (status, detail, raw_lines).

    status is one of 'ok', 'skipped', 'error'.
    """
    status = None
    detail = ""
    raw_lines = []
    for line in (l.strip() for l in (out or "").splitlines()):
        if not line:
            continue
        if line.startswith("RP_OK"):
            status = "ok"
            detail = line.split(":", 1)[1] if ":" in line else ""
        elif line.startswith("RP_SKIPPED:"):
            status = "skipped"
            detail = line.split(":", 1)[1].strip()
        elif line.startswith("RP_ERR:"):
            status = "error"
            detail = line.split(":", 1)[1].strip()
        else:
            raw_lines.append(line)
    if status is None:
        status = "error"
        detail = (out or f"exit code {rc}").strip()
    return status, detail, raw_lines

# ------------------------------------------------------------- cleaning -----

_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
TEMP_MIN_AGE_SECONDS = 24 * 3600


def _is_reparse_or_link(st):
    """Return True if lstat metadata denotes a symlink, junction, or reparse point."""
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR)


def _temp_dir_norms():
    norms = set()
    candidates = [
        get_user_temp_dir(),
        tempfile.gettempdir(),
        os.environ.get("TEMP"),
        os.environ.get("TMP"),
        os.environ.get("TMPDIR"),
    ]
    for raw in candidates:
        if raw:
            try:
                norms.add(os.path.normcase(os.path.abspath(raw)))
                norms.add(os.path.normcase(os.path.realpath(raw)))
            except OSError:
                pass
    return norms


def get_user_temp_dir():
    """Return <KnownLocalAppData>\\Temp via SHGetKnownFolderPath, or None if unavailable."""
    local_appdata = get_known_local_appdata()
    if not local_appdata:
        return None
    return os.path.join(local_appdata, "Temp")


def get_junk_temp_targets(include_user=True, include_win=True):
    """Return trusted temporary directories for scan/clean (never TEMP/TMP/TMPDIR env vars)."""
    targets = []
    if include_user:
        user_temp = get_user_temp_dir()
        if user_temp and os.path.isdir(user_temp):
            targets.append(user_temp)
    if include_win:
        try:
            win_temp = os.path.join(get_windows_dir(), "Temp")
        except OSError:
            win_temp = None
        if win_temp and os.path.isdir(win_temp):
            targets.append(win_temp)
    return targets


def _is_excluded_clean_dir(path, temp_norms=None, is_temp_root=False):
    """Return True for sys._MEIPASS and _MEI* directories inside %TEMP%."""
    try:
        norm_abs = os.path.normcase(os.path.abspath(path))
    except OSError:
        return True
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        try:
            if norm_abs == os.path.normcase(os.path.abspath(meipass)):
                return True
            if os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.realpath(meipass)):
                return True
        except OSError:
            pass
    name = os.path.basename(norm_abs)
    if name.startswith("_mei"):
        if is_temp_root:
            return True
        if temp_norms is None:
            temp_norms = _temp_dir_norms()
        parent_abs = os.path.normcase(os.path.dirname(norm_abs))
        if parent_abs in temp_norms:
            return True
        try:
            parent_real = os.path.normcase(os.path.realpath(os.path.dirname(path)))
            if parent_real in temp_norms:
                return True
        except OSError:
            pass
    return False


def scan_directory(path, min_age_seconds=0, is_temp=False):
    """Sum size of eligible files without crossing junctions, symlinks, or reparse points."""
    try:
        root_st = os.lstat(path)
    except OSError:
        return 0
    if _is_reparse_or_link(root_st) or not stat.S_ISDIR(root_st.st_mode):
        return 0
    temp_norms = _temp_dir_norms()
    if _is_excluded_clean_dir(path, temp_norms=temp_norms, is_temp_root=False):
        return 0

    cutoff = (time.time() - min_age_seconds) if min_age_seconds > 0 else None
    total = 0
    stack = [(path, is_temp)]
    while stack:
        cur_dir, cur_is_temp_root = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            try:
                st = os.lstat(entry.path)
            except OSError:
                continue
            if _is_reparse_or_link(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                if _is_excluded_clean_dir(entry.path, temp_norms=temp_norms, is_temp_root=cur_is_temp_root):
                    continue
                stack.append((entry.path, False))
            elif stat.S_ISREG(st.st_mode):
                if cutoff is not None and st.st_mtime > cutoff:
                    continue
                total += st.st_size
    return total


def clean_directory(path, min_age_seconds=0, is_temp=False):
    """Safely delete eligible files inside a directory without crossing reparse points.

    Returns (freed_bytes, removed, failed).
    """
    freed = removed = failed = 0
    try:
        root_st = os.lstat(path)
    except OSError:
        return freed, removed, failed
    if _is_reparse_or_link(root_st) or not stat.S_ISDIR(root_st.st_mode):
        return freed, removed, failed
    temp_norms = _temp_dir_norms()
    if _is_excluded_clean_dir(path, temp_norms=temp_norms, is_temp_root=False):
        return freed, removed, failed

    cutoff = (time.time() - min_age_seconds) if min_age_seconds > 0 else None
    stack = [(path, is_temp)]
    dirs_to_prune = []
    while stack:
        cur_dir, cur_is_temp_root = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            try:
                st = os.lstat(entry.path)
            except OSError:
                failed += 1
                continue
            if _is_reparse_or_link(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                if _is_excluded_clean_dir(entry.path, temp_norms=temp_norms, is_temp_root=cur_is_temp_root):
                    continue
                dirs_to_prune.append((entry.path, st.st_mtime))
                stack.append((entry.path, False))
            elif stat.S_ISREG(st.st_mode):
                if cutoff is not None and st.st_mtime > cutoff:
                    continue
                try:
                    os.remove(entry.path)
                    freed += st.st_size
                    removed += 1
                except OSError:
                    failed += 1

    for dpath, dmtime in reversed(dirs_to_prune):
        if cutoff is not None and dmtime > cutoff:
            continue
        try:
            st = os.lstat(dpath)
            if _is_reparse_or_link(st):
                continue
            os.rmdir(dpath)
        except OSError:
            pass
    return freed, removed, failed


def shader_cache_dirs():
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return []
    candidates = [
        os.path.join(local, "D3DSCache"),
        os.path.join(local, "NVIDIA", "DXCache"),
        os.path.join(local, "NVIDIA", "GLCache"),
        os.path.join(local, "AMD", "DxCache"),
        os.path.join(local, "Intel", "ShaderCache"),
    ]
    return [c for c in candidates if os.path.isdir(c)]

# ---------------------------------------------------- startup logic ---------

def _is_safe_startup_filename(name):
    """Return True iff name is a plain filename with no path separators, drive, or traversal."""
    if not isinstance(name, str) or not name:
        return False
    if name in (".", "..") or "\x00" in name:
        return False
    if "/" in name or "\\" in name or ":" in name:
        return False
    if os.path.basename(name) != name:
        return False
    if os.path.splitdrive(name)[0]:
        return False
    return True


def _validate_direct_child(parent_dir, candidate_path):
    """Ensure candidate_path is a direct child of parent_dir with no traversal."""
    if not parent_dir or not isinstance(candidate_path, str) or not candidate_path:
        return None
    if "\x00" in candidate_path:
        return None
    parts = candidate_path.replace("/", "\\").split("\\")
    if ".." in parts:
        return None
    parent_abs = os.path.abspath(parent_dir)
    cand_abs = os.path.abspath(candidate_path)
    try:
        if os.path.commonpath([parent_abs, cand_abs]) != parent_abs:
            return None
    except ValueError:
        return None
    if os.path.normcase(os.path.dirname(cand_abs)) != os.path.normcase(parent_abs):
        return None
    if not _is_safe_startup_filename(os.path.basename(cand_abs)):
        return None
    return cand_abs


def _is_path_reparse_point(path):
    """Return True if path exists and is a symlink, junction, or reparse point."""
    if not path:
        return False
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return _is_reparse_or_link(st)


def _assert_safe_startup_dirs():
    """Refuse operation if STARTUP_FOLDER, BACKUP_DIR, or %APPDATA%\\WinExhale is a reparse point."""
    dirs_to_check = [
        ("STARTUP_FOLDER", STARTUP_FOLDER),
        ("BACKUP_DIR", BACKUP_DIR),
        ("APPDATA_DIR", APPDATA_DIR),
    ]
    for path_var in (BACKUP_DIR, BACKUP_INDEX_PATH):
        if path_var:
            parent = os.path.dirname(os.path.abspath(path_var))
            dirs_to_check.append(("APPDATA_PARENT", parent))
    seen = set()
    for label, dpath in dirs_to_check:
        if not dpath:
            continue
        norm = os.path.normcase(os.path.abspath(dpath))
        if norm in seen:
            continue
        seen.add(norm)
        if _is_path_reparse_point(dpath):
            raise ValueError(f"Refusing to operate on reparse point ({label}): {dpath}")
    if BACKUP_INDEX_PATH and _is_path_reparse_point(BACKUP_INDEX_PATH):
        raise ValueError(f"Refusing to operate on reparse point (BACKUP_INDEX_PATH): {BACKUP_INDEX_PATH}")


def _move_no_overwrite(src, dst):
    """Move src to dst without ever overwriting an existing destination file."""
    if os.path.lexists(dst):
        raise FileExistsError(dst)
    try:
        os.rename(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        with open(src, "rb") as rf, open(dst, "xb") as wf:
            shutil.copyfileobj(rf, wf)
        try:
            shutil.copystat(src, dst)
        except OSError:
            pass
        os.remove(src)


def load_backup_index():
    try:
        with open(BACKUP_INDEX_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_backup_index(entries):
    try:
        with open(BACKUP_INDEX_PATH, "w", encoding="utf-8") as fh:
            json.dump(entries, fh, indent=2)
    except OSError:
        pass


def scan_startup_items():
    """Collect autorun entries from HKCU/HKLM Run keys and startup folder."""
    _assert_safe_startup_dirs()
    items = []
    hives = (
        ("HKCU", winreg.HKEY_CURRENT_USER, RUN_KEY_HKCU),
        ("HKLM", winreg.HKEY_LOCAL_MACHINE, RUN_KEY_HKLM),
    )
    for label, root, subkey in hives:
        for path, disabled in ((subkey, False),
                               (subkey + "\\" + DISABLED_SUBKEY, True)):
            try:
                key = winreg.OpenKey(root, path)
            except OSError:
                continue
            with key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    try:
                        name, data, vtype = winreg.EnumValue(key, i)
                    except OSError:
                        continue
                    if isinstance(data, str):
                        items.append({"source": label, "name": name,
                                      "command": data, "vtype": vtype,
                                      "disabled": disabled})
    if os.path.isdir(STARTUP_FOLDER):
        for fname in sorted(os.listdir(STARTUP_FOLDER)):
            fpath = os.path.join(STARTUP_FOLDER, fname)
            if os.path.isfile(fpath) and fname.lower().endswith(FOLDER_EXTS):
                items.append({"source": "Folder", "name": fname,
                               "command": fpath, "vtype": None,
                               "disabled": False})
    for entry in load_backup_index():
        if not isinstance(entry, dict):
            continue
        fname = entry.get("file", "")
        if not _is_safe_startup_filename(fname):
            continue
        backup_path = _validate_direct_child(BACKUP_DIR, os.path.join(BACKUP_DIR, fname))
        if not backup_path or not os.path.isfile(backup_path):
            continue
        raw_from = entry.get("from")
        if raw_from:
            valid_from = _validate_direct_child(STARTUP_FOLDER, raw_from)
            if not valid_from:
                continue
            display_cmd = valid_from
        else:
            display_cmd = os.path.join(STARTUP_FOLDER, fname)
        items.append({"source": "Folder", "name": fname,
                      "command": display_cmd,
                      "vtype": None, "disabled": True})
    return items


def startup_toggle_registry(item, disable):
    root = (winreg.HKEY_CURRENT_USER if item["source"] == "HKCU"
            else winreg.HKEY_LOCAL_MACHINE)
    subkey = RUN_KEY_HKCU if item["source"] == "HKCU" else RUN_KEY_HKLM
    src_path = subkey + "\\" + DISABLED_SUBKEY if item["disabled"] else subkey
    dst_path = subkey if item["disabled"] else subkey + "\\" + DISABLED_SUBKEY
    with winreg.OpenKey(root, src_path, 0, winreg.KEY_READ) as src:
        data, vtype = winreg.QueryValueEx(src, item["name"])
    with winreg.CreateKeyEx(root, dst_path, 0, winreg.KEY_SET_VALUE) as dst:
        winreg.SetValueEx(dst, item["name"], 0, vtype, data)
    with winreg.OpenKey(root, src_path, 0, winreg.KEY_SET_VALUE) as src:
        winreg.DeleteValue(src, item["name"])


def startup_toggle_folder(item, disable):
    _assert_safe_startup_dirs()
    os.makedirs(BACKUP_DIR, exist_ok=True)
    _assert_safe_startup_dirs()
    index = load_backup_index()
    name = item.get("name", "")
    if not _is_safe_startup_filename(name):
        raise ValueError(f"Invalid startup item name: {name!r}")
    if disable:
        src = _validate_direct_child(STARTUP_FOLDER, os.path.join(STARTUP_FOLDER, name))
        if not src:
            raise ValueError(f"Invalid startup source path: {name!r}")
        src_st = os.lstat(src)
        if _is_reparse_or_link(src_st) or not stat.S_ISREG(src_st.st_mode):
            raise ValueError(f"Refusing to disable non-regular startup file: {name!r}")
        dst = _validate_direct_child(BACKUP_DIR, os.path.join(BACKUP_DIR, name))
        if not dst:
            raise ValueError(f"Invalid backup destination path: {name!r}")
        counter = 1
        while os.path.lexists(dst):
            stem, ext = os.path.splitext(name)
            dst = os.path.join(BACKUP_DIR, f"{stem}_{counter}{ext}")
            counter += 1
        _move_no_overwrite(src, dst)
        index.append({"file": os.path.basename(dst), "from": src})
    else:
        entry = next((e for e in index if isinstance(e, dict) and e.get("file") == name), None)
        if entry is None:
            raise FileNotFoundError(name)
        backup_name = entry.get("file", "")
        if not _is_safe_startup_filename(backup_name):
            raise ValueError(f"Invalid backup filename in index: {backup_name!r}")
        src = _validate_direct_child(BACKUP_DIR, os.path.join(BACKUP_DIR, backup_name))
        if not src:
            raise ValueError(f"Invalid backup source path: {backup_name!r}")
        src_st = os.lstat(src)
        if _is_reparse_or_link(src_st) or not stat.S_ISREG(src_st.st_mode):
            raise ValueError(f"Refusing to restore non-regular backup file: {backup_name!r}")
        raw_dst = entry.get("from") or os.path.join(STARTUP_FOLDER, backup_name)
        dst = _validate_direct_child(STARTUP_FOLDER, raw_dst)
        if not dst:
            raise ValueError(f"Refusing to restore outside startup folder: {raw_dst!r}")
        os.makedirs(STARTUP_FOLDER, exist_ok=True)
        _assert_safe_startup_dirs()
        _move_no_overwrite(src, dst)
        index.remove(entry)
    save_backup_index(index)

# --------------------------------------------------------- DNS Benchmark ----

_PING_AVG_RE = re.compile(r"(?:Average|Moyenne)\s*=\s*(<\s*)?(\d+)\s*ms", re.IGNORECASE)


def parse_ping_latency_ms(output):
    """Parse average latency (ms) from EN/FR Windows ping output (12ms, 12 ms, <1ms)."""
    if not output:
        return None
    m = _PING_AVG_RE.search(output)
    if not m:
        return None
    is_lt, num = m.group(1), int(m.group(2))
    if is_lt and num <= 1:
        return 0.5
    return float(num)


def measure_dns_latency(ip, port=53, timeout=1.5, iterations=3):
    """Measure average socket or ping latency to a DNS server across iterations."""
    latencies = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect((ip, port))
            sock.close()
            t1 = time.perf_counter()
            latencies.append((t1 - t0) * 1000.0)
        except Exception:
            try:
                if sock:
                    sock.close()
            except Exception:
                pass
        time.sleep(0.04)

    if not latencies:
        # Fallback to ICMP ping
        _rc, out = run_simple([system_exe("ping.exe"), "-n", "2", "-w", "1000", ip], timeout=5)
        return parse_ping_latency_ms(out)
    return sum(latencies) / len(latencies)


def get_active_network_adapter():
    """Detect active network adapter via default route (RouteMetric + InterfaceMetric)."""
    script = (
        "$up = @{}\n"
        "Get-NetAdapter | Where-Object { $_.Status -eq 'Up' } | ForEach-Object { $up[$_.ifIndex] = $_.Name }\n"
        "$best = $null\n"
        "foreach ($pair in @(@('0.0.0.0/0', 'IPv4'), @('::/0', 'IPv6'))) {\n"
        "    $ifMetrics = @{}\n"
        "    Get-NetIPInterface -AddressFamily $pair[1] -ErrorAction SilentlyContinue | "
        "ForEach-Object { $ifMetrics[$_.InterfaceIndex] = [int]$_.InterfaceMetric }\n"
        "    $best = Get-NetRoute -DestinationPrefix $pair[0] -ErrorAction SilentlyContinue | "
        "Where-Object { $up.ContainsKey($_.InterfaceIndex) } | "
        "Sort-Object { [int]$_.RouteMetric + $(if ($ifMetrics.ContainsKey($_.InterfaceIndex)) { $ifMetrics[$_.InterfaceIndex] } else { 0 }) } | "
        "Select-Object -First 1\n"
        "    if ($best) { break }\n"
        "}\n"
        "if ($best) { Write-Output $up[$best.InterfaceIndex] }\n"
    )
    rc, out = run_powershell(script, timeout=15)
    lines = [line.strip() for line in (out or "").splitlines() if line.strip()]
    return lines[0] if rc == 0 and lines else None


def apply_dns_for_adapter(adapter, primary, secondary):
    """Apply static DNS servers using Set-DnsClientServerAddress and flush DNS cache."""
    if not adapter:
        return False, "No active network adapter"
    ps_cmd = ps_set_dns(adapter, primary, secondary)
    rc, out = run_powershell(ps_cmd, timeout=30)
    if rc == 0:
        run_simple([system_exe("ipconfig.exe"), "/flushdns"], timeout=10)
        return True, ""
    return False, (out or f"exit code {rc}").strip()


def reset_dns_for_adapter(adapter):
    """Reset adapter DNS to DHCP using Set-DnsClientServerAddress and flush DNS cache."""
    if not adapter:
        return False, "No active network adapter"
    ps_cmd = ps_reset_dns(adapter)
    rc, out = run_powershell(ps_cmd, timeout=30)
    if rc == 0:
        run_simple([system_exe("ipconfig.exe"), "/flushdns"], timeout=10)
        return True, ""
    return False, (out or f"exit code {rc}").strip()


def get_startup_dpi_scale():
    """Query the Windows system DPI once at startup and return a clean scale factor (1.0, 1.25, 1.5...)."""
    if os.name != "nt":
        return 1.0
    dpi = 96
    try:
        fn = ctypes.windll.user32.GetDpiForSystem
        fn.argtypes = []
        fn.restype = ctypes.c_uint
        val = int(fn())
        if val > 0:
            dpi = val
    except Exception:
        try:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            hdc = user32.GetDC(0)
            if hdc:
                try:
                    val = int(gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSX
                    if val > 0:
                        dpi = val
                finally:
                    user32.ReleaseDC(0, hdc)
        except Exception:
            dpi = 96
    scale = round(dpi / 96.0, 2)
    return max(1.0, min(3.0, scale))


def configure_startup_dpi_scaling(scale=None):
    """Declare DPI awareness once, disable CTk's DPI polling loop, and apply a single startup scale."""
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    if scale is None:
        scale = get_startup_dpi_scale()

    try:
        ctk.deactivate_automatic_dpi_awareness()
    except Exception:
        pass

    try:
        from customtkinter.windows.widgets.scaling.scaling_tracker import ScalingTracker
        # Stop ScalingTracker's 100 ms check_dpi_scaling polling loop before any window is created
        ScalingTracker.update_loop_running = True
        ScalingTracker.check_dpi_scaling = classmethod(lambda cls: None)
        ScalingTracker.update_scaling_callbacks_for_window = staticmethod(lambda *a, **k: None)
    except Exception:
        pass

    try:
        ctk.set_widget_scaling(scale)
        ctk.set_window_scaling(scale)
    except Exception:
        pass
    return scale


def compute_window_geometry(screen_w, screen_h, scale=1.0,
                            default_w=960, default_h=650,
                            min_w=820, min_h=560):
    """Compute logical (win_w, win_h, min_w, min_h) that always fits inside the screen at any DPI."""
    scale = max(1.0, float(scale or 1.0))
    avail_w = max(640, int((screen_w - 40) / scale))
    avail_h = max(480, int((screen_h - 80) / scale))
    w = min(default_w, avail_w)
    h = min(default_h, avail_h)
    mw = min(min_w, w)
    mh = min(min_h, h)
    return w, h, mw, mh


def set_dark_titlebar(window):
    """Enable native Windows immersive dark mode on standard window title bar via DWM API."""
    if os.name != "nt":
        return
    window.update_idletasks()
    try:
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        if not hwnd:
            hwnd = window.winfo_id()
        # DWMWA_USE_IMMERSIVE_DARK_MODE (20 on Windows 11, 19 on Windows 10) expects BOOL TRUE (1)
        value = ctypes.c_int(1)
        for attr in (20, 19):
            res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd,
                attr,
                ctypes.byref(value),
                ctypes.sizeof(value)
            )
            if res == 0:
                break
    except Exception:
        pass


class _WIN32_RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _get_toplevel_hwnd(window):
    """Return the native Win32 top-level HWND for a Tk/CTk window."""
    if os.name != "nt":
        return 0
    try:
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        return hwnd or window.winfo_id()
    except Exception:
        return 0


def apply_neon_window_chrome(window):
    """Apply Windows 11 native obsidian titlebar & subtle neon cyan border via DWM (no-op on Win10)."""
    if os.name != "nt":
        return
    try:
        hwnd = _get_toplevel_hwnd(window)
        if not hwnd:
            return
        # COLORREF = 0x00BBGGRR: caption #06080F, border #00E5FF, title text #F1F5F9
        for attr, colorref in ((35, 0x000F0806), (34, 0x00FFE500), (36, 0x00F9F5F1)):
            val = ctypes.c_int(colorref)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            )
    except Exception:
        pass


def install_pure_tcl_configure_filter(window):
    """Filter root <Configure> events in pure Tcl so position-only window moves
    incur ZERO Python callbacks and ZERO Tcl->Python event marshalling.
    """
    try:
        cb_name = window.register(window._update_dimensions_event)
        window.tk.eval("set ::wx_cfg_w -1; set ::wx_cfg_h -1")
        script = (
            'if {"%W" eq "." && ("%w" ne $::wx_cfg_w || "%h" ne $::wx_cfg_h)} {'
            ' set ::wx_cfg_w "%w"; set ::wx_cfg_h "%h"; '
            f'{cb_name}'
            ' }'
        )
        window.tk.call("bind", str(window), "<Configure>", script)
        return True
    except Exception:
        return False


def bind_smooth_drag(targets, window, min_interval_s=0.008):
    """Bind 125 Hz throttled native SetWindowPos dragging onto one or more handle widgets.

    Avoids both the 1000 Hz mouse-polling flood of Win32's modal move loop and
    any unsafe Python WNDPROC subclassing under Tkinter/Python 3.14.
    """
    SWP_MOVE_ONLY = 0x0001 | 0x0004 | 0x0010  # NOSIZE | NOZORDER | NOACTIVATE
    state = {
        "dragging": False,
        "hwnd": 0,
        "start_cursor": (0, 0),
        "start_win": (0, 0),
        "last_move": 0.0,
        "pending_pos": None,
        "throttled_count": 0,
        "passed_count": 0,
    }

    def _move_hwnd(hwnd, nx, ny):
        if os.name == "nt" and hwnd:
            user32 = ctypes.windll.user32
            user32.SetWindowPos.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ]
            user32.SetWindowPos.restype = ctypes.c_bool
            user32.SetWindowPos(hwnd, 0, int(nx), int(ny), 0, 0, SWP_MOVE_ONLY)
        else:
            window.geometry(f"+{int(nx)}+{int(ny)}")

    def _on_press(event):
        hwnd = _get_toplevel_hwnd(window)
        state["hwnd"] = hwnd
        state["dragging"] = True
        state["last_move"] = 0.0
        state["pending_pos"] = None
        state["start_cursor"] = (event.x_root, event.y_root)
        if os.name == "nt" and hwnd:
            rect = _WIN32_RECT()
            user32 = ctypes.windll.user32
            user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WIN32_RECT)]
            user32.GetWindowRect.restype = ctypes.c_bool
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                state["start_win"] = (rect.left, rect.top)
                return
        state["start_win"] = (window.winfo_x(), window.winfo_y())

    def _on_motion(event):
        if not state["dragging"]:
            return
        nx = state["start_win"][0] + (event.x_root - state["start_cursor"][0])
        ny = state["start_win"][1] + (event.y_root - state["start_cursor"][1])
        now = time.perf_counter()
        if (now - state["last_move"]) < min_interval_s:
            state["pending_pos"] = (nx, ny)
            state["throttled_count"] += 1
            return
        state["last_move"] = now
        state["pending_pos"] = None
        state["passed_count"] += 1
        _move_hwnd(state["hwnd"], nx, ny)

    def _on_release(_event):
        if not state["dragging"]:
            return
        state["dragging"] = False
        pos = state["pending_pos"]
        state["pending_pos"] = None
        if pos is not None:
            _move_hwnd(state["hwnd"], pos[0], pos[1])

    for w in targets:
        try:
            w.bind("<ButtonPress-1>", _on_press, add="+")
            w.bind("<B1-Motion>", _on_motion, add="+")
            w.bind("<ButtonRelease-1>", _on_release, add="+")
        except Exception:
            pass

    window._smooth_drag_state = state
    return state


def apply_acrylic_effect(window):
    """Apply native obsidian/neon window chrome with zero DWM blur drag penalty."""
    if os.name != "nt":
        return
    apply_neon_window_chrome(window)

# ----------------------------------------------------------- Widgets ----

class JunkCleanerWidget(ctk.CTkToplevel):
    def __init__(self, master=None):
        super().__init__(master=master)
        self.app = master
        self._destroyed = False
        self._scanning = False
        self.title(self.app.t("widget_junk_title"))
        self.geometry("316x236+80+80")
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(fg_color=COL_BG)

        self.junk_bytes = 0
        self.freed_bytes = 0

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.withdraw()  # hide until fully built
        self._build_ui()

        self.update_idletasks()
        self.deiconify()
        self.lift()
        self.focus_force()

        self._scan_async()

    def _safe_after(self, fn, *args):
        if self._destroyed:
            return

        def _guarded():
            if self._destroyed:
                return
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return
            fn(*args)

        try:
            self.after(0, _guarded)
        except Exception:
            pass

    def destroy(self):
        self._destroyed = True
        super().destroy()

    def rebuild_ui(self):
        if self._destroyed:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        for child in self.winfo_children():
            child.destroy()
        self.title(self.app.t("widget_junk_title"))
        self._build_ui()
        self.junk_size_lbl.configure(text=fmt_bytes(self.junk_bytes) if self.junk_bytes > 0 else "--")
        self.progress.set(1.0 if self.junk_bytes > 0 else 0)
        self.freed_lbl.configure(text=self.app.t("widget_freed", size=fmt_bytes(self.freed_bytes)))
        self.status_lbl.configure(
            text=self.app.t("widget_analyzing") if self._scanning else self.app.t("widget_complete")
        )
        if self._scanning:
            self.scan_btn.configure(state="disabled")

    def _build_ui(self):
        shell = ctk.CTkFrame(
            self, fg_color=COL_BG, corner_radius=10,
            border_width=1, border_color=COL_BORDER_NEON,
        )
        shell.pack(fill="both", expand=True)

        header = ctk.CTkFrame(
            shell, fg_color=COL_SIDEBAR, height=36, corner_radius=8,
            border_width=0,
        )
        header.pack(fill="x", padx=2, pady=(2, 0))

        title_lbl = ctk.CTkLabel(
            header, text="●  " + self.app.t("widget_junk_title"), text_color=COL_ACCENT,
            font=(FONT_FAMILY, 12, "bold"),
        )
        title_lbl.pack(side="left", padx=(10, 4))
        bind_smooth_drag((header, title_lbl), self)

        close_btn = ctk.CTkButton(
            header, text="✕", width=26, height=24, corner_radius=6,
            fg_color="transparent", hover_color=COL_DANGER,
            text_color=COL_TEXT_DIM, font=(FONT_FAMILY, 12, "bold"),
            command=self._on_close,
        )
        close_btn.pack(side="right", padx=6, pady=4)

        body = ctk.CTkFrame(shell, fg_color="transparent", border_width=0)
        body.pack(fill="both", expand=True, padx=14, pady=12)

        self.status_lbl = ctk.CTkLabel(
            body, text=self.app.t("widget_analyzing"), text_color=COL_TEXT_DIM,
            font=(FONT_FAMILY, 11),
        )
        self.status_lbl.pack(anchor="w")

        self.junk_size_lbl = ctk.CTkLabel(
            body, text="--", text_color=COL_ACCENT, font=(FONT_MONO, 26, "bold"),
        )
        self.junk_size_lbl.pack(anchor="w", pady=(2, 8))

        self.progress = ctk.CTkProgressBar(
            body, height=6, fg_color=COL_CARD_2, progress_color=COL_ACCENT,
        )
        self.progress.set(0)
        self.progress.pack(fill="x", pady=(0, 8))

        self.freed_lbl = ctk.CTkLabel(
            body, text=self.app.t("widget_freed", size="0 B"),
            text_color=COL_SUCCESS, font=(FONT_FAMILY, 11, "bold"),
        )
        self.freed_lbl.pack(anchor="w")

        btn_row = ctk.CTkFrame(body, fg_color="transparent", border_width=0)
        btn_row.pack(fill="x", pady=(12, 0))

        self.scan_btn = CyberButton(
            btn_row, text=self.app.t("widget_scan"), height=32,
            command=self._scan_async, btn_type="accent_outline",
        )
        self.scan_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))

        self.clean_btn = CyberButton(
            btn_row, text=self.app.t("widget_clean"), height=32,
            command=self._clean_async, btn_type="primary",
        )
        self.clean_btn.pack(side="left", expand=True, fill="x")

    def _start_move(self, event):
        """Initiate native Windows drag for frameless window."""
        try:
            hwnd = _get_toplevel_hwnd(self)
            ctypes.windll.user32.ReleaseCapture()
            ctypes.windll.user32.SendMessageW(hwnd, 0x0112, 0xF012, 0)
        except Exception:
            pass

    def _on_close(self):
        self._destroyed = True
        if self.app:
            self.app.junk_widget_window = None
        self.destroy()

    def _scan_async(self):
        if self._destroyed or self._scanning:
            return
        self._scanning = True
        self.status_lbl.configure(text=self.app.t("widget_analyzing"), text_color=COL_TEXT_DIM)
        self.scan_btn.configure(state="disabled")
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self):
        total = 0
        for d in get_junk_temp_targets(include_user=True, include_win=True):
            total += scan_directory(d, min_age_seconds=TEMP_MIN_AGE_SECONDS, is_temp=True)
        for d in (shader_cache_dirs() or []):
            total += scan_directory(d, min_age_seconds=0, is_temp=False)
        self.junk_bytes = total
        self._safe_after(self._update_scan_ui)

    def _update_scan_ui(self):
        self._scanning = False
        self.junk_size_lbl.configure(text=fmt_bytes(self.junk_bytes))
        self.status_lbl.configure(text=self.app.t("widget_complete"), text_color=COL_TEXT_DIM)
        self.progress.set(1.0 if self.junk_bytes > 0 else 0)
        self.scan_btn.configure(state="normal")

    def _clean_async(self):
        if self._destroyed:
            return
        if not self.app._confirm_action(
            self.app.t("confirm_clean_title"),
            self.app.t("confirm_clean_msg"),
            parent=self,
        ):
            return
        if self._destroyed:
            return
        if not self.app.try_begin_task():
            self.status_lbl.configure(text=self.app.t("widget_busy"), text_color=COL_WARN)
            return
        self.clean_btn.configure(state="disabled")
        self.scan_btn.configure(state="disabled")
        threading.Thread(target=self._clean_worker, daemon=True).start()

    def _clean_worker(self):
        freed = 0
        try:
            for d in get_junk_temp_targets(include_user=True, include_win=True):
                f, _, _ = clean_directory(d, min_age_seconds=TEMP_MIN_AGE_SECONDS, is_temp=True)
                freed += f
            for d in (shader_cache_dirs() or []):
                f, _, _ = clean_directory(d, min_age_seconds=0, is_temp=False)
                freed += f
            self.freed_bytes += freed
        finally:
            self.app.finish_task_from_worker(log_done=False)
            self._safe_after(self._update_clean_ui)

    def _update_clean_ui(self):
        self.freed_lbl.configure(text=self.app.t("widget_freed", size=fmt_bytes(self.freed_bytes)))
        self.clean_btn.configure(state="normal")
        self.scan_btn.configure(state="normal")
        self._scan_async()


class DNSOptimizerWidget(ctk.CTkToplevel):
    def __init__(self, master=None):
        super().__init__(master=master)
        self.app = master
        self._destroyed = False
        self._refreshing = False
        self.title(self.app.t("widget_dns_title"))
        self.geometry("324x326+420+80")
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(fg_color=COL_BG)

        self.results = {}
        self.row_widgets = {}

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.withdraw()  # hide until fully built
        self._build_ui()

        self.update_idletasks()
        self.deiconify()
        self.lift()
        self.focus_force()

        self._refresh_async()

    def _safe_after(self, fn, *args):
        if self._destroyed:
            return

        def _guarded():
            if self._destroyed:
                return
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return
            fn(*args)

        try:
            self.after(0, _guarded)
        except Exception:
            pass

    def destroy(self):
        self._destroyed = True
        super().destroy()

    def rebuild_ui(self):
        if self._destroyed:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        for child in self.winfo_children():
            child.destroy()
        self.row_widgets = {}
        self.title(self.app.t("widget_dns_title"))
        self._build_ui()
        for name, ms in self.results.items():
            if name in self.row_widgets:
                self._update_row(name, ms)
        if self._refreshing:
            self.refresh_btn.configure(state="disabled")

    def _build_ui(self):
        shell = ctk.CTkFrame(
            self, fg_color=COL_BG, corner_radius=10,
            border_width=1, border_color=COL_BORDER_NEON,
        )
        shell.pack(fill="both", expand=True)

        header = ctk.CTkFrame(
            shell, fg_color=COL_SIDEBAR, height=36, corner_radius=8,
            border_width=0,
        )
        header.pack(fill="x", padx=2, pady=(2, 0))

        title_lbl = ctk.CTkLabel(
            header, text="●  " + self.app.t("widget_dns_title"), text_color=COL_ACCENT,
            font=(FONT_FAMILY, 12, "bold"),
        )
        title_lbl.pack(side="left", padx=(10, 4))
        bind_smooth_drag((header, title_lbl), self)

        close_btn = ctk.CTkButton(
            header, text="✕", width=26, height=24, corner_radius=6,
            fg_color="transparent", hover_color=COL_DANGER,
            text_color=COL_TEXT_DIM, font=(FONT_FAMILY, 12, "bold"),
            command=self._on_close,
        )
        close_btn.pack(side="right", padx=6, pady=4)

        body = ctk.CTkFrame(shell, fg_color="transparent", border_width=0)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        self.list_frame = ctk.CTkFrame(body, fg_color="transparent", border_width=0)
        self.list_frame.pack(fill="both", expand=True)

        for provider in DNS_SERVERS:
            row = ctk.CTkFrame(
                self.list_frame, fg_color=COL_CARD, corner_radius=8,
                border_width=1, border_color=COL_BORDER,
            )
            row.pack(fill="x", pady=3)

            name_lbl = ctk.CTkLabel(
                row, text=provider["name"].replace(" Public DNS", ""), text_color=COL_TEXT,
                font=(FONT_FAMILY, 12, "bold"), width=92, anchor="w",
            )
            name_lbl.pack(side="left", padx=(10, 0), pady=6)

            ip_lbl = ctk.CTkLabel(
                row, text=provider["primary"], text_color=COL_TEXT_DIM, font=(FONT_MONO, 11),
            )
            ip_lbl.pack(side="left", padx=(4, 0))

            latency_lbl = ctk.CTkLabel(
                row, text="-- ms", text_color=COL_TEXT_DIM, font=(FONT_MONO, 12, "bold"),
            )
            latency_lbl.pack(side="right", padx=10)

            self.row_widgets[provider["name"]] = latency_lbl

        btn_row = ctk.CTkFrame(body, fg_color="transparent", border_width=0)
        btn_row.pack(fill="x", pady=(10, 0))

        self.refresh_btn = CyberButton(
            btn_row, text=self.app.t("widget_retest"), height=32,
            command=self._refresh_async, btn_type="accent_outline",
        )
        self.refresh_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))

        self.apply_btn = CyberButton(
            btn_row, text=self.app.t("widget_apply"), height=32,
            command=self._apply_best_async, btn_type="primary",
        )
        self.apply_btn.pack(side="left", expand=True, fill="x")

        self.reset_btn = CyberButton(
            body, text=self.app.t("widget_reset"), height=28,
            command=self._reset_async, btn_type="danger",
        )
        self.reset_btn.pack(fill="x", pady=(8, 0))

        self.status_lbl = ctk.CTkLabel(
            body, text="", text_color=COL_TEXT_DIM, font=(FONT_FAMILY, 10),
        )
        self.status_lbl.pack(anchor="w", pady=(6, 0))

    def _start_move(self, event):
        """Initiate native Windows drag for frameless window."""
        try:
            hwnd = _get_toplevel_hwnd(self)
            ctypes.windll.user32.ReleaseCapture()
            ctypes.windll.user32.SendMessageW(hwnd, 0x0112, 0xF012, 0)
        except Exception:
            pass

    def _on_close(self):
        self._destroyed = True
        if self.app:
            self.app.dns_widget_window = None
        self.destroy()

    def _badge_color(self, ms):
        if ms is None: return COL_DANGER
        if ms < 20: return COL_SUCCESS
        if ms < 50: return "#D29922"
        return COL_DANGER

    def _refresh_async(self):
        if self._destroyed or self._refreshing:
            return
        self._refreshing = True
        self.refresh_btn.configure(state="disabled")
        for lbl in self.row_widgets.values():
            lbl.configure(text="...", text_color=COL_TEXT_DIM)
        threading.Thread(target=self._refresh_worker, daemon=True).start()

    def _refresh_worker(self):
        for provider in DNS_SERVERS:
            if self._destroyed:
                return
            ms = measure_dns_latency(provider["primary"])
            self.results[provider["name"]] = ms
            self._safe_after(self._update_row, provider["name"], ms)
        self._safe_after(self._finish_refresh_ui)

    def _finish_refresh_ui(self):
        self._refreshing = False
        self.refresh_btn.configure(state="normal")

    def _update_row(self, name, ms):
        lbl = self.row_widgets.get(name)
        if not lbl:
            return
        color = self._badge_color(ms)
        text = f"{ms:.1f} ms" if ms is not None else self.app.t("widget_timeout")
        lbl.configure(text=text, text_color=color)

    def _apply_best_async(self):
        if self._destroyed:
            return
        valid = {k: v for k, v in self.results.items() if v is not None}
        if not valid:
            return
        if not self.app.try_begin_task():
            self.status_lbl.configure(text=self.app.t("widget_busy"), text_color=COL_WARN)
            return
        best_name = min(valid, key=valid.get)
        srv = next(p for p in DNS_SERVERS if p["name"] == best_name)

        self.apply_btn.configure(state="disabled")
        self.reset_btn.configure(state="disabled")

        def _apply():
            adapter = None
            ok = False
            err = ""
            try:
                adapter = get_active_network_adapter()
                if not adapter:
                    self.app.log(self.app.t("log_dns_no_adapter"), "error")
                else:
                    self.app.log(
                        self.app.t(
                            "log_dns_applying",
                            adapter=adapter,
                            name=srv["name"],
                            p=srv["primary"],
                            s=srv["secondary"],
                        ),
                        "info",
                    )
                    ok, err = apply_dns_for_adapter(adapter, srv["primary"], srv["secondary"])
                    if ok:
                        self.app.log(self.app.t("log_dns_applied"), "success")
                    else:
                        self.app.log(self.app.t("log_dns_err", err=err), "error")
            except Exception as exc:
                ok, err = False, str(exc)
                self.app.log(self.app.t("log_dns_err", err=err), "error")
            finally:
                self.app.finish_task_from_worker(log_done=False)

            def _ui():
                if not adapter:
                    self.status_lbl.configure(text=self.app.t("widget_no_adapter"), text_color=COL_ERROR)
                elif ok:
                    self.status_lbl.configure(
                        text=self.app.t("widget_applied", name=best_name, adapter=adapter),
                        text_color=COL_SUCCESS,
                    )
                else:
                    self.status_lbl.configure(
                        text=self.app.t("widget_dns_err", err=err),
                        text_color=COL_ERROR,
                    )
                self.apply_btn.configure(state="normal")
                self.reset_btn.configure(state="normal")

            self._safe_after(_ui)

        threading.Thread(target=_apply, daemon=True).start()

    def _reset_async(self):
        if self._destroyed:
            return
        if not self.app.try_begin_task():
            self.status_lbl.configure(text=self.app.t("widget_busy"), text_color=COL_WARN)
            return
        self.apply_btn.configure(state="disabled")
        self.reset_btn.configure(state="disabled")

        def _reset():
            adapter = None
            ok = False
            err = ""
            try:
                adapter = get_active_network_adapter()
                if not adapter:
                    self.app.log(self.app.t("log_dns_no_adapter"), "error")
                else:
                    self.app.log(self.app.t("log_dns_resetting", adapter=adapter), "info")
                    ok, err = reset_dns_for_adapter(adapter)
                    if ok:
                        self.app.log(self.app.t("log_dns_reset"), "success")
                    else:
                        self.app.log(self.app.t("log_dns_err", err=err), "error")
            except Exception as exc:
                ok, err = False, str(exc)
                self.app.log(self.app.t("log_dns_err", err=err), "error")
            finally:
                self.app.finish_task_from_worker(log_done=False)

            def _ui():
                if not adapter:
                    self.status_lbl.configure(text=self.app.t("widget_no_adapter"), text_color=COL_ERROR)
                elif ok:
                    self.status_lbl.configure(
                        text=self.app.t("widget_reset_done", adapter=adapter),
                        text_color=COL_SUCCESS,
                    )
                else:
                    self.status_lbl.configure(
                        text=self.app.t("widget_dns_err", err=err),
                        text_color=COL_ERROR,
                    )
                self.apply_btn.configure(state="normal")
                self.reset_btn.configure(state="normal")

            self._safe_after(_ui)

        threading.Thread(target=_reset, daemon=True).start()

# ------------------------------------------------------------------- app ----

class WinExhaleApp(ctk.CTk):

    def __init__(self):
        super().__init__(fg_color=COL_BG)

        # ── Drag-performance fix ────────────────────────────────────────────────
        # Filter root <Configure> in pure Tcl so position-only window moves invoke
        # ZERO Python callbacks and ZERO Tcl->Python event marshalling.
        install_pure_tcl_configure_filter(self)
        # ───────────────────────────────────────────────────────────────────────

        self.title(f"{APP_NAME} {APP_VERSION}")
        try:
            from customtkinter.windows.widgets.scaling.scaling_tracker import ScalingTracker
            win_scale = ScalingTracker.get_window_scaling(self)
        except Exception:
            win_scale = 1.0
        win_w, win_h, min_w, min_h = compute_window_geometry(
            self.winfo_screenwidth(), self.winfo_screenheight(), scale=win_scale
        )
        self.geometry(f"{win_w}x{win_h}")
        self.minsize(min_w, min_h)

        icon_path = find_resource("app_icon.ico")
        if icon_path:
            try:
                self.iconbitmap(icon_path)
            except Exception:
                pass

        set_dark_titlebar(self)
        apply_acrylic_effect(self)

        self.cfg = load_config()
        self.lang = self.cfg.get("language")
        if self.lang not in ("en", "fr"):
            self.lang = None

        self.busy = False
        self._app_destroyed = False
        self._task_lock = threading.Lock()
        self._pending_startup_refresh = False
        self._startup_loaded = False
        self._busy_widgets = []
        self._page_busy_widgets = []
        self._startup_switches = []
        self._log_queue = queue.Queue()
        self.sidebar = None
        self.header = None
        self.tab_area = None
        self._page_host = None
        self._nav_items = {}
        self._console_collapsed = False
        self.junk_widget_window = None
        self.dns_widget_window = None

        # Persistent per-page state so destroying inactive pages keeps user choices
        self._state_debloat = {}
        self._state_privacy = {}
        self._state_perf = {}
        self._state_annoyances = {}
        self._state_apps = {}
        self._state_clean = {"user_temp": True, "win_temp": True, "dns": True, "shader": True}
        self._state_dns_key = DNS_SERVERS[0]["key"]
        self._dns_results_cache = {}
        self._dns_fastest_key = None
        self._current_adapter = None
        self._last_freed_text = "—"
        self._startup_items_cache = None

        self.grid_columnconfigure(0, weight=0, minsize=204)  # Neon sidebar
        self.grid_columnconfigure(1, weight=1)               # Main content column
        self.grid_rowconfigure(0, weight=0)                  # Top command bar
        self.grid_rowconfigure(1, weight=1)                  # Active page workspace
        self.grid_rowconfigure(2, weight=0)                  # Live console

        self._build_console()
        self.after(100, self._poll_log_queue)
        if self.lang is None:
            self.after(150, self._startup_language_flow)
        else:
            self.rebuild_ui()
        self.log(self.t("log_welcome", app=APP_NAME, v=APP_VERSION), "success")

    def open_junk_widget(self):
        try:
            if self.junk_widget_window is not None and self.junk_widget_window.winfo_exists():
                self.junk_widget_window.lift()
                self.junk_widget_window.focus()
                return
            self.junk_widget_window = JunkCleanerWidget(master=self)
        except Exception as e:
            self.log(f"[ERROR] Failed to open Junk Cleaner widget: {e}", "error")

    def open_dns_widget(self):
        try:
            if self.dns_widget_window is not None and self.dns_widget_window.winfo_exists():
                self.dns_widget_window.lift()
                self.dns_widget_window.focus()
                return
            self.dns_widget_window = DNSOptimizerWidget(master=self)
        except Exception as e:
            self.log(f"[ERROR] Failed to open DNS Optimizer widget: {e}", "error")

    # --------------------------------------------------------- helpers ----

    def t(self, key, **fmt):
        table = TRANSLATIONS.get(self.lang, TRANSLATIONS["en"])
        text = table.get(key) or TRANSLATIONS["en"].get(key) or key
        return text.format(**fmt) if fmt else text

    def destroy(self):
        self._app_destroyed = True
        super().destroy()

    def _post(self, fn):
        """Schedule a UI update from a worker thread safely."""
        if self._app_destroyed:
            return False

        def _guarded():
            if self._app_destroyed:
                return
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return
            fn()

        try:
            self.after(0, _guarded)
            return True
        except Exception:
            return False

    def log(self, message, level="info"):
        ts = datetime.now().strftime("%H:%M:%S")
        self._log_queue.put((ts, message, level))

    def _poll_log_queue(self):
        try:
            while True:
                ts, msg, level = self._log_queue.get_nowait()
                self._append_log(ts, msg, level)
        except queue.Empty:
            pass
        try:
            if self.winfo_exists():
                self.after(100, self._poll_log_queue)
        except Exception:
            pass

    def _append_log(self, ts, msg, level):
        box = self.console
        box.configure(state="normal")
        box.insert("end", f"[{ts}] ", ("dim",))
        box.insert("end", msg.rstrip("\n") + "\n", (level,))
        box.see("end")
        box.configure(state="disabled")

    def _clear_console(self):
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.configure(state="disabled")

    def try_begin_task(self):
        """Acquire the shared task lock on the UI thread; return False if another task runs."""
        if not self._task_lock.acquire(blocking=False):
            self.log(self.t("log_busy"), "warn")
            return False
        self.busy = True
        self._set_busy_ui(True)
        return True

    def finish_task_from_worker(self, log_done=True):
        """Release the shared task lock and restore UI state on the main thread."""
        released = [False]

        def _release_lock():
            if not released[0]:
                released[0] = True
                try:
                    self._task_lock.release()
                except RuntimeError:
                    pass

        def _done():
            _release_lock()
            if self._app_destroyed:
                return
            try:
                if not self.winfo_exists():
                    return
            except Exception:
                return
            self.busy = False
            self._set_busy_ui(False)
            if log_done:
                self.log(self.t("log_done"), "dim")
            if self._pending_startup_refresh:
                self._pending_startup_refresh = False
                self.after(0, self.on_startup_refresh)

        if self._app_destroyed:
            _release_lock()
            return
        try:
            self.after(0, _done)
        except Exception:
            _release_lock()

    def _run_task(self, fn, *args):
        """Run a system task on a background thread; UI stays responsive."""
        if not self.try_begin_task():
            return False

        def wrap():
            try:
                fn(*args)
            except Exception as exc:
                self.log(self.t("log_task_error", err=exc), "error")
            finally:
                self.finish_task_from_worker(log_done=True)

        threading.Thread(target=wrap, daemon=True).start()
        return True

    def _task_finished(self):
        self.busy = False
        self._set_busy_ui(False)
        self.log(self.t("log_done"), "dim")

    def _set_busy_ui(self, disabled):
        state = "disabled" if disabled else "normal"
        widgets = (
            list(self._busy_widgets)
            + list(getattr(self, "_page_busy_widgets", []))
            + list(getattr(self, "_startup_switches", []))
        )
        for widget in widgets:
            try:
                widget.configure(state=state)
            except Exception:
                pass
        lbl = getattr(self, "_status_lbl", None)
        if lbl is not None:
            try:
                if disabled:
                    lbl.configure(text="● " + self.t("status_busy"), text_color=COL_WARN)
                else:
                    lbl.configure(text="● " + self.t("status_ready"), text_color=COL_SUCCESS)
            except Exception:
                pass

    @staticmethod
    def _is_window_visible_for_modal(win):
        """Return True iff win exists and is not minimized (iconic) or withdrawn."""
        try:
            if not win.winfo_exists():
                return False
            if win.state() in ("iconic", "withdrawn"):
                return False
            return bool(win.winfo_viewable())
        except Exception:
            return False

    def _confirm_action(self, title, message, parent=None):
        """Show an integrated dark modal confirmation dialog on the main UI thread.

        Parents the dialog to `parent` (e.g. a floating widget) when provided, and
        never calls transient() + grab_set() on a minimized/hidden window.
        """
        owner = parent if parent is not None else self
        owner_visible = self._is_window_visible_for_modal(owner)
        result = [False]
        dlg = ctk.CTkToplevel(owner, fg_color=COL_BG)
        dlg.title(title)
        dlg.attributes("-topmost", True)
        if owner_visible:
            dlg.transient(owner)
        dlg.resizable(False, False)
        set_dark_titlebar(dlg)

        def _accept():
            result[0] = True
            dlg.destroy()

        def _cancel():
            result[0] = False
            dlg.destroy()

        dlg.protocol("WM_DELETE_WINDOW", _cancel)

        card = ctk.CTkFrame(
            dlg, fg_color=COL_CARD, corner_radius=12,
            border_width=1, border_color=COL_BORDER_NEON,
        )
        card.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            card, text=title, font=(FONT_FAMILY, 15, "bold"), text_color=COL_TEXT, anchor="w"
        ).pack(anchor="w", padx=18, pady=(16, 6))
        ctk.CTkLabel(
            card, text=message, font=(FONT_FAMILY, 12), text_color=COL_TEXT_DIM,
            wraplength=400, justify="left", anchor="w"
        ).pack(anchor="w", padx=18, pady=(0, 16))

        btn_bar = ctk.CTkFrame(card, fg_color="transparent", border_width=0)
        btn_bar.pack(fill="x", padx=18, pady=(0, 16))
        CyberButton(
            btn_bar, text=self.t("btn_confirm"), width=130, height=34,
            command=_accept, btn_type="danger"
        ).pack(side="right")
        CyberButton(
            btn_bar, text=self.t("btn_cancel"), width=120, height=34,
            command=_cancel, btn_type="nav"
        ).pack(side="right", padx=(0, 8))

        w, h = 460, 230
        x = (owner.winfo_screenwidth() - w) // 2
        y = (owner.winfo_screenheight() - h) // 2
        dlg.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")
        try:
            dlg.wait_visibility()
        except Exception:
            pass
        dlg.lift()
        dlg.focus_force()
        if owner_visible:
            dlg.grab_set()
        owner.wait_window(dlg)
        return result[0]

    def _ask_restore_defaults_if_needed(self, reg_targets=(), service_targets=(), check_power=False):
        """Check for missing backups and prompt before falling back to generic Windows defaults.

        Returns (proceed, use_windows_defaults).
        """
        try:
            missing, total = count_missing_backups(
                reg_targets=reg_targets,
                service_targets=service_targets,
                check_power=check_power,
            )
        except Exception as exc:
            self.log(self.t("log_backup_err", target="backup.json", err=exc), "error")
            return False, False
        if missing == 0:
            return True, False
        confirmed = self._confirm_action(
            self.t("confirm_win_defaults_title"),
            self.t("confirm_win_defaults_msg"),
        )
        if not confirmed and missing == total:
            return False, False
        return True, confirmed

    # ------------------------------------------------------ language ------

    def _ask_language(self):
        dlg = ctk.CTkToplevel(self, fg_color=COL_BG)
        dlg.title(f"{APP_NAME} — Language / Langue")
        dlg.attributes("-topmost", True)
        dlg.transient(self)
        dlg.resizable(False, False)
        set_dark_titlebar(dlg)
        apply_acrylic_effect(dlg)
        self._lang_dlg = dlg
        self._lang_cancelled = False
        dlg.protocol("WM_DELETE_WINDOW", self._cancel_language)

        shell = ctk.CTkFrame(
            dlg, fg_color=COL_CARD, corner_radius=12,
            border_width=1, border_color=COL_BORDER_NEON,
        )
        shell.pack(fill="both", expand=True, padx=18, pady=18)

        ctk.CTkLabel(shell, text=APP_NAME, font=(FONT_FAMILY, 13, "bold"),
                     text_color=COL_ACCENT).pack(pady=(22, 4))
        ctk.CTkLabel(shell, text="Choose your language", font=(FONT_FAMILY, 19, "bold"),
                     text_color=COL_TEXT).pack(pady=(0, 2))
        ctk.CTkLabel(shell, text="Choisissez votre langue", font=(FONT_FAMILY, 13),
                     text_color=COL_TEXT_DIM).pack(pady=(0, 20))
        CyberButton(shell, text="English", width=280, height=44,
                    font=(FONT_FAMILY, 15, "bold"),
                    command=lambda: self._pick_language("en"), btn_type="primary").pack(pady=6)
        CyberButton(shell, text="Français", width=280, height=44,
                    font=(FONT_FAMILY, 15, "bold"),
                    command=lambda: self._pick_language("fr"), btn_type="accent_outline").pack(pady=6)
        ctk.CTkLabel(shell, text="You can change this later from the sidebar — Modifiable plus tard.",
                     font=(FONT_FAMILY, 10), text_color=COL_TEXT_DIM).pack(pady=(16, 0))

        w, h = 470, 360
        x = (self.winfo_screenwidth() - w) // 2
        y = (self.winfo_screenheight() - h) // 2
        dlg.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")
        try:
            dlg.wait_visibility()
        except Exception:
            pass
        dlg.grab_set()
        self.wait_window(dlg)

    def _startup_language_flow(self):
        try:
            self._ask_language()
        except Exception as exc:
            self.log(f"Language dialog error ({exc}) — defaulting to English.", "warn")
            if self.lang not in ("en", "fr"):
                self.lang = "en"
                self.cfg["language"] = "en"
                save_config(self.cfg)
        if self._lang_cancelled or self.lang not in ("en", "fr"):
            self.destroy()
            return
        self.rebuild_ui()

    def _pick_language(self, code):
        self.lang = code
        self.cfg["language"] = code
        save_config(self.cfg)
        if getattr(self, "_lang_dlg", None):
            self._lang_dlg.destroy()

    def _cancel_language(self):
        self._lang_cancelled = True
        if getattr(self, "_lang_dlg", None):
            self._lang_dlg.destroy()

    def _on_lang_change(self, choice):
        new = "en" if choice == "English" else "fr"
        if new == self.lang:
            return
        self.lang = new
        self.cfg["language"] = new
        save_config(self.cfg)
        self.rebuild_ui()
        for widget_win in (self.junk_widget_window, self.dns_widget_window):
            if widget_win is not None and not getattr(widget_win, "_destroyed", False):
                try:
                    if widget_win.winfo_exists():
                        widget_win.rebuild_ui()
                except Exception:
                    pass
        self.log(self.t("log_lang_changed"), "info")

    # ---------------------------------------------------------- layout ----

    _NAV_GROUPS = (
        ("nav_group_system", (
            ("tab_debloat", "🧹", "debloat_desc"),
            ("tab_privacy", "🛡", "privacy_desc"),
            ("tab_perf", "⚡", "perf_desc"),
            ("tab_annoyances", "✦", "annoyances_desc"),
        )),
        ("nav_group_network", (
            ("tab_dns", "🌐", "dns_desc"),
            ("tab_apps", "📦", "apps_desc"),
        )),
        ("nav_group_maintenance", (
            ("tab_startup", "🚀", "startup_desc"),
            ("tab_clean", "✨", "clean_desc"),
        )),
    )

    def rebuild_ui(self):
        active_tab_key = getattr(self, "_active_tab_key", "tab_debloat")
        if self.sidebar:
            self.sidebar.destroy()
        if self.header:
            self.header.destroy()
        if self.tab_area:
            self.tab_area.destroy()
        self._busy_widgets = []
        self._page_busy_widgets = []
        self._startup_switches = []
        self._nav_items = {}
        self._build_sidebar()
        self._build_header()
        self._build_tabs(initial_tab_key=active_tab_key)
        self.console_label.configure(text="●  " + self.t("console_title"))
        self.console_clear_btn.configure(text=self.t("btn_clear"))
        if getattr(self, "console_toggle_btn", None) is not None:
            self.console_toggle_btn.configure(
                text=self.t("console_expand" if self._console_collapsed else "console_collapse")
            )

    def _load_logo(self, size=(34, 34)):
        if Image is None:
            return None
        path = find_resource("app_logo.png")
        if not path:
            return None
        try:
            return ctk.CTkImage(light_image=Image.open(path), dark_image=Image.open(path),
                                size=size)
        except Exception:
            return None

    def _build_sidebar(self):
        self.sidebar = ctk.CTkFrame(
            self, width=204, fg_color=COL_SIDEBAR, corner_radius=0,
            border_width=1, border_color=COL_BORDER,
        )
        self.sidebar.grid(row=0, column=0, rowspan=3, sticky="nsew")
        self.sidebar.grid_propagate(False)

        # Brand block (also acts as a silky 125 Hz drag handle)
        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent", border_width=0)
        brand.pack(fill="x", padx=12, pady=(14, 6))
        brand.grid_columnconfigure(1, weight=1)
        logo = self._load_logo(size=(34, 34))
        brand_drag_handles = [brand]
        if logo:
            self._logo_img = logo
            logo_lbl = ctk.CTkLabel(brand, image=logo, text="")
            logo_lbl.grid(row=0, column=0, rowspan=2, padx=(0, 9))
            brand_drag_handles.append(logo_lbl)
        name_lbl = ctk.CTkLabel(
            brand, text=APP_NAME, font=(FONT_FAMILY, 17, "bold"),
            text_color=COL_TEXT, anchor="w",
        )
        name_lbl.grid(row=0, column=1, sticky="w")
        ver_lbl = ctk.CTkLabel(
            brand, text=f"v{APP_VERSION}  •  {self.t('badge_admin')}",
            font=(FONT_MONO, 10, "bold"), text_color=COL_ACCENT, anchor="w",
        )
        ver_lbl.grid(row=1, column=1, sticky="w")
        brand_drag_handles += [name_lbl, ver_lbl]
        bind_smooth_drag(brand_drag_handles, self)

        # Navigation groups directly on sidebar (minimal HWND footprint)
        for g_idx, (group_key, entries) in enumerate(self._NAV_GROUPS):
            ctk.CTkLabel(
                self.sidebar, text=self.t(group_key),
                font=(FONT_FAMILY, 10, "bold"), text_color=COL_TEXT_DIM, anchor="w",
            ).pack(anchor="w", padx=16, pady=(10 if g_idx > 0 else 4, 3))

            for tab_key, icon, _desc_key in entries:
                btn = ctk.CTkButton(
                    self.sidebar, text=f"  {icon}  {self.t(tab_key)}", anchor="w",
                    height=31, corner_radius=8, border_width=0,
                    border_color=COL_ACCENT,
                    fg_color="transparent", hover_color=COL_CARD_HOVER,
                    text_color=COL_TEXT_DIM, font=(FONT_FAMILY, 12, "bold"),
                    command=lambda tk_key=tab_key: self._select_tab(self.t(tk_key)),
                )
                btn.pack(fill="x", padx=10, pady=1)
                self._nav_items[tab_key] = (btn, icon)

        # Bottom dock: quick widgets + language switcher
        dock = ctk.CTkFrame(self.sidebar, fg_color="transparent", border_width=0)
        dock.pack(side="bottom", fill="x", padx=10, pady=(4, 12))
        dock.grid_columnconfigure(0, weight=1, uniform="dw")
        dock.grid_columnconfigure(1, weight=1, uniform="dw")

        ctk.CTkLabel(
            dock, text=self.t("nav_group_widgets"),
            font=(FONT_FAMILY, 10, "bold"), text_color=COL_TEXT_DIM, anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 4))

        CyberButton(
            dock, text="↗ " + self.t("btn_widget_junk_short"), height=28,
            font=(FONT_FAMILY, 11, "bold"),
            command=self.open_junk_widget, btn_type="accent_outline",
        ).grid(row=1, column=0, sticky="ew", padx=(0, 3), pady=(0, 8))
        CyberButton(
            dock, text="↗ " + self.t("btn_widget_dns_short"), height=28,
            font=(FONT_FAMILY, 11, "bold"),
            command=self.open_dns_widget, btn_type="accent_outline",
        ).grid(row=1, column=1, sticky="ew", padx=(3, 0), pady=(0, 8))

        self.lang_menu = ctk.CTkOptionMenu(
            dock, values=["English", "Français"], height=28,
            fg_color=COL_CARD_2, button_color=COL_CARD_HOVER,
            button_hover_color=COL_ACCENT_DARK, text_color=COL_TEXT,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._on_lang_change,
        )
        self.lang_menu.set("English" if self.lang == "en" else "Français")
        self.lang_menu.grid(row=2, column=0, columnspan=2, sticky="ew")
        self._busy_widgets.append(self.lang_menu)

    def _update_nav_highlight(self, active_tab_key):
        for tab_key, (btn, icon) in self._nav_items.items():
            if tab_key == active_tab_key:
                btn.configure(
                    text=f"▌ {icon}  {self.t(tab_key)}",
                    fg_color=COL_ACCENT_SOFT,
                    border_width=1,
                    border_color=COL_ACCENT_DARK,
                    text_color=COL_ACCENT,
                )
            else:
                btn.configure(
                    text=f"  {icon}  {self.t(tab_key)}",
                    fg_color="transparent",
                    border_width=0,
                    text_color=COL_TEXT_DIM,
                )

    def _build_header(self):
        self.header = ctk.CTkFrame(
            self, fg_color=COL_CARD, corner_radius=10,
            border_width=1, border_color=COL_BORDER,
        )
        self.header.grid(row=0, column=1, sticky="ew", padx=(12, 14), pady=(10, 4))
        self.header.grid_columnconfigure(0, weight=1)

        self._page_title_lbl = ctk.CTkLabel(
            self.header, text="", font=(FONT_FAMILY, 17, "bold"),
            text_color=COL_TEXT, anchor="w",
        )
        self._page_title_lbl.grid(row=0, column=0, sticky="w", padx=(14, 8), pady=(8, 2))

        self._status_lbl = ctk.CTkLabel(
            self.header,
            text="● " + self.t("status_busy" if self.busy else "status_ready"),
            font=(FONT_MONO, 10, "bold"),
            text_color=COL_WARN if self.busy else COL_SUCCESS,
            fg_color=COL_BG, corner_radius=12, padx=10, pady=3,
        )
        self._status_lbl.grid(row=0, column=1, padx=(4, 8), pady=(8, 2))

        self.rp_btn = CyberButton(
            self.header, text="🛡  " + self.t("btn_restore_point"), height=30,
            command=self.on_restore_point, btn_type="purple",
        )
        self.rp_btn.grid(row=0, column=2, padx=(0, 12), pady=(8, 2))
        self._busy_widgets.append(self.rp_btn)

        self._page_desc_lbl = ctk.CTkLabel(
            self.header, text="", font=(FONT_FAMILY, 11),
            text_color=COL_TEXT_DIM, anchor="w", wraplength=600, justify="left",
        )
        self._page_desc_lbl.grid(row=1, column=0, columnspan=3, sticky="w", padx=(14, 14), pady=(0, 8))

        # Allow grabbing the top command bar to drag the window smoothly at 125 Hz
        bind_smooth_drag((self.header, self._page_title_lbl, self._page_desc_lbl), self)

    def _build_tabs(self, initial_tab_key="tab_debloat"):
        self.tab_area = ctk.CTkFrame(
            self, fg_color=COL_CARD, corner_radius=10,
            border_width=1, border_color=COL_BORDER,
        )
        self.tab_area.grid(row=1, column=1, sticky="nsew", padx=(12, 14), pady=4)
        self._page_host = self.tab_area

        self._tab_name_to_key = {}
        self._tab_desc_keys = {}
        for _g, entries in self._NAV_GROUPS:
            for tab_key, _icon, desc_key in entries:
                tab_name = self.t(tab_key)
                self._tab_name_to_key[tab_name] = tab_key
                self._tab_desc_keys[tab_key] = desc_key

        self._built_tabs = set()
        self._tab_builders = {
            self.t("tab_debloat"): self._build_debloat_tab,
            self.t("tab_privacy"): self._build_privacy_tab,
            self.t("tab_perf"): self._build_perf_tab,
            self.t("tab_annoyances"): self._build_annoyances_tab,
            self.t("tab_dns"): self._build_dns_tab,
            self.t("tab_apps"): self._build_apps_tab,
            self.t("tab_startup"): self._build_startup_tab,
            self.t("tab_clean"): self._build_clean_tab,
        }

        # Lightweight tabview compatibility adapter for sidebar navigation & tests
        app_ref = self

        class _NavTabAdapter:
            def __init__(self):
                self._current_name = ""

            def get(self):
                return self._current_name

            def set(self, name):
                app_ref._select_tab(name)

            def _segmented_button_callback(self, selected_name):
                app_ref._select_tab(selected_name)

        self.tabview = _NavTabAdapter()

        if initial_tab_key not in self._tab_desc_keys:
            initial_tab_key = "tab_debloat"
        self._select_tab(self.t(initial_tab_key), force=True)

    def _select_tab(self, selected_name, force=False):
        if selected_name not in self._tab_builders:
            return
        if not force and self.tabview._current_name == selected_name:
            return

        tab_key = self._tab_name_to_key.get(selected_name, "tab_debloat")
        self._active_tab_key = tab_key
        self.tabview._current_name = selected_name
        self._built_tabs.add(selected_name)

        # Destroy previous page's widgets so Win32 child HWND count stays minimal (~100-170)
        for child in self._page_host.winfo_children():
            child.destroy()
        self._page_busy_widgets = []
        self._startup_switches = []

        self._update_nav_highlight(tab_key)
        if getattr(self, "_page_title_lbl", None) is not None:
            self._page_title_lbl.configure(text=selected_name)
        if getattr(self, "_page_desc_lbl", None) is not None:
            desc_key = self._tab_desc_keys.get(tab_key, "")
            self._page_desc_lbl.configure(text=self.t(desc_key) if desc_key else "")

        builder = self._tab_builders.get(selected_name)
        if builder:
            builder(self._page_host)

        if self.busy:
            self._set_busy_ui(True)

        self._on_tab_changed()

    def _on_tab_changed(self):
        try:
            current = self.tabview.get()
        except Exception:
            return
        if current == self.t("tab_startup") and not self._startup_loaded:
            self.after(50, self.on_startup_refresh)

    def _toggle_console(self):
        self._console_collapsed = not self._console_collapsed
        if self._console_collapsed:
            self.console.pack_forget()
            self.console_toggle_btn.configure(text=self.t("console_expand"))
        else:
            self.console.pack(fill="both", expand=True, padx=10, pady=(2, 8))
            self.console_toggle_btn.configure(text=self.t("console_collapse"))

    def _build_console(self):
        frame = ctk.CTkFrame(
            self, fg_color=COL_CARD, corner_radius=10,
            border_width=1, border_color=COL_BORDER,
        )
        frame.grid(row=2, column=1, sticky="ew", padx=(12, 14), pady=(4, 10))

        hdr = ctk.CTkFrame(frame, fg_color="transparent", border_width=0)
        hdr.pack(fill="x", padx=10, pady=(6, 4))

        self.console_label = ctk.CTkLabel(
            hdr, text="", font=(FONT_FAMILY, 12, "bold"), text_color=COL_ACCENT,
        )
        self.console_label.pack(side="left", padx=(2, 0))

        self.console_clear_btn = CyberButton(
            hdr, text="", width=70, height=24, font=(FONT_FAMILY, 11, "bold"),
            command=self._clear_console, btn_type="secondary",
        )
        self.console_clear_btn.pack(side="right")

        self.console_toggle_btn = CyberButton(
            hdr, text="", width=70, height=24, font=(FONT_FAMILY, 11),
            command=self._toggle_console, btn_type="secondary",
        )
        self.console_toggle_btn.pack(side="right", padx=(0, 6))

        self.console = ctk.CTkTextbox(
            frame, height=120, font=(FONT_MONO, 11),
            fg_color=COL_CONSOLE_BG, text_color=COL_TEXT,
            wrap="word", border_width=1, border_color=COL_BORDER,
        )
        self.console.pack(fill="both", expand=True, padx=10, pady=(2, 8))
        for tag, color in (("info", COL_TEXT), ("dim", "#64748B"), ("success", COL_SUCCESS),
                           ("warn", COL_WARN), ("error", COL_ERROR), ("raw", "#38BDF8")):
            try:
                self.console.tag_config(tag, foreground=color)
            except Exception:
                pass
        self.console.configure(state="disabled")

    # ------------------------------------------------------ tab: debloat ---

    def _update_debloat_counter(self):
        lbl = getattr(self, "_debloat_count_lbl", None)
        if lbl is None:
            return
        try:
            if not lbl.winfo_exists():
                return
            n = sum(1 for _app, v in self._debloat_vars if v.get())
            lbl.configure(
                text=self.t("selected_count", n=n, total=len(self._debloat_vars)),
                text_color=COL_ACCENT if n > 0 else COL_TEXT_DIM,
            )
        except Exception:
            pass

    def _build_debloat_tab(self, tab):
        bar = ctk.CTkFrame(tab, fg_color="transparent", border_width=0)
        bar.pack(fill="x", padx=14, pady=(10, 6))

        CyberButton(
            bar, text=self.t("btn_select_all"), width=10, height=30,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._select_all_debloat, btn_type="secondary",
        ).pack(side="left")
        CyberButton(
            bar, text=self.t("btn_deselect_all"), width=10, height=30,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._deselect_all_debloat, btn_type="secondary",
        ).pack(side="left", padx=6)

        self._debloat_count_lbl = ctk.CTkLabel(
            bar, text="", font=(FONT_MONO, 11, "bold"), text_color=COL_TEXT_DIM,
        )
        self._debloat_count_lbl.pack(side="left", padx=8)

        btn = CyberButton(
            bar, text=self.t("btn_apply_debloat"), width=10, height=32,
            command=self.on_debloat, btn_type="primary",
        )
        btn.pack(side="right")
        self._page_busy_widgets.append(btn)

        scroll = ctk.CTkScrollableFrame(tab, fg_color=COL_CARD_2, corner_radius=8, border_width=1, border_color=COL_BORDER)
        scroll.pack(fill="both", expand=True, padx=14, pady=(2, 12))
        scroll.grid_columnconfigure(0, weight=1, uniform="deb")
        scroll.grid_columnconfigure(1, weight=1, uniform="deb")

        self._debloat_vars = []
        for idx, app in enumerate(BLOAT_APPS):
            var = ctk.BooleanVar(value=bool(self._state_debloat.get(app["pattern"], False)))

            def _on_toggle(p=app["pattern"], v=var):
                self._state_debloat[p] = bool(v.get())
                self._update_debloat_counter()

            ctk.CTkCheckBox(
                scroll, text=app[self.lang], variable=var, command=_on_toggle,
                font=(FONT_FAMILY, 12), fg_color=COL_ACCENT,
                hover_color=COL_ACCENT_HOVER, checkmark_color=COL_ON_ACCENT,
                border_color="#2B3F66", text_color=COL_TEXT,
            ).grid(row=idx // 2, column=idx % 2, sticky="w", padx=12, pady=6)
            self._debloat_vars.append((app, var))
        self._update_debloat_counter()

    def _select_all_debloat(self):
        for app, var in self._debloat_vars:
            var.set(True)
            self._state_debloat[app["pattern"]] = True
        self._update_debloat_counter()

    def _deselect_all_debloat(self):
        for app, var in self._debloat_vars:
            var.set(False)
            self._state_debloat[app["pattern"]] = False
        self._update_debloat_counter()

    def on_debloat(self):
        selected = [(app, var) for app, var in self._debloat_vars if var.get()]
        if not selected:
            self.log(self.t("log_none_selected"), "warn")
            return
        if not self._confirm_action(
            self.t("confirm_debloat_title"),
            self.t("confirm_debloat_msg", n=len(selected)),
        ):
            return
        self._run_task(self._task_debloat, selected)

    def _task_debloat(self, selected):
        self.log(self.t("log_deb_start", n=len(selected)), "info")
        for app, _var in selected:
            name = app[self.lang]
            _rc, out = run_powershell(ps_remove_appx(app["pattern"]), timeout=300)
            status = ""
            for line in (l.strip() for l in out.splitlines()):
                if line.startswith("RESULT_"):
                    status = line
                elif line:
                    self.log(f"  {name}: {line}", "raw")
            if status.startswith("RESULT_REMOVED"):
                self.log(self.t("log_deb_removed", name=name), "success")
            elif status.startswith("RESULT_NOT_FOUND"):
                self.log(self.t("log_deb_notfound", name=name), "dim")
            else:
                remaining = status.split(":", 1)[1] if ":" in status else "?"
                self.log(self.t("log_deb_partial", name=name, n=remaining), "warn")
        self.log(self.t("log_deb_done"), "success")

    # ------------------------------------------------------ tab: privacy ---

    def _update_privacy_counter(self):
        lbl = getattr(self, "_privacy_count_lbl", None)
        if lbl is None:
            return
        try:
            if not lbl.winfo_exists():
                return
            n = sum(1 for _it, v in self._privacy_vars if v.get())
            lbl.configure(
                text=f"{n}/{len(self._privacy_vars)}",
                text_color=COL_ACCENT if n > 0 else COL_TEXT_DIM,
            )
        except Exception:
            pass

    def _select_all_privacy(self):
        for item, var in self._privacy_vars:
            var.set(True)
            self._state_privacy[item["key"]] = True
        self._update_privacy_counter()

    def _deselect_all_privacy(self):
        for item, var in self._privacy_vars:
            var.set(False)
            self._state_privacy[item["key"]] = False
        self._update_privacy_counter()

    def _build_privacy_tab(self, tab):
        bar = ctk.CTkFrame(tab, fg_color="transparent", border_width=0)
        bar.pack(fill="x", padx=14, pady=(10, 6))

        CyberButton(
            bar, text=self.t("btn_select_all"), width=10, height=30,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._select_all_privacy, btn_type="secondary",
        ).pack(side="left")
        CyberButton(
            bar, text=self.t("btn_deselect_all"), width=10, height=30,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._deselect_all_privacy, btn_type="secondary",
        ).pack(side="left", padx=6)

        self._privacy_count_lbl = ctk.CTkLabel(
            bar, text="", font=(FONT_MONO, 10, "bold"), text_color=COL_TEXT_DIM,
        )
        self._privacy_count_lbl.pack(side="left", padx=6)

        btn = CyberButton(
            bar, text=self.t("btn_apply_privacy"), width=10, height=30,
            command=self.on_privacy, btn_type="primary",
        )
        btn.pack(side="right")
        btn_restore = CyberButton(
            bar, text=self.t("btn_restore_privacy"), width=10, height=30,
            command=self.on_privacy_restore, btn_type="danger",
        )
        btn_restore.pack(side="right", padx=(0, 6))
        self._page_busy_widgets += [btn, btn_restore]

        scroll = ctk.CTkScrollableFrame(tab, fg_color=COL_BG, corner_radius=8, border_width=1, border_color=COL_BORDER)
        scroll.pack(fill="both", expand=True, padx=14, pady=(2, 12))

        self._privacy_vars = []
        for item in PRIVACY_ITEMS:
            card = ctk.CTkFrame(
                scroll, fg_color=COL_CARD_2, corner_radius=8,
                border_width=1, border_color=COL_BORDER,
            )
            card.pack(fill="x", padx=4, pady=3)
            card.grid_columnconfigure(0, weight=1)

            tag_parts = []
            if item.get("service"):
                tag_parts.append(self.t("badge_service"))
            if item.get("regs"):
                tag_parts.append(self.t("badge_registry"))
            title_text = item["title"][self.lang]
            if tag_parts:
                title_text = f"{title_text}   [{', '.join(tag_parts)}]"

            ctk.CTkLabel(
                card, text=title_text, font=(FONT_FAMILY, 12, "bold"),
                text_color=COL_TEXT, anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=(12, 8), pady=(8, 1))
            ctk.CTkLabel(
                card, text=item["desc"][self.lang], font=(FONT_FAMILY, 11),
                text_color=COL_TEXT_DIM, anchor="w", wraplength=540, justify="left",
            ).grid(row=1, column=0, sticky="w", padx=(12, 8), pady=(0, 8))

            var = ctk.BooleanVar(value=bool(self._state_privacy.get(item["key"], False)))

            def _on_toggle(k=item["key"], v=var):
                self._state_privacy[k] = bool(v.get())
                self._update_privacy_counter()

            ctk.CTkSwitch(
                card, text="", variable=var, width=48, command=_on_toggle,
                progress_color=COL_ACCENT, fg_color="#1E2D4A",
            ).grid(row=0, column=1, rowspan=2, padx=(8, 12), pady=8)
            self._privacy_vars.append((item, var))
        self._update_privacy_counter()

    def on_privacy(self):
        selected = [(item, var) for item, var in self._privacy_vars if var.get()]
        if not selected:
            self.log(self.t("log_none_selected"), "warn")
            return
        self._run_task(self._task_privacy, selected)

    def on_privacy_restore(self):
        selected = [(item, var) for item, var in self._privacy_vars if var.get()]
        if not selected:
            self.log(self.t("log_none_selected"), "warn")
            return
        reg_targets = [(k, v) for item, _ in selected for k, v, _t, _d in item.get("regs", [])]
        svc_targets = [item["service"] for item, _ in selected if item.get("service")]
        proceed, use_defaults = self._ask_restore_defaults_if_needed(
            reg_targets=reg_targets, service_targets=svc_targets
        )
        if not proceed:
            return
        self._run_task(self._task_privacy_restore, selected, use_defaults)

    def _log_service_output(self, out):
        for line in (l.strip() for l in out.splitlines()):
            if not line:
                continue
            if line.startswith("SVC_OK:"):
                self.log(self.t("log_svc_ok", name=line.split(":", 1)[1]), "info")
            elif line.startswith("SVC_ERR:"):
                parts = line.split(":", 2)
                name = parts[1] if len(parts) > 2 else "?"
                err = parts[2] if len(parts) > 2 else line
                self.log(self.t("log_svc_err", name=name, err=err), "error")
            else:
                self.log(line, "raw")

    def _apply_reg_with_backup(self, key, value, rtype, data):
        """Back up initial registry state first; abort write if backup fails."""
        try:
            backup_registry_initial(key, value, target_type=rtype, target_data=data)
        except Exception as exc:
            self.log(self.t("log_backup_err", target=f"{key}\\{value}", err=exc), "error")
            return False
        ok, err = apply_registry_value(key, value, rtype, data)
        if ok:
            self.log(self.t("log_reg_ok", reg_key=key, value=value, data=data), "info")
            return True
        if is_taskbarda_protected_failure(value, ok):
            self.log(self.t("log_taskbarda_blocked"), "warn")
        else:
            self.log(self.t("log_reg_err", reg_key=key, value=value, err=err), "error")
        return False

    def _restore_reg_from_backup(self, key, value, use_windows_defaults=False):
        """Restore a known registry value from backup.json (or explicit Windows defaults if confirmed)."""
        try:
            action, detail = restore_registry_from_backup(key, value, use_windows_defaults=use_windows_defaults)
        except Exception as exc:
            self.log(self.t("log_backup_err", target=f"{key}\\{value}", err=exc), "error")
            return False
        if action == "restored":
            self.log(self.t("log_reg_ok", reg_key=key, value=value, data=detail), "info")
            return True
        if action == "deleted":
            self.log(self.t("log_reg_deleted", reg_key=key, value=value), "info")
            return True
        if action == "no_backup":
            self.log(self.t("log_restore_no_backup", target=f"{key}\\{value}"), "warn")
            return False
        if action == "invalid":
            self.log(self.t("log_restore_invalid", target=f"{key}\\{value}", err=detail), "error")
            return False
        if is_taskbarda_protected_failure(value, False):
            self.log(self.t("log_taskbarda_blocked"), "warn")
        else:
            self.log(self.t("log_reg_err", reg_key=key, value=value, err=detail), "error")
        return False

    def _disable_service_with_backup(self, service_name):
        """Back up initial service state first; abort modification if backup fails."""
        try:
            backup_service_initial(service_name)
        except Exception as exc:
            self.log(self.t("log_backup_err", target=service_name, err=exc), "error")
            return False
        _rc, out = run_powershell(ps_service(service_name, disable=True))
        self._log_service_output(out)
        return True

    def _restore_service_from_backup(self, service_name, use_windows_defaults=False):
        """Restore a known service strictly from backup.json (or explicit Windows defaults if confirmed)."""
        try:
            action, detail = restore_service_from_backup(service_name, use_windows_defaults=use_windows_defaults)
        except Exception as exc:
            self.log(self.t("log_backup_err", target=service_name, err=exc), "error")
            return False
        if action == "restored":
            self._log_service_output(detail)
            return True
        if action == "no_backup":
            self.log(self.t("log_restore_no_backup", target=service_name), "warn")
            return False
        if action == "invalid":
            self.log(self.t("log_restore_invalid", target=service_name, err=detail), "error")
            return False
        self._log_service_output(detail)
        return False

    def _task_privacy(self, selected):
        self.log(self.t("log_priv_start", n=len(selected)), "info")
        for item, _var in selected:
            if item.get("service"):
                self._disable_service_with_backup(item["service"])
            for key, value, rtype, data in item.get("regs", []):
                self._apply_reg_with_backup(key, value, rtype, data)
        self.log(self.t("log_priv_done"), "success")

    def _task_privacy_restore(self, selected, use_windows_defaults=False):
        self.log(self.t("log_priv_restore", n=len(selected)), "info")
        for item, _var in selected:
            if item.get("service"):
                self._restore_service_from_backup(item["service"], use_windows_defaults=use_windows_defaults)
            for key, value, _rtype, _data in item.get("regs", []):
                self._restore_reg_from_backup(key, value, use_windows_defaults=use_windows_defaults)
        self.log(self.t("log_priv_restored"), "success")

    # ---------------------------------------------------------- tab: perf ---

    def _build_perf_tab(self, tab):
        bar = ctk.CTkFrame(tab, fg_color="transparent", border_width=0)
        bar.pack(fill="x", padx=14, pady=(10, 6))
        btn = CyberButton(
            bar, text=self.t("btn_apply_perf"), width=10, height=32,
            command=self.on_perf, btn_type="primary",
        )
        btn.pack(side="right")
        rbtn = CyberButton(
            bar, text=self.t("btn_restore_perf"), width=10, height=32,
            command=self.on_perf_restore, btn_type="danger",
        )
        rbtn.pack(side="right", padx=(0, 8))
        self._page_busy_widgets += [btn, rbtn]

        body = ctk.CTkFrame(tab, fg_color=COL_BG, corner_radius=8, border_width=1, border_color=COL_BORDER)
        body.pack(fill="both", expand=True, padx=14, pady=(2, 12))

        self._perf_vars = []
        rows = (
            ("switch_sysmain", "perf_sysmain_desc", "sysmain"),
            ("switch_wsearch", "perf_wsearch_desc", "wsearch"),
            ("switch_powerplan", "perf_powerplan_desc", "power"),
        )
        for label_key, desc_key, var_key in rows:
            card = ctk.CTkFrame(
                body, fg_color=COL_CARD_2, corner_radius=8,
                border_width=1, border_color=COL_BORDER,
            )
            card.pack(fill="x", padx=10, pady=(10, 0))
            card.grid_columnconfigure(0, weight=1)

            ctk.CTkLabel(
                card, text=self.t(label_key), font=(FONT_FAMILY, 13, "bold"),
                text_color=COL_TEXT, anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=(14, 8), pady=(10, 2))
            ctk.CTkLabel(
                card, text=self.t(desc_key), font=(FONT_FAMILY, 11),
                text_color=COL_TEXT_DIM, anchor="w", wraplength=540, justify="left",
            ).grid(row=1, column=0, sticky="w", padx=(14, 8), pady=(0, 10))

            var = ctk.BooleanVar(value=False)
            if self._state_perf.get(var_key):
                var.set(True)

            def _on_toggle(k=var_key, v=var):
                self._state_perf[k] = bool(v.get())

            ctk.CTkSwitch(
                card, text="", variable=var, width=48, command=_on_toggle,
                progress_color=COL_ACCENT, fg_color="#1E2D4A",
            ).grid(row=0, column=1, rowspan=2, padx=(8, 14), pady=10)
            self._perf_vars.append((var_key, var))

    def on_perf(self):
        keys = [key for key, var in self._perf_vars if var.get()]
        if not keys:
            self.log(self.t("log_none_selected"), "warn")
            return
        self._run_task(self._task_perf, keys, False)

    def on_perf_restore(self):
        proceed, use_defaults = self._ask_restore_defaults_if_needed(
            service_targets=("SysMain", "WSearch"),
            check_power=True,
        )
        if not proceed:
            return
        self._run_task(self._task_perf, ["sysmain", "wsearch", "power"], True, use_defaults)

    def _set_power_plan(self, guid):
        powercfg = system_exe("powercfg.exe")
        rc, _out = run_simple([powercfg, "/setactive", guid])
        if rc == 0:
            return True
        _rc2, out2 = run_simple([powercfg, "-duplicatescheme", guid])
        match = re.search(r"GUID:\s*([0-9a-fA-F]{8}-[0-9a-fA-F-]+)", out2 or "")
        if match:
            rc3, _out3 = run_simple([powercfg, "/setactive", match.group(1)])
            return rc3 == 0
        return False

    def _task_perf(self, keys, restore, use_windows_defaults=False):
        self.log(self.t("log_perf_restore" if restore else "log_perf_start"), "info")
        if "sysmain" in keys:
            if restore:
                if self._restore_service_from_backup("SysMain", use_windows_defaults=use_windows_defaults):
                    if hasattr(self, "_state_perf"):
                        self._state_perf["sysmain"] = False
                    for key, var in getattr(self, "_perf_vars", []):
                        if key == "sysmain":
                            self._post(lambda v=var: v.set(False))
            else:
                self._disable_service_with_backup("SysMain")
        if "wsearch" in keys:
            if restore:
                if self._restore_service_from_backup("WSearch", use_windows_defaults=use_windows_defaults):
                    if hasattr(self, "_state_perf"):
                        self._state_perf["wsearch"] = False
                    for key, var in getattr(self, "_perf_vars", []):
                        if key == "wsearch":
                            self._post(lambda v=var: v.set(False))
            else:
                self._disable_service_with_backup("WSearch")
        if "power" in keys:
            if restore:
                try:
                    saved = (load_system_backup_readonly().get("power_plan") or {}).get("active_guid")
                except Exception as exc:
                    self.log(self.t("log_backup_err", target="power_plan", err=exc), "error")
                else:
                    guid = None
                    if isinstance(saved, str):
                        try:
                            guid = str(uuid.UUID(saved))
                        except ValueError:
                            self.log(self.t("log_restore_invalid", target="power_plan", err=saved), "error")
                    elif use_windows_defaults:
                        guid = BALANCED_GUID
                    else:
                        self.log(self.t("log_restore_no_backup", target="power_plan"), "warn")
                    if guid is not None:
                        if self._set_power_plan(guid):
                            self.log(self.t("log_pp_balanced"), "success")
                        else:
                            self.log(self.t("log_pp_err"), "error")
            else:
                try:
                    backup_power_plan_initial()
                except Exception as exc:
                    self.log(self.t("log_backup_err", target="power_plan", err=exc), "error")
                else:
                    if self._set_power_plan(HIGH_PERF_GUID):
                        self.log(self.t("log_pp_high"), "success")
                    else:
                        self.log(self.t("log_pp_err"), "error")
        self.log(self.t("log_perf_restored" if restore else "log_perf_done"), "success")

    # ---------------------------------------------------- tab: annoyances ---

    def _update_annoyances_counter(self):
        lbl = getattr(self, "_annoy_count_lbl", None)
        if lbl is None:
            return
        try:
            if not lbl.winfo_exists():
                return
            n = sum(1 for _it, v in self._annoyance_vars if v.get())
            lbl.configure(
                text=f"{n}/{len(self._annoyance_vars)}",
                text_color=COL_ACCENT if n > 0 else COL_TEXT_DIM,
            )
        except Exception:
            pass

    def _select_all_annoyances(self):
        for item, var in self._annoyance_vars:
            var.set(True)
            self._state_annoyances[item["key"]] = True
        self._update_annoyances_counter()

    def _deselect_all_annoyances(self):
        for item, var in self._annoyance_vars:
            var.set(False)
            self._state_annoyances[item["key"]] = False
        self._update_annoyances_counter()

    def _build_annoyances_tab(self, tab):
        bar = ctk.CTkFrame(tab, fg_color="transparent", border_width=0)
        bar.pack(fill="x", padx=14, pady=(10, 6))

        CyberButton(
            bar, text=self.t("btn_select_all"), width=10, height=30,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._select_all_annoyances, btn_type="secondary",
        ).pack(side="left")
        CyberButton(
            bar, text=self.t("btn_deselect_all"), width=10, height=30,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._deselect_all_annoyances, btn_type="secondary",
        ).pack(side="left", padx=6)

        self._annoy_count_lbl = ctk.CTkLabel(
            bar, text="", font=(FONT_MONO, 10, "bold"), text_color=COL_TEXT_DIM,
        )
        self._annoy_count_lbl.pack(side="left", padx=6)

        btn_apply = CyberButton(
            bar, text=self.t("btn_apply_annoyances"), width=10, height=30,
            command=self.on_annoyances, btn_type="primary",
        )
        btn_apply.pack(side="right")
        btn_restore = CyberButton(
            bar, text=self.t("btn_restore_annoyances"), width=10, height=30,
            command=self.on_annoyances_restore, btn_type="danger",
        )
        btn_restore.pack(side="right", padx=(0, 6))
        self._page_busy_widgets += [btn_apply, btn_restore]

        scroll = ctk.CTkScrollableFrame(tab, fg_color=COL_BG, corner_radius=8, border_width=1, border_color=COL_BORDER)
        scroll.pack(fill="both", expand=True, padx=14, pady=(2, 12))

        self._annoyance_vars = []
        for item in ANNOYANCE_ITEMS:
            card = ctk.CTkFrame(
                scroll, fg_color=COL_CARD_2, corner_radius=8,
                border_width=1, border_color=COL_BORDER,
            )
            card.pack(fill="x", padx=4, pady=3)
            card.grid_columnconfigure(0, weight=1)

            title_text = item["title"][self.lang]
            if item["key"] == "bing_search":
                title_text = f"{title_text}   [{self.t('badge_explorer_restart')}]"
            elif item["key"] == "widgets":
                title_text = f"{title_text}   [{self.t('badge_win11_protected')}]"

            ctk.CTkLabel(
                card, text=title_text, font=(FONT_FAMILY, 12, "bold"),
                text_color=COL_TEXT, anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=(12, 8), pady=(8, 1))
            ctk.CTkLabel(
                card, text=item["desc"][self.lang], font=(FONT_FAMILY, 11),
                text_color=COL_TEXT_DIM, anchor="w", wraplength=540, justify="left",
            ).grid(row=1, column=0, sticky="w", padx=(12, 8), pady=(0, 8))

            var = ctk.BooleanVar(value=False)
            if self._state_annoyances.get(item["key"]):
                var.set(True)

            def _on_toggle(k=item["key"], v=var):
                self._state_annoyances[k] = bool(v.get())
                self._update_annoyances_counter()

            ctk.CTkSwitch(
                card, text="", variable=var, width=48, command=_on_toggle,
                progress_color=COL_ACCENT, fg_color="#1E2D4A",
            ).grid(row=0, column=1, rowspan=2, padx=(8, 12), pady=8)
            self._annoyance_vars.append((item, var))
        self._update_annoyances_counter()

    def on_annoyances(self):
        selected = [(item, var) for item, var in self._annoyance_vars if var.get()]
        if not selected:
            self.log(self.t("log_none_selected"), "warn")
            return
        if any(item["key"] == "bing_search" for item, _var in selected):
            if not self._confirm_action(
                self.t("confirm_explorer_title"),
                self.t("confirm_explorer_msg"),
            ):
                return
        self._run_task(self._task_annoyances, selected, False)

    def on_annoyances_restore(self):
        selected = [(item, var) for item, var in self._annoyance_vars if var.get()]
        if not selected:
            self.log(self.t("log_none_selected"), "warn")
            return
        reg_targets = [(k, v) for item, _ in selected for k, v, _t, _d in item.get("tweak_regs", [])]
        proceed, use_defaults = self._ask_restore_defaults_if_needed(reg_targets=reg_targets)
        if not proceed:
            return
        if any(item["key"] == "bing_search" for item, _var in selected):
            if not self._confirm_action(
                self.t("confirm_explorer_title"),
                self.t("confirm_explorer_msg"),
            ):
                return
        self._run_task(self._task_annoyances, selected, True, use_defaults)

    def _task_annoyances(self, selected, restore, use_windows_defaults=False):
        key = "log_annoy_restore" if restore else "log_annoy_start"
        self.log(self.t(key, n=len(selected)), "info")
        bing_changed = False
        for item, _var in selected:
            if restore:
                for rkey, rval, _rtype, _rdata in item["tweak_regs"]:
                    if self._restore_reg_from_backup(rkey, rval, use_windows_defaults=use_windows_defaults) and item["key"] == "bing_search":
                        bing_changed = True
            else:
                for rkey, rval, rtype, rdata in item["tweak_regs"]:
                    if self._apply_reg_with_backup(rkey, rval, rtype, rdata) and item["key"] == "bing_search":
                        bing_changed = True
        if bing_changed:
            run_powershell("Stop-Process -Name explorer -Force")
        done_key = "log_annoy_restored" if restore else "log_annoy_done"
        self.log(self.t(done_key), "success")

    # ----------------------------------------------------------- tab: DNS ---

    def _format_dns_latency(self, key, lat, fastest_key):
        if lat is None:
            return "Timeout", COL_ERROR
        is_fastest = (key == fastest_key)
        text = f"{lat:.0f} ms" + (f"  ★ {self.t('dns_fastest_badge')}" if is_fastest else "")
        if lat < 20.0:
            color = COL_SUCCESS
        elif lat < 50.0:
            color = COL_WARN
        else:
            color = COL_ERROR
        return text, color

    def _build_dns_tab(self, tab):
        adapter_bar = ctk.CTkFrame(
            tab, fg_color=COL_BG, corner_radius=8,
            border_width=1, border_color=COL_BORDER,
        )
        adapter_bar.pack(fill="x", padx=14, pady=(10, 6))
        ctk.CTkLabel(adapter_bar, text="●", font=(FONT_FAMILY, 10), text_color=COL_ACCENT).pack(
            side="left", padx=(12, 6), pady=7
        )
        ctk.CTkLabel(
            adapter_bar, text=self.t("dns_adapter_label"),
            font=(FONT_FAMILY, 11, "bold"), text_color=COL_TEXT_DIM,
        ).pack(side="left", padx=(0, 6), pady=7)
        adapter_txt = self._current_adapter if self._current_adapter else self.t("dns_adapter_detecting")
        adapter_col = COL_SUCCESS if self._current_adapter else COL_ACCENT
        self.dns_adapter_label = ctk.CTkLabel(
            adapter_bar, text=adapter_txt,
            font=(FONT_MONO, 11, "bold"), text_color=adapter_col,
        )
        self.dns_adapter_label.pack(side="left", pady=7)

        btn_widget = CyberButton(
            adapter_bar, text="↗ " + self.t("btn_detach_widget"), width=10, height=26,
            font=(FONT_FAMILY, 11, "bold"),
            command=self.open_dns_widget, btn_type="secondary",
        )
        btn_widget.pack(side="right", padx=8, pady=5)

        action_bar = ctk.CTkFrame(tab, fg_color="transparent", border_width=0)
        action_bar.pack(fill="x", padx=14, pady=(0, 6))
        btn_bench = CyberButton(
            action_bar, text=self.t("btn_benchmark_dns"), width=10, height=32,
            command=self.on_benchmark_dns, btn_type="accent_outline",
        )
        btn_bench.pack(side="left")

        btn_apply = CyberButton(
            action_bar, text=self.t("btn_apply_dns"), width=10, height=32,
            command=self.on_apply_dns, btn_type="primary",
        )
        btn_apply.pack(side="right")

        btn_reset = CyberButton(
            action_bar, text=self.t("btn_reset_dns"), width=10, height=32,
            command=self.on_reset_dns, btn_type="danger",
        )
        btn_reset.pack(side="right", padx=(0, 8))
        self._page_busy_widgets += [btn_bench, btn_apply, btn_reset]

        scroll = ctk.CTkScrollableFrame(tab, fg_color=COL_BG, corner_radius=8, border_width=1, border_color=COL_BORDER)
        scroll.pack(fill="both", expand=True, padx=14, pady=(2, 12))

        self._dns_radio_var = ctk.StringVar(value=self._state_dns_key)
        self._dns_latency_labels = {}

        def _on_dns_select():
            self._state_dns_key = self._dns_radio_var.get()

        for srv in DNS_SERVERS:
            card = ctk.CTkFrame(
                scroll, fg_color=COL_CARD_2, corner_radius=8,
                border_width=1, border_color=COL_BORDER,
            )
            card.pack(fill="x", padx=4, pady=3)
            card.grid_columnconfigure(1, weight=1)

            ctk.CTkRadioButton(
                card, text="", variable=self._dns_radio_var, value=srv["key"],
                width=22, command=_on_dns_select,
                fg_color=COL_ACCENT, hover_color=COL_ACCENT_HOVER,
            ).grid(row=0, column=0, rowspan=2, padx=(12, 6), pady=10)

            ctk.CTkLabel(
                card, text=f"{srv['name']}   ({srv['primary']}  /  {srv['secondary']})",
                font=(FONT_FAMILY, 12, "bold"), text_color=COL_TEXT, anchor="w",
            ).grid(row=0, column=1, sticky="w", padx=(2, 8), pady=(8, 1))
            ctk.CTkLabel(
                card, text=srv["desc"][self.lang], font=(FONT_FAMILY, 11),
                text_color=COL_TEXT_DIM, anchor="w", wraplength=390, justify="left",
            ).grid(row=1, column=1, sticky="w", padx=(2, 8), pady=(0, 8))

            cached = self._dns_results_cache.get(srv["key"], "MISSING")
            if cached != "MISSING":
                lat_txt, lat_col = self._format_dns_latency(srv["key"], cached, self._dns_fastest_key)
            else:
                lat_txt, lat_col = "— ms", COL_TEXT_DIM

            lat_lbl = ctk.CTkLabel(
                card, text=lat_txt, font=(FONT_MONO, 12, "bold"),
                text_color=lat_col, width=130, anchor="e",
            )
            lat_lbl.grid(row=0, column=2, rowspan=2, padx=(6, 14), pady=10)
            self._dns_latency_labels[srv["key"]] = lat_lbl

        self.after(200, self._detect_dns_adapter)

    def _detect_dns_adapter(self):
        def worker():
            adapter = get_active_network_adapter()
            self._current_adapter = adapter

            def _apply():
                lbl = getattr(self, "dns_adapter_label", None)
                if lbl is not None and lbl.winfo_exists():
                    lbl.configure(
                        text=adapter if adapter else self.t("dns_adapter_none"),
                        text_color=COL_SUCCESS if adapter else COL_WARN,
                    )

            self._post(_apply)

        threading.Thread(target=worker, daemon=True).start()

    def on_benchmark_dns(self):
        self._run_task(self._task_benchmark_dns)

    def _task_benchmark_dns(self):
        self.log(self.t("log_dns_bench_start"), "info")
        results = {}

        def _set_lbl(key, text, color):
            lbl = getattr(self, "_dns_latency_labels", {}).get(key)
            if lbl is not None:
                try:
                    if lbl.winfo_exists():
                        lbl.configure(text=text, text_color=color)
                except Exception:
                    pass

        for srv in DNS_SERVERS:
            self._post(lambda k=srv["key"]: _set_lbl(k, self.t("dns_latency_measuring"), COL_TEXT_DIM))

            lat = measure_dns_latency(srv["primary"], timeout=1.5, iterations=3)
            results[srv["key"]] = lat
            self._dns_results_cache[srv["key"]] = lat

            if lat is not None:
                self.log(self.t("log_dns_bench_res", name=srv["name"], ip=srv["primary"], ms=f"{lat:.1f}"), "info")
            else:
                self.log(self.t("log_dns_bench_fail", name=srv["name"], ip=srv["primary"]), "warn")

        # Find fastest valid latency
        valid = {k: v for k, v in results.items() if v is not None}
        fastest_key = min(valid, key=valid.get) if valid else None
        self._dns_fastest_key = fastest_key

        for srv in DNS_SERVERS:
            k = srv["key"]
            text, color = self._format_dns_latency(k, results.get(k), fastest_key)
            self._post(lambda k=k, t=text, c=color: _set_lbl(k, t, c))

        if fastest_key and valid.get(fastest_key) is not None:
            fastest_srv = next(s for s in DNS_SERVERS if s["key"] == fastest_key)
            self._state_dns_key = fastest_key
            self._post(lambda k=fastest_key: self._dns_radio_var.set(k) if hasattr(self, "_dns_radio_var") else None)
            self.log(self.t("log_dns_bench_done", name=fastest_srv["name"], ms=f"{valid[fastest_key]:.1f}"), "success")

    def on_apply_dns(self):
        selected_key = self._dns_radio_var.get()
        self._run_task(self._task_apply_dns, selected_key)

    def _task_apply_dns(self, selected_key):
        adapter = get_active_network_adapter()
        if not adapter:
            self.log(self.t("log_dns_no_adapter"), "error")
            return

        srv = next((s for s in DNS_SERVERS if s["key"] == selected_key), DNS_SERVERS[0])

        self.log(self.t("log_dns_applying", adapter=adapter, name=srv["name"], p=srv["primary"], s=srv["secondary"]), "info")
        ok, err = apply_dns_for_adapter(adapter, srv["primary"], srv["secondary"])
        if ok:
            self.log(self.t("log_dns_applied"), "success")
        else:
            self.log(self.t("log_dns_err", err=err), "error")

    def on_reset_dns(self):
        self._run_task(self._task_reset_dns)

    def _task_reset_dns(self):
        adapter = get_active_network_adapter()
        if not adapter:
            self.log(self.t("log_dns_no_adapter"), "error")
            return

        self.log(self.t("log_dns_resetting", adapter=adapter), "info")
        ok, err = reset_dns_for_adapter(adapter)
        if ok:
            self.log(self.t("log_dns_reset"), "success")
        else:
            self.log(self.t("log_dns_err", err=err), "error")

    # ------------------------------------------------- tab: App Installer ---

    def _update_apps_counter(self):
        lbl = getattr(self, "_apps_count_lbl", None)
        if lbl is None:
            return
        try:
            if not lbl.winfo_exists():
                return
            n = sum(1 for _a, v in self._app_vars if v.get())
            lbl.configure(
                text=self.t("selected_count", n=n, total=len(self._app_vars)),
                text_color=COL_ACCENT if n > 0 else COL_TEXT_DIM,
            )
        except Exception:
            pass

    def _build_apps_tab(self, tab):
        bar = ctk.CTkFrame(tab, fg_color="transparent", border_width=0)
        bar.pack(fill="x", padx=14, pady=(10, 6))

        CyberButton(
            bar, text=self.t("btn_select_all"), width=10, height=30,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._select_all_apps, btn_type="secondary",
        ).pack(side="left")
        CyberButton(
            bar, text=self.t("btn_deselect_all"), width=10, height=30,
            font=(FONT_FAMILY, 11, "bold"),
            command=self._deselect_all_apps, btn_type="secondary",
        ).pack(side="left", padx=6)

        self._apps_count_lbl = ctk.CTkLabel(
            bar, text="", font=(FONT_MONO, 11, "bold"), text_color=COL_TEXT_DIM,
        )
        self._apps_count_lbl.pack(side="left", padx=8)

        btn = CyberButton(
            bar, text=self.t("btn_install_apps"), width=10, height=32,
            command=self.on_install_apps, btn_type="primary",
        )
        btn.pack(side="right")
        self._page_busy_widgets.append(btn)

        scroll = ctk.CTkScrollableFrame(tab, fg_color=COL_BG, corner_radius=8, border_width=1, border_color=COL_BORDER)
        scroll.pack(fill="both", expand=True, padx=14, pady=(2, 12))
        scroll.grid_columnconfigure(0, weight=1, uniform="appcol")
        scroll.grid_columnconfigure(1, weight=1, uniform="appcol")

        self._app_vars = []
        grid_row = 0
        for cat in APP_PACKAGES:
            ctk.CTkLabel(
                scroll, text=self.t(cat["category"]), font=(FONT_FAMILY, 12, "bold"),
                text_color=COL_ACCENT, anchor="w",
            ).grid(row=grid_row, column=0, columnspan=2, sticky="w", padx=6, pady=(10 if grid_row > 0 else 4, 3))
            grid_row += 1

            for idx, app in enumerate(cat["apps"]):
                r = grid_row + (idx // 2)
                c = idx % 2
                card = ctk.CTkFrame(
                    scroll, fg_color=COL_CARD_2, corner_radius=8,
                    border_width=1, border_color=COL_BORDER,
                )
                card.grid(row=r, column=c, sticky="ew", padx=4, pady=3)
                card.grid_columnconfigure(1, weight=1)

                var = ctk.BooleanVar(value=bool(self._state_apps.get(app["id"], False)))

                def _on_toggle(pid=app["id"], v=var):
                    self._state_apps[pid] = bool(v.get())
                    self._update_apps_counter()

                ctk.CTkCheckBox(
                    card, text="", variable=var, width=22, command=_on_toggle,
                    fg_color=COL_ACCENT, hover_color=COL_ACCENT_HOVER,
                    checkmark_color=COL_ON_ACCENT, border_color="#2B3F66",
                ).grid(row=0, column=0, rowspan=2, padx=(10, 4), pady=8)

                ctk.CTkLabel(
                    card, text=app["name"], font=(FONT_FAMILY, 12, "bold"),
                    text_color=COL_TEXT, anchor="w",
                ).grid(row=0, column=1, sticky="w", padx=(2, 8), pady=(6, 0))
                ctk.CTkLabel(
                    card, text=f"{app['desc']}  •  {app['id']}",
                    font=(FONT_FAMILY, 10), text_color=COL_TEXT_DIM,
                    anchor="w", wraplength=245, justify="left",
                ).grid(row=1, column=1, sticky="w", padx=(2, 8), pady=(0, 6))

                self._app_vars.append((app, var))
            grid_row += (len(cat["apps"]) + 1) // 2
        self._update_apps_counter()

    def _select_all_apps(self):
        for app, var in self._app_vars:
            var.set(True)
            self._state_apps[app["id"]] = True
        self._update_apps_counter()

    def _deselect_all_apps(self):
        for app, var in self._app_vars:
            var.set(False)
            self._state_apps[app["id"]] = False
        self._update_apps_counter()

    def on_install_apps(self):
        selected = [app for app, var in self._app_vars if var.get()]
        if not selected:
            self.log(self.t("log_none_selected"), "warn")
            return
        self._run_task(self._task_install_apps, selected)

    def _task_install_apps(self, selected):
        winget_path = resolve_winget()
        if not winget_path:
            self.log(self.t("log_winget_missing"), "error")
            return

        self.log(self.t("log_apps_start", n=len(selected)), "info")
        for app in selected:
            name = app["name"]
            pkg_id = app["id"]
            self.log(self.t("log_app_start", name=name, id=pkg_id), "info")

            try:
                rc, timed_out, output_lines = run_winget_install(
                    winget_path,
                    pkg_id,
                    on_line=lambda line, n=name: self.log(f"  [{n}] {line}", "raw"),
                    timeout=600,
                )
                if timed_out:
                    self.log(self.t("log_app_timeout", name=name), "warn")
                    if is_msi_service_running():
                        self.log(self.t("log_apps_msi_abort"), "error")
                        return
                elif rc == 0:
                    self.log(self.t("log_app_ok", name=name), "success")
                elif is_winget_already_installed(rc, output_lines):
                    self.log(self.t("log_app_already", name=name), "info")
                else:
                    self.log(self.t("log_app_warn", rc=rc, name=name), "warn")
            except Exception as exc:
                self.log(f"  [{name}] Error: {exc}", "error")

        self.log(self.t("log_apps_done"), "success")

    # --------------------------------------------------------- tab: clean ---

    def _build_clean_tab(self, tab):
        bar = ctk.CTkFrame(tab, fg_color="transparent", border_width=0)
        bar.pack(fill="x", padx=14, pady=(10, 6))

        self.freed_label = ctk.CTkLabel(
            bar, text=self._last_freed_text, font=(FONT_MONO, 13, "bold"),
            text_color=COL_SUCCESS,
        )
        self.freed_label.pack(side="left", padx=4)

        btn = CyberButton(
            bar, text=self.t("btn_clean"), width=10, height=32,
            command=self.on_clean, btn_type="primary",
        )
        btn.pack(side="right")

        btn_widget = CyberButton(
            bar, text="↗ " + self.t("btn_detach_widget"), width=10, height=32,
            font=(FONT_FAMILY, 11, "bold"),
            command=self.open_junk_widget, btn_type="accent_outline",
        )
        btn_widget.pack(side="right", padx=(0, 8))
        self._page_busy_widgets.append(btn)

        body = ctk.CTkFrame(tab, fg_color=COL_BG, corner_radius=8, border_width=1, border_color=COL_BORDER)
        body.pack(fill="both", expand=True, padx=14, pady=(2, 12))

        self._clean_vars = []
        rows = (
            ("switch_user_temp", "clean_user_temp_desc", "user_temp"),
            ("switch_win_temp", "clean_win_temp_desc", "win_temp"),
            ("switch_dns", "clean_dns_desc", "dns"),
            ("switch_shader", "clean_shader_desc", "shader"),
        )
        for label_key, desc_key, var_key in rows:
            card = ctk.CTkFrame(
                body, fg_color=COL_CARD_2, corner_radius=8,
                border_width=1, border_color=COL_BORDER,
            )
            card.pack(fill="x", padx=8, pady=(6, 0))
            card.grid_columnconfigure(0, weight=1)

            ctk.CTkLabel(
                card, text=self.t(label_key), font=(FONT_FAMILY, 12, "bold"),
                text_color=COL_TEXT, anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=(12, 8), pady=(6, 0))
            ctk.CTkLabel(
                card, text=self.t(desc_key), font=(FONT_FAMILY, 11),
                text_color=COL_TEXT_DIM, anchor="w", wraplength=540, justify="left",
            ).grid(row=1, column=0, sticky="w", padx=(12, 8), pady=(0, 6))

            var = ctk.BooleanVar(value=bool(self._state_clean.get(var_key, True)))

            def _on_toggle(k=var_key, v=var):
                self._state_clean[k] = bool(v.get())

            ctk.CTkSwitch(
                card, text="", variable=var, width=48, command=_on_toggle,
                progress_color=COL_ACCENT, fg_color="#1E2D4A",
            ).grid(row=0, column=1, rowspan=2, padx=(8, 12), pady=6)
            self._clean_vars.append((var_key, var))

    def on_clean(self):
        keys = [key for key, var in self._clean_vars if var.get()]
        if not keys:
            self.log(self.t("log_none_selected"), "warn")
            return
        if not self._confirm_action(
            self.t("confirm_clean_title"),
            self.t("confirm_clean_msg"),
        ):
            return
        self._run_task(self._task_clean, keys)

    def _task_clean(self, keys):
        self.log(self.t("log_clean_start"), "info")
        total = 0

        def report_total():
            txt = self.t("label_freed", size=fmt_bytes(total))
            self._last_freed_text = txt

            def _upd():
                lbl = getattr(self, "freed_label", None)
                if lbl is not None and lbl.winfo_exists():
                    lbl.configure(text=txt)

            self._post(_upd)

        groups = []
        if "user_temp" in keys:
            user_dirs = get_junk_temp_targets(include_user=True, include_win=False)
            if user_dirs:
                groups.append(("clean_user_temp", user_dirs, TEMP_MIN_AGE_SECONDS, True))
        if "win_temp" in keys:
            win_dirs = get_junk_temp_targets(include_user=False, include_win=True)
            if win_dirs:
                groups.append(("clean_win_temp", win_dirs, TEMP_MIN_AGE_SECONDS, True))
        if "shader" in keys:
            dirs = shader_cache_dirs()
            if dirs:
                groups.append(("clean_shader", dirs, 0, False))
            else:
                self.log(self.t("log_shader_none"), "dim")

        for name_key, dirs, min_age, is_temp in groups:
            self.log(self.t("log_clean_target", name=self.t(name_key)), "info")
            for directory in dirs:
                freed, removed, failed = clean_directory(directory, min_age_seconds=min_age, is_temp=is_temp)
                total += freed
                report_total()
                self.log(self.t("log_clean_result", path=directory, size=fmt_bytes(freed),
                                files=removed, failed=failed),
                         "success" if freed > 0 else "dim")

        if "dns" in keys:
            rc, out = run_simple([system_exe("ipconfig.exe"), "/flushdns"])
            if rc == 0:
                self.log(self.t("log_dns_ok"), "success")
            else:
                self.log((out or "ipconfig /flushdns failed").strip(), "error")

        self.log(self.t("log_clean_done", size=fmt_bytes(total)), "success")

    # ---------------------------------------------------- tab: startup -----

    def _build_startup_tab(self, tab):
        bar = ctk.CTkFrame(tab, fg_color="transparent", border_width=0)
        bar.pack(fill="x", padx=14, pady=(10, 6))
        self.startup_status_label = ctk.CTkLabel(
            bar, text="…", font=(FONT_MONO, 11, "bold"), text_color=COL_ACCENT,
        )
        self.startup_status_label.pack(side="left", padx=4)
        btn = CyberButton(
            bar, text=self.t("btn_refresh"), width=10, height=32,
            command=self.on_startup_refresh, btn_type="accent_outline",
        )
        btn.pack(side="right")
        self._page_busy_widgets.append(btn)

        self.startup_scroll = ctk.CTkScrollableFrame(
            tab, fg_color=COL_BG, corner_radius=8, border_width=1, border_color=COL_BORDER,
        )
        self.startup_scroll.pack(fill="both", expand=True, padx=14, pady=(2, 12))
        self._startup_switches = []
        if self._startup_items_cache is not None:
            self._populate_startup_rows(self._startup_items_cache)
        else:
            self._startup_loaded = False
            self._populate_startup_rows([])

    def _populate_startup_rows(self, items):
        self._startup_items_cache = list(items)
        scroll = getattr(self, "startup_scroll", None)
        if scroll is None or not scroll.winfo_exists():
            return
        for widget in scroll.winfo_children():
            widget.destroy()
        self._startup_switches = []
        if not items:
            ctk.CTkLabel(
                scroll, text=self.t("startup_empty"),
                font=(FONT_FAMILY, 12), text_color=COL_TEXT_DIM,
            ).pack(pady=18)
        for item in items:
            card = ctk.CTkFrame(
                scroll, fg_color=COL_CARD_2, corner_radius=8,
                border_width=1, border_color=COL_BORDER,
            )
            card.pack(fill="x", padx=4, pady=3)
            card.grid_columnconfigure(0, weight=1)

            ctk.CTkLabel(
                card, text=item["name"], font=(FONT_FAMILY, 12, "bold"),
                text_color=COL_TEXT if not item["disabled"] else COL_TEXT_DIM,
                anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=(12, 8), pady=(8, 1))
            ctk.CTkLabel(
                card, text=item["command"], font=(FONT_MONO, 10),
                text_color=COL_TEXT_DIM, anchor="w", wraplength=460, justify="left",
            ).grid(row=1, column=0, sticky="w", padx=(12, 8), pady=(0, 8))

            source = item["source"] if item["source"] != "Folder" else self.t("src_folder")
            ctk.CTkLabel(
                card, text=source, font=(FONT_MONO, 10, "bold"),
                text_color=COL_ACCENT if not item["disabled"] else COL_TEXT_DIM,
            ).grid(row=0, column=1, rowspan=2, padx=(6, 8), pady=8)

            var = ctk.BooleanVar(value=not item["disabled"])
            switch = ctk.CTkSwitch(
                card, text="", variable=var, width=48,
                progress_color=COL_ACCENT, fg_color="#1E2D4A",
                command=lambda it=item, v=var: self.on_startup_toggle(it, v),
            )
            switch.grid(row=0, column=2, rowspan=2, padx=(4, 12), pady=8)
            self._startup_switches.append(switch)
        disabled_count = sum(1 for it in items if it["disabled"])
        lbl = getattr(self, "startup_status_label", None)
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(text=self.t("startup_status", n=len(items), d=disabled_count))

    def on_startup_refresh(self):
        if self.busy or self._task_lock.locked():
            self._pending_startup_refresh = True
            self.log(self.t("log_busy"), "warn")
            return
        self._pending_startup_refresh = False
        self._run_task(self._task_startup_refresh)

    def _task_startup_refresh(self):
        self.log(self.t("log_startup_scan"), "info")
        items = scan_startup_items()
        self._startup_loaded = True
        self._startup_items_cache = list(items)
        self.log(self.t("log_startup_scan_done", n=len(items)), "dim")
        self._post(lambda: self._populate_startup_rows(items))

    def on_startup_toggle(self, item, var=None):
        started = self._run_task(self._task_startup_toggle, item, var)
        if not started and var is not None:
            var.set(not item["disabled"])

    def _task_startup_toggle(self, item, var=None):
        disable = not item["disabled"]
        try:
            if item["source"] == "Folder":
                startup_toggle_folder(item, disable)
            else:
                startup_toggle_registry(item, disable)
            key = "log_startup_disable" if disable else "log_startup_enable"
            self.log(self.t(key, name=item["name"], source=item["source"]), "success")
        except Exception as exc:
            self.log(self.t("log_startup_err", name=item["name"], err=exc), "error")
            if var is not None:
                expected = not item["disabled"]
                self._post(lambda v=var, val=expected: v.set(val))
        try:
            items = scan_startup_items()
            self._startup_loaded = True
            self._startup_items_cache = list(items)
            self._post(lambda: self._populate_startup_rows(items))
        except Exception as exc:
            self.log(self.t("log_startup_err", name=item["name"], err=exc), "error")

    # -------------------------------------------------- restore point ------

    def on_restore_point(self):
        self._run_task(self._task_restore_point)

    def _task_restore_point(self):
        self.log(self.t("log_rp_start"), "info")
        rc, out = run_powershell(ps_restore_point(), timeout=300)
        status, detail, raw_lines = parse_restore_point_output(rc, out)
        for line in raw_lines:
            self.log(line, "raw")
        if status == "ok":
            self.log(self.t("log_rp_ok"), "success")
        elif status == "skipped":
            self.log(self.t("log_rp_skipped", reason=detail), "warn")
        else:
            self.log(self.t("log_rp_err", err=detail), "error")


def main():
    if os.name != "nt":
        sys.exit(f"{APP_NAME} only runs on Windows.")

    if not is_admin():
        if relaunch_elevated():
            sys.exit(0)
        ctypes.windll.user32.MessageBoxW(
            0,
            "WinExhale requires administrator privileges.\n\n"
            "WinExhale nécessite des privilèges administrateur.",
            APP_NAME, 0x00000010)
        sys.exit(1)

    # Apply a single DPI scale computed once at startup without CTk's 100 ms polling loop
    configure_startup_dpi_scaling()

    ctk.set_appearance_mode("dark")
    _theme_path = find_resource("winexhale_theme.json") or "winexhale_theme.json"
    ctk.set_default_color_theme(_theme_path)
    app = WinExhaleApp()
    app.mainloop()


if __name__ == "__main__":
    main()
