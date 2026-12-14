"""Real non-reentrant lock regressions; all device/native boundaries are fakes."""
import threading
import unittest
from unittest.mock import patch

from . import ptt_policy_harness as h


class VoiceClassifierLockingTests(unittest.TestCase):
    def setUp(self):
        known = patch.object(h.config, '_known_interval_button_ids',
                             lambda: set(h.key_mapping.default_button_actions()))
        known.start()
        self.addCleanup(known.stop)

    def bounded(self, callback):
        errors = []
        def run():
            try:
                callback()
            except BaseException as exc:
                errors.append(exc)
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(2)
        self.assertFalse(worker.is_alive(), 'classifier re-entered non-reentrant shortcut lock')
        if errors:
            raise errors[0]

    def test_expired_press_under_real_lock_returns_once(self):
        app = h.fixture(enabled=True)
        app._voice_shortcut.lock = threading.Lock()
        app.clock.advance(1)
        def arm():
            with app._voice_shortcut.lock:
                app._arm_voice_shortcut_press_delay_locked(h.voice_controller.VoiceHostAction.KEY_DOWN, 2)
        self.bounded(arm)
        self.assertEqual(app.events.count('KEY_DOWN'), 1)
        self.assertEqual(app.events.count('DELIVERY'), 1)
        self.assertIsNone(app._voice_delayed_press_token)

    def test_early_callback_crossing_threshold_does_not_reenter_lock(self):
        app = h.fixture(enabled=True)
        app._voice_shortcut.lock = threading.Lock()
        with app._voice_shortcut.lock:
            app._arm_voice_shortcut_press_delay_locked(h.voice_controller.VoiceHostAction.KEY_DOWN, 2)
        token = app._voice_delayed_press_token
        times = iter((100.1, 100.3, 100.3))
        app._voice_clock_now = lambda: next(times)
        self.bounded(lambda: app._voice_shortcut_press_delay_elapsed(token))
        self.assertEqual(app.events.count('KEY_DOWN'), 1)
        self.assertIsNone(app._voice_delayed_press_token)
        self.bounded(lambda: app._voice_shortcut_press_delay_elapsed(token))
        self.assertEqual(app.events.count('KEY_DOWN'), 1)

    def test_public_arbitration_remains_available_after_delayed_initialization(self):
        app = h.fixture_public(enabled=True)
        app._voice_shortcut.lock = threading.Lock()
        app._capture_voice_focus_before = lambda: app.clock.advance(1)
        self.bounded(lambda: app._on_button_event('mic', True, event_source='hid'))
        self.assertEqual(app.events.count('KEY_DOWN'), 1)
        self.bounded(lambda: app._on_button_event('mic', False, event_source='hid'))
        self.assertEqual(app._voice_edge_ticket, app._voice_edge_next)
        self.assertFalse(app._voice_shortcut_physical_sources_down)


    def test_late_release_classifies_under_real_lock_without_reentry(self):
        app = h.fixture(enabled=True)
        app._voice_shortcut.lock = threading.Lock()
        with app._voice_shortcut.lock:
            action = app._voice_shortcut.controller.on_mic_button_pressed()
            app._arm_voice_shortcut_press_delay_locked(action, 2)
        def release():
            with app._voice_shortcut.lock:
                h.release(app, elapsed=1)
        self.bounded(release)
        self.assertEqual(app.events.count('KEY_DOWN'), 1)
        self.assertEqual(app.events.count('KEY_UP'), 1)


if __name__ == '__main__':
    unittest.main()
