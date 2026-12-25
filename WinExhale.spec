# -*- mode: python ; coding: utf-8 -*-
# WinExhale v1.3.1 — PyInstaller Standalone Executable Specification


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
    name='WinExhale',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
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
