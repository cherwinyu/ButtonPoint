"""Exercise synthetic bridge IPC and Qt lifecycle; never launch input hooks."""

import logging
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from motedeck import bridge_runtime_status, key_detection_bridge, qt_settings_app


class Pr9DetectionLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(mock.patch.dict(
            os.environ,
            {"LOCALAPPDATA": tmp.name, "RC003_DISABLE_LIVE_INPUT": "1"},
        ))
        self.enterContext(mock.patch.object(qt_settings_app.config, "config_root", return_value=self.root))
        self.enterContext(mock.patch.object(qt_settings_app.audio_output, "enumerate_output_endpoints", return_value=[]))
        self.enterContext(mock.patch.object(qt_settings_app.single_instance, "bridge_instance_running", return_value=False))
        state = qt_settings_app.startup_windows.StartupState(False)
        for name in ("read_startup_state", "rebind_owned_frozen_startup"):
            self.enterContext(mock.patch.object(qt_settings_app.startup_windows, name, return_value=state))
        classes = qt_settings_app._load_qt_classes()
        self.controller = classes["SettingsController"](
            classes["ButtonMappingModel"](), background_task_runner=lambda target, _name: target()
        )
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        c = self.controller
        c._mapping_auto_save_timer.stop()
        c._mapping_auto_save_scheduled = False
        c.shutdownForProcessExit()
        # Personal fixture ownership even when run against PR9 as a red control.
        bridge_runtime_status.remove_voice_active_slot_listener(c._emit_bridge_voice_slot_pushed)
        logger = logging.getLogger(qt_settings_app.logging_setup.LOGGER_NAME)
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)
        qt_settings_app.logging_setup._configured = False

    def _arm(self):
        c = self.controller
        request = key_detection_bridge.request_detection(self.root)
        c._key_detection_bridge_request = request
        c._key_detection_bridge_requested_at = time.monotonic() - 31
        c._set_input_operation_state("key_detection", "active")
        c._set_key_detection_active_state(True)
        return request

    def test_renew_error_retries_after_backoff_and_does_not_duplicate_key(self):
        c = self.controller
        self._arm()
        self.assertTrue(key_detection_bridge.publish_next_button(self.root, "left"))
        real_request = key_detection_bridge.request_detection
        clock = mock.Mock(return_value=100.0)
        with mock.patch.object(time, "monotonic", clock), mock.patch.object(
            key_detection_bridge, "request_detection",
            side_effect=[OSError("temporary publish failure"), real_request(self.root)],
        ) as create, mock.patch.object(c, "_on_raw_key_detected") as detected:
            c.pollKeyDetectionBridge()
            self.assertIn("正在重试", c.keyDetectionText)
            self.assertTrue(c.keyDetectionActive)
            c.pollKeyDetectionBridge()
            self.assertEqual(create.call_count, 1)
            clock.return_value = 101.0
            c.pollKeyDetectionBridge()
            self.assertEqual(create.call_count, 2)
            self.assertIn("已恢复", c.keyDetectionText)
            detected.assert_called_once_with("left", " 来源=后台服务。")

    def test_exit_waits_for_real_ipc_rollback_and_does_not_ack_early(self):
        c = self.controller
        request = self._arm()
        writing = threading.Event()
        finish = threading.Event()
        outcome = []

        def block_write(*_args, **_kwargs):
            writing.set()
            if not finish.wait(2):
                raise TimeoutError("test never released the synthetic publisher")
            raise OSError("injected result write failure forces rollback")

        with mock.patch.object(key_detection_bridge, "_write_json_atomic", side_effect=block_write):
            publisher = threading.Thread(
                target=lambda: outcome.append(
                    key_detection_bridge.publish_next_button(self.root, "left")
                )
            )
            publisher.start()
            try:
                self.assertTrue(writing.wait(2))
                self.assertFalse(c.shutdownForProcessExit())
                self.assertIs(c._key_detection_bridge_request, request)
                self.assertTrue(request.claimed_path.is_file())
                self.assertTrue(request.claim_lock_path.is_file())
            finally:
                finish.set()
                publisher.join(2)
        self.assertFalse(publisher.is_alive())
        self.assertEqual(outcome, [False])
        self.assertTrue(request.request_path.is_file())  # actual rollback
        self.assertTrue(c.shutdownForProcessExit())
        self.assertIsNone(c._key_detection_bridge_request)
        self.assertFalse(request.request_path.exists())

    def test_renew_keeps_owner_on_unlink_error_and_does_not_create_second_request(self):
        c = self.controller
        request = self._arm()
        real_unlink = Path.unlink

        def fail_owned_request(path, *args, **kwargs):
            if path == request.request_path:
                raise PermissionError("injected unlink denial")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", fail_owned_request), mock.patch.object(
            key_detection_bridge, "request_detection", wraps=key_detection_bridge.request_detection,
        ) as create:
            c.pollKeyDetectionBridge()
            self.assertIs(c._key_detection_bridge_request, request)
            self.assertTrue(request.request_path.is_file())
            create.assert_not_called()
            self.assertIn("正在重试", c.keyDetectionText)
        c._key_detection_bridge_retry_at = time.monotonic() - 1
        c.pollKeyDetectionBridge()
        self.assertFalse(request.request_path.exists())
        self.assertNotEqual(c._key_detection_bridge_request.token, request.token)

    def test_exit_detaches_voice_push_and_rejects_both_late_callback_routes(self):
        c = self.controller
        callback = c._emit_bridge_voice_slot_pushed
        self.assertIn(callback, bridge_runtime_status._VOICE_SLOT_LISTENERS)
        with mock.patch.object(c, "_refresh_voice_tray_badge") as refresh:
            bridge_runtime_status.notify_voice_active_slot_changed(1)
            self.assertEqual(c._voice_tray_active_slot, 1)
            refresh.assert_called_once()
            self.assertTrue(c.shutdownForProcessExit())
            self.assertNotIn(callback, bridge_runtime_status._VOICE_SLOT_LISTENERS)
            callback(2)  # already copied by the publishing thread
            c._on_bridge_voice_slot_pushed(3)  # already queued into Qt
            self.assertEqual(c._voice_tray_active_slot, 1)
            refresh.assert_called_once()

    def test_stop_during_retry_disarms_and_does_not_restart_ipc(self):
        c = self.controller
        self._arm()
        with mock.patch.object(key_detection_bridge, "request_detection", side_effect=OSError) as create:
            c.pollKeyDetectionBridge()
            self.assertIn("正在重试", c.keyDetectionText)
            self.assertTrue(c.stopKeyDetection())
            self.assertFalse(c.keyDetectionActive)
            c.pollKeyDetectionBridge()
            create.assert_called_once()
        self.assertFalse(key_detection_bridge.has_pending_request(self.root))
