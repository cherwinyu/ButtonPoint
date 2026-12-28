"""Cloud-runnable verification for macOS and iOS skin-spec v1 profiles."""

from __future__ import annotations

import collections
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


REPO_ROOT = Path(__file__).resolve().parents[2]
SKIN_SPEC = REPO_ROOT / "skin-spec"
APPLE_PROFILES = SKIN_SPEC / "apple-profiles-v1.json"
REGISTRY = REPO_ROOT / "apps/windows/rc003/src/motedeck/assets/skin-spec/registry-v1.json"
BUILDER = SKIN_SPEC / "skin-builder.py"
WIN_TEMPLATE = SKIN_SPEC / "bundled/ButtonPoint-Skin-Template-Windows.zip"
ANDROID_TEMPLATE = SKIN_SPEC / "bundled/ButtonPoint-Skin-Template-Android.zip"


def _run_builder(*args: str) -> dict:
    env = dict(os.environ)
    src = str(REPO_ROOT / "apps/windows/rc003/src")
    env["PYTHONPATH"] = f"{src}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src
    completed = subprocess.run(
        [sys.executable, str(BUILDER), *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"skin-builder.py failed ({completed.returncode}): {completed.stderr or completed.stdout}"
        )
    return json.loads(completed.stdout)


class AppleSkinProfilesTest(unittest.TestCase):
    def test_apple_profiles_registry_matches_v1_contract(self):
        spec = json.loads(APPLE_PROFILES.read_text(encoding="utf-8"))
        registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
        slot_counts = collections.Counter(item["platform"] for item in registry["slots"])

        self.assertEqual(spec["format"], "buttonpoint-apple-skin-profiles")
        self.assertEqual(spec["formatVersion"], 1)
        self.assertTrue((REPO_ROOT / spec["uxSpec"]).is_file())
        self.assertEqual(set(spec["profiles"].keys()), {"macos", "ios"})

        for name, profile in spec["profiles"].items():
            inherited = profile["inheritsContract"]
            self.assertEqual(
                profile["expectedSlotCount"],
                slot_counts[inherited],
                f"{name} expectedSlotCount must match registry-v1.json {inherited} slot count",
            )
            self.assertGreaterEqual(len(profile["snapshotMatrix"]), 5)
            ids = [row["id"] for row in profile["snapshotMatrix"]]
            self.assertEqual(len(ids), len(set(ids)), f"Duplicate snapshot IDs in {name}")

    def test_validate_and_inspect_macos_profile(self):
        report = _run_builder("validate", str(WIN_TEMPLATE), "--platform", "macos")
        self.assertEqual(report["platforms"]["windows"]["status"], "validated-v1")
        self.assertIn("appleProfiles", report)
        mac = report["appleProfiles"]["macos"]
        self.assertEqual(mac["status"], "validated-v1-via-windows")
        self.assertEqual(mac["inheritsContract"], "windows")
        self.assertEqual(mac["visualFingerprint"], report["platforms"]["windows"]["visualFingerprint"])
        self.assertEqual(mac["snapshotCount"], 5)

    def test_validate_and_inspect_ios_profile(self):
        report = _run_builder("validate", str(ANDROID_TEMPLATE), "--platform", "ios")
        self.assertEqual(report["platforms"]["android"]["status"], "validated-v1")
        self.assertIn("appleProfiles", report)
        ios = report["appleProfiles"]["ios"]
        self.assertEqual(ios["status"], "validated-v1-via-android")
        self.assertEqual(ios["inheritsContract"], "android")
        self.assertEqual(ios["visualFingerprint"], report["platforms"]["android"]["visualFingerprint"])
        self.assertEqual(ios["snapshotCount"], 5)
        self.assertGreaterEqual(
            ios["visualAdaptations"]["safeArea"]["touchpadBottomClearanceFromPhysicalEdgePt"],
            110,
        )

    def test_preview_dry_run_for_macos_and_ios(self):
        with TemporaryDirectory(prefix="bp-apple-preview-") as tmp:
            mac = _run_builder(
                "preview", str(WIN_TEMPLATE), str(Path(tmp) / "mac"),
                "--platform", "macos", "--theme", "dark", "--dry-run",
            )
            self.assertEqual(mac["previewPlan"]["platform"], "macos")
            self.assertEqual(mac["previewPlan"]["theme"], "dark")
            self.assertEqual(len(mac["previewPlan"]["snapshotIds"]), 5)

            ios = _run_builder(
                "preview", str(ANDROID_TEMPLATE), str(Path(tmp) / "ios"),
                "--platform", "ios", "--theme", "light", "--dry-run",
            )
            self.assertEqual(ios["previewPlan"]["platform"], "ios")
            self.assertEqual(ios["previewPlan"]["theme"], "light")
            self.assertEqual(len(ios["previewPlan"]["snapshotIds"]), 5)

    def test_existing_windows_validate_output_stays_backward_compatible(self):
        report = _run_builder("validate", str(WIN_TEMPLATE), "--platform", "windows")
        self.assertEqual(report["platforms"]["windows"]["status"], "validated-v1")
        self.assertNotIn("appleProfiles", report)



    def test_macos_menubar_template_svgs_are_strictly_monochrome(self):
        spec = json.loads(APPLE_PROFILES.read_text(encoding="utf-8"))
        states = spec["profiles"]["macos"]["visualAdaptations"]["menuBarIcon"]["states"]
        menubar_dir = SKIN_SPEC / "apple-assets/menubar"
        for state in states:
            svg = menubar_dir / f"buttonpoint-menubar-{state}.svg"
            self.assertTrue(svg.is_file(), f"Missing menubar template SVG: {svg}")
            content = svg.read_text(encoding="utf-8")
            self.assertIn('viewBox="0 0 18 18"', content)
            # Ensure monochrome template compliance (only #000000 or none)
            for token in ("#fff", "#FFF", "rgb(", "hsl("):
                self.assertNotIn(token, content, f"Non-monochrome color token {token} in {svg.name}")

    def test_bilingual_apple_guides_exist(self):
        for guide in ("docs/guides/macos-setup.md", "docs/guides/ios-lan-control.md"):
            path = REPO_ROOT / guide
            self.assertTrue(path.is_file(), f"Missing guide: {guide}")
            content = path.read_text(encoding="utf-8")
            self.assertIn("apple-clients-ux-spec.md", content)



    def test_apple_layout_tokens_align_with_profiles_and_assets(self):
        tokens = json.loads((SKIN_SPEC / "apple-layout-tokens-v1.json").read_text(encoding="utf-8"))
        profiles = json.loads(APPLE_PROFILES.read_text(encoding="utf-8"))["profiles"]

        self.assertEqual(tokens["format"], "buttonpoint-apple-layout-tokens")
        self.assertEqual(tokens["formatVersion"], 1)
        self.assertEqual(
            tokens["macos"]["window"]["trafficLightSafeLeadingPt"],
            profiles["macos"]["visualAdaptations"]["windowChrome"]["trafficLightSafeLeadingPt"],
        )
        for state, rel_path in tokens["macos"]["menuBar"]["states"].items():
            self.assertTrue((REPO_ROOT / rel_path).is_file(), f"Missing menubar asset for {state}: {rel_path}")
        self.assertEqual(
            tokens["ios"]["touchpad"]["minBottomClearanceFromPhysicalEdgePt"],
            profiles["ios"]["visualAdaptations"]["safeArea"]["touchpadBottomClearanceFromPhysicalEdgePt"],
        )
        self.assertEqual(tokens["ios"]["dock"]["pages"], ["dpad", "touchpad", "keys", "devices"])
        self.assertTrue(tokens["ios"]["globalHeader"]["stopButtonAlwaysVisible"])

    def test_apple_snapshot_acceptance_and_verifier_cli(self):
        import importlib.util
        from PIL import Image, ImageDraw

        spec = json.loads((SKIN_SPEC / "apple-snapshot-acceptance-v1.json").read_text(encoding="utf-8"))
        profiles = json.loads(APPLE_PROFILES.read_text(encoding="utf-8"))["profiles"]
        for platform in ("macos", "ios"):
            expected_ids = [row["id"] for row in profiles[platform]["snapshotMatrix"]]
            actual_ids = [row["id"] for row in spec["platforms"][platform]["cases"]]
            self.assertEqual(actual_ids, expected_ids)

        mod_spec = importlib.util.spec_from_file_location("verify_apple_snapshots", SKIN_SPEC / "verify_apple_snapshots.py")
        verifier = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(verifier)

        mac_items = verifier.expected_artifacts("macos", spec)
        ios_items = verifier.expected_artifacts("ios", spec)
        self.assertEqual(len(mac_items), 14)
        self.assertGreaterEqual(len(ios_items), 30)

        with TemporaryDirectory(prefix="bp-snap-verify-") as tmp:
            out_dir = Path(tmp)
            # 1) Empty dir must fail with all macOS snapshots reported missing
            empty_report = verifier.verify_directory(out_dir, "macos", spec)
            self.assertFalse(empty_report["passed"])
            self.assertEqual(len(empty_report["missing"]), len(mac_items))

            # 2) Valid non-blank PNGs with >= min viewport must pass
            for item in mac_items:
                w, h = item["minViewportPx"]
                img = Image.new("RGB", (w, h), (245, 245, 247))
                draw = ImageDraw.Draw(img)
                draw.rectangle([10, 10, 120, 60], fill=(22, 119, 255))
                draw.rectangle([140, 10, 260, 60], fill=(255, 59, 48))
                draw.rectangle([280, 10, 400, 60], fill=(52, 199, 89))
                img.save(out_dir / item["filename"], format="PNG")
            ok_report = verifier.verify_directory(out_dir, "macos", spec)
            self.assertTrue(ok_report["passed"], ok_report)
            self.assertEqual(ok_report["verifiedCount"], len(mac_items))

            # 3) Blank single-color PNG must be caught and fail
            Image.new("RGB", (920, 620), (255, 255, 255)).save(out_dir / mac_items[0]["filename"], format="PNG")
            blank_report = verifier.verify_directory(out_dir, "macos", spec)
            self.assertFalse(blank_report["passed"])
            self.assertTrue(any("blank/flat" in err for err in blank_report["failures"]))



    def test_export_ios_swiftui_bundle_default_and_eva08_complete(self):
        complete_dual = SKIN_SPEC / "fixtures/v1-complete-dual.zip"
        self.assertTrue(complete_dual.is_file())

        with TemporaryDirectory(prefix="bp-ios-export-") as tmp:
            # 1) Official default Android template -> iOS SwiftUI bundle
            default_out = Path(tmp) / "ios-default"
            default_res = _run_builder(
                "export-ios", str(ANDROID_TEMPLATE), str(default_out), "--skin-id", "default",
            )
            self.assertEqual(default_res["skinId"], "default")
            default_manifest = json.loads((default_out / "ios-skin-bundle.json").read_text(encoding="utf-8"))
            self.assertEqual(default_manifest["format"], "buttonpoint-ios-skin-bundle")
            self.assertEqual(default_manifest["inheritsContract"], "android")
            self.assertEqual(default_manifest["layoutTokens"]["dock"]["pages"], ["dpad", "touchpad", "keys", "devices"])
            self.assertGreater(default_manifest["themes"]["light"]["fallbackCount"], 0)

            # 2) Complete dual skin exported as EVA 08 iOS SwiftUI bundle
            eva_out = Path(tmp) / "ios-eva08"
            eva_res = _run_builder(
                "export-ios", str(complete_dual), str(eva_out), "--skin-id", "eva08",
            )
            self.assertEqual(eva_res["skinId"], "eva08")
            self.assertGreater(eva_res["exportedAssetFiles"], 0)
            eva_manifest = json.loads((eva_out / "ios-skin-bundle.json").read_text(encoding="utf-8"))
            for theme in ("light", "dark"):
                self.assertEqual(len(eva_manifest["themes"][theme]["palette"]), 16)
                self.assertGreater(eva_manifest["themes"][theme]["effectiveCount"], 0)
                first_rel = next(iter(eva_manifest["themes"][theme]["effectiveAssets"].values()))
                self.assertTrue((eva_out / first_rel).is_file(), f"Missing exported PNG: {first_rel}")

    def test_ios_appicon_a11y_and_pairing_state_machine_spec(self):
        spec = json.loads((SKIN_SPEC / "ios-appicon-and-a11y-spec-v1.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["format"], "buttonpoint-ios-appicon-and-a11y")
        self.assertTrue((REPO_ROOT / spec["implSpec"]).is_file())
        self.assertEqual(spec["appIcon"]["sizePx"], [1024, 1024])
        self.assertFalse(spec["appIcon"]["allowAlpha"])
        self.assertEqual({v["id"] for v in spec["appIcon"]["variants"]}, {"light", "dark", "tinted"})
        self.assertIn("bp.header.stop", spec["voiceOver"]["requiredIdentifiers"])
        for tier in spec["dynamicType"]["tiers"]:
            self.assertGreaterEqual(tier["minTouchpadBottomClearancePt"], 110)
        states = set(spec["pairingStateMachine"]["states"])
        self.assertEqual(set(spec["pairingStateMachine"]["fallbackPaths"]), {"open-settings", "qr-scan", "manual-host-port"})
        for tr in spec["pairingStateMachine"]["transitions"]:
            self.assertIn(tr["from"], states)
            self.assertIn(tr["to"], states)



    def test_ios_phase2_simulator_acceptance_matrix_and_meta_verifier(self):
        import importlib.util
        from PIL import Image, ImageDraw

        p2_spec = json.loads((SKIN_SPEC / "ios-phase2-simulator-acceptance-v1.json").read_text(encoding="utf-8"))
        a11y_spec = json.loads((SKIN_SPEC / "ios-appicon-and-a11y-spec-v1.json").read_text(encoding="utf-8"))
        self.assertTrue((REPO_ROOT / "docs/development/ios-phase2-simulator-checklist.md").is_file())

        # Cover all 4 pages, all 14 required VoiceOver IDs, and AX1-AX5 degradation cases
        pages_covered = {c["page"] for c in p2_spec["cases"]}
        self.assertEqual(pages_covered, {"dpad", "touchpad", "keys", "devices"})
        ids_covered = {aid for c in p2_spec["cases"] for aid in c["requiredIdentifiers"]}
        self.assertTrue(set(a11y_spec["voiceOver"]["requiredIdentifiers"]).issubset(ids_covered))
        dts_covered = {c["dynamicType"] for c in p2_spec["cases"]}
        self.assertIn("accessibility2", dts_covered)
        self.assertIn("accessibility5", dts_covered)

        mod_spec = importlib.util.spec_from_file_location("verify_apple_snapshots", SKIN_SPEC / "verify_apple_snapshots.py")
        verifier = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(verifier)

        items = verifier.expected_ios_phase2_artifacts(p2_spec)
        self.assertGreaterEqual(len(items), 20)

        with TemporaryDirectory(prefix="bp-ios-p2-acc-") as tmp:
            out_dir = Path(tmp)
            for item in items:
                w, h = item["minViewportPx"]
                img = Image.new("RGB", (w, h), (242, 242, 247))
                draw = ImageDraw.Draw(img)
                draw.rectangle([16, 16, 110, 52], fill=(255, 59, 48))
                draw.rectangle([130, 16, 260, 52], fill=(0, 122, 255))
                draw.rectangle([16, 80, w - 16, h - 120], fill=(28, 28, 30))
                img.save(out_dir / item["filename"], format="PNG")

                metrics = {}
                for k, rule in item["metricBounds"].items():
                    if "eq" in rule:
                        metrics[k] = rule["eq"]
                    elif "min" in rule:
                        metrics[k] = rule["min"] + 4
                    elif "max" in rule:
                        metrics[k] = rule["max"] - 4
                meta = {
                    "caseId": item["caseId"],
                    "page": item["page"],
                    "device": item["device"],
                    "theme": item["theme"],
                    "dynamicType": item["dynamicType"],
                    "skinId": item["skin"],
                    "stopButtonVisible": True,
                    "presentAccessibilityIdentifiers": item["requiredIdentifiers"],
                    "metrics": metrics,
                }
                (out_dir / item["metaFilename"]).write_text(json.dumps(meta), encoding="utf-8")

            ok = verifier.verify_ios_phase2_directory(out_dir, p2_spec)
            self.assertTrue(ok["passed"], ok)
            self.assertEqual(ok["verifiedCount"], len(items))

            # Regression check: touchpad bottom clearance < 110pt must fail
            tp_item = next(it for it in items if it["caseId"] == "IOS-P2-14")
            tp_meta_path = out_dir / tp_item["metaFilename"]
            bad_meta = json.loads(tp_meta_path.read_text(encoding="utf-8"))
            bad_meta["metrics"]["touchpadBottomClearancePt"] = 88
            tp_meta_path.write_text(json.dumps(bad_meta), encoding="utf-8")
            bad = verifier.verify_ios_phase2_directory(out_dir, p2_spec)
            self.assertFalse(bad["passed"])
            self.assertTrue(any("touchpadBottomClearancePt" in f for f in bad["failures"]))



    def test_phase3_ios_appicons_macos_dmg_assets_and_troubleshooting_guide(self):
        from PIL import Image

        a11y_spec = json.loads((SKIN_SPEC / "ios-appicon-and-a11y-spec-v1.json").read_text(encoding="utf-8"))
        icon_dir = SKIN_SPEC / "apple-assets/ios-appicon"
        contents = json.loads((icon_dir / "Contents.json").read_text(encoding="utf-8"))
        self.assertEqual(len(contents["images"]), 3)
        for variant in a11y_spec["appIcon"]["variants"]:
            png = icon_dir / variant["filename"]
            self.assertTrue(png.is_file(), f"Missing iOS AppIcon: {png}")
            with Image.open(png) as img:
                self.assertEqual(img.format, "PNG")
                self.assertEqual(img.size, (1024, 1024))
                self.assertEqual(img.mode, "RGB", f"AppIcon must have no alpha channel: {png.name}")

        dmg_dir = SKIN_SPEC / "apple-assets/macos-dmg"
        dmg_layout = json.loads((dmg_dir / "dmg-layout-v1.json").read_text(encoding="utf-8"))
        self.assertEqual(dmg_layout["format"], "buttonpoint-macos-dmg-layout")
        bg_path = REPO_ROOT / dmg_layout["window"]["backgroundImage"]
        self.assertTrue(bg_path.is_file())
        with Image.open(bg_path) as img:
            self.assertEqual(img.format, "PNG")
            self.assertEqual(list(img.size), dmg_layout["window"]["backgroundPixelSize"])
            self.assertEqual(img.mode, "RGB")
        win_w, win_h = dmg_layout["window"]["sizePt"]
        for name, (x, y) in dmg_layout["iconView"]["positionsPt"].items():
            self.assertTrue(0 < x < win_w and 0 < y < win_h, f"DMG icon out of bounds: {name}")

        guide = REPO_ROOT / "docs/guides/apple-phase3-device-troubleshooting.md"
        self.assertTrue(guide.is_file())
        gtext = guide.read_text(encoding="utf-8")
        for keyword in ("BlackHole", "RC003", "Local Network", "dirty_shutdown", "tls-sha256:"):
            self.assertIn(keyword, gtext)



    def test_generate_and_verify_ios_phase2_snapshots_end_to_end_and_p3_signoff(self):
        generator = REPO_ROOT / "apps/macos/build/generate_apple_snapshots.py"
        verifier_cli = SKIN_SPEC / "verify_apple_snapshots.py"
        self.assertTrue(generator.is_file())
        with TemporaryDirectory(prefix="bp-p2-e2e-") as tmp:
            gen = subprocess.run(
                [sys.executable, str(generator), "--platform", "ios-phase2", "--output-dir", tmp],
                cwd=REPO_ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(gen.returncode, 0, gen.stderr or gen.stdout)
            ver = subprocess.run(
                [sys.executable, str(verifier_cli), "--check-ios-phase2-dir", tmp],
                cwd=REPO_ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(ver.returncode, 0, ver.stderr or ver.stdout)
            report = json.loads(ver.stdout)
            self.assertTrue(report["passed"], report)
            self.assertGreaterEqual(report["verifiedCount"], 20)

        signoff = REPO_ROOT / "docs/development/apple-phase3-release-signoff.md"
        self.assertTrue(signoff.is_file())
        for target in re.findall(r"\]\(([^)]+)\)", signoff.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "#")):
                continue
            self.assertTrue((signoff.parent / target.split("#", 1)[0]).resolve().exists(), f"Broken link: {target}")


if __name__ == "__main__":
    unittest.main()
