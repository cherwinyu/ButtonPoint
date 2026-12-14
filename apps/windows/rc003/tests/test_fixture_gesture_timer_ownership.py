"""Fixture teardown must retire real gesture timers, not wait for expiry."""
import io
import threading
import unittest
from unittest import mock

from tests import test_upstream_app_028 as upstream_tests


class FixtureGestureTimerOwnershipTests(unittest.TestCase):
    def test_mic_mapping_fixtures_leave_no_timer_or_late_gesture_callback(self):
        names = (
            "test_late_audio_start_still_reaches_block_after_voice_to_ordinary_rebind",
            "test_restoring_the_mic_voice_mapping_clears_the_published_block",
        )
        cases = [upstream_tests.VoiceMappingProductBoundaryTests(name) for name in names]
        baseline = set(threading.enumerate())
        output = io.StringIO()
        result = unittest.TextTestRunner(stream=output).run(unittest.TestSuite(cases))
        self.assertTrue(result.wasSuccessful(), output.getvalue())
        self.assertFalse(set(threading.enumerate()) - baseline)
        timer_count = 0
        for case in cases:
            dispatcher = case.app._button_gestures
            callbacks = [mock.Mock() for _ in range(4)]
            (dispatcher._on_trigger, dispatcher._on_hold_start,
             dispatcher._on_hold_repeat, dispatcher._on_hold_end) = callbacks
            for timer in case._owned_gesture_timers:
                if isinstance(timer, threading.Timer):
                    timer_count += 1
                    self.assertFalse(timer.is_alive())
                    # Simulate an already-delivered timer callback after teardown.
                    # Production generation invalidation must reject it.
                    timer.function(*timer.args, **timer.kwargs)
            for callback in callbacks:
                callback.assert_not_called()
        self.assertGreaterEqual(timer_count, 4)


if __name__ == "__main__":
    unittest.main()
