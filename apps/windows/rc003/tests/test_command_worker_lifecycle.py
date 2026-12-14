import tempfile
import threading
import time
import unittest
from pathlib import Path

class AppBridgeLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_readiness_callback_failure_still_closes_app(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock
        from motedeck import app as app_module

        async def forever():
            await asyncio.Event().wait()

        app = SimpleNamespace(
            run_forever=forever, stop=mock.AsyncMock(return_value=True),
            clear_runtime_status=mock.Mock(), _logger=mock.Mock())
        def fail(_):
            raise RuntimeError("ready callback failed")
        with self.assertRaisesRegex(RuntimeError, "ready callback failed"):
            await app_module._run(app_factory=lambda: app, show_notification_icon=False,
                                  on_runtime_ready=fail)
        app.stop.assert_awaited_once()
        app.clear_runtime_status.assert_called_once()


class BridgePendingOwnerTests(unittest.TestCase):
    def _exercise_pending_guard(self, *, release_fails=False):
        from unittest import mock
        from motedeck import app as app_module, bridge_launcher, single_instance
        from motedeck.app_runtime_status import RuntimeStatusMixin, BridgeCleanupPending
        import logging
        owner = RuntimeStatusMixin()
        owner._logger = logging.getLogger("test.lifecycle")
        owner.clear_runtime_status = mock.Mock()
        guard_entered, guard_exited, polling, release = (
            threading.Event() for _ in range(4)
        )

        def finish(timeout):
            polling.set()
            return release.wait(timeout)

        owner._finish_mouse_input_shutdown = finish

        class Guard:
            def __enter__(guard):
                guard_entered.set()
            def __exit__(guard, *args):
                # Cross-process ownership cannot be surrendered before native exit.
                if not release.is_set():
                    raise AssertionError("released mutex with live native worker")
                guard_exited.set()
                if release_fails:
                    raise single_instance.MutexCleanupError("release failed")

        bridge_thread = None
        try:
            with mock.patch.object(bridge_launcher, "_in_process_handle", None), \
                 mock.patch.object(bridge_launcher, "_in_process_pending_cleanup_owner", None), \
                 mock.patch.object(bridge_launcher, "_in_process_restart_blocked", False), \
                 mock.patch.object(single_instance, "BridgeInstanceGuard", return_value=Guard()), \
                 mock.patch.object(app_module, "main",
                                   side_effect=BridgeCleanupPending(owner)):
                handle = bridge_launcher._InProcessBridgeHandle()
                stale_callback = mock.Mock(side_effect=RuntimeError("Event loop is closed"))
                handle.bind_stop(stale_callback)
                handle.bind_reconnect(stale_callback)
                handle.bind_settings_reload(stale_callback)
                bridge_thread = threading.Thread(
                    target=bridge_launcher._run_in_process_bridge, args=(handle,))
                handle.attach(bridge_thread)
                bridge_launcher._in_process_handle = handle
                bridge_thread.start()
                self.assertTrue(guard_entered.wait(1))
                self.assertTrue(polling.wait(1))
                self.assertFalse(guard_exited.is_set())
                self.assertIsNone(handle.poll())
                self.assertFalse(handle.wait(0.01))
                self.assertFalse(bridge_launcher.stop_in_process_bridge(timeout=0.01))
                self.assertFalse(handle.request_reconnect_now())
                self.assertFalse(handle.request_settings_reload_now())
                stale_callback.assert_not_called()
                self.assertIs(bridge_launcher._in_process_pending_cleanup_owner, owner)
                result = bridge_launcher.start_in_process_bridge(
                    grace_checks=0, _official_owner_probe=lambda: False)
                self.assertEqual(result.outcome, bridge_launcher.LaunchOutcome.QUICK_EXIT)
                owner.clear_runtime_status.assert_not_called()
                release.set()
                bridge_thread.join(2)
                self.assertFalse(bridge_thread.is_alive())
                self.assertTrue(guard_exited.is_set())
                self.assertEqual(handle.poll(), single_instance.CLEANUP_FAILED_EXIT_CODE
                                 if release_fails else 0)
                self.assertEqual(bridge_launcher._in_process_restart_blocked, release_fails)
                if release_fails:
                    self.assertIs(bridge_launcher._in_process_pending_cleanup_owner, owner)
                else:
                    self.assertIsNone(bridge_launcher._in_process_pending_cleanup_owner)
                with mock.patch.object(bridge_launcher.threading, "Thread") as spawn:
                    result = bridge_launcher.start_in_process_bridge(
                        grace_checks=0, _official_owner_probe=lambda: False)
                    if release_fails:
                        spawn.assert_not_called()
                    else:
                        self.assertEqual(result.outcome, bridge_launcher.LaunchOutcome.STARTED)
                        spawn.assert_called_once()
                owner.clear_runtime_status.assert_called_once()
        finally:
            release.set()
            if bridge_thread is not None:
                bridge_thread.join(2)

    def test_pending_mouse_owner_keeps_cross_process_guard_until_release(self):
        self._exercise_pending_guard()

    def test_guard_release_failure_preserves_owner_and_blocks_restart(self):
        self._exercise_pending_guard(release_fails=True)


if __name__ == "__main__":
    unittest.main()
