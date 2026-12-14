from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from motedeck import chromecast_hid_tap_windows
from motedeck import private_profile


class PrivateIsolationAndPackagingTests(unittest.TestCase):
    def test_symbol_cache_never_writes_official_remotemic(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}, clear=False):
                private_profile.activate()
                try:
                    cache = chromecast_hid_tap_windows._symbol_cache()
                finally:
                    private_profile.deactivate()
            self.assertNotIn("RemoteMic", cache.parts)
            self.assertIn(private_profile.CONFIG_APP_ID, cache.parts)
            self.assertEqual(cache.name, "HidSymbols")
            official = Path(tmp) / "RemoteMic" / "HidSymbols"
            self.assertFalse(official.exists())

    def test_symbol_cache_source_has_no_official_write_target(self):
        source_path = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "chromecast_hid_tap_windows.py"
        source = source_path.read_text(encoding="utf-8")
        self.assertNotIn('Path(root) / "RemoteMic" / "HidSymbols"', source)
        self.assertIn("private_profile.config_root_for_base", source)

    def test_package_scripts_refuse_official_installer(self):
        root = Path(__file__).resolve().parents[1] / "build"
        for name in ("package-private-mouse-control.ps1", "build-candidate.ps1", "package-installer.ps1"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertTrue(
                "拒绝" in text and ("-Build" in text or "官方 ISS" in text or "MoteDeck" in text),
                f"{name} must refuse official overwrite packaging",
            )
            if name != "package-private-mouse-control.ps1":
                self.assertIn("此私有树不得运行本脚本", text)

    def test_application_updater_and_rescue_installer_are_absent(self):
        root = Path(__file__).resolve().parents[1]
        self.assertFalse((root / "src" / "motedeck" / "application_update.py").exists())
        self.assertFalse((root / "installer" / "MoteDeckSetupUniversal.iss").exists())
        qml = root / "src" / "motedeck" / "qml"
        for name in ("main.qml", "SettingsPage.qml"):
            text = (qml / name).read_text(encoding="utf-8")
            for removed in ("startupUpdateTimer", "checkForUpdates", "downloadApplicationUpdate"):
                self.assertNotIn(removed, text)
