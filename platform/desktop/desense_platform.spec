# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Desense Platform desktop app."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

DESKTOP = Path(SPECPATH)
PLATFORM = DESKTOP.parent
REPO = PLATFORM.parent
BACKEND = PLATFORM / "backend"
FRONTEND_DIST = PLATFORM / "frontend" / "dist"

block_cipher = None

datas = [
    (str(FRONTEND_DIST), "frontend/dist"),
    (str(PLATFORM / "config"), "config"),
    (str(REPO / "bandlist"), "bandlist"),
]

emc_apk = REPO / "EMC_Test.apk"
if emc_apk.is_file():
    datas.append((str(emc_apk), "."))

hiddenimports = collect_submodules("uvicorn")
hiddenimports += collect_submodules("fastapi")
hiddenimports += collect_submodules("starlette")
hiddenimports += collect_submodules("sqlalchemy")
hiddenimports += collect_submodules("pydantic")
hiddenimports += collect_submodules("openpyxl")
hiddenimports += collect_submodules("app")
hiddenimports += [
    "app.instruments.drivers.callbox.cmw500",
    "app.instruments.drivers.callbox.mt8821c",
    "webview",
    "clr",
]

a = Analysis(
    [str(DESKTOP / "launcher.py")],
    pathex=[str(BACKEND)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="DS_Platform_V3",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)












