import io
import threading
import unittest
from tests import test_button_gesture as gesture_tests


class DispatcherFixtureTimerOwnershipTests(unittest.TestCase):
    def test_direct_dispatcher_fixtures_join_timers_and_reject_late_callbacks(self):
        cases = [gesture_tests.ButtonGestureDispatcherTests(name) for name in (
            "test_stale_repeat_timer_cannot_attach_to_a_new_hold",
            "test_stale_long_timer_cannot_trigger_a_new_hold_early",
            "test_wheel_repeat_accelerates_and_release_cancels_next_step",
        )]
        baseline = set(threading.enumerate())
        output = io.StringIO()
        result = unittest.TextTestRunner(stream=output).run(unittest.TestSuite(cases))
        self.assertTrue(result.wasSuccessful(), output.getvalue())
        self.assertFalse(set(threading.enumerate()) - baseline)
        real_timers = 0
        for case in cases:
            before = [list(getattr(case, name)) for name in
                      ("triggers", "holds_started", "holds_repeated", "holds_ended")]
            for dispatcher, timers in case._owned_dispatchers:
                for timer in timers:
                    if isinstance(timer, threading.Timer):
                        real_timers += 1
                        self.assertFalse(timer.is_alive())
                        timer.function(*timer.args, **timer.kwargs)
            after = [list(getattr(case, name)) for name in
                     ("triggers", "holds_started", "holds_repeated", "holds_ended")]
            self.assertEqual(after, before)
        self.assertGreater(real_timers, 0)


class IntervalFixtureTimerOwnershipTests(unittest.TestCase):
    def test_per_button_interval_fixtures_join_real_hold_timers(self):
        from tests import test_button_intervals as interval_tests
        cases = [interval_tests.PerButtonGestureWindowTests(name) for name in (
            "test_two_buttons_can_use_different_windows",
            "test_zero_interval_fires_single_immediately",
        )]
        baseline = set(threading.enumerate())
        output = io.StringIO()
        result = unittest.TextTestRunner(stream=output).run(unittest.TestSuite(cases))
        self.assertTrue(result.wasSuccessful(), output.getvalue())
        self.assertFalse(set(threading.enumerate()) - baseline)
        timers = [timer for case in cases for _, owned in case._owned_dispatchers
                  for timer in owned if isinstance(timer, threading.Timer)]
        self.assertTrue(timers)
        self.assertTrue(all(not timer.is_alive() for timer in timers))


if __name__ == "__main__":
    unittest.main()
