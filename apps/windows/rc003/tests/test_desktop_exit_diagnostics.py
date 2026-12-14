"""Verify persisted desktop lifecycle evidence without touching the user runtime."""

import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from motedeck import desktop_exit_diagnostics as lifecycle


_SOURCE = Path(lifecycle.__file__).resolve().parents[1]
_CHILD = """
from pathlib import Path
import sys
from unittest import mock

from motedeck import config, desktop_exit_diagnostics, private_profile, qt_settings_app, settings_ui

root = Path(sys.argv[1])
scenario = sys.argv[2]
config.config_root = lambda: root
private_profile.activate()

def desktop(**_options):
    desktop_exit_diagnostics.record("window_visibility", visibility="hidden")
    desktop_exit_diagnostics.record("event_loop_started")
    if scenario == "kill":
        (root / "ready").touch()
        import time
        time.sleep(60)
    if scenario == "exception":
        raise RuntimeError("sample private content")
    desktop_exit_diagnostics.record("exit_requested", exit_source="ui_request")
    desktop_exit_diagnostics.record("event_loop_returned", exit_code=0)

with mock.patch.object(qt_settings_app, "run_settings_window", side_effect=desktop):
    settings_ui.main(start_hidden=True)
"""


@unittest.skipUnless(sys.platform == "win32", "Windows desktop lifecycle")
class DesktopExitDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "logs" / "app.log"
        # The Windows venv launcher has its own PID. Kill the actual Python
        # process so the run marker belongs to the process being terminated.
        self.command = [sys._base_executable, "-c", _CHILD, str(self.root)]
        self.environment = dict(os.environ, PYTHONPATH=str(_SOURCE))

    def run_child(self, scenario):
        return subprocess.run(
            [*self.command, scenario], env=self.environment, capture_output=True,
            timeout=15, check=scenario != "exception",
        )

    def test_normal_exit_records_hidden_window_and_terminal_outcome(self):
        self.run_child("normal")
        log = self.log.read_text(encoding="utf-8")
        self.assertIn("desktop_lifecycle start", log)
        self.assertIn("mode=background", log)
        self.assertIn("desktop_lifecycle window_visibility", log)
        self.assertIn("visibility=hidden", log)
        self.assertIn("outcome=returned exit_source=ui_request", log)
        self.assertIn("last_event=event_loop_returned exit_code=0", log)
        self.assertEqual(list(self.log.parent.glob("desktop-run-*.json")), [])
        self.run_child("normal")
        self.assertNotIn("desktop_lifecycle previous_run", self.log.read_text(encoding="utf-8"))

    def test_windows_force_kill_is_recovered_in_the_existing_log(self):
        with subprocess.Popen(
            [*self.command, "kill"], env=self.environment, stderr=subprocess.PIPE,
        ) as process:
            try:
                deadline = time.monotonic() + 10
                while not (self.root / "ready").exists() and process.poll() is None:
                    if time.monotonic() >= deadline:
                        self.fail("child did not reach its event loop")
                    time.sleep(0.025)
                self.assertIsNone(process.poll())
                marker, = self.log.parent.glob("desktop-run-*.json")
                state = json.loads(marker.read_text(encoding="utf-8"))
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate(timeout=5)

        self.assertEqual(state["pid"], process.pid)
        self.run_child("normal")
        self.run_child("normal")
        log = self.log.read_text(encoding="utf-8")
        self.assertEqual(log.count("desktop_lifecycle previous_run"), 1)
        self.assertIn(f"previous_run_id={state['run_id']} previous_pid={process.pid}", log)
        self.assertIn("previous_last_event=event_loop_started", log)
        self.assertIn("previous_last_seen_utc=", log)
        self.assertIn("previous_outcome=missing_exit_record", log)

    def test_main_exception_is_recorded_without_message_or_full_paths(self):
        self.assertNotEqual(self.run_child("exception").returncode, 0)
        log = self.log.read_text(encoding="utf-8")
        self.assertIn("origin=desktop error_type=RuntimeError", log)
        self.assertIn("motedeck.settings_ui.main:", log)
        self.assertIn("outcome=exception", log)
        self.assertNotIn("sample private content", log)
        self.assertNotIn(str(_SOURCE), log)

    def test_failed_recovery_flush_preserves_previous_marker(self):
        with mock.patch.object(lifecycle.logging_setup, "get_logger"):
            run = lifecycle._DesktopRun(self.root, 5, start_hidden=False)
            run.record("event_loop_started")
            previous_marker = run.marker
            previous = previous_marker.read_bytes()
            with mock.patch.object(lifecycle.logging_setup, "flush_application_logs", return_value=False):
                next_run = lifecycle._DesktopRun(self.root, 5, start_hidden=True)
                next_run.recover()
                next_run.record("event_loop_started")
                next_run.finish("returned")
            self.assertEqual(previous_marker.read_bytes(), previous)

    def test_real_qml_close_logs_hiding_before_full_exit(self):
        from tests.test_qt_settings_app import (
            _APPLICATION_EXIT_PROBE_SCRIPT, _HAS_PYSIDE6, QT_TEST_BOOTSTRAP,
        )

        if not _HAS_PYSIDE6:
            self.skipTest("Qt unavailable")
        setup = """
from motedeck import desktop_exit_diagnostics, private_profile, qt_settings_app
private_profile.activate()
run_settings_window = qt_settings_app.run_settings_window

def tracked_window(*, start_hidden):
    with desktop_exit_diagnostics.track_desktop_run(start_hidden=start_hidden):
        return run_settings_window(start_hidden=start_hidden)

qt_settings_app.run_settings_window = tracked_window
"""
        environment = dict(
            self.environment, LOCALAPPDATA=str(self.root), QT_QPA_PLATFORM="offscreen",
            RC003_DISABLE_LIVE_INPUT="1", RC003_EXIT_PROBE_ACTION="window_close_hide",
        )
        result = subprocess.run(
            [sys.executable, "-c", QT_TEST_BOOTSTRAP + setup + _APPLICATION_EXIT_PROBE_SCRIPT],
            env=environment, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("TypeError: record_visibility()", result.stderr)
        log = self.root.joinpath("ClickPilot", "logs", "app.log").read_text(encoding="utf-8")
        entries = [line for line in log.splitlines() if "desktop_lifecycle" in line]
        hidden_index = next(i for i, line in enumerate(entries) if "visibility=hidden" in line)
        exit_index = next(i for i, line in enumerate(entries) if "exit_requested" in line)
        self.assertLess(hidden_index, exit_index)
        self.assertIn("exit_source=ui_request", entries[exit_index])
        self.assertTrue(any("desktop_lifecycle qt_about_to_quit" in line for line in entries))
        self.assertTrue(any("last_event=event_loop_returned exit_code=0" in line for line in entries))
