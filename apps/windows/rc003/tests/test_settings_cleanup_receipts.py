import ctypes
import threading
import types
import unittest
from unittest import mock
with mock.patch.object(ctypes,'WINFUNCTYPE',getattr(ctypes,'WINFUNCTYPE',ctypes.CFUNCTYPE),create=True):
    from motedeck import qt_settings_controller as module

class ReceiptTests(unittest.TestCase):
    def test_real_resource_stop_failure_retains_resource_and_returns_false(self):
        listener=mock.Mock();listener.stop.side_effect=OSError('not stopped')
        cancel=threading.Event()
        fake=types.SimpleNamespace(
            _application_exit_intent=threading.Event(),_input_operation_cancel_event=cancel,
            shutdownBackgroundTasks=lambda:True,_take_input_worker_result=lambda:None,
            _hotkey_capture=None,_key_detection_bridge_request=None,
            _key_detection_listener=listener,_key_detection_tap=None,
            _input_operation_kind='key_detection',
            _set_key_detection_active_state=mock.Mock(),_set_input_operation_state=mock.Mock())
        fake._stop_input_resources=lambda *a,**k:module.SettingsController._stop_input_resources(fake,*a,**k)
        self.assertFalse(module.SettingsController.shutdownForProcessExit(fake))
        self.assertIs(fake._key_detection_listener,listener)
        self.assertIs(fake._input_operation_cancel_event,cancel)
        self.assertTrue(cancel.is_set())
        fake._set_key_detection_active_state.assert_not_called()
        fake._set_input_operation_state.assert_called_with('key_detection','cleanup_pending')
        listener.stop.side_effect=None
        self.assertTrue(module.SettingsController.shutdownForProcessExit(fake))
        self.assertIsNone(fake._key_detection_listener)
        self.assertIsNone(fake._input_operation_cancel_event)

    def test_join_timeout_does_not_report_background_settled(self):
        alive=mock.Mock();alive.is_alive.return_value=True
        fake=types.SimpleNamespace(stopMicrophoneLevelMonitor=lambda:None,_vokie_bridge=mock.Mock(),
            _background_threads_lock=threading.Lock(),_background_shutdown_event=threading.Event(),
            _background_threads={alive},_endpoint_preflight_token=0,
            _emit_bridge_voice_slot_pushed=mock.Mock())
        with mock.patch.object(module.QApplication,'instance',return_value=None):
            self.assertFalse(module.SettingsController.shutdownBackgroundTasks(fake))
            alive.is_alive.return_value=False
            self.assertTrue(module.SettingsController.shutdownBackgroundTasks(fake))
