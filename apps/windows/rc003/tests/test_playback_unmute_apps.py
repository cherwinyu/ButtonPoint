"""Playback allowlist regressions using temporary settings and fake sessions."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from motedeck import config, playback_unmute_apps as apps, playback_unmute_guard as guard
from tests.test_playback_unmute_guard import FakeCatalog, FakeSink, session


class PlaybackUnmuteAppsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config.json"

    def write_settings(self, processes, *, enabled=True):
        self.path.write_text(json.dumps({
            "playback_unmute_on_voice": enabled,
            "playback_unmute_custom_processes": processes,
        }), encoding="utf-8")

    def test_exact_names_and_shared_host_validation(self):
        self.assertEqual(
            apps.normalize_custom_playback_processes([
                "  My Player.EXE  ", "my player.exe", "播放器.EXE",
                "firefox.exe", "msedgewebview2.exe", "C:\\Apps\\foo.exe",
                "*.exe", "https://example.com/foo.exe", "foo.exe --arg", None,
            ]),
            ["my player.exe", "播放器.exe"],
        )
        self.assertEqual(apps.normalize_custom_playback_processes("player.exe"), [])
        self.assertTrue(all(
            image == apps.normalize_playback_process(image)
            for image in apps.PLAYBACK_UNMUTE_ALLOWLIST
        ))
        self.assertFalse(apps.PLAYBACK_UNMUTE_ALLOWLIST & apps.SHARED_PLAYBACK_HOSTS)

    def test_config_roundtrip_preserves_preferences_and_legacy_defaults(self):
        self.path.write_text('{"playback_unmute_on_voice": false}', encoding="utf-8")
        old = config.load_config(self.path)
        self.assertEqual(config.playback_unmute_custom_processes(old), [])
        self.assertFalse(config.playback_unmute_on_voice(old))
        old["playback_unmute_custom_processes"] = ["  Player.EXE", "player.exe"]
        saved = config.save_config_and_load(self.path, old)
        self.assertEqual(config.playback_unmute_custom_processes(saved), ["player.exe"])
        self.assertIs(saved["playback_unmute_on_voice"], False)
        self.assertIsNone(guard.read_playback_unmute_allowlist(self.path))

    def make_guard(self):
        player = session(image="ExamplePlayer.EXE")
        catalog = FakeCatalog([player])
        subject = guard.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            allowlist_at_write=lambda: guard.read_playback_unmute_allowlist(self.path),
            catalog_factory=lambda: catalog,
            sink_factory=FakeSink,
            backend_available=True,
            synchronous=True,
        )
        self.addCleanup(subject.shutdown)
        return subject, catalog, player

    def test_addition_waits_for_next_pre_hotkey_baseline(self):
        subject, catalog, player = self.make_guard()
        self.write_settings([])
        subject.start(1)
        self.write_settings(["exampleplayer.exe"])
        self.assertEqual(guard.deliver_hotkey_then_arm(subject, 1, lambda: True), (True, True))
        catalog.sessions[player.key] = replace(player, muted=True)
        self.assertFalse(subject.inject_mute(0))
        self.assertFalse(subject.writes)

        subject.stop(1)
        catalog.sessions[player.key] = player
        subject.start(2)
        self.assertEqual(guard.deliver_hotkey_then_arm(subject, 2, lambda: True), (True, True))
        catalog.sessions[player.key] = replace(player, muted=True)
        subject.inject_mute(0)
        self.assertEqual(subject.writes, [player.key])

    def test_custom_removal_before_first_mute_prevents_a_write(self):
        subject, catalog, player = self.make_guard()
        self.write_settings(["exampleplayer.exe"])
        subject.start(1)
        guard.deliver_hotkey_then_arm(subject, 1, lambda: True)
        self.write_settings([])
        catalog.sessions[player.key] = replace(player, muted=True)
        subject.inject_mute(0)
        self.assertEqual(subject.writes, [])
        self.assertIn("not_allowlisted", subject.decisions)

    def test_custom_removal_also_prevents_the_follow_up_write(self):
        subject, catalog, player = self.make_guard()
        self.write_settings(["exampleplayer.exe"])
        subject.start(1)
        guard.deliver_hotkey_then_arm(subject, 1, lambda: True)
        with patch.object(guard, "monotonic", return_value=10.0) as clock:
            catalog.sessions[player.key] = replace(player, muted=True)
            subject.inject_mute(0)
            self.assertEqual(subject.writes, [player.key])
            self.write_settings([])
            catalog.sessions[player.key] = replace(player, muted=True)
            clock.return_value = 10.2
            subject._drain_mutes()
        self.assertEqual(subject.writes, [player.key])
        self.assertTrue(catalog.sessions[player.key].muted)
        self.assertIn("not_allowlisted", subject.decisions)


if __name__ == "__main__":
    unittest.main()
