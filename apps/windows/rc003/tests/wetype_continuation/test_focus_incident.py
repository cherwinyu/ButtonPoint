"""Reproduce a voice tail crossing windows, missed focus and deliberate retry."""
import array
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .test_continuation import bridge, until


class FocusIncidentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("motedeck.wetype_continuation.focus_diagnostics.snapshot", return_value={}))
        self.enterContext(patch("motedeck.win32_input._right_ctrl_owner", return_value=((1, (0,)), None)))
        self.key_state = self.enterContext(patch(
            "motedeck.win32_input._real_async_key_state_observation", return_value=False))

    def _miss(self, c, sample):
        c.focus = None
        self.assertTrue(c.down())
        draft = c.host._wetype_auto.pending
        c.pcm(array.array("h", [sample]) * 320)
        c.up()
        self.assertTrue(draft.done.wait(3))
        self.assertEqual(c.stages[-1], "focus_unavailable")
        self.assertFalse(draft.attempted_hold)
        return c.messages[-1]

    def test_cross_window_tail_then_missing_focus_then_new_gesture(self):
        with tempfile.TemporaryDirectory() as folder, bridge(Path(folder), "rctrl", seed=False) as c:
            p = c.host._wetype_auto
            origin = c.focus
            self.assertTrue(c.down())
            first = p.pending
            c.pcm(array.array("h", [11]) * 16000)
            until(lambda: first.submitted > 0)
            c.up()
            c.focus = (8, 9, 10)
            self.assertTrue(first.done.wait(3))
            self.assertIn("playback_interrupted", c.stages)
            self.assertLess(len(c.written), 16000)
            self.assertTrue(first.reservation.path.is_file())
            self.assertIsNone(c.host._voice_shortcut.pending_tokens)
            self.key_state.assert_called_once_with(0xA3)
            del c.written[:]

            self.assertIn("键盘焦点", self._miss(c, 22))
            self.assertIn("重新按语音键", self._miss(c, 33))
            self.assertFalse(c.written)
            self.assertEqual(c.keys, ["key_down", "key_up"])
            # A stale negative receipt must not cancel the new explicit retry.
            c.receipts[0].lost_reason = "native_focus"
            c.focus = origin
            self.assertTrue(c.down())
            fresh = p.pending
            self.assertIsNone(fresh.previous)
            source = array.array("h", [44]) * 640
            c.pcm(source)
            c.up()
            self.assertTrue(fresh.done.wait(3))
            self.assertEqual(c.keys, ["key_down", "key_up"] * 2)
            self.assertEqual(c.written, source)
            self.assertTrue(fresh.finished)
            self.assertNotIn("连续", self._miss(c, 55))

    def test_focus_abort_with_stuck_right_ctrl_compensates_before_reuse(self):
        with tempfile.TemporaryDirectory() as folder, bridge(Path(folder), "rctrl", seed=False) as c:
            self.key_state.side_effect = [True, True, False]
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            c.pcm(array.array("h", [12]) * 16000)
            until(lambda: draft.submitted > 0)
            c.up()
            c.focus = (4, 5, 6)
            self.assertTrue(draft.done.wait(3))
            until(lambda: c.host._voice_shortcut.pending_tokens is None)
            self.assertEqual(c.keys, ["key_down", "key_up", "key_up"])
            self.assertEqual(self.key_state.call_count, 3)
            self.assertIsNone(c.host._voice_shortcut.retry_timer)
            self.assertTrue(draft.reservation.path.is_file())

    def test_refocus_while_recording_never_adopts_a_new_destination(self):
        with tempfile.TemporaryDirectory() as folder, bridge(Path(folder), "rctrl", seed=False) as c:
            c.focus = None
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            c.focus = (9, 8, 7)
            c.pcm(array.array("h", [99]) * 320)
            c.up()
            self.assertTrue(draft.done.wait(3))
            self.assertTrue(draft.reservation.path.is_file())
            self.assertFalse(c.keys)
            self.assertFalse(c.written)

    def test_same_native_window_different_editor_stops_even_without_focus_gap(self):
        with tempfile.TemporaryDirectory() as folder, bridge(
                Path(folder), "rctrl", seed=False, composition=True) as c:
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            c.pcm(array.array("h", [15]) * 32000)
            until(lambda: draft.submitted > 0 and draft.composition.identity == c.editor)
            c.editor = (42, 2)
            until(lambda: draft.composition.editor_changed)
            try:
                until(lambda: draft.target_lost and draft.capture_only, timeout=.75)
            finally:
                c.up()
            self.assertTrue(draft.done.wait(3))
            self.assertEqual(c.keys, ["key_down", "key_up"])
            self.assertLess(len(c.written), 32000)
            self.assertTrue(draft.reservation.path.is_file())
            self.assertIn("输入框已切换", c.messages[-1])

    def test_unidentified_editor_in_shared_window_cannot_resume_after_gap(self):
        with tempfile.TemporaryDirectory() as folder, bridge(
                Path(folder), "rctrl", seed=False, composition=True) as c:
            c.focus = (1, 2, 1)
            c.composition_query = lambda: (None, "query_failed")
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            c.pcm(array.array("h", [17]) * 16000)
            until(lambda: draft.submitted > 0)
            c.host._wetype_auto.focus_sample = lambda: (1, 2, None)
            until(lambda: draft.target_lost or draft.focus_deadline is not None)
            before = len(c.written)
            c.composition_query = lambda: ((42, 2), "inactive")
            c.host._wetype_auto.focus_sample = lambda: c.focus
            c.up()
            self.assertTrue(draft.done.wait(3))
            self.assertTrue(draft.target_lost)
            self.assertEqual(len(c.written), before)

    def test_missing_focus_guidance_survives_full_slots_and_write_failure(self):
        with tempfile.TemporaryDirectory() as folder, bridge(Path(folder), "rctrl", seed=False) as c:
            with patch.object(c.host._wetype_auto, "_reserve_recovery", return_value=None):
                message = self._miss(c, 12)
                self.assertIn("键盘焦点", message)
                self.assertIn("未保存", message)
            with patch("motedeck.wetype_continuation.continuation.save_draft", side_effect=PermissionError):
                message = self._miss(c, 13)
                self.assertIn("重新按语音键", message)
                self.assertIn("保存失败", message)
            self.assertFalse(c.keys)
