"""Tests for staged Shift+Enter delivery and IME open-status guarding."""

import types
import unittest
from unittest import mock

from motedeck import key_mapping, win32_input, win32_keys
from motedeck.mobile_controller.windows.backend import WindowsBackend


class RecordingSender:
    def __init__(self, sent_counts=None, fail_on_call=None):
        self._sent_counts = list(sent_counts or [])
        self._fail_on_call = fail_on_call
        self.calls = []

    def __call__(self, events):
        idx = len(self.calls)
        self.calls.append(list(events))
        if self._fail_on_call is not None and idx == self._fail_on_call:
            raise RuntimeError(f"boom at call {idx}")
        if self._sent_counts:
            return self._sent_counts.pop(0)
        return len(events)


class SendShiftEnterTests(unittest.TestCase):
    def setUp(self):
        self.vk_shift = win32_keys.VK_CODES["shift"]
        self.vk_enter = win32_keys.VK_CODES["enter"]

    def test_sends_four_staged_edges_with_inter_edge_delays(self):
        sender = RecordingSender()
        sleeps = []
        win32_input.send_shift_enter(
            _sender=sender,
            _sleep=sleeps.append,
        )
        self.assertEqual(
            sender.calls,
            [
                [(self.vk_shift, False)],
                [(self.vk_enter, False)],
                [(self.vk_enter, True)],
                [(self.vk_shift, True)],
            ],
        )
        self.assertEqual(
            sleeps,
            [
                win32_input.SHIFT_ENTER_PRE_KEY_DELAY_SECONDS,
                win32_input.SHIFT_ENTER_KEY_HOLD_SECONDS,
                win32_input.SHIFT_ENTER_POST_KEY_DELAY_SECONDS,
            ],
        )

    def test_physical_key_preflight_blocks_before_any_input(self):
        sender = RecordingSender()
        with self.assertRaises(win32_input.PhysicalKeyInUseError):
            win32_input.send_shift_enter(
                _sender=sender,
                _key_down_query=lambda vk: vk == self.vk_shift,
                _sleep=lambda _d: None,
            )
        self.assertEqual(sender.calls, [])

    def test_unavailable_on_first_step_reraises_without_rollback(self):
        calls = []

        def sender(events):
            calls.append(list(events))
            raise win32_input.Win32InputUnavailableError("no windows")

        with self.assertRaises(win32_input.Win32InputUnavailableError):
            win32_input.send_shift_enter(_sender=sender, _sleep=lambda _d: None)
        self.assertEqual(calls, [[(self.vk_shift, False)]])

    def test_zero_delivery_at_enter_down_releases_held_shift(self):
        sender = RecordingSender(sent_counts=[1, 0, 1])
        with self.assertRaises(OSError) as ctx:
            win32_input.send_shift_enter(_sender=sender, _sleep=lambda _d: None)
        self.assertNotIsInstance(ctx.exception, win32_input.InputCleanupIncompleteError)
        self.assertEqual(
            sender.calls,
            [
                [(self.vk_shift, False)],
                [(self.vk_enter, False)],
                [(self.vk_shift, True)],
            ],
        )

    def test_exception_at_enter_down_releases_enter_and_shift_in_reverse_order(self):
        sender = RecordingSender(fail_on_call=1)
        with self.assertRaises(OSError) as ctx:
            win32_input.send_shift_enter(_sender=sender, _sleep=lambda _d: None)
        self.assertNotIsInstance(ctx.exception, win32_input.InputCleanupIncompleteError)
        self.assertEqual(
            sender.calls,
            [
                [(self.vk_shift, False)],
                [(self.vk_enter, False)],
                [(self.vk_enter, True)],
                [(self.vk_shift, True)],
            ],
        )

    def test_failed_rollback_raises_input_cleanup_incomplete_error(self):
        sender = RecordingSender(sent_counts=[1, 0, 0])
        with self.assertRaises(win32_input.InputCleanupIncompleteError):
            win32_input.send_shift_enter(_sender=sender, _sleep=lambda _d: None)

    def test_ime_guard_restores_when_chinese_flips_to_english_on_same_focus(self):
        sender = RecordingSender()
        sleeps = []
        probe = mock.Mock(side_effect=[(100, 200, True), (100, 200, False)])
        restore = mock.Mock(return_value=True)
        trace = mock.Mock(enabled=True)
        with mock.patch.object(win32_input, "_diagnostic_trace", trace):
            win32_input.send_shift_enter(
                _sender=sender,
                _sleep=sleeps.append,
                _ime_probe=probe,
                _ime_restore=restore,
            )
        restore.assert_called_once_with((100, 200))
        self.assertEqual(sleeps[-1], win32_input.SHIFT_ENTER_IME_SETTLE_SECONDS)
        trace.emit.assert_called_once_with(
            "shift_enter_ime_guard",
            before_open=True,
            after_open=False,
            restored=True,
        )

    def test_ime_guard_does_not_restore_when_focus_changes_or_stays_chinese_or_started_english(self):
        for readings in (
            [(100, 200, True), (100, 200, True)],
            [(100, 200, True), (100, 999, False)],
            [(100, 200, True), (999, 200, False)],
            [(100, 200, False)],
            [(100, 200, None)],
            [None],
        ):
            with self.subTest(readings=readings):
                sender = RecordingSender()
                probe = mock.Mock(side_effect=readings)
                restore = mock.Mock(return_value=True)
                win32_input.send_shift_enter(
                    _sender=sender,
                    _sleep=lambda _d: None,
                    _ime_probe=probe,
                    _ime_restore=restore,
                )
                restore.assert_not_called()

    def test_mobile_backend_uses_send_shift_enter_when_present(self):
        native = mock.Mock()
        backend = WindowsBackend(native=native, eligible=lambda: True)
        backend.action("keyboard.shift_enter")
        native.send_shift_enter.assert_called_once_with()
        native.send_key_combo_tap.assert_not_called()

    def test_mobile_backend_falls_back_to_combo_tap_if_send_shift_enter_absent(self):
        class MinimalNative:
            def __init__(self):
                self.taps = []

            def send_key_combo_tap(self, tokens):
                self.taps.append(tuple(tokens))

        native = MinimalNative()
        backend = WindowsBackend(native=native, eligible=lambda: True)
        backend.action("keyboard.shift_enter")
        self.assertEqual(native.taps, [("shift", "enter")])


class ButtonRoutingShiftEnterTests(unittest.TestCase):
    def test_shift_enter_action_dispatches_to_send_shift_enter(self):
        from motedeck import app_button_routing

        dummy = mock.MagicMock()
        dummy._button_key_release_pending = None
        dummy._button_mouse_release_pending = None
        dummy._button_hold_release_pending = set()
        dummy._diagnostic_trace = mock.MagicMock()
        dummy._diagnostic_trace._local = types.SimpleNamespace(action="")
        with mock.patch.object(win32_input, "send_shift_enter") as send_shift_enter, \
                mock.patch.object(win32_input, "send_key_combo_tap") as send_combo:
            app_button_routing.ButtonRoutingMixin._apply_button_action_locked(
                dummy,
                key_mapping.ButtonAction(key_mapping.ActionKind.SHIFT_ENTER),
            )
        send_shift_enter.assert_called_once_with()
        send_combo.assert_not_called()


if __name__ == "__main__":
    unittest.main()
