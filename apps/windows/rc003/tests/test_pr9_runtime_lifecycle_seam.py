"""PR 9 startup status remains inside the owned-runtime lifecycle."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest import mock

from motedeck import app_runtime_status


class RuntimeLifecycleSeamTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, registration_error=None):
        calls = []

        def register():
            calls.append("register")
            if registration_error is not None:
                raise registration_error

        async def heartbeat():
            await asyncio.Event().wait()

        async def run_supervisor():
            calls.append("supervisor")

        app = SimpleNamespace(
            _event_loop=asyncio.get_running_loop(),
            _runtime_status_heartbeat=heartbeat,
            _register_mouse_input_owner=register,
            _publish_voice_mic_blocked_from_mapping=lambda: calls.append("mic-status"),
            _active_voice_slot=lambda: 3,
            _set_runtime_voice_active_slot=lambda slot: calls.append(("slot", slot)),
            _chromecast_real=False,
            _start_input_channels=lambda: calls.append("start-input"),
            _start_preset_switching=lambda: calls.append("start-presets"),
            _supervisor=SimpleNamespace(run_forever=run_supervisor),
            _stop_preset_switching=mock.AsyncMock(),
            _stop_input_channels=lambda: calls.append("stop-input"),
            _voice_mode_toast_watch=mock.Mock(), _voice_mode_toast=mock.Mock(),
            _finish_bridge_cleanup=lambda: calls.append("finish-cleanup"),
            _diagnostic_trace=mock.Mock(), _voice_gesture_diag=mock.Mock(),
        )
        app._logger = mock.Mock()
        app._voice_mode_toast_watch.stop.return_value = True
        app._voice_mode_toast.stop.return_value = True
        def finish_cleanup():
            calls.append("finish-cleanup")
            return app_runtime_status.RuntimeStatusMixin._finish_voice_ui_shutdown(app)
        app._finish_bridge_cleanup = finish_cleanup
        before = asyncio.all_tasks()
        with mock.patch.object(
            app_runtime_status.element_navigation_runtime, "clear_diagnostic_trace"
        ):
            if registration_error is None:
                await app_runtime_status.RuntimeStatusMixin.run_forever(app)
            else:
                with self.assertRaisesRegex(RuntimeError, "owner rejected"):
                    await app_runtime_status.RuntimeStatusMixin.run_forever(app)
        self.assertEqual(asyncio.all_tasks(), before)
        app._stop_preset_switching.assert_awaited_once()
        app._voice_mode_toast_watch.stop.assert_called_once()
        app._voice_mode_toast.stop.assert_called_once()
        self.assertTrue(app._mouse_input_release_allowed)
        return calls

    async def test_current_slot_is_published_after_owner_registration(self):
        self.assertEqual(await self.exercise(), [
            "register", "mic-status", ("slot", 3), "start-input", "start-presets",
            "supervisor", "stop-input", "finish-cleanup",
        ])

    async def test_rejected_owner_cannot_publish_slot_and_still_cleans_up(self):
        self.assertEqual(await self.exercise(RuntimeError("owner rejected")), [
            "register", "stop-input", "finish-cleanup",
        ])
