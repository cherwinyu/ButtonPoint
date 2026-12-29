"""A missing native focus can only be repaired by a click during this hold."""
import array
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

from motedeck.wetype_continuation import focus_recovery
from .test_continuation import bridge, until


class InitialFocusTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("motedeck.wetype_continuation.focus_diagnostics.snapshot", return_value={}))
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("motedeck.dev_session.isolated_root", return_value=self.folder))
        self.enterContext(patch("motedeck.logging_setup.get_logger", return_value=logging.Logger("click-test")))
        self.c = self.enterContext(bridge(self.folder, seed=False, composition=True))
        self.p = self.c.host._wetype_auto
        self.c.focus = (1, 2, None)
        self.mouse = self.enterContext(patch.object(focus_recovery, "primary_down", return_value=False))
        self.point = self.enterContext(patch.object(focus_recovery, "click_point", return_value=(30, 40)))
        self.source = array.array("h", [17]) * 320
        self.tail = array.array("h", [29]) * 480

        def verified_edit():
            session = self.p.composition_monitor.session
            if session.click_point == (30, 40):
                session.clicked_identity = self.c.editor
                session.click_point = None
            return self.c.editor, self.c.composition_state

        self.c.composition_query = verified_edit

    def start(self):
        self.assertTrue(self.c.down())
        draft = self.p.pending
        self.c.pcm(self.source)
        until(lambda: any("保持按住" in message for message in self.c.messages), timeout=1)
        self.assertFalse(self.c.keys)
        self.assertFalse(self.c.written)
        return draft

    def click(self):
        self.mouse.return_value = True
        self.c.focus = (1, 2, 1)
        until(lambda: self.point.called, timeout=1)
        self.mouse.return_value = False

    def assert_saved(self, draft):
        self.c.up()
        self.assertTrue(draft.done.wait(3))
        self.assertTrue(draft.reservation.path.is_file())
        self.assertFalse(self.c.keys)
        self.assertFalse(self.c.written)

    def test_click_continues_same_buffer_once(self):
        self.c.composition_state = "active"  # T3 can retain a range on a writable edit.
        draft = self.start()
        self.click()
        until(lambda: draft.opened, timeout=2)
        self.c.pcm(self.tail)
        self.c.up()
        self.assertTrue(draft.done.wait(4))
        self.assertEqual(draft.target, (1, 2, 1))
        self.assertEqual(draft.composition.identity, self.c.editor)
        self.assertEqual(self.c.keys, ["key_down", "key_up"])
        self.assertEqual(self.c.written, self.source + self.tail)
        self.assertTrue(self.c.hidden)
        self.assertIsNone(self.p.focus_recovery.message(draft.sequence))

    def test_focus_alone_cannot_authorize_delivery(self):
        draft = self.start()
        self.c.focus = (1, 2, 1)
        time.sleep(.1)
        self.assert_saved(draft)
        self.point.assert_not_called()

    def test_window_is_bound_before_slow_disk_work(self):
        reserve = self.p._reserve_recovery
        def switch_during_reservation():
            self.c.focus = (99, 88, 99)
            return reserve()
        self.p._reserve_recovery = switch_during_reservation
        with self.assertLogs(self.c.host._logger, level="INFO") as logs:
            self.assertTrue(self.c.down())
            draft = self.p.pending
            self.c.pcm(self.source)
            until(lambda: draft.focus_result == "window_changed", timeout=1)
            self.assert_saved(draft)
        self.assertTrue(any("stage=focus_unavailable reason=window_changed" in line for line in logs.output))

    def test_second_explicit_click_after_empty_click(self):
        with self.assertLogs(self.c.host._logger, level="INFO") as logs:
            draft = self.start()
            self.mouse.return_value = True
            until(lambda: self.point.called)
            self.mouse.return_value = False
            until(lambda: any("再点一下" in m for m in self.c.messages))
            self.point.reset_mock()
            self.click()
            until(lambda: draft.opened)
            self.c.up()
            self.assertTrue(draft.done.wait(4))
        self.assertEqual(self.c.written, self.source)
        stages = [s.split("stage=", 1)[1] for s in logs.output if "stage=focus_" in s]
        self.assertTrue(any(s.startswith("focus_click_retry reason=still_missing") for s in stages))
        self.assertTrue(any(s.startswith("focus_click_verified reason=same_window") and "attempts=2" in s
                            and "elapsed_ms=" in s for s in stages))
        self.assertFalse(any("30, 40" in s or "path=" in s or "window_title" in s for s in stages))

    def test_short_remote_click_between_polls(self):
        from motedeck import key_mapping
        draft = self.start()
        def delivered(_button):
            self.c.focus = (1, 2, 1)
        with patch("motedeck.win32_input.send_mouse_button_click", side_effect=delivered) as send:
            self.c.host._apply_button_action(key_mapping.ButtonAction(key_mapping.ActionKind.MOUSE_LEFT_CLICK))
        send.assert_called_once_with("left")
        until(lambda: draft.opened, timeout=2)
        self.c.up()
        self.assertTrue(draft.done.wait(4))
        self.assertEqual(self.c.written, self.source)

    def test_remote_click_polled_before_late_confirmation_counts_once(self):
        from motedeck import key_mapping
        self.c.composition_state = "active"
        query = self.c.composition_query
        resume = threading.Event()
        self.addCleanup(resume.set)

        def slow_query():
            resume.wait(2)
            return query()

        self.c.composition_query = slow_query
        draft = self.start()

        def delivered(_button):
            self.c.focus = (1, 2, 1)
            self.mouse.return_value = True
            time.sleep(.04)
            self.mouse.return_value = False
            time.sleep(.06)  # Windows already reported both edges before SendInput returned.

        with patch("motedeck.win32_input.send_mouse_button_click", side_effect=delivered):
            self.c.host._apply_button_action(key_mapping.ButtonAction(key_mapping.ActionKind.MOUSE_LEFT_CLICK))
        time.sleep(.04)
        resume.set()
        until(lambda: draft.opened or draft.focus_result == "another_click", timeout=2)
        self.assertEqual(draft.focus_result, "click_verified")
        self.c.up()
        self.assertTrue(draft.done.wait(4))
        self.assertEqual(self.c.keys, ["key_down", "key_up"])
        self.assertEqual(self.c.written, self.source)

    def test_failed_remote_tap_does_not_authorize_later_focus(self):
        from motedeck import key_mapping
        draft = self.start()

        def partial(_button):
            self.c.focus = (1, 2, 1)
            self.mouse.return_value = True
            time.sleep(.04)
            self.mouse.return_value = False
            time.sleep(.04)
            raise OSError

        with patch("motedeck.win32_input.send_mouse_button_click", side_effect=partial):
            self.c.host._apply_button_action(key_mapping.ButtonAction(key_mapping.ActionKind.MOUSE_LEFT_CLICK))
        time.sleep(.1)
        self.assert_saved(draft)

    def test_late_receipt_cannot_authorize_another_hold(self):
        first = self.start()
        complete = self.p.before_editor_click()
        self.assert_saved(first)
        self.c.messages.clear()
        second = self.start()
        self.c.focus = (1, 2, 1)
        complete(True)
        time.sleep(.1)
        self.assert_saved(second)

    def test_ordinary_shared_window_rejects_observed_protected_input(self):
        self.c.focus = (1, 2, 1)
        def protected():
            time.sleep(.04)
            return None, "password_excluded"
        self.c.composition_query = protected
        self.assertTrue(self.c.down())
        draft = self.p.pending
        self.c.pcm(self.source)
        until(lambda: draft.target_lost, timeout=1)
        self.assert_saved(draft)
        self.assertIn("不支持语音", self.c.messages[-1])

    def test_foreground_change_ends_wait_even_if_it_returns(self):
        draft = self.start()
        self.c.focus = (7, 2, 7)
        until(lambda: self.c.stages or any("松开后" in m for m in self.c.messages), timeout=1)
        self.c.focus = (1, 2, 1)
        self.mouse.return_value = True
        self.assert_saved(draft)

    def pending_click(self):
        started = threading.Event()
        resume = threading.Event()
        self.addCleanup(resume.set)
        query = self.c.composition_query
        def slow_query():
            started.set()
            resume.wait(2)
            return query()
        self.c.composition_query = slow_query
        draft = self.start()
        self.click()
        self.assertTrue(started.wait(1))
        return draft, resume

    def test_release_during_edit_check_does_not_arm_late(self):
        draft, resume = self.pending_click()
        self.c.up()
        resume.set()
        self.assertTrue(draft.done.wait(3))
        self.assertTrue(draft.reservation.path.is_file())
        self.assertFalse(self.c.keys)
        self.assertFalse(self.c.written)

    def test_changing_native_control_while_verifying_aborts(self):
        draft, resume = self.pending_click()
        self.c.focus = (1, 2, 7)
        resume.set()
        time.sleep(.1)
        self.assert_saved(draft)

    def test_second_click_during_verification_cannot_replace_editor(self):
        draft, resume = self.pending_click()
        self.mouse.return_value = True
        until(lambda: draft.focus_result == "another_click", timeout=1)
        resume.set()
        self.assert_saved(draft)

    def test_second_remote_click_during_verification_is_rejected(self):
        from motedeck import key_mapping
        draft, resume = self.pending_click()
        with patch("motedeck.win32_input.send_mouse_button_click"):
            self.c.host._apply_button_action(key_mapping.ButtonAction(key_mapping.ActionKind.MOUSE_LEFT_CLICK))
        until(lambda: draft.focus_result == "another_click", timeout=1)
        resume.set()
        self.assert_saved(draft)

    def test_click_without_focus_cannot_authorize_a_later_edit(self):
        draft = self.start()
        self.mouse.return_value = True
        until(lambda: self.point.called)
        self.mouse.return_value = False
        until(lambda: self.point.call_count >= 2)
        self.c.focus = (1, 2, 1)
        time.sleep(.1)
        self.assert_saved(draft)

    def test_password_in_same_window_stops_playback(self):
        draft = self.start()
        self.c.pcm(self.source * 70)
        self.click()
        until(lambda: draft.submitted > 0)
        self.c.composition_query = lambda: (None, "password_excluded")
        until(lambda: draft.target_lost, timeout=1)
        self.c.up()
        self.assertTrue(draft.done.wait(3))
        self.assertTrue(draft.reservation.path.is_file())
        self.assertLess(len(self.c.written), 71 * len(self.source))
        self.assertEqual(self.c.keys, ["key_down", "key_up"])

    def test_failed_click_does_not_replace_next_normal_gesture(self):
        draft = self.start()
        self.assert_saved(draft)
        self.c.focus = (1, 2, 1)
        self.assertTrue(self.c.down())
        fresh = self.p.pending
        self.c.pcm(self.tail)
        self.c.up()
        self.assertTrue(fresh.done.wait(3))
        self.assertEqual(self.c.written, self.tail)

    def test_click_starts_fresh_after_stale_browser_receipt(self):
        self.c.focus = (1, 2, 1)
        self.assertTrue(self.c.down())
        first = self.p.pending
        self.c.pcm(self.tail)
        self.c.up()
        self.assertTrue(first.done.wait(3))
        self.c.receipts[0].lost_reason = "native_focus"
        self.p.released_at = time.monotonic() - .25
        self.c.focus = (1, 2, None)
        self.c.keys.clear()
        del self.c.written[:]
        draft = self.start()
        self.assertIsNotNone(draft.previous)
        self.click()
        until(lambda: draft.opened, timeout=2)
        self.c.up()
        self.assertTrue(draft.done.wait(3))
        self.assertIsNone(draft.previous)
        self.assertEqual(self.c.written, self.source)

    def test_press_already_down_is_not_a_new_click(self):
        self.mouse.return_value = True
        draft = self.start()
        self.mouse.return_value = False
        self.c.focus = (1, 2, 1)
        time.sleep(.08)
        self.assert_saved(draft)
        self.point.assert_not_called()

    def test_unverified_edit_never_opens(self):
        self.c.composition_query = lambda: (None, "focused_edit_unavailable")
        draft = self.start()
        self.click()
        until(lambda: any("松开后" in m for m in self.c.messages), timeout=2)
        self.assert_saved(draft)

    def test_no_press_window_cannot_be_replaced(self):
        self.c.focus = None
        self.assertTrue(self.c.down())
        draft = self.p.pending
        self.c.pcm(self.source)
        self.c.focus = (1, 2, 1)
        self.mouse.return_value = True
        self.assert_saved(draft)
        self.mouse.assert_not_called()


