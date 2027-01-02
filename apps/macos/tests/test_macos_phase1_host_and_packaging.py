"""Cloud unit tests for MacOSHostCoordinator, MacOSRC003Bridge, and ad-hoc bundle builder."""

from __future__ import annotations

import importlib.util
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List, Tuple

REPO_ROOT = Path(__file__).resolve().parents[3]
for p in (REPO_ROOT / "apps/windows/rc003/src", REPO_ROOT / "apps/macos/src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from buttonpoint_macos import (  # noqa: E402
    DiscoveredRemote,
    MacOSHostCoordinator,
    MacOSRC003Bridge,
    MenubarState,
    hash_device_identity,
)
from motedeck.platform_contracts import (  # noqa: E402
    ContractError,
    MockAudioRouteBackend,
    MockInputBackend,
    PermissionStatus,
)


class _FakeScanner:
    def __init__(self, remotes: List[DiscoveredRemote]) -> None:
        self._remotes = remotes

    def list_paired_remotes(self) -> List[DiscoveredRemote]:
        return self._remotes


class MacOSHostCoordinatorTest(unittest.TestCase):
    def test_dirty_shutdown_recovery_and_emergency_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            # Simulate previous dirty crash
            (state_dir / "receiver.dirty").write_text("active\n", encoding="utf-8")

            inp = MockInputBackend()
            audio = MockAudioRouteBackend()
            coord = MacOSHostCoordinator(
                state_dir=state_dir, input_backend=inp, audio_backend=audio
            )
            self.assertTrue(coord.dirty_detected_on_boot)
            self.assertEqual(coord.menubar_state(), MenubarState.ATTENTION)
            with self.assertRaises(ContractError) as ctx:
                coord.enable_receiver()
            self.assertEqual(ctx.exception.code, "dirty_shutdown_ack_required")

            coord.acknowledge_dirty_shutdown()
            self.assertEqual(coord.menubar_state(), MenubarState.IDLE)
            coord.enable_receiver()

            peer = "tls-sha256:" + "c" * 64
            session_id, token = coord.start_session(peer)
            self.assertTrue(session_id)
            self.assertTrue(coord.can_resume(peer, token))
            self.assertEqual(coord.menubar_state(), MenubarState.ACTIVE)

            coord.emergency_stop()
            self.assertEqual(coord.menubar_state(), MenubarState.STOPPED)
            self.assertFalse(coord.can_resume(peer, token))
            self.assertEqual(inp.events[-1], ("release_all", None))

            coord.clean_shutdown()
            self.assertFalse((state_dir / "receiver.dirty").exists())

    def test_permission_card_attention_when_accessibility_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            inp = MockInputBackend(
                permissions=PermissionStatus(accessibility_override=False, input_monitoring=True)
            )
            audio = MockAudioRouteBackend(available=False)
            coord = MacOSHostCoordinator(
                state_dir=Path(tmp), input_backend=inp, audio_backend=audio
            )
            card = coord.permission_card()
            self.assertFalse(card.ready_for_control)
            self.assertEqual(card.control.status, "needs_action")
            self.assertEqual(card.audio_route.status, "optional_missing")
            self.assertEqual(coord.menubar_state(), MenubarState.ATTENTION)


class MacOSRC003BridgeTest(unittest.TestCase):
    def test_explicit_remote_selection_and_fail_closed_unknown_code(self) -> None:
        target_hash = hash_device_identity("AA:BB:CC:DD:EE:01")
        scanner = _FakeScanner(
            [
                DiscoveredRemote(
                    device_id_hash=target_hash,
                    advertised_name="Xiaomi Remote Pro",
                    gatt_model="RC003",
                )
            ]
        )
        seen: List[Tuple[str, bool]] = []
        bridge = MacOSRC003Bridge(scanner=scanner, on_button=lambda b, p: seen.append((b, p)))
        remote = bridge.select_remote(target_hash)
        self.assertEqual(remote.profile_id, "xiaomi-rc003")

        bridge.handle_hid_button("ok", True)
        bridge.handle_hid_button("ok", False)
        self.assertEqual(seen, [("ok", True), ("ok", False)])

        with self.assertRaises(ContractError) as ctx:
            bridge.handle_hid_button("", True)
        self.assertEqual(ctx.exception.code, "unknown_hid_code")
        self.assertFalse(bridge.connected)


