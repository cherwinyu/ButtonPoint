"""Pure construction/path tests; never calls shell, COM, or a live HWND."""
import ctypes
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock
from motedeck import taskbar_identity_windows as t
class TaskbarPreservationTests(unittest.TestCase):
    def test_guid_tail_has_eight_bytes_not_sixteen_overlapping_nibbles(self):
        g=t._GUID.from_string("{00112233-4455-6677-8899-aabbccddeeff}")
        tail=getattr(g,g._fields_[-1][0]);self.assertEqual(bytes(tail),bytes.fromhex("8899aabbccddeeff"))
    def test_source_relaunch_targets_running_runtime_not_old_desktop_copy(self):
        with mock.patch.object(sys,"frozen",False,create=True),mock.patch.object(Path,"is_file",return_value=False):
            cmd=t._relaunch_command()
        self.assertIn(str(Path(t.__file__).resolve().parents[1]/"launcher.py"),cmd)
        self.assertNotIn("Desktop",cmd)