class ClickedEditTests(unittest.TestCase):
    def test_requires_a_writable_visible_focused_edit_at_click(self):
        pattern = Mock()
        value = pattern.QueryInterface.return_value
        value.CurrentIsReadOnly = False
        client = Mock()
        client.CompareElements.return_value = True
        element = SimpleNamespace(CurrentHasKeyboardFocus=True, CurrentIsEnabled=True,
                                  CurrentIsOffscreen=False, CurrentIsPassword=False,
                                  CurrentControlType=50004, GetCurrentPattern=lambda _: pattern,
                                  CurrentBoundingRectangle=SimpleNamespace(left=10, top=10, right=40, bottom=50))
        def check(**changes):
            candidate = SimpleNamespace(**(vars(element) | changes))
            return focus_recovery.clicked_edit(client, candidate, object(), (30, 40))
        self.assertTrue(check())
        for changes in (dict(CurrentHasKeyboardFocus=False), dict(CurrentIsEnabled=False),
                        dict(CurrentIsOffscreen=True), dict(CurrentIsPassword=True),
                        dict(CurrentControlType=50000), dict(GetCurrentPattern=lambda _: None),
                        dict(CurrentBoundingRectangle=SimpleNamespace(left=31, top=10, right=40, bottom=50))):
            with self.subTest(**changes):
                self.assertFalse(check(**changes))
        value.CurrentIsReadOnly = True
        self.assertFalse(check())
        value.CurrentIsReadOnly = False
        client.CompareElements.return_value = False
        client.ElementFromPoint.return_value.CurrentControlType = 50000  # Button overlay
        self.assertFalse(check())
        def fragment(kind):
            return SimpleNamespace(CurrentControlType=kind, CurrentIsKeyboardFocusable=False,
                                   GetCurrentPattern=lambda _: None)
        client.ElementFromPoint.return_value = fragment(50020)
        client.RawViewWalker.GetParentElement.side_effect = [
            fragment(50026), fragment(50007), fragment(50008), element]
        client.CompareElements.side_effect = [False, False, False, False, True]
        self.assertTrue(check())
        client.CompareElements.side_effect = None
        for action in (10000, 10010):
            item = fragment(50007)
            item.GetCurrentPattern = lambda which: which == action
            client.ElementFromPoint.return_value = item
            self.assertFalse(check())
