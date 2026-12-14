"""Bridge ownership wiring only; no real device/driver claims."""
import logging
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from motedeck.app_runtime_status import RuntimeStatusMixin
from motedeck import button_gesture


class Timer:
    def __init__(self, delay, callback):
        self.callback = callback
    def start(self):
        pass
    def cancel(self):
        pass  # deliberately let tests fire stale callbacks


class MouseInputOwnerWiringTests(unittest.TestCase):
    def make_app(self):
        app = RuntimeStatusMixin()
        app._logger = logging.getLogger("test.mouse-owner")
        app._input_arbitration_lock = threading.RLock()
        app._button_action_lock = threading.RLock()
        app._pointer_consumes_single = set()
        app._pointer_owned_gesture_buttons = set()
        app._button_hold_release_pending = set()
        app._button_key_release_pending = None
        app._button_mouse_release_pending = None
        app._block_input_until_release = mock.Mock()
        app._remote_pointer = SimpleNamespace(
            quiesce=mock.Mock(return_value=True), resume=mock.Mock(return_value=True))
        return app

    def test_released_mouse_double_timer_is_cancelled_but_other_button_survives(self):
        app = self.make_app()
        timers, output = [], []
        def factory(delay, callback):
            timer = Timer(delay, callback)
            timers.append(timer)
            return timer
        gestures = button_gesture.ButtonGestureDispatcher(
            is_action_configured=lambda *_: True,
            on_trigger=lambda *x: output.append(x),
            timer_factory=factory, hold_timer_factory=factory)
        app._button_gestures = gestures
        try:
            gestures.press("left")
            gestures.release("left")
            old_timers = list(timers)
            app._pointer_owned_gesture_buttons.add("left")
            # A separate, non-mouse button must not be cancelled.
            gestures.press("enter")
            self.assertTrue(app._quiesce_mouse_input_owner())
            self.assertTrue(gestures._recognizer.is_pressed("enter"))
            app._block_input_until_release.assert_called_once_with(set())
            # Fresh physical press after cancellation is a distinct generation.
            gestures.press("left")
            for timer in old_timers:
                timer.callback()
            self.assertEqual(output, [])
            self.assertTrue(gestures._recognizer.is_pressed("left"))
        finally:
            gestures.reset()

    def test_cancels_only_owned_hold_token_not_unrelated_hold(self):
        app = self.make_app()
        released = []
        gestures = button_gesture.ButtonGestureDispatcher(
            is_action_configured=lambda *_: False,
            on_trigger=lambda *_: None, on_hold_end=released.append,
            timer_factory=Timer, hold_timer_factory=Timer)
        left, other = object(), object()
        gestures._sustained_tokens.update(left=left, enter=other)
        app._button_gestures = gestures
        app._pointer_owned_gesture_buttons.add("left")
        app._pointer_consumes_single.add("left")
        try:
            self.assertTrue(app._quiesce_mouse_input_owner())
            self.assertEqual(released, [left])
            self.assertIs(gestures._sustained_tokens["enter"], other)
            app._block_input_until_release.assert_called_once_with({"left"})
        finally:
            gestures.reset()

    def test_pending_key_release_or_pointer_output_never_acknowledged(self):
        app = self.make_app()
        app._button_gestures = mock.Mock()
        app._button_key_release_pending = ("CTRL", "LEFT")
        self.assertFalse(app._quiesce_mouse_input_owner())
        app._button_key_release_pending = None
        app._remote_pointer.quiesce.return_value = False
        self.assertFalse(app._quiesce_mouse_input_owner())
        app._remote_pointer.quiesce.return_value = True
        self.assertTrue(app._quiesce_mouse_input_owner())

    def test_registry_failure_retains_owner_and_success_unregisters(self):
        app = self.make_app()
        app._mouse_input_owner_registered = True
        app._mouse_input_release_allowed = True
        with mock.patch("motedeck.mouse_control.release_registered_input_owner",
                        create=True, side_effect=[False, True]), \
             mock.patch("motedeck.mouse_control.unregister_input_owner",
                        create=True, return_value=True) as unregister:
            self.assertFalse(app._finish_mouse_input_shutdown(0.0))
            self.assertTrue(app._mouse_input_owner_registered)
            unregister.assert_not_called()
            self.assertTrue(app._finish_mouse_input_shutdown(0.2))
            self.assertFalse(app._mouse_input_owner_registered)
            unregister.assert_called_once_with(app)

    def test_registration_endpoint_failure_retains_only_actual_owner(self):
        for actually_registered in (True, False):
            with self.subTest(actually_registered=actually_registered):
                app = self.make_app()
                with mock.patch("motedeck.mouse_control.register_input_owner", create=True,
                                side_effect=RuntimeError("registration failed")), \
                     mock.patch("motedeck.mouse_control.registered_input_owner_is", create=True,
                                return_value=actually_registered):
                    with self.assertRaisesRegex(RuntimeError, "registration failed"):
                        app._register_mouse_input_owner()
                    self.assertTrue(app._mouse_input_owner_registration_attempted)
                    self.assertEqual(app._mouse_input_owner_registered, actually_registered)


if __name__ == "__main__":
    unittest.main()
