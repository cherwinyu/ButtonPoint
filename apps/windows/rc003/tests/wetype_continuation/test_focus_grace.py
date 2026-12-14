"""Synthetic focus and PCM only; no live hotkeys, targets, audio, or recordings."""
import array
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from motedeck.wetype_continuation import commit_witness
from .test_continuation import bridge, until


class FocusSampleTests(unittest.TestCase):
    def sample(self, *, active=1, focus=None, flags=0, success=True, last=1):
        def thread_id(window, pid):
            pid._obj.value = 2
            return 7

        def gui_info(tid, gui):
            gui._obj.active, gui._obj.focus, gui._obj.flags = active, focus, flags
            return success

        user = SimpleNamespace(GetForegroundWindow=Mock(side_effect=[1, last]),
                               GetWindowThreadProcessId=thread_id, GetGUIThreadInfo=gui_info)
        with patch.object(commit_witness, "os", SimpleNamespace(name="nt")), patch.object(
                commit_witness.ctypes, "windll", SimpleNamespace(user32=user), create=True):
            return commit_witness.focus_sample()

    def test_partial_sample_is_never_a_target(self):
        self.assertEqual(self.sample(focus=3), (1, 2, 3))
        self.assertEqual(self.sample(), (1, 2, None))
        with patch.object(commit_witness, "focus_sample", return_value=(1, 2, None)):
            self.assertIsNone(commit_witness.target())
        for options in (dict(active=4), dict(flags=4), dict(success=False), dict(last=4, focus=3)):
            with self.subTest(**options):
                self.assertIsNone(self.sample(**options))


class FocusGraceTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.c = self.enterContext(bridge(Path(directory), seed=False, hold_key="ralt"))
        self.p = self.c.host._wetype_auto
        self.sample = self.c.focus
        self.p.focus_sample = lambda: self.sample
        self.pcm = array.array("h", range(320)) * 8

    def start(self):
        self.assertTrue(self.c.down())
        draft = self.p.pending
        self.c.pcm(self.pcm)
        return draft

    def test_pause_before_wake_allows_pcm_and_rechecks_original_target(self):
        self.sample = (1, 2, None)
        draft = self.start()
        until(lambda: draft.focus_deadline is not None)
        self.assertEqual(self.c.keys, [])
        self.assertFalse(self.c.written)
        self.sample = self.c.focus
        until(lambda: draft.opened)
        self.c.up()
        self.assertTrue(draft.done.wait(2))
        self.assertEqual(self.c.keys, ["key_down", "key_up"])
        self.assertEqual(self.c.written, self.pcm)

    def test_gap_in_release_tail_waits_for_fresh_capture_and_preserves_order(self):
        draft = self.start()
        until(lambda: draft.submitted > 0)
        self.sample = (1, 2, None)
        self.c.up()
        until(lambda: draft.focus_deadline is not None)
        before = len(self.c.written)
        time.sleep(.04)
        self.assertGreater(before, 0)
        self.assertLess(before, len(self.pcm))
        self.assertEqual(len(self.c.written), before)
        self.sample = self.c.focus
        self.assertTrue(draft.done.wait(2))
        self.assertTrue(draft.finished)
        self.assertGreaterEqual(draft.capture_checked, draft.focus_restored_at)
        self.assertEqual(self.c.written, self.pcm)
        self.assertEqual(self.c.keys, ["key_down", "key_up"])

    def test_different_control_cannot_resume_even_if_original_returns(self):
        self.sample = (1, 2, None)
        draft = self.start()
        until(lambda: draft.focus_deadline is not None)
        self.sample = (1, 2, 9)
        until(lambda: draft.target_lost)
        self.sample = self.c.focus
        self.c.up()
        self.assertTrue(draft.done.wait(2))
        self.assertFalse(self.c.keys)
        self.assertFalse(self.c.written)

    def test_timeout_aborts_held_key_and_keeps_remainder_local(self):
        draft = self.start()
        until(lambda: draft.submitted > 0)
        self.sample = (1, 2, None)
        until(lambda: draft.focus_deadline is not None)
        before = len(self.c.written)
        until(lambda: draft.target_lost and draft.capture_only, timeout=1)
        self.sample = self.c.focus
        self.c.up()
        self.assertTrue(draft.done.wait(2))
        self.assertEqual(len(self.c.written), before)
        self.assertEqual(self.c.keys, ["key_down", "key_up"])
        self.assertTrue(draft.reservation.path.exists())

    def test_new_capture_must_still_be_on_cable(self):
        draft = self.start()
        until(lambda: draft.submitted > 0)
        self.sample = (1, 2, None)
        until(lambda: draft.focus_deadline is not None)
        before = len(self.c.written)
        self.c.capture = lambda: "idle"
        self.sample = self.c.focus
        until(lambda: draft.capture_only)
        self.c.up()
        self.assertTrue(draft.done.wait(2))
        self.assertEqual(len(self.c.written), before)
        self.assertEqual(self.c.keys, ["key_down", "key_up"])

    def test_cancellation_invalidates_paused_worker(self):
        self.sample = (1, 2, None)
        draft = self.start()
        until(lambda: draft.focus_deadline is not None)
        with self.c.host._voice_shortcut.lock:
            self.p.invalidate()
        self.sample = self.c.focus
        self.c.up()
        self.assertTrue(draft.done.wait(2))
        self.assertFalse(self.c.keys)
        self.assertFalse(self.c.written)

    def test_editor_switch_then_return_cannot_revive_paused_audio(self):
        self.sample = (1, 2, None)
        draft = self.start()
        until(lambda: draft.focus_deadline is not None)
        with self.c.host._voice_shortcut.lock:
            for identity in ((42, 1), (42, 2), (42, 1)):
                now = time.monotonic()
                draft.composition.publish(identity, "inactive", now, now)
            self.assertTrue(draft.composition.latest.same_editor)
            self.sample = self.c.focus
        until(lambda: draft.target_lost)
        self.c.up()
        self.assertTrue(draft.done.wait(2))
        self.assertFalse(self.c.keys)

    def test_stale_editor_observation_cannot_authorize_resume(self):
        self.sample = (1, 2, None)
        draft = self.start()
        until(lambda: draft.focus_deadline is not None)
        session = draft.composition
        now = time.monotonic()
        session.publish((42, 1), "inactive", now, now)
        self.sample = self.c.focus
        until(lambda: draft.native_returned_at is not None)
        session.publish((42, 1), "inactive", now, time.monotonic())
        time.sleep(.03)
        self.assertFalse(self.c.keys)
        now = time.monotonic()
        session.publish((42, 1), "inactive", now, now)
        until(lambda: draft.opened)
        self.c.up()
        self.assertTrue(draft.done.wait(2))
        self.assertEqual(self.c.written, self.pcm)

    def test_capture_probe_started_before_gap_does_not_allow_another_frame(self):
        started, resume = threading.Event(), threading.Event()

        def capture():
            if self.p.pending and self.p.pending.opened:
                if started.is_set():
                    return "idle"
                started.set()
                resume.wait(2)
                return "cable"
            return "cable" if self.c.host._voice_shortcut.pending_tokens else "idle"

        self.c.capture = capture
        self.pcm *= 5
        draft = self.start()
        try:
            self.assertTrue(started.wait(2))
            self.sample = (1, 2, None)
            until(lambda: draft.focus_deadline is not None)
            before = len(self.c.written)
            self.sample = self.c.focus
            until(lambda: draft.focus_restored_at is not None)
        finally:
            resume.set()
        until(lambda: draft.capture_only)
        self.c.up()
        self.assertTrue(draft.done.wait(2))
        self.assertEqual(len(self.c.written), before)
