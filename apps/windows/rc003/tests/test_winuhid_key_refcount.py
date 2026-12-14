from __future__ import annotations

import unittest

from motedeck import winuhid_windows


class FakeKeyboard(winuhid_windows.WinUHidKeyboard):
    def __init__(self):
        # Skip the real HID device constructor.
        self._lock = __import__("threading").RLock()
        self._held = []
        self._held_counts = {}
        self.reports = []

    def _submit(self, report: bytes) -> None:
        self.reports.append(report)



class WinUHidKeyRefcountTests(unittest.TestCase):
    def test_voice_modifier_survives_ordinary_key_tap(self):
        keyboard = FakeKeyboard()
        keyboard.key_down(("rctrl",))
        self.assertEqual(keyboard._held, ["rctrl"])
        keyboard.key_tap(("rctrl", "enter"))
        self.assertEqual(keyboard._held, ["rctrl"])
        self.assertEqual(keyboard._held_counts.get("rctrl"), 1)
        keyboard.key_up(("rctrl",))
        self.assertEqual(keyboard._held, [])

    def test_two_ordinary_holds_share_a_modifier(self):
        keyboard = FakeKeyboard()
        keyboard.key_down(("rctrl", "a"))
        keyboard.key_down(("rctrl", "b"))
        self.assertEqual(keyboard._held_counts["rctrl"], 2)
        keyboard.key_up(("rctrl", "a"))
        self.assertIn("rctrl", keyboard._held)
        self.assertIn("b", keyboard._held)
        self.assertNotIn("a", keyboard._held)
        keyboard.key_up(("rctrl", "b"))
        self.assertEqual(keyboard._held, [])


    def test_repeats_do_not_acquire_extra_references(self):
        keyboard = FakeKeyboard()
        tokens = ("rctrl", "a")
        keyboard.key_down(tokens)
        for _ in range(10):
            keyboard.key_repeat(tokens)
            self.assertEqual(keyboard._held_counts, {"rctrl": 1, "a": 1})
            self.assertEqual(keyboard.reports[-2], bytes([0x10, 0, 0, 0, 0, 0, 0, 0]))
            self.assertEqual(keyboard.reports[-1], bytes([0x10, 0, 4, 0, 0, 0, 0, 0]))
        keyboard.key_up(tokens)
        self.assertEqual(keyboard._held_counts, {})
        self.assertEqual(keyboard._held, [])
        self.assertEqual(keyboard.reports[-1], bytes(8))

    def test_two_owners_of_same_chord_release_once_each_after_repeats(self):
        keyboard = FakeKeyboard()
        tokens = ("rctrl", "a")
        keyboard.key_down(tokens)
        keyboard.key_down(tokens)
        for _ in range(4):
            keyboard.key_repeat(tokens)
        self.assertEqual(keyboard._held_counts, {"rctrl": 2, "a": 2})
        keyboard.key_up(tokens)
        self.assertEqual(keyboard._held_counts, {"rctrl": 1, "a": 1})
        self.assertEqual(keyboard.reports[-1][2], 4)
        keyboard.key_up(tokens)
        self.assertEqual(keyboard.reports[-1], bytes(8))
        self.assertEqual(keyboard._held_counts, {})

    def test_shared_modifier_keeps_other_owner_down_until_stop_cleanup(self):
        keyboard = FakeKeyboard()
        owners = {object(): ("rctrl", "a"), object(): ("rctrl", "b")}
        for tokens in owners.values():
            keyboard.key_down(tokens)
        for tokens in owners.values():
            for _ in range(3):
                keyboard.key_repeat(tokens)
        first = next(iter(owners))
        keyboard.key_up(owners.pop(first))
        self.assertEqual(keyboard._held_counts, {"rctrl": 1, "b": 1})
        # Stop releases one hold per remaining owner, not once per repeat.
        for owner in tuple(owners):
            keyboard.key_up(owners.pop(owner))
        self.assertEqual(keyboard._held, [])
        self.assertEqual(keyboard._held_counts, {})
        self.assertEqual(keyboard.reports[-1], bytes(8))

    def test_modifier_only_repeat_does_not_acquire_extra_references(self):
        keyboard = FakeKeyboard()
        keyboard.key_down(("rctrl",))
        for _ in range(5):
            keyboard.key_repeat(("rctrl",))
        self.assertEqual(keyboard._held_counts, {"rctrl": 1})
        keyboard.key_up(("rctrl",))
        self.assertEqual(keyboard.reports[-1], bytes(8))

    def test_repeat_without_prior_down_acquires_only_once(self):
        keyboard = FakeKeyboard()
        for _ in range(3):
            keyboard.key_repeat(("ctrl", "a"))
        self.assertEqual(keyboard._held_counts, {"ctrl": 1, "a": 1})
        keyboard.key_up(("ctrl", "a"))
        self.assertEqual(keyboard.reports[-1], bytes(8))

    def test_repeat_report_failure_keeps_release_cleanup_possible(self):
        for failing_report in (1, 2):
            with self.subTest(failing_report=failing_report):
                keyboard = FakeKeyboard()
                keyboard.key_down(("rctrl", "a"))
                submit = keyboard._submit
                calls = []
                def fail_once(report):
                    calls.append(report)
                    if len(calls) == failing_report:
                        raise winuhid_windows.WinUHidUnavailableError("mock report failure")
                    submit(report)
                keyboard._submit = fail_once
                with self.assertRaises(winuhid_windows.WinUHidUnavailableError):
                    keyboard.key_repeat(("rctrl", "a"))
                self.assertEqual(keyboard._held_counts, {"rctrl": 1, "a": 1})
                self.assertEqual(set(keyboard._held), {"rctrl", "a"})
                keyboard._submit = submit
                keyboard.key_up(("rctrl", "a"))
                self.assertEqual(keyboard._held_counts, {})
                self.assertEqual(keyboard.reports[-1], bytes(8))

    def test_host_close_stops_and_destroys_device_once_after_repeats(self):
        from unittest.mock import Mock

        keyboard = FakeKeyboard()
        keyboard._device = object()
        device = keyboard._device
        keyboard._dll = Mock()
        keyboard.key_down(("ctrl", "a"))
        keyboard.key_repeat(("ctrl", "a"))
        keyboard.close()
        keyboard.close()
        keyboard._dll.WinUHidStopDevice.assert_called_once_with(device)
        keyboard._dll.WinUHidDestroyDevice.assert_called_once_with(device)
        self.assertIsNone(keyboard._device)
