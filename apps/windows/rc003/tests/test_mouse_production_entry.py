"""Actual entry dispatch compatibility; no real UI/bridge/process is started."""
import ctypes
import sys
import unittest
from unittest import mock
with mock.patch.object(ctypes,'WINFUNCTYPE',getattr(ctypes,'WINFUNCTYPE',ctypes.CFUNCTYPE),create=True):
    from motedeck import __main__ as entry
    from motedeck import bridge_launcher

class EntryTests(unittest.TestCase):
    def test_legacy_bridge_flag_uses_same_hidden_desktop_not_standalone_worker(self):
        with mock.patch.object(sys,'argv',['ButtonPoint','--bridge']),mock.patch.object(entry.dev_session,'consume_marker',side_effect=lambda args:args),mock.patch.object(entry.dev_session,'is_isolated',return_value=False),mock.patch.object(entry,'_run_settings') as settings:
            entry._dispatch_main()
        settings.assert_called_once_with(start_hidden=True,start_bridge=True,activate_duplicate=False)

    def test_default_launch_is_the_existing_in_process_bridge(self):
        with mock.patch.object(bridge_launcher,'start_in_process_bridge',return_value=mock.sentinel.launch) as start:
            result=bridge_launcher.start_bridge_launch()
        self.assertIs(result,mock.sentinel.launch)
        start.assert_called_once_with(grace_checks=bridge_launcher.DEFAULT_GRACE_CHECKS)
