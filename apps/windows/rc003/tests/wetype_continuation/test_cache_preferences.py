import asyncio
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from motedeck import voice_continuation_settings as settings
from motedeck.app_runtime_status import RuntimeStatusMixin
from motedeck.voice_recovery_files import expire_recordings, reserve
from motedeck.wetype_continuation.continuation import save_draft


class CachePreferencesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.first = self.root / "WeTypeRecovery" / "pending.wav"
        self.logger = logging.getLogger(__name__)

    def test_profile_defaults_explicit_overrides_and_provider_isolation(self):
        defaults = settings.load(self.root, "wetype")
        self.assertEqual((defaults["retention_minutes"], defaults["catchup_rate"]), (30, 2))
        self.assertEqual((defaults["max_switches"], defaults["retry_interval_ms"]), (2, 150))
        self.assertFalse(settings.profile_path(self.root, "wetype").exists())
        settings.save(self.root, "wetype", {"catchup_rate": 1, "first_retry_ms": 320})
        self.assertEqual(settings.load(self.root, "wetype")["first_retry_ms"], 320)
        self.assertEqual(settings.load(self.root, "another_ime"), defaults)
        with self.assertRaises(ValueError):
            settings.profile_path(self.root, "../other")
        for changes in ({"catchup_rate": 3}, {"first_retry_ms": 149}, {"max_switches": True},
                        {"retention_minutes": 0}, {"recording_seconds": 121}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                settings.save(self.root, "wetype", changes)
        self.assertEqual(settings.load(self.root, "wetype")["catchup_rate"], 1)
        path = settings.profile_path(self.root, "wetype")
        path.write_text('{"future_option": true}', encoding="utf-8")
        settings.save(self.root, "wetype", {"mic_wait_ms": 600})
        self.assertTrue(json.loads(path.read_text(encoding="utf-8"))["future_option"])
        path.write_text("invalid", encoding="utf-8")
        with self.assertRaises(ValueError):
            settings.save(self.root, "wetype", {})
        self.assertEqual(path.read_text(), "invalid")

    def test_initial_hold_effective_value_preserves_legacy_windows(self):
        defaults = settings.load(self.root, "wetype")
        self.assertEqual((defaults["continuation_ms"], defaults["initial_hold_ms"], defaults["mic_wait_ms"]),
                         (1300, 1000, 520))
        path = settings.profile_path(self.root, "wetype")
        path.parent.mkdir()
        path.write_text('{"continuation_ms":1600,"first_retry_ms":350,"max_switches":18}', encoding="utf-8")
        saved = settings.load(self.root, "wetype")
        self.assertEqual(saved["max_switches"], 2)
        self.assertEqual((saved["continuation_ms"], saved["initial_hold_ms"], saved["first_retry_ms"]),
                         (1600, 1000, 350))
        settings.save(self.root, "wetype", {"initial_hold_ms": 1500})
        self.assertEqual(settings.load(self.root, "wetype")["initial_hold_ms"], 1500)
        settings.save(self.root, "wetype", {"mic_wait_ms": 2000})
        self.assertEqual(settings.load(self.root, "wetype")["initial_hold_ms"], 2001)

    def test_old_zero_stays_disabled_and_new_explicit_one_survives_save(self):
        path = settings.profile_path(self.root, "wetype")
        path.parent.mkdir()
        path.write_text('{"max_switches":0,"retry_interval_ms":500}', encoding="utf-8")
        saved = settings.load(self.root, "wetype")
        self.assertEqual((saved["max_switches"], saved["retry_interval_ms"]), (0, 150))
        path.write_text('{"max_switches":1,"retry_interval_ms":275}', encoding="utf-8")
        saved = settings.load(self.root, "wetype")
        self.assertEqual((saved["max_switches"], saved["retry_interval_ms"]), (2, 275))
        settings.save(self.root, "wetype", {"max_switches": 1, "retry_interval_ms": 500})
        saved = settings.load(self.root, "wetype")
        self.assertEqual((saved["max_switches"], saved["retry_interval_ms"]), (1, 500))

    def test_expiry_obeys_boundary_and_active_writer_and_reuses_slot(self):
        claims = [reserve(self.first) for _ in range(4)]
        self.addCleanup(lambda: [claim.close() for claim in claims])
        for i, claim in enumerate(claims):
            save_draft(b"\0\0", claim.path)
            os.utime(claim.path, (1000+i, 1000+i))
        for claim in claims[:3]:
            claim.close()
        other = self.first.with_name("renamed.wav")
        save_draft(b"\0\0", other)
        os.utime(other, (10, 10))
        self.assertIsNone(reserve(self.first))
        self.assertEqual(expire_recordings(self.first, 30, self.logger, now=2801), 2)
        self.assertTrue(claims[2].path.is_file())
        self.assertEqual(expire_recordings(self.first, 30, self.logger, now=3000), 1)
        self.assertTrue(claims[3].path.is_file())
        self.assertTrue(other.is_file())
        reused = reserve(self.first)
        self.assertEqual(reused.path, self.first)
        reused.close()
        claims[3].close()
        self.assertEqual(expire_recordings(self.first, 30, self.logger, now=3000), 1)

    def test_expired_interrupted_write_and_non_audio_and_journal(self):
        self.first.parent.mkdir()
        self.first.write_bytes(b"unrelated")
        part = self.first.with_suffix(".wav.part")
        part.write_bytes(b"partial")
        journal = self.first.with_name("recent.json")
        journal.write_text("[]")
        for path in (part, self.first, journal):
            os.utime(path, (1000, 1000))
        self.assertEqual(expire_recordings(self.first, 1, self.logger, now=1061), 1)
        self.assertFalse(part.exists())
        self.assertTrue(self.first.exists())
        self.assertTrue(journal.exists())

    def test_damaged_riff_does_not_stop_other_slots_or_bridge(self):
        self.first.parent.mkdir()
        self.first.write_bytes(b"RIFF\x24\0\0\0WAVEJUNK\xff\xff\xff\xff" + bytes(48))
        other = self.first.with_stem("pending-2")
        save_draft(b"\x01\x02", other)
        for path in (self.first, other):
            os.utime(path, (1000, 1000))
        self.assertEqual(expire_recordings(self.first, 1, self.logger, now=1061), 1)
        self.assertTrue(self.first.exists())
        self.assertFalse(other.exists())

    def test_invalid_replay_or_retention_cannot_leave_existing_recordings_forever(self):
        path = settings.profile_path(self.root, "wetype")
        path.parent.mkdir()
        for text, expected in [('{"catchup_rate":3,"retention_minutes":70}', 70),
                               ('{"retention_minutes":0}', 1440), ("invalid", 1440)]:
            path.write_text(text, encoding="utf-8")
            with self.assertLogs(self.logger, level="WARNING"):
                self.assertEqual(settings.for_service(self.root, "wetype", self.logger), (None, expected))

    def test_service_heartbeat_expires_without_a_loaded_plugin(self):
        save_draft(b"\0\0", self.first)
        os.utime(self.first, (1000, 1000))
        host = Mock(_config_root=self.root, _voice_cache_retention_minutes=30, _logger=self.logger,
                    _wetype_auto=None)
        async def one_heartbeat():
            with patch("motedeck.app_runtime_status.asyncio.sleep", side_effect=asyncio.CancelledError):
                with self.assertRaises(asyncio.CancelledError):
                    await RuntimeStatusMixin._runtime_status_heartbeat(host)
        asyncio.run(one_heartbeat())
        self.assertFalse(self.first.exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows continuation host")
    def test_host_loads_builtin_continuation_with_existing_profile(self):
        settings.save(self.root / "ClickPilot", "wetype", {"retention_minutes": 75, "max_switches": 0})
        src = Path(__file__).resolve().parents[2] / "src"
        env = dict(os.environ, LOCALAPPDATA=str(self.root), PYTHONPATH=str(src),
            RC003_DISABLE_LIVE_INPUT="1", CLICKPILOT_WETYPE_AUTO_CONTINUATION="1")
        env.pop("REMOTE_MIC_ISOLATED_TEST", None)
        code = """from unittest.mock import patch
from motedeck import private_profile
from motedeck.app import RC003App
private_profile.activate()
with patch('motedeck.wetype_continuation.continuation.Continuation', new=lambda host: host):
    h = RC003App()
    assert h._wetype_auto is h
    assert h._voice_cache_retention_minutes == 75
    assert h._voice_cache_preferences["max_switches"] == 0
"""
        result = subprocess.run([sys.executable, "-B", "-c", code], env=env,
                                cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
