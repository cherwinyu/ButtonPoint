"""Production Qt final-exit integration; no native input or device mutation."""
from contextlib import ExitStack
import unittest
import threading
from unittest import mock
from tests import test_qt_settings_app as fixtures
from tests.qt_test_bootstrap import without_mouse_status_disk_writes
from motedeck import qt_settings_app as app
from motedeck import winuhid_host_windows as host
from motedeck import owned_diagnostic_process as owned


@unittest.skipUnless(fixtures._HAS_PYSIDE6, 'Qt unavailable')
class WinUHidQtFinalExitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.gui = QApplication.instance() or QApplication([])
    setUp = fixtures.RunSettingsWindowShutdownCoverageTests.setUp
    tearDown = fixtures.RunSettingsWindowShutdownCoverageTests.tearDown
    _fake_classes = fixtures.RunSettingsWindowShutdownCoverageTests._fake_classes

    def run_case(self, *, qml_error=None, host_error=None, bridge_stopped=True, inputs_settled=True, navigation_error=None, diagnostics_error=None):
        events = []
        mouse_threads_before = {
            thread for thread in threading.enumerate()
            if thread.name == "motedeck-mouse-control"
        }
        classes = self._fake_classes(load_side_effect=qml_error, root_objects=[object()])
        def cleanup_step(name, error=None):
            events.append(name)
            if error is not None:
                raise error
        def host_shutdown():
            events.append('winuhid')
            if host_error is not None:
                raise host_error
        with ExitStack() as stack:
            stack.enter_context(without_mouse_status_disk_writes())
            stack.enter_context(mock.patch.object(app, '_load_qt_classes', return_value=classes))
            # This function creates a REAL MouseControlService. Observe its
            # shutdown, but never replace the actual stop/join with a True stub.
            mouse_shutdown = stack.enter_context(mock.patch.object(
                app, '_shutdown_mouse_controller', wraps=app._shutdown_mouse_controller
            ))
            stack.enter_context(mock.patch.object(classes['SettingsController'], 'shutdownForProcessExit', side_effect=lambda: events.append('inputs') or inputs_settled))
            stack.enter_context(mock.patch.object(app.bridge_launcher, 'stop_in_process_bridge', side_effect=lambda **kw: events.append('bridge') or bridge_stopped))
            stack.enter_context(mock.patch.object(app.element_navigation_control_windows, 'shutdown_element_navigation', side_effect=lambda: cleanup_step('navigation', navigation_error)))
            stack.enter_context(mock.patch.object(host, 'shutdown_host', side_effect=host_shutdown))
            stack.enter_context(mock.patch.object(owned, 'begin_shutdown', side_effect=lambda: events.append('admission')))
            stack.enter_context(mock.patch.object(owned, 'shutdown_diagnostics', side_effect=lambda: events.append('processes')))
            stack.enter_context(mock.patch.object(app, '_shutdown_diagnostics_workers', side_effect=lambda: cleanup_step('diagnostics', diagnostics_error)))
            stack.enter_context(mock.patch.object(app.audio_playback, 'cleanup_retained_portaudio_test_resources', side_effect=lambda **kw: events.append('audio')))
            error = None
            try:
                result = app.run_settings_window()
            except Exception as exc:
                error = exc; result = None
        mouse_shutdown.assert_called_once()
        mouse_controller = mouse_shutdown.call_args.args[0]
        self.assertIsNotNone(mouse_controller)
        self.assertFalse(mouse_controller._service._thread.is_alive())
        self.assertEqual(
            {thread for thread in threading.enumerate()
             if thread.name == "motedeck-mouse-control"},
            mouse_threads_before,
            "final-exit fixture must return real Mouse workers to its baseline",
        )
        return events, result, error

    def test_normal_exit_stops_winuhid_after_input_owners(self):
        events, result, error = self.run_case()
        self.assertIsNone(error); self.assertEqual(result, 0)
        self.assertEqual(events, ['inputs', 'bridge', 'navigation', 'winuhid', 'admission', 'diagnostics', 'processes', 'audio'])

    def test_qml_failure_still_closes_host_and_preserves_error(self):
        original = RuntimeError('QML failed')
        events, result, error = self.run_case(qml_error=original)
        self.assertIs(error, original)
        self.assertIn('winuhid', events); self.assertEqual(events[-3:], ['diagnostics', 'processes', 'audio'])

    def test_pending_host_is_not_reported_as_success(self):
        events, result, error = self.run_case(host_error=host.winuhid_windows.WinUHidUnavailableError('pending'))
        self.assertIsInstance(error, RuntimeError)
        self.assertIsNone(result); self.assertIn('WinUHid', str(error))
        self.assertEqual(events[-3:], ['diagnostics', 'processes', 'audio'])

    def test_pending_host_does_not_replace_qml_error(self):
        original = RuntimeError('QML failed')
        events, result, error = self.run_case(qml_error=original, host_error=OSError('handle pending'))
        self.assertIs(error, original)
        self.assertEqual(events[-3:], ['diagnostics', 'processes', 'audio'])

    def test_bridge_pending_retains_host_and_continues_other_cleanup(self):
        events, result, error = self.run_case(bridge_stopped=False)
        self.assertIsInstance(error, RuntimeError)
        self.assertNotIn('winuhid', events)
        self.assertEqual(events[-3:], ['diagnostics', 'processes', 'audio'])

    def test_qt_input_pending_retains_shared_host(self):
        events, result, error = self.run_case(inputs_settled=False)
        self.assertIsInstance(error, RuntimeError)
        self.assertNotIn('winuhid', events)
        self.assertEqual(events[-3:], ['diagnostics', 'processes', 'audio'])

    def test_cleanup_errors_preserve_qml_error_and_still_clean_audio(self):
        original = RuntimeError('original QML failure')
        events, result, error = self.run_case(qml_error=original,
            navigation_error=OSError('navigation pending'), diagnostics_error=OSError('diagnostics pending'))
        self.assertIs(error, original)
        self.assertEqual(events[-1], 'audio')
        self.assertIn('diagnostics', events)

    def test_cleanup_errors_without_qml_error_report_incomplete(self):
        events, result, error = self.run_case(diagnostics_error=OSError('diagnostics pending'))
        self.assertIsInstance(error, RuntimeError)
        self.assertIsNone(result)
        self.assertEqual(events[-1], 'audio')
