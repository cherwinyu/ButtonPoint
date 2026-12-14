import unittest

from motedeck.wetype_continuation.focus_recovery import FocusRecovery


class FocusRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.recovery = FocusRecovery(clock=lambda: self.now)
        self.target = (11, 22, 33)

    def test_incident_retries_start_fresh_only_once(self):
        for sequence, second in enumerate((0, 6, 12, 13, 48, 49, 50, 51), 1):
            self.now = second
            self.assertFalse(self.recovery.begin(sequence, None))
            notice = self.recovery.message(sequence)
            self.assertIn("键盘焦点", notice)
            self.assertIn("点击输入框", notice)
            self.assertEqual("重新按语音键" in notice, sequence > 1)
            self.assertIsNone(self.recovery.message(sequence - 1))
        self.now = 85
        self.assertTrue(self.recovery.begin(9, self.target))
        self.assertIsNone(self.recovery.message(8))
        self.assertIsNone(self.recovery.message(9))
        self.assertFalse(self.recovery.begin(10, self.target))

    def test_single_miss_does_not_break_normal_continuation(self):
        self.assertFalse(self.recovery.begin(1, self.target))
        self.recovery.begin(2, None)
        self.assertFalse(self.recovery.begin(3, self.target))
        self.recovery.begin(4, None)
        self.assertNotIn("连续", self.recovery.message(4))

    def test_duplicate_and_delayed_callbacks_cannot_advance_or_clear_streak(self):
        self.recovery.begin(3, None)
        first = self.recovery.message(3)
        self.assertFalse(self.recovery.begin(3, None))
        self.assertFalse(self.recovery.begin(2, self.target))
        self.assertEqual(self.recovery.message(3), first)
        self.recovery.begin(5, None)
        self.assertFalse(self.recovery.begin(5, self.target))
        self.assertTrue(self.recovery.begin(6, self.target))
        self.assertFalse(self.recovery.begin(5, None))
        self.assertIsNone(self.recovery.message(5))

    def test_timeout_expires_message_and_recovery(self):
        self.recovery.begin(1, None)
        self.recovery.begin(2, None)
        self.now += FocusRecovery.WINDOW_SECONDS
        self.assertIsNone(self.recovery.message(2))
        self.assertFalse(self.recovery.begin(3, self.target))
        self.recovery.begin(4, None)
        self.now += FocusRecovery.WINDOW_SECONDS
        self.recovery.begin(5, None)
        self.assertNotIn("连续", self.recovery.message(5))

    def test_reset_discards_streak_but_rejects_delayed_callbacks(self):
        self.recovery.begin(1, None)
        self.recovery.begin(2, None)
        self.recovery.reset()
        self.recovery.begin(2, None)
        self.assertIsNone(self.recovery.message(2))
        self.assertFalse(self.recovery.begin(3, self.target))
