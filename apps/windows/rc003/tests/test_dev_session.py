"""Developer source-session marker tests without starting real processes."""

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from motedeck import bridge_launcher, dev_session, hid_source_injector, isolated_settings_runtime
from motedeck.__main__ import INVALID_ARGUMENTS_EXIT_CODE, main


class DevSessionTests(unittest.TestCase):
    def test_isolated_settings_refuses_hardware_worker_before_dispatch(self):
        flags = ["motedeck", "--isolated-test", "--rc003-source-injector"]
        with (
            patch.object(sys, "argv", flags),
            patch.dict(os.environ, {}, clear=True),
            patch.object(hid_source_injector, "main", return_value=0) as worker,
        ):
            with self.assertRaises(SystemExit) as refused:
                main()
            worker.assert_not_called()
        self.assertEqual(refused.exception.code, INVALID_ARGUMENTS_EXIT_CODE)

    def test_isolated_root_rejects_reparse_flag_even_if_resolution_keeps_path(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            source = workspace / "src" / "motedeck" / "dev_session.py"
            reparse = workspace / ".build"
            real_lstat = Path.lstat

            def lstat(path):
                if path == reparse:
                    return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
                return real_lstat(path)

            with patch.object(dev_session, "__file__", str(source)), patch.object(Path, "lstat", lstat):
                with self.assertRaises(ValueError):
                    isolated_settings_runtime.checked_root()

    def test_marker_is_consumed_and_enables_child_inheritance(self):
        with patch.dict(os.environ, {}, clear=True):
            arguments = dev_session.consume_marker(
                ["--settings", dev_session.DEV_SESSION_FLAG]
            )

            self.assertEqual(arguments, ["--settings"])
            self.assertTrue(dev_session.is_active())
            self.assertEqual(os.environ[dev_session.DEV_SESSION_ENV], "1")

    def test_inactive_commands_are_unchanged(self):
        with patch.dict(os.environ, {}, clear=True):
            command = ["python.exe", "-m", "motedeck", "--settings"]
            self.assertEqual(dev_session.mark_command(command), command)

    def test_source_bridge_and_settings_children_keep_the_marker(self):
        with patch.dict(
            os.environ,
            {dev_session.DEV_SESSION_ENV: "1"},
            clear=True,
        ):
            bridge_command = bridge_launcher.build_launch_command(
                frozen=False,
                executable=r"C:\Python312\pythonw.exe",
            )
            settings_command = bridge_launcher.build_settings_command(
                frozen=False,
                executable=r"C:\Python312\pythonw.exe",
            )

            self.assertEqual(bridge_command[-1], dev_session.DEV_SESSION_FLAG)
            self.assertEqual(settings_command[-1], dev_session.DEV_SESSION_FLAG)


if __name__ == "__main__":
    unittest.main()
