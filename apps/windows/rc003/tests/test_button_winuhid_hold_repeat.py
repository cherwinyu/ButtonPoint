from __future__ import annotations

import logging
import threading
import unittest
from unittest.mock import Mock, patch

from motedeck import app_button_routing, injection_backend, key_mapping, winuhid_windows


class RecordingKeyboard(winuhid_windows.WinUHidKeyboard):
    def __init__(self):
        self._lock = threading.RLock()
        self._held = []
        self._held_counts = {}
        self.reports = []

    def _submit(self, report):
        self.reports.append(report)


class HoldRouting(app_button_routing.ButtonRoutingMixin):
    def __init__(self):
        self._logger = logging.getLogger(__name__)
        self._button_action_lock = threading.RLock()
        self._button_key_holds = {}
        self._button_tap_hold_actions = {}
        self._button_hold_repeat_suppressed = set()
        self._accept_input_events = True
        self._bindings = {}
        self._release_pending_button_inputs = lambda: True
        self._finish_button_input_release_if_complete_locked = lambda: None


class WinUHidButtonHoldRepeatTests(unittest.TestCase):
    def setUp(self):
        self.routing = HoldRouting()
        self.keyboard = RecordingKeyboard()
        self.backend = injection_backend.WinUHidBackend()
        self.operations = []

        def request(message):
            op = message["op"]
            self.operations.append(op)
            self.assertIn(op, ("key_down", "key_repeat", "key_up"))
            getattr(self.keyboard, op)(message["tokens"])

        self.backend._request = request
        self.enterContext(patch.object(app_button_routing, "_mouse_engine_is_active", return_value=False))

    def begin(self, owner, button, tokens):
        action = key_mapping.ButtonAction(kind=key_mapping.ActionKind.KEY_COMBO,
                                          keys=tokens, inject_mode=key_mapping.INJECT_MODE_WINUHID)
        with patch.object(key_mapping, "button_action_for", return_value=action), \
             patch.object(injection_backend, "backend_for", return_value=self.backend):
            self.routing._begin_button_key_hold(owner, button)

    def test_multiple_repeats_release_with_one_up(self):
        owner = object()
        self.begin(owner, "up", ("rctrl", "a"))
        self.assertEqual(self.keyboard._held_counts, {"rctrl": 1, "a": 1})

        for _ in range(3):
            self.routing._on_button_hold_repeat("up", owner)
        self.routing._end_button_key_hold(owner)

        self.assertEqual(self.keyboard._held_counts, {})
        self.assertEqual(self.keyboard.reports[-1], bytes(8))
        self.assertEqual(self.operations, ["key_down", "key_repeat", "key_repeat",
                                           "key_repeat", "key_up"])

    def test_repeats_do_not_acquire_references_to_shared_modifier(self):
        first, second = object(), object()
        self.begin(first, "up", ("rctrl", "a"))
        self.begin(second, "down", ("rctrl", "b"))

        for _ in range(3):
            self.routing._on_button_hold_repeat("up", first)
            self.routing._on_button_hold_repeat("down", second)
        self.routing._end_button_key_hold(first)

        self.assertEqual(self.keyboard._held_counts, {"rctrl": 1, "b": 1})
        self.assertEqual(self.keyboard.reports[-1], bytes([0x10, 0, 5, 0, 0, 0, 0, 0]))
        self.routing._end_button_key_hold(second)
        self.assertEqual(self.keyboard._held_counts, {})
        self.assertEqual(self.keyboard.reports[-1], bytes(8))

    def test_other_backends_keep_pr9_untracked_repeat_path(self):
        for backend_type in (injection_backend.SendInputBackend,
                             injection_backend.InterceptionBackend):
            with self.subTest(backend=backend_type.__name__):
                backend = backend_type()
                backend.key_down = Mock()
                backend.key_repeat = Mock()
                owner = object()
                self.routing._button_key_holds[owner] = (("a",), backend)
                self.routing._on_button_hold_repeat("up", owner)
                backend.key_down.assert_called_once_with(("a",), require_tracked_hold=False)
                backend.key_repeat.assert_not_called()
