# Copyright (C) 2026 MoteDeck contributors
# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""Private-build isolation: official config, startup name, and BLE ownership."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from motedeck import bridge_launcher, config, private_profile, single_instance, startup_windows


class PrivateProfileTests(unittest.TestCase):
    def tearDown(self) -> None:
        private_profile.deactivate()

    def test_config_root_stays_official_until_activated(self) -> None:
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": "/tmp/private-profile-appdata"}):
            self.assertEqual(
                config.config_root(),
                Path("/tmp/private-profile-appdata") / "RemoteMic" / "RC003",
            )
            private_profile.activate()
            self.assertEqual(
                config.config_root(),
                Path("/tmp/private-profile-appdata")
                / "ClickPilot",
            )
            self.assertNotIn("RemoteMic", str(config.config_root()))

    def test_import_copies_voice_settings_without_writing_official_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            official = root / "RemoteMic" / "RC003"
            private = root / "MoteDeckMouseControlPrivate" / "RC003"
            official.mkdir(parents=True)
            voice = {
                "voice_hold_2": {"hotkey": "ralt", "types": ["release"]},
            }
            import json

            official.joinpath("config.json").write_text("{}", encoding="utf-8")
            official.joinpath("key_bindings.json").write_text(
                json.dumps(voice), encoding="utf-8"
            )
            before = {
                path.name: path.read_bytes() for path in official.iterdir()
            }
            copied = private_profile.import_official_config(official, private)
            self.assertEqual(copied, ["config.json", "key_bindings.json"])
            self.assertEqual(
                {path.name: path.read_bytes() for path in official.iterdir()},
                before,
            )
            self.assertEqual(
                private.joinpath("key_bindings.json").read_text(encoding="utf-8"),
                official.joinpath("key_bindings.json").read_text(encoding="utf-8"),
            )
            private.joinpath("key_bindings.json").write_text('{"changed": true}', encoding="utf-8")
            private_profile.import_official_config(official, private)
            self.assertIn("voice_hold_2", private.joinpath("key_bindings.json").read_text(encoding="utf-8"))
            self.assertTrue(Path(str(private / "key_bindings.json") + ".bak").is_file())
            self.assertEqual(
                official.joinpath("key_bindings.json").read_bytes(),
                before["key_bindings.json"],
            )

    def test_startup_value_does_not_replace_the_official_name(self) -> None:
        self.assertEqual(startup_windows.active_run_value_name(), "RemoteMicRC003")
        private_profile.activate()
        self.assertEqual(
            startup_windows.active_run_value_name(),
            "MoteDeckMouseControlPrivate",
        )
        self.assertNotEqual(
            startup_windows.active_run_value_name(),
            startup_windows.RUN_VALUE_NAME,
        )

    def test_private_mutex_does_not_match_official_bridge_mutex(self) -> None:
        self.assertEqual(
            single_instance.resolve_mutex_name(single_instance._SETTINGS_MUTEX_NAME),
            single_instance._SETTINGS_MUTEX_NAME,
        )
        private_profile.activate()
        private_name = single_instance.resolve_mutex_name(
            single_instance._SETTINGS_MUTEX_NAME
        )
        self.assertIn("MoteDeckMouseControlPrivate", private_name)
        self.assertNotEqual(private_name, single_instance._SETTINGS_MUTEX_NAME)
        self.assertNotEqual(private_name, private_profile.OFFICIAL_BRIDGE_MUTEX)

    def test_ble_start_refuses_official_owner_and_unknown_probe(self) -> None:
        private_profile.activate()
        refused = bridge_launcher.start_in_process_bridge(
            _official_owner_probe=lambda: True
        )
        self.assertEqual(refused.outcome, bridge_launcher.LaunchOutcome.LAUNCH_FAILED)
        self.assertIn("上游官方版本", refused.error or "")
        self.assertFalse(bridge_launcher.in_process_bridge_running())

        def unavailable() -> bool:
            raise single_instance.SingleInstanceUnavailableError("no win32")

        closed = bridge_launcher.start_in_process_bridge(
            _official_owner_probe=unavailable
        )
        self.assertEqual(closed.outcome, bridge_launcher.LaunchOutcome.LAUNCH_FAILED)
        self.assertIn("无法确认", closed.error or "")
        self.assertFalse(bridge_launcher.in_process_bridge_running())
        private_profile.deactivate()
        self.assertIsNone(private_profile.official_ble_block_reason(lambda: True))

    def test_version_entry_does_not_leave_isolation_enabled(self) -> None:
        from motedeck.__main__ import main

        with mock.patch.object(sys, "argv", ["motedeck", "--version"]):
            with mock.patch("sys.stdout"):
                main()
        self.assertFalse(private_profile.is_active())


if __name__ == "__main__":
    unittest.main()
