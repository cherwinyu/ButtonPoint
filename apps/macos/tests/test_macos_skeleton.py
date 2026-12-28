"""Tests for Phase 0 macOS skeleton metadata and runtime check."""

from __future__ import annotations

import importlib.util
import plistlib
import unittest
from pathlib import Path

MACOS_DIR = Path(__file__).resolve().parent.parent


class MacOSSkeletonTest(unittest.TestCase):
    def test_entitlements_non_sandboxed_and_valid_plist(self) -> None:
        data = plistlib.loads((MACOS_DIR / "entitlements.plist").read_bytes())
        self.assertIs(data["com.apple.security.app-sandbox"], False)
        self.assertIs(data["com.apple.security.network.server"], True)
        self.assertIs(data["com.apple.security.device.bluetooth"], True)

    def test_info_plist_declares_bonjour_and_usage_descriptions(self) -> None:
        data = plistlib.loads((MACOS_DIR / "Info.plist.template").read_bytes())
        self.assertIn("_buttonpoint._tcp", data["NSBonjourServices"])
        self.assertTrue(data["NSLocalNetworkUsageDescription"])
        self.assertTrue(data["NSBluetoothAlwaysUsageDescription"])
        self.assertTrue(data["NSMicrophoneUsageDescription"])
        self.assertIs(data["LSUIElement"], True)
        self.assertEqual(data["CFBundleExecutable"], "ButtonPoint")

    def test_runtime_check_reports_contracts_ok(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "macos_runtime_check", MACOS_DIR / "runtime_check.py"
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        report = mod.run_check()
        self.assertFalse(report["sandboxed"])
        self.assertTrue(report["contracts"]["transport_loopback"])


if __name__ == "__main__":
    unittest.main()
