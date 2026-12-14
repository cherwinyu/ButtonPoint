"""Qt shutdown receipts, run offscreen; no native process claims."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from PySide6.QtWidgets import QApplication
from motedeck.mouse_control_qt import MouseControlController

class ShutdownQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
    def test_application_fixture_supports_later_settings_tests(self):
        # A QCoreApplication first would permanently downgrade this process
        # and make the full settings module fail before running its assertions.
        from tests import test_qt_settings_app as settings_tests
        self.assertIsInstance(self.app, QApplication)
        settings_tests.setUpModule()
        self.assertIs(QApplication.instance(), self.app)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        patch=mock.patch('motedeck.mouse_control_qt.mouse_control.MouseControlService')
        self.factory=patch.start();self.addCleanup(patch.stop)
        self.service=self.factory.return_value
        self.controller=MouseControlController(root=Path(self.tmp.name))
        self.addCleanup(self.controller._timer.stop)
    def test_disabling_autostart_cancels_only_automatic_intent(self):
        self.controller.setAutoStart(False)
        self.service.cancel_automatic_start.assert_called_once()

    def test_pending_reports_failure_without_blocking_snapshot(self):
        self.service.shutdown.return_value=False
        failures=[];self.controller.cleanupFailed.connect(failures.append)
        with mock.patch.object(self.controller._supervisor,'snapshot',side_effect=AssertionError('must not lock')):
            self.assertFalse(self.controller.shutdown(timeout=.01))
            self.controller.refresh()
        self.assertEqual(self.controller.state,'cleanup_pending')
        self.assertFalse(self.controller.statusOk)
        self.assertEqual(len(failures),1)
        self.service.shutdown.assert_called_once_with(timeout=.01)
    def test_retry_success_stops_timer(self):
        self.service.shutdown.return_value=False
        self.assertFalse(self.controller.shutdown())
        self.service.shutdown.return_value=True
        self.assertTrue(self.controller.shutdown())
        self.assertFalse(self.controller._timer.isActive())
        self.assertEqual(self.controller.state,'stopped')
    def test_exception_is_failure_not_success(self):
        self.service.shutdown.side_effect=OSError('test denied')
        with self.assertLogs('motedeck.mouse_control_qt'):
            self.assertFalse(self.controller.shutdown())
        self.assertEqual(self.controller.state,'cleanup_pending')

class FinalReceiptTests(unittest.TestCase):
    def test_final_receipt_propagates_pending_and_exception(self):
        import ctypes
        # Import compatibility only; not evidence of Win32 functionality.
        with mock.patch.object(ctypes, 'WINFUNCTYPE', getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE), create=True):
            from motedeck import qt_settings_app as q
        with mock.patch.object(q.logging_setup, 'get_logger', return_value=mock.Mock()), mock.patch.object(q.config, 'config_root', return_value='unused'):
            self.assertTrue(q._shutdown_mouse_controller(None))
            controller=mock.Mock();controller.shutdown.return_value=False
            self.assertFalse(q._shutdown_mouse_controller(controller))
            controller.shutdown.return_value=True
            self.assertTrue(q._shutdown_mouse_controller(controller))
            controller.shutdown.side_effect=OSError('denied')
            self.assertFalse(q._shutdown_mouse_controller(controller))

if __name__=='__main__':unittest.main()
