#!/usr/bin/env python3
"""Build an ad-hoc signed ButtonPoint.app and .dmg in cloud CI (no Apple Developer account).

When ``APPLE_SIGNING_IDENTITY`` is set (Phase 3), uses that Developer ID
certificate instead of ad-hoc ``-`` signing. Optional notarization runs only
when ``APPLE_NOTARY_PROFILE`` is also configured.

DMG staging incorporates ``skin-spec/apple-assets/macos-dmg/dmg-layout-v1.json``
and ``dmg-background@2x.png`` along with the ``/Applications`` drop symlink.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
MACOS_DIR = REPO_ROOT / "apps/macos"
DMG_ASSETS_DIR = REPO_ROOT / "skin-spec/apple-assets/macos-dmg"
MENUBAR_ASSETS_DIR = REPO_ROOT / "skin-spec/apple-assets/menubar"
MENUBAR_STATES = ("idle", "active", "attention", "stopped")
VERSION_FILE = REPO_ROOT / "apps/windows/rc003/src/motedeck/VERSION"


def read_version() -> str:
    return VERSION_FILE.read_text(encoding="utf-8").strip()


def load_dmg_layout() -> dict:
    layout_path = DMG_ASSETS_DIR / "dmg-layout-v1.json"
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    bg_path = DMG_ASSETS_DIR / "dmg-background@2x.png"
    if not bg_path.is_file():
        raise FileNotFoundError(f"Missing DMG background asset: {bg_path}")
    return layout


def render_info_plist(version: str) -> bytes:
    template = (MACOS_DIR / "Info.plist.template").read_text(encoding="utf-8")
    rendered = template.replace("${BUTTONPOINT_VERSION}", version).encode("utf-8")
    plistlib.loads(rendered)
    return rendered


def build_app_bundle(output_dir: Path) -> Path:
    version = read_version()
    app_path = output_dir / "ButtonPoint.app"
    if app_path.exists():
        shutil.rmtree(app_path)

    contents = app_path / "Contents"
    macos_bin = contents / "MacOS"
    resources = contents / "Resources"
    python_pkg = resources / "python"
    for d in (macos_bin, resources, python_pkg):
        d.mkdir(parents=True, exist_ok=True)

    (contents / "Info.plist").write_bytes(render_info_plist(version))
    shutil.copy2(MACOS_DIR / "entitlements.plist", resources / "entitlements.plist")
    shutil.copytree(
        MACOS_DIR / "src/buttonpoint_macos",
        python_pkg / "buttonpoint_macos",
    )
    shutil.copy2(
        REPO_ROOT / "apps/windows/rc003/src/motedeck/platform_contracts.py",
        python_pkg / "platform_contracts.py",
    )
    shutil.copy2(MACOS_DIR / "runtime_check.py", resources / "runtime_check.py")
    menubar_out = resources / "menubar"
    menubar_out.mkdir(parents=True, exist_ok=True)
    for state in MENUBAR_STATES:
        svg_src = MENUBAR_ASSETS_DIR / f"buttonpoint-menubar-{state}.svg"
        if not svg_src.is_file():
            raise FileNotFoundError(f"Missing menubar icon asset: {svg_src}")
        shutil.copy2(svg_src, menubar_out / svg_src.name)

    launcher = macos_bin / "ButtonPoint"
    launcher.write_text(
        "#!/bin/sh\n"
        'DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"\n'
        'exec /usr/bin/env python3 "$DIR/runtime_check.py" "$@"\n',
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return app_path


def stage_dmg_folder(app_path: Path, staging_dir: Path) -> tuple[Path, dict]:
    layout = load_dmg_layout()
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)

    shutil.copytree(app_path, staging_dir / "ButtonPoint.app", symlinks=True)
    applications_link = staging_dir / "Applications"
    applications_link.symlink_to("/Applications")

    bg_dir = staging_dir / ".background"
    bg_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DMG_ASSETS_DIR / "dmg-background@2x.png", bg_dir / "dmg-background@2x.png")
    shutil.copy2(DMG_ASSETS_DIR / "dmg-layout-v1.json", bg_dir / "dmg-layout-v1.json")
    return staging_dir, layout


def sign_and_verify_macos(app_path: Path) -> None:
    identity = os.environ.get("APPLE_SIGNING_IDENTITY", "-").strip() or "-"
    entitlements = MACOS_DIR / "entitlements.plist"
    cmd = [
        "codesign",
        "--force",
        "--deep",
        "--sign",
        identity,
        "--entitlements",
        str(entitlements),
    ]
    if identity != "-":
        cmd.extend(["--options", "runtime", "--timestamp"])
    cmd.append(str(app_path))
    subprocess.run(cmd, check=True)
    subprocess.run(
        ["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app_path)],
        check=True,
    )


def create_and_verify_dmg(app_path: Path, output_dir: Path) -> Path:
    version = read_version()
    dmg_path = output_dir / f"ButtonPoint-{version}-macos-adhoc.dmg"
    if dmg_path.exists():
        dmg_path.unlink()
    with tempfile.TemporaryDirectory(prefix="buttonpoint-dmg-") as tmp:
        staging_dir, layout = stage_dmg_folder(app_path, Path(tmp) / "dmg-root")
        volname = str(layout.get("volumeName", "ButtonPoint"))
        subprocess.run(
            [
                "hdiutil",
                "create",
                "-volname",
                volname,
                "-srcfolder",
                str(staging_dir),
                "-ov",
                "-format",
                "UDZO",
                str(dmg_path),
            ],
            check=True,
        )
    subprocess.run(["hdiutil", "verify", str(dmg_path)], check=True)
    return dmg_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build ad-hoc signed macOS .app and .dmg")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--bundle-only", action="store_true", help="Skip macOS codesign/hdiutil")
    args = parser.parse_args(argv)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    app_path = build_app_bundle(args.output_dir)
    print(f"Built app bundle: {app_path}")

    if not args.bundle_only and sys.platform == "darwin":
        sign_and_verify_macos(app_path)
        dmg_path = create_and_verify_dmg(app_path, args.output_dir)
        digest = hashlib.sha256(dmg_path.read_bytes()).hexdigest()
        print(f"Verified DMG: {dmg_path} (sha256={digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
