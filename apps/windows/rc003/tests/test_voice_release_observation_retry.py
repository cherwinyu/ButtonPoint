"""No native calls: retry observation, never input injection or safety guards."""
import unittest
from types import SimpleNamespace
from unittest import mock
from motedeck import win32_input as w
class ReleaseObservationTests(unittest.TestCase):
    def setUp(self):
        self.receipt=SimpleNamespace(generation=1,installation_epoch=1)
        self.guard=SimpleNamespace(generation=1,installation_epoch=1)
        self.tick=0
    def clock(self): self.tick+=.005;return self.tick
    def observe(self,query,guard=None,ambiguous=lambda vk:False):
        return w._wait_for_logical_key_up(165,_confirmation=self.receipt,_query=query,
          _guard_query=guard or (lambda vk:self.guard),_ambiguous_owner_query=ambiguous,
          _sleep=lambda seconds:None,_clock=self.clock,_timeout=.03)
    def test_unknown_context_then_confirmed_up_uses_existing_settle_budget(self):
        q=mock.Mock(side_effect=[None,False]);self.assertTrue(self.observe(q));self.assertEqual(q.call_count,2)
    def test_unknown_then_down_then_up_still_requires_confirmed_up(self):
        q=mock.Mock(side_effect=[None,True,False]);self.assertTrue(self.observe(q));self.assertEqual(q.call_count,3)
    def test_permanently_unknown_is_bounded_and_not_acknowledged(self):
        q=mock.Mock(return_value=None);self.assertIsNone(self.observe(q));self.assertLessEqual(q.call_count,8)
    def test_physical_ambiguity_never_retried_or_acknowledged(self):
        q=mock.Mock();self.assertIsNone(self.observe(q,ambiguous=lambda vk:True));q.assert_not_called()
    def test_guard_generation_change_is_not_retried(self):
        q=mock.Mock(return_value=None);g=mock.Mock(side_effect=[self.guard,SimpleNamespace(generation=2,installation_epoch=1)])
        self.assertIsNone(self.observe(q,guard=g));self.assertEqual(q.call_count,1)
    def test_still_down_remains_failure_at_deadline(self):
        self.assertFalse(self.observe(lambda vk:True))
