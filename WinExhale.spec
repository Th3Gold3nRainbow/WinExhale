# -*- mode: python ; coding: utf-8 -*-
# WinExhale — PyInstaller Standalone Executable Specification

import pathlib
import re

_main_src = pathlib.Path(SPECPATH, 'main.py').read_text(encoding='utf-8')
_ver_match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', _main_src, re.MULTILINE)
if not _ver_match:
    raise RuntimeError("APP_VERSION not found in main.py")
APP_VERSION = _ver_match.group(1)

pathlib.Path(DISTPATH).mkdir(parents=True, exist_ok=True)
pathlib.Path(DISTPATH, 'version.iss').write_text(
    f'#define MyAppVersion "{APP_VERSION}"\n',
    encoding='utf-8',
)

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('app_logo.png', '.'), ('app_icon.ico', '.'), ('winexhale_theme.json', '.')],
    hiddenimports=['pywinstyles'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=f'WinExhale_v{APP_VERSION}_Portable',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
    icon=['app_icon.ico'],
)
