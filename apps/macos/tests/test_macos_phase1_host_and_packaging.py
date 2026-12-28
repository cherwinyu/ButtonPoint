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


if __name__ == "__main__":
    unittest.main()
