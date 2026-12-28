"""Phase 3 cloud-verifiable sign-off QA regression suite (no physical hardware required)."""

from __future__ import annotations

import importlib.util
import plistlib
import re
import tempfile
import unittest
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[3]
MACOS_DIR = REPO_ROOT / "apps" / "macos"
IOS_DIR = REPO_ROOT / "mobile-controller" / "ios"
SKIN_ASSETS_DIR = REPO_ROOT / "skin-spec" / "apple-assets"
EVIDENCE_DOC = REPO_ROOT / "docs" / "development" / "apple-clients-cloud-qa-evidence.md"


class Phase3CloudSignoffQATest(unittest.TestCase):
    def test_macos_bundle_includes_four_menubar_svgs_plist_and_dmg_layout(self) -> None:
        packager_path = MACOS_DIR / "build" / "package_macos_adhoc.py"
        spec = importlib.util.spec_from_file_location("package_macos_adhoc_p3qa", packager_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            app_path = mod.build_app_bundle(tmp_path)

            info = plistlib.loads((app_path / "Contents" / "Info.plist").read_bytes())
            self.assertEqual(info["CFBundleExecutable"], "ButtonPoint")
            self.assertTrue(bool(info.get("CFBundleVersion")))
            self.assertIn("_buttonpoint._tcp", info.get("NSBonjourServices", []))
            for desc_key in (
                "NSBluetoothAlwaysUsageDescription",
                "NSLocalNetworkUsageDescription",
                "NSMicrophoneUsageDescription",
            ):
                self.assertTrue(info.get(desc_key), f"Missing macOS Info.plist key {desc_key}")

            entitlements = plistlib.loads((app_path / "Contents" / "Resources" / "entitlements.plist").read_bytes())
            self.assertFalse(entitlements.get("com.apple.security.app-sandbox", False))

            # Verify all 4 monochrome menubar state SVGs are bundled byte-for-byte
            for state in ("idle", "active", "attention", "stopped"):
                fname = f"buttonpoint-menubar-{state}.svg"
                src_svg = SKIN_ASSETS_DIR / "menubar" / fname
                dst_svg = app_path / "Contents" / "Resources" / "menubar" / fname
                self.assertTrue(dst_svg.is_file(), f"Missing bundled menubar icon {fname}")
                self.assertEqual(dst_svg.read_bytes(), src_svg.read_bytes())

            # Verify DMG staging includes ButtonPoint.app, .background assets, and layout JSON
            layout = mod.load_dmg_layout()
            self.assertEqual(layout.get("volumeName"), "ButtonPoint")
            stage_dir, _ = mod.stage_dmg_folder(app_path, tmp_path / "dmg-stage")
            self.assertTrue((stage_dir / "ButtonPoint.app").is_dir())
            self.assertTrue((stage_dir / ".background" / "dmg-background@2x.png").is_file())
            self.assertTrue((stage_dir / ".background" / "dmg-layout-v1.json").is_file())

    def test_ios_info_plist_template_and_appicon_xcassets_signoff(self) -> None:
        plist_path = IOS_DIR / "Info.plist.template"
        self.assertTrue(plist_path.is_file())
        rendered = plist_path.read_text(encoding="utf-8").replace("${BUTTONPOINT_VERSION}", "0.8.122").encode("utf-8")
        info = plistlib.loads(rendered)
        self.assertIn("_buttonpoint._tcp", info.get("NSBonjourServices", []))
        for desc_key in (
            "NSLocalNetworkUsageDescription",
            "NSCameraUsageDescription",
            "NSMicrophoneUsageDescription",
        ):
            self.assertTrue(info.get(desc_key), f"Missing iOS Info.plist key {desc_key}")

        xc_dir = IOS_DIR / "Sources" / "ButtonPointApp" / "Resources" / "Assets.xcassets" / "AppIcon.appiconset"
        src_dir = SKIN_ASSETS_DIR / "ios-appicon"
        for fname in (
            "Contents.json",
            "AppIcon-Light-1024.png",
            "AppIcon-Dark-1024.png",
            "AppIcon-Tinted-1024.png",
        ):
            self.assertTrue((xc_dir / fname).is_file(), f"Missing iOS AppIcon asset {fname}")
            self.assertEqual((xc_dir / fname).read_bytes(), (src_dir / fname).read_bytes())

    def test_phase3_qa_evidence_doc_relative_links_resolve(self) -> None:
        self.assertTrue(EVIDENCE_DOC.is_file())
        text = EVIDENCE_DOC.read_text(encoding="utf-8")
        for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text):
            if target.startswith(("http://", "https://", "#")):
                continue
            resolved = (EVIDENCE_DOC.parent / target.split("#", 1)[0]).resolve()
            self.assertTrue(resolved.exists(), f"Broken relative link in evidence doc: {target}")


if __name__ == "__main__":
    unittest.main()
