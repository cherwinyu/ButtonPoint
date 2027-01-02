# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the standalone macOS ButtonPoint.app bundle.

Bundles:
- Embedded Python 3.12 runtime + PySide6-Essentials (Qt 6 / QML / QtQuickControls2 / QtSvg / QtWidgets)
- Shared ``motedeck`` core + QML UI tree + device profiles + remote photos + skin templates + docs
- Native macOS host modules (``buttonpoint_macos``) + 4-state monochrome menubar SVG icons
"""

from __future__ import annotations

import os
from pathlib import Path

block_cipher = None

SPEC_DIR = Path(SPECPATH).resolve()
MACOS_DIR = SPEC_DIR.parent
REPO_ROOT = MACOS_DIR.parents[1]
RC003_ROOT = REPO_ROOT / "apps" / "windows" / "rc003"
RC003_SRC = RC003_ROOT / "src"
MACOS_SRC = MACOS_DIR / "src"
LAUNCHER = MACOS_DIR / "launcher.py"

VERSION_FILE = RC003_SRC / "motedeck" / "VERSION"
QML_SOURCE_DIR = RC003_SRC / "motedeck" / "qml"
APP_ICON_DIR = RC003_SRC / "motedeck" / "assets" / "icons"
DEVICE_PROFILES_DIR = REPO_ROOT / "device-profiles"
REMOTE_PHOTO = REPO_ROOT / "Resources" / "RC003-remote-photo.png"
MENUBAR_ASSETS_DIR = REPO_ROOT / "skin-spec" / "apple-assets" / "menubar"
MENUBAR_STATES = ("idle", "active", "attention", "stopped")

if not LAUNCHER.is_file():
    raise SystemExit(f"Missing macOS launcher script: {LAUNCHER}")
if not (QML_SOURCE_DIR / "main.qml").is_file():
    raise SystemExit(f"Missing shared QML entrypoint: {QML_SOURCE_DIR / 'main.qml'}")

datas: list[tuple[str, str]] = [
    (str(VERSION_FILE), "motedeck"),
    (str(QML_SOURCE_DIR), "motedeck_qml"),
    (str(DEVICE_PROFILES_DIR), "device-profiles"),
]

if REMOTE_PHOTO.is_file():
    datas.append((str(REMOTE_PHOTO), "Resources"))
if APP_ICON_DIR.is_dir():
    datas.append((str(APP_ICON_DIR), "app_icons"))

_phone_catalog = RC003_SRC / "motedeck" / "mobile_controller" / "shared" / "action_catalog" / "actions.json"
if _phone_catalog.is_file():
    datas.append((str(_phone_catalog), "motedeck/mobile_controller/shared/action_catalog"))

for _skin_file in (
    RC003_SRC / "motedeck" / "assets" / "skin-spec" / "registry-v1.json",
    REPO_ROOT / "skin-spec" / "bundled" / "ButtonPoint-Skin-Template-Windows.zip",
    REPO_ROOT / "skin-spec" / "bundled" / "ButtonPoint-Skin-Template-Android.zip",
):
    if _skin_file.is_file():
        datas.append((str(_skin_file), "motedeck/assets/skin-spec"))

for _state in MENUBAR_STATES:
    _svg = MENUBAR_ASSETS_DIR / f"buttonpoint-menubar-{_state}.svg"
    if not _svg.is_file():
        raise SystemExit(f"Missing menubar SVG asset: {_svg}")
    datas.append((str(_svg), "menubar"))

for _doc_rel in (
    "README.md",
    "LICENSE.md",
    "apps/windows/rc003/README.md",
    "apps/windows/rc003/ATTRIBUTION.md",
):
    _doc_path = REPO_ROOT / _doc_rel
    if _doc_path.is_file():
        datas.append((str(_doc_path), str(Path("buttonpoint_docs") / Path(_doc_rel).parent)))


def _discover_package_modules(pkg_root: Path, pkg_name: str) -> list[str]:
    found: list[str] = []
    for py_file in sorted(pkg_root.rglob("*.py")):
        rel = py_file.relative_to(pkg_root)
        if "__pycache__" in rel.parts:
            continue
        parts = list(rel.parts)
        if parts[-1] == "__init__.py":
            mod_parts = [pkg_name, *parts[:-1]]
        else:
            mod_parts = [pkg_name, *parts[:-1], rel.stem]
        found.append(".".join(mod_parts))
    return found


hiddenimports = sorted(
    set(
        _discover_package_modules(RC003_SRC / "motedeck", "motedeck")
        + _discover_package_modules(MACOS_SRC / "buttonpoint_macos", "buttonpoint_macos")
        + [
            "PySide6.QtCore",
            "PySide6.QtGui",
            "PySide6.QtNetwork",
            "PySide6.QtQml",
            "PySide6.QtQuick",
            "PySide6.QtQuickControls2",
            "PySide6.QtSvg",
            "PySide6.QtWidgets",
            "PIL",
            "PIL.Image",
        ]
    )
)

excludes = [
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "winrt",
    "frida",
    "uiautomation",
    "comtypes",
    "tkinter",
    "_tkinter",
]

a = Analysis(
    [str(LAUNCHER)],
    pathex=[str(RC003_SRC), str(MACOS_SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

_UNUSED_QT_TOKENS = (
    "QtWebEngine",
    "QtPdf",
    "Qt3D",
    "QtCharts",
    "QtDataVisualization",
    "QtGraphs",
)


def _keep_entry(entry: tuple) -> bool:
    target = str(entry[0])
    return not any(tok in target for tok in _UNUSED_QT_TOKENS)


a.binaries = [e for e in a.binaries if _keep_entry(e)]
a.datas = [e for e in a.datas if _keep_entry(e)]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ButtonPoint",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ButtonPoint",
)

_mac_icon = os.environ.get("BUTTONPOINT_MACOS_ICON", "").strip() or None
app = BUNDLE(
    coll,
    name="ButtonPoint.app",
    icon=_mac_icon,
    bundle_identifier="io.github.cherwinyu.buttonpoint.macos",
)
