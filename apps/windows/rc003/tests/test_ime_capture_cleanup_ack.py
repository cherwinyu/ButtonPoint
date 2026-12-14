from __future__ import annotations

import asyncio
from types import MethodType
from unittest import mock

from motedeck import app_chromecast_voice, app_input_channels, app_voice_config
from motedeck.ime_capture_switch import CaptureSnapshot, ProcessCapture, ProcessSwitchResult

from . import test_app_wiring as wiring


class CaptureCleanupAckTests(wiring._AppWiringTestCase):
    def setUp(self):
        super().setUp()
        self.app._restore_ime_capture_switch_locked = MethodType(
            app_voice_config.VoiceConfigMixin._restore_ime_capture_switch_locked,
            self.app,
        )
        self.app._connect_once = MethodType(
            app_chromecast_voice.ChromecastVoiceMixin._connect_once, self.app
        )

    def run_attempts(self, outcome):
        app = self.app
        old_snapshot = CaptureSnapshot(
            processes=[ProcessCapture(17, "wetype.exe")],
            restore_roles={17: {"console"}},
        )
        new_snapshot = CaptureSnapshot()
        connections = []
        app._ime_capture_snapshot = old_snapshot
        supervisor = app._supervisor

        class Session:
            def __init__(self, **_callbacks):
                pass

            async def connect(self, _candidate):
                connections.append((app._accept_ble_events, app._ime_capture_snapshot))
                if len(connections) == 2:
                    # Simulate a snapshot owned by the new generation after
                    # admission; the first cleanup must already be finished.
                    app._ime_capture_snapshot = new_snapshot
                    await supervisor.stop()
                else:
                    supervisor.request_reconnect()

            async def close(self):
                pass

        async def scenario():
            supervisor._loop = asyncio.get_running_loop()
            supervisor._connect = app._connect_once
            supervisor._retry_delay = 0
            await asyncio.wait_for(supervisor.run_forever(), 2)

        transport = app_chromecast_voice.ble_transport_winrt
        with mock.patch.object(transport, "discover_candidates", return_value=[]), \
             mock.patch.object(transport, "select_connectable_candidate", return_value=object()), \
             mock.patch.object(transport, "RC003BleSession", Session), \
             mock.patch.object(app_voice_config.ime_capture_switch, "restore_ime_capture",
                               side_effect=outcome) as restore:
            error = None
            try:
                self._loop.run_until_complete(scenario())
            except app_input_channels.CleanupIncompleteError as exc:
                error = exc
        return error, connections, old_snapshot, new_snapshot, restore

    def test_restore_nack_retains_debt_and_never_admits_second_attempt(self):
        error, connections, old, new, restore = self.run_attempts(
            [OSError("restore failed"), ([], [], [])]
        )

        self.assertEqual(connections, [(True, old)])
        self.assertIsInstance(error, app_input_channels.CleanupIncompleteError)
        self.assertIn("IME capture route restore", str(error))
        self.assertIs(self.app._ime_capture_snapshot, old)
        self.assertFalse(self.app._accept_ble_events)
        self.assertFalse(self.app._handle_mic_button_pressed())
        self.assertIsNone(self.app._ble_session)
        restore.assert_called_once_with(old, preserve_newer_route=True)

    def test_restore_ack_allows_new_generation_with_its_own_snapshot(self):
        error, connections, old, new, restore = self.run_attempts([
            ([17], [], [ProcessSwitchResult(
                17, "wetype.exe", True, "accepted", (("console", "ok"),)
            )]),
            ([], [], []),
        ])

        self.assertIsNone(error)
        self.assertEqual(connections, [(True, old), (True, None)])
        self.assertEqual(restore.call_args_list, [
            mock.call(old, preserve_newer_route=True),
            mock.call(new, preserve_newer_route=True),
        ])
        self.assertIsNone(self.app._ime_capture_snapshot)

    def test_route_receipts_correlate_delivered_hotkey_and_restore_to_snapshot_owner(self):
        app = self.app
        app._config["ime_capture_switch"] = True
        app._voice_attempt_id = "first"
        snapshot = CaptureSnapshot(restore_roles={17: {"console"}})
        result = ProcessSwitchResult(17, "wetype.exe", True, "accepted", (("console", "ok"),))
        trace = mock.Mock(enabled=True)
        with mock.patch.object(app, "_diagnostic_trace", trace), \
             mock.patch.object(app_voice_config.ime_capture_switch, "set_ime_capture_to_cable",
                               return_value=(snapshot, [17], [], [result])), \
             mock.patch.object(app_voice_config.ime_capture_switch, "restore_ime_capture",
                               return_value=([17], [], [result])):
            self.assertTrue(app_voice_config.VoiceConfigMixin._apply_ime_capture_switch_locked(app))
            app._log_voice_hotkey_injection_target_locked()
            app._voice_attempt_id = "next"
            self.assertTrue(app._restore_ime_capture_switch_locked())
            app._log_voice_hotkey_injection_target_locked()

        prepare, first_down, restore, next_down = [call.kwargs for call in trace.emit.call_args_list]
        self.assertEqual([row["phase"] for row in (prepare, first_down, restore, next_down)],
                         ["prepare", "hotkey_delivered", "restore", "hotkey_delivered"])
        self.assertEqual(prepare["processes"], [dict(pid=17, image="wetype.exe", result="applied",
                                                     reason="accepted", roles={"console": "ok"})])
        self.assertEqual(first_down["snapshot_attempt_id"], "first")
        self.assertNotIn("failure_key", first_down)
        self.assertEqual((restore["attempt_id"], restore["snapshot_attempt_id"]), ("first", "first"))
        self.assertEqual(next_down["attempt_id"], "next")
        self.assertFalse(next_down["snapshot_present"])
        self.assertEqual(next_down["failure_key"], "voice_hotkey_without_capture_route_snapshot")

    def test_failed_reset_key_up_does_not_restore_capture_route(self):
        from motedeck import win32_input

        old = CaptureSnapshot(
            processes=[ProcessCapture(17, "wetype.exe")],
            restore_roles={17: {"console"}},
        )
        self.app._ime_capture_snapshot = old
        self.app._voice_shortcut.controller.on_mic_button_pressed()
        self.assertIsNone(self.app._voice_shortcut.pending_tokens)
        with mock.patch.object(win32_input, "send_voice_key_combo_up",
                               side_effect=OSError("key up not delivered")), \
             mock.patch.object(app_voice_config.ime_capture_switch, "restore_ime_capture") as restore:
            with self.assertRaises(app_input_channels.CleanupIncompleteError):
                self._loop.run_until_complete(self.app._cleanup_once())
        restore.assert_not_called()
        self.assertIs(self.app._ime_capture_snapshot, old)
        self.assertTrue(self.app._voice_shortcut.controller.holding)
        self.assertFalse(self.app._accept_ble_events)