class MacOSAdhocPackagingTest(unittest.TestCase):
    def test_bundle_only_creates_valid_app_structure(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "package_macos_adhoc", REPO_ROOT / "apps/macos/build/package_macos_adhoc.py"
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            app_path = mod.build_app_bundle(Path(tmp))
            info = plistlib.loads((app_path / "Contents/Info.plist").read_bytes())
            self.assertEqual(info["CFBundleName"], "ButtonPoint")
            self.assertNotIn("${BUTTONPOINT_VERSION}", info["CFBundleShortVersionString"])
            self.assertTrue((app_path / "Contents/MacOS/ButtonPoint").is_file())
            self.assertTrue((app_path / "Contents/Resources/entitlements.plist").is_file())


    def test_dmg_staging_embeds_background_layout_and_applications_symlink(self) -> None:
        import importlib.util, json, os, tempfile

        repo_root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location(
            "package_macos_adhoc_dmg",
            repo_root / "apps/macos/build/package_macos_adhoc.py",
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            app = mod.build_app_bundle(tmp_path / "out")
            stage, layout = mod.stage_dmg_folder(app, tmp_path / "stage")
            self.assertEqual(layout["volumeName"], "ButtonPoint")
            self.assertTrue((stage / "ButtonPoint.app/Contents/Info.plist").is_file())
            self.assertTrue((stage / "Applications").is_symlink())
            self.assertEqual(os.readlink(stage / "Applications"), "/Applications")
            self.assertTrue((stage / ".background/dmg-background@2x.png").is_file())
            embedded = json.loads((stage / ".background/dmg-layout-v1.json").read_text(encoding="utf-8"))
            self.assertEqual(embedded["iconView"]["iconSizePt"], 128)

    def test_ios_appicon_xcassets_matches_skin_spec_assets(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        src_dir = repo_root / "skin-spec/apple-assets/ios-appicon"
        dst_dir = repo_root / "mobile-controller/ios/Sources/ButtonPointApp/Resources/Assets.xcassets/AppIcon.appiconset"
        self.assertTrue((dst_dir.parent / "Contents.json").is_file())
        for name in ("AppIcon-Light-1024.png", "AppIcon-Dark-1024.png", "AppIcon-Tinted-1024.png", "Contents.json"):
            self.assertTrue((dst_dir / name).is_file(), f"Missing {name} in AppIcon.appiconset")
            self.assertEqual((dst_dir / name).read_bytes(), (src_dir / name).read_bytes())


    def test_app_bundle_embeds_all_four_menubar_template_svgs(self) -> None:
        import importlib.util, tempfile

        repo_root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location(
            "package_macos_adhoc_menubar",
            repo_root / "apps/macos/build/package_macos_adhoc.py",
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        src_dir = repo_root / "skin-spec/apple-assets/menubar"
        with tempfile.TemporaryDirectory() as tmp:
            app = mod.build_app_bundle(Path(tmp) / "out")
            menubar_dir = app / "Contents/Resources/menubar"
            for state in ("idle", "active", "attention", "stopped"):
                fname = f"buttonpoint-menubar-{state}.svg"
                self.assertTrue((menubar_dir / fname).is_file(), f"Missing packaged {fname}")
                self.assertEqual((menubar_dir / fname).read_bytes(), (src_dir / fname).read_bytes())

    def test_ios_and_macos_info_plist_templates_have_phase3_signoff_permissions(self) -> None:
        import plistlib

        repo_root = Path(__file__).resolve().parents[3]
        mac_data = plistlib.loads((repo_root / "apps/macos/Info.plist.template").read_bytes())
        self.assertEqual(mac_data["CFBundleExecutable"], "ButtonPoint")
        self.assertIn("CFBundleVersion", mac_data)
        self.assertIn("_buttonpoint._tcp", mac_data["NSBonjourServices"])
        for key in ("NSBluetoothAlwaysUsageDescription", "NSLocalNetworkUsageDescription", "NSMicrophoneUsageDescription"):
            self.assertTrue(mac_data.get(key), f"macOS Info.plist missing {key}")

        ios_data = plistlib.loads((repo_root / "mobile-controller/ios/Info.plist.template").read_bytes())
        self.assertEqual(ios_data["CFBundleIdentifier"], "io.github.cherwinyu.buttonpoint.ios")
        self.assertIn("_buttonpoint._tcp", ios_data["NSBonjourServices"])
        for key in ("NSLocalNetworkUsageDescription", "NSCameraUsageDescription", "NSMicrophoneUsageDescription"):
            self.assertTrue(ios_data.get(key), f"iOS Info.plist missing {key}")



class MacOSAppBundleRuntimeTest(unittest.TestCase):
    def test_bundle_includes_motedeck_package_qml_and_launches_real_app(self) -> None:
        import os
        import subprocess

        spec = importlib.util.spec_from_file_location(
            "package_macos_adhoc_runtime",
            REPO_ROOT / "apps/macos/build/package_macos_adhoc.py",
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            app_path = mod.build_app_bundle(Path(tmp))
            launcher = app_path / "Contents/MacOS/ButtonPoint"
            launcher_text = launcher.read_text(encoding="utf-8")
            self.assertNotIn("runtime_check.py", launcher_text)
            self.assertIn("buttonpoint_macos.macos_app", launcher_text)
            self.assertTrue((app_path / "Contents/Resources/python/motedeck/platform_contracts.py").is_file())
            self.assertTrue((app_path / "Contents/Resources/python/motedeck/qt_settings_app.py").is_file())
            self.assertTrue((app_path / "Contents/Resources/python/motedeck/qml/main.qml").is_file())
            self.assertTrue((app_path / "Contents/Resources/python/buttonpoint_macos/macos_app.py").is_file())
            icns_path = app_path / "Contents/Resources/ButtonPoint.icns"
            self.assertTrue(icns_path.is_file())
            self.assertEqual(icns_path.read_bytes()[:4], b"icns")
            info = plistlib.loads((app_path / "Contents/Info.plist").read_bytes())
            self.assertEqual(info.get("CFBundleIconFile"), "ButtonPoint")

            # Launch from outside the repo with PYTHONPATH cleared to ensure no ModuleNotFoundError.
            clean_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
            result = subprocess.run(
                [str(launcher), "--version"],
                cwd=tmp,
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, f"stderr={result.stderr!r} stdout={result.stdout!r}")
            self.assertIn("ButtonPoint", result.stdout)

    def test_pyinstaller_spec_and_macos_app_helpers(self) -> None:
        import ast
        from buttonpoint_macos.macos_app import (
            menubar_icon_path,
            parse_args,
            resolve_menubar_icon_dir,
            status_label_for_state,
        )

        spec_path = REPO_ROOT / "apps/macos/build/ButtonPointMacOS.spec"
        spec_src = spec_path.read_text(encoding="utf-8")
        ast.parse(spec_src, filename=str(spec_path))
        for token in ("motedeck_qml", "device-profiles", "menubar", "PySide6.QtWidgets", "BUNDLE"):
            self.assertIn(token, spec_src)

        args = parse_args(["--smoke-launch", "--smoke-screenshot", "/tmp/shot.png", "-psn_0_98765"])
        self.assertTrue(args.smoke_launch)
        self.assertEqual(args.smoke_screenshot, Path("/tmp/shot.png"))
        self.assertFalse(args.background)

        main_qml = (REPO_ROOT / "apps/windows/rc003/src/motedeck/qml/main.qml").read_text(encoding="utf-8")
        self.assertIn('Qt.platform.os !== "osx" && available', main_qml)
        self.assertIn('Qt.platform.os === "osx" ? 78 : 20', main_qml)
        self.assertIn('visible: Qt.platform.os !== "osx"', main_qml)
        tokens_qml = (REPO_ROOT / "apps/windows/rc003/src/motedeck/qml/Tokens.qml").read_text(encoding="utf-8")
        self.assertIn('isMacOS ? "PingFang SC"', tokens_qml)
        self.assertIn('isMacOS ? "Menlo"', tokens_qml)

        icon_dir = resolve_menubar_icon_dir()
        self.assertIsNotNone(icon_dir)
        for state in MenubarState:
            icon_file = menubar_icon_path(state, icon_dir)
            self.assertIsNotNone(icon_file)
            assert icon_file is not None
            self.assertTrue(icon_file.is_file())

        self.assertIn("异常退出", status_label_for_state(MenubarState.ATTENTION, dirty_detected=True))
        self.assertIn("权限", status_label_for_state(MenubarState.ATTENTION, ready_for_control=False))


if __name__ == "__main__":
    unittest.main()
