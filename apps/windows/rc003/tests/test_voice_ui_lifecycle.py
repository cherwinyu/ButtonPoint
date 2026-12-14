"""Real thread ownership with fake Win32/window APIs, never desktop probes."""
import asyncio
import ctypes
import threading
import types
import unittest
from unittest import mock

with mock.patch.object(ctypes, "WINFUNCTYPE", getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE), create=True):
    from motedeck import input_method_watch_windows as watches
    from motedeck import voice_mode_toast_windows as toasts
from motedeck import app_runtime_status


class FakePump:
    def __init__(self, *, delayed=False):
        self.initializing, self.ready, self.quit = (threading.Event() for _ in range(3))
        self.allow_init = threading.Event()
        if not delayed:
            self.allow_init.set()
        self.pump_entries = 0
        self.user32 = types.SimpleNamespace(
            RegisterClassExW=mock.Mock(return_value=1),
            CreateWindowExW=mock.Mock(return_value=123),
            PeekMessageW=mock.Mock(return_value=0),
            GetMessageW=mock.Mock(side_effect=self.get_message),
            DestroyWindow=mock.Mock(return_value=1),
            PostThreadMessageW=mock.Mock(side_effect=self.post),
        )
        self.kernel32 = types.SimpleNamespace(
            GetModuleHandleW=lambda *_: 0, GetCurrentThreadId=lambda: 12345,
        )

    def bind(self):
        self.initializing.set()
        if not self.allow_init.wait(3):
            raise AssertionError("test did not release native startup")
        return self.user32, object(), self.kernel32

    def get_message(self, *_):
        self.pump_entries += 1
        self.ready.set()
        if not self.quit.wait(3):
            raise AssertionError("test did not release message pump")
        return 0

    def post(self, _tid, message, *_):
        if message == toasts.WM_QUIT:
            self.quit.set()
        return 1


class VoiceToastOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.baseline = set(threading.enumerate())
        self.pumps = []
        self.owners = []
        patcher = mock.patch.object(toasts, "sys", types.SimpleNamespace(platform="win32"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.clean_owners()

    def clean_owners(self):
        for pump in self.pumps:
            pump.allow_init.set()
            pump.quit.set()
        for toast in self.owners:
            self.assertTrue(toast.stop(timeout=1))
        self.assertEqual(set(threading.enumerate()), self.baseline)

    def make_toast(self, *, delayed=False):
        pump = FakePump(delayed=delayed)
        toast = toasts.VoiceModeToast()
        self.pumps.append(pump)
        self.owners.append(toast)
        for patcher in (
            mock.patch.object(toast, "_bind_win32", side_effect=pump.bind),
            mock.patch.object(toast, "_draw"),
            mock.patch.object(ctypes, "windll", types.SimpleNamespace(user32=pump.user32), create=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.clean_owners)
        return toast, pump

    def test_stop_before_native_ready_retains_owner_and_prevents_late_pump(self):
        toast, pump = self.make_toast(delayed=True)
        toast.show("slot 2")
        self.assertTrue(pump.initializing.wait(1))
        thread = toast._thread
        self.assertFalse(toast.stop(timeout=0))
        self.assertIs(toast._thread, thread)
        self.assertTrue(thread.is_alive())
        pump.allow_init.set()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(pump.pump_entries, 0)
        toast._draw.assert_not_called()
        self.assertTrue(toast.stop(timeout=0))
        self.assertIsNone(toast._thread)
        toast.show("late")
        self.assertFalse(toast.show_level())
        self.assertIsNone(toast._thread)

    def test_ready_pump_ack_waits_for_real_thread_exit_and_is_repeatable(self):
        toast, pump = self.make_toast()
        toast.show("slot 1")
        self.assertTrue(pump.ready.wait(1))
        thread = toast._thread
        self.assertTrue(toast.stop(timeout=1))
        self.assertFalse(thread.is_alive())
        self.assertTrue(toast.stop(timeout=0))
        self.assertIn(mock.call(12345, toasts.WM_QUIT, 0, 0), pump.user32.PostThreadMessageW.call_args_list)

    def test_failed_quit_post_and_concurrent_stops_do_not_forget_worker(self):
        toast, pump = self.make_toast()
        toast.show("slot 1")
        self.assertTrue(pump.ready.wait(1))
        thread = toast._thread
        pump.user32.PostThreadMessageW.side_effect = lambda *_: 0
        results = []
        callers = [threading.Thread(target=lambda: results.append(toast.stop(timeout=0))) for _ in range(2)]
        for caller in callers: caller.start()
        for caller in callers: caller.join(1)
        self.assertEqual(results, [False, False])
        self.assertIs(toast._thread, thread)
        self.assertTrue(thread.is_alive())
        pump.quit.set()
        self.assertTrue(toast.stop(timeout=1))
        self.assertFalse(thread.is_alive())

    def test_native_worker_can_request_stop_without_self_join(self):
        toast, pump = self.make_toast()
        results = []
        original = toast._bind_win32.side_effect
        def bind():
            results.append(toast.stop(timeout=0))
            return original()
        toast._bind_win32.side_effect = bind
        toast.show("slot 1")
        thread = toast._thread
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [False])
        self.assertEqual(pump.pump_entries, 0)
        self.assertTrue(toast.stop(timeout=0))

    def test_natural_pump_exit_retires_id_before_stop_or_late_post(self):
        toast, pump = self.make_toast()
        toast.show("slot 1")
        self.assertTrue(pump.ready.wait(1))
        thread = toast._thread
        native_id = toast._thread_id
        pump.quit.set()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(toast._thread_id, 0)
        pump.user32.PostThreadMessageW.reset_mock()
        self.assertFalse(toast._post_message(native_id, toasts.WM_LEVEL_UPDATE))
        self.assertTrue(toast.stop(timeout=0))
        pump.user32.PostThreadMessageW.assert_not_called()

    def test_bridge_mutex_stays_owned_until_actual_toast_thread_exits(self):
        from motedeck import app as app_module, bridge_launcher, single_instance
        toast, pump = self.make_toast(delayed=True)
        toast.show("slot 1")
        self.assertTrue(pump.initializing.wait(1))
        native_thread = toast._thread
        owner = app_runtime_status.RuntimeStatusMixin()
        owner._logger = mock.Mock()
        owner._voice_mode_toast = toast
        owner._voice_mode_toast_watch = mock.Mock()
        owner._voice_mode_toast_watch.stop.return_value = True
        owner.clear_runtime_status = mock.Mock()
        polled, exited = threading.Event(), threading.Event()
        finish = owner._finish_voice_ui_shutdown
        def collect(*args, **kwargs):
            polled.set()
            return finish(*args, **kwargs)
        owner._finish_voice_ui_shutdown = collect
        test = self
        class Guard:
            def __enter__(self): return self
            def __exit__(self, *_):
                test.assertFalse(native_thread.is_alive())
                exited.set()
        with mock.patch.object(bridge_launcher, "_in_process_handle", None), \
             mock.patch.object(bridge_launcher, "_in_process_pending_cleanup_owner", None), \
             mock.patch.object(bridge_launcher, "_in_process_restart_blocked", False), \
             mock.patch.object(single_instance, "BridgeInstanceGuard", return_value=Guard()), \
             mock.patch.object(app_module, "main", side_effect=app_runtime_status.BridgeCleanupPending(owner)):
            handle = bridge_launcher._InProcessBridgeHandle()
            thread = threading.Thread(target=bridge_launcher._run_in_process_bridge, args=(handle,))
            handle.attach(thread)
            bridge_launcher._in_process_handle = handle
            thread.start()
            try:
                self.assertTrue(polled.wait(1))
                self.assertFalse(exited.is_set())
                self.assertIsNone(handle.poll())
                self.assertIs(bridge_launcher._in_process_pending_cleanup_owner, owner)
                owner.clear_runtime_status.assert_not_called()
            finally:
                pump.allow_init.set()
                thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertTrue(exited.is_set())
            self.assertEqual(handle.poll(), 0)
            self.assertIsNone(bridge_launcher._in_process_pending_cleanup_owner)
            owner.clear_runtime_status.assert_called_once()

    def test_start_failure_has_no_live_owner(self):
        toast, _ = self.make_toast()
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("cannot start")):
            toast.show("slot 1")
        self.assertIsNone(toast._thread)
        self.assertTrue(toast.stop(timeout=0))


class InputMethodWatchOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.baseline = set(threading.enumerate())
        self.entered, self.release = threading.Event(), threading.Event()
        self.watch = watches.InputMethodWatch()
        self.callers = []
        # Register cleanup last so all fake OS functions remain while joining.
        for patcher in (
            mock.patch.object(watches, "sys", types.SimpleNamespace(platform="win32")),
            mock.patch.object(watches, "_bind_user32", return_value=object()),
            mock.patch.object(watches, "_own_pid", return_value=7),
            mock.patch.object(self.watch, "_snapshot", return_value=set()),
            mock.patch.object(watches, "_visible_windows", side_effect=self.visible),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.clean_owner)

    def visible(self, *_):
        self.entered.set()
        if not self.release.wait(3):
            raise AssertionError("test did not release enumeration")
        return {9}

    def clean_owner(self):
        self.release.set()
        for thread in self.callers: thread.join(1)
        self.assertTrue(self.watch.stop(timeout=1))
        self.assertEqual(set(threading.enumerate()), self.baseline)

    def test_cancel_timeout_retains_owner_blocks_rearm_and_late_callback(self):
        calls = []
        self.watch.watch(lambda: calls.append("popup"))
        self.assertTrue(self.entered.wait(1))
        first = self.watch._thread
        old_token = self.watch._cancel
        self.assertFalse(self.watch.cancel(timeout=0))
        self.assertIs(self.watch._thread, first)
        self.assertFalse(self.watch.arm())
        self.assertIs(self.watch._thread, first)
        self.release.set()
        first.join(1)
        self.assertEqual(calls, [])
        self.assertTrue(self.watch.cancel(timeout=0))
        self.assertTrue(self.watch.arm())
        self.assertIsNot(self.watch._thread, first)
        self.assertFalse(self.watch._notify_popup(old_token))
        self.assertTrue(self.watch.stop(timeout=1))
        self.assertFalse(self.watch.arm())

    def test_terminal_stop_covers_snapshot_inflight_and_late_admission(self):
        original = self.watch._snapshot
        def snapshot():
            self.entered.set()
            self.release.wait(3)
            return set()
        self.watch._snapshot = snapshot
        results = []
        thread = threading.Thread(target=lambda: results.append(self.watch.arm()))
        self.callers.append(thread)
        thread.start()
        self.assertTrue(self.entered.wait(1))
        self.assertFalse(self.watch.stop(timeout=0))
        self.release.set()
        thread.join(1)
        self.assertEqual(results, [False])
        self.assertIsNone(self.watch._thread)
        self.assertTrue(self.watch.stop(timeout=0))
        self.watch._snapshot = original
        self.assertFalse(self.watch.arm())

    def test_cancel_during_snapshot_invalidates_that_arm_but_allows_later_one(self):
        original = self.watch._snapshot
        def snapshot():
            self.entered.set()
            self.release.wait(3)
            return set()
        self.watch._snapshot = snapshot
        results = []
        thread = threading.Thread(target=lambda: results.append(self.watch.arm()))
        self.callers.append(thread)
        thread.start()
        self.assertTrue(self.entered.wait(1))
        self.assertFalse(self.watch.cancel(timeout=0))
        self.release.set()
        thread.join(1)
        self.assertEqual(results, [False])
        self.watch._snapshot = original
        self.assertTrue(self.watch.arm())
        self.assertTrue(self.watch.stop(timeout=1))

    def test_immediate_callback_inflight_is_part_of_stop_receipt(self):
        self.assertTrue(self.watch.arm())
        self.assertTrue(self.entered.wait(1))
        with self.watch._lock:
            self.watch._seen = {9}
        callback_entered, callback_release = threading.Event(), threading.Event()
        self.addCleanup(callback_release.set)
        def callback():
            callback_entered.set()
            callback_release.wait(3)
        thread = threading.Thread(target=lambda: self.watch.watch(callback))
        self.callers.append(thread)
        thread.start()
        self.assertTrue(callback_entered.wait(1))
        self.release.set()
        self.watch._thread.join(1)
        self.assertFalse(self.watch.stop(timeout=0))
        callback_release.set()
        thread.join(1)
        self.assertTrue(self.watch.stop(timeout=1))

    def test_self_cancel_then_external_stop_confirms_real_completion(self):
        results, callback_done = [], threading.Event()
        def callback():
            results.append(self.watch.cancel(timeout=0))
            callback_done.set()
        self.watch.watch(callback)
        self.assertTrue(self.entered.wait(1))
        self.release.set()
        self.assertTrue(callback_done.wait(1))
        self.assertTrue(self.watch.stop(timeout=1))
        self.assertEqual(results, [False])

    def test_start_failure_can_retry_and_concurrent_stop_is_idempotent(self):
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("cannot start")):
            self.assertFalse(self.watch.arm())
        self.assertIsNone(self.watch._thread)
        self.assertTrue(self.watch.arm())
        self.assertTrue(self.entered.wait(1))
        original = self.watch._thread
        results = []
        callers = [threading.Thread(target=lambda: results.append(self.watch.stop(timeout=0))) for _ in range(2)]
        for thread in callers: thread.start()
        for thread in callers: thread.join(1)
        self.assertEqual(results, [False, False])
        self.assertIs(self.watch._thread, original)
        self.release.set()
        self.assertTrue(self.watch.stop(timeout=1))
        self.assertFalse(original.is_alive())


class VoiceUIRuntimeReceiptTests(unittest.IsolatedAsyncioTestCase):
    def make_app(self):
        app = app_runtime_status.RuntimeStatusMixin()
        app._logger = mock.Mock()
        app._voice_mode_toast_watch = mock.Mock()
        app._voice_mode_toast = mock.Mock()
        app._voice_mode_toast_watch.stop.return_value = True
        app._voice_mode_toast.stop.return_value = True
        app._finish_mouse_input_shutdown = mock.Mock(return_value=True)
        app._chromecast_real = False
        app._supervisor = types.SimpleNamespace(stop=mock.AsyncMock(), run_forever=mock.AsyncMock())
        return app

    async def test_false_or_none_ack_retains_app_owner_until_both_confirm(self):
        app = self.make_app()
        for result in (False, None):
            app._voice_mode_toast_watch.stop.return_value = result
            self.assertFalse(await app.stop())
            self.assertEqual(app._voice_ui_cleanup_pending, ("_voice_mode_toast_watch",))
            app._voice_mode_toast.stop.assert_called()
        app._voice_mode_toast_watch.stop.return_value = True
        self.assertTrue(await app.stop())
        self.assertEqual(app._voice_ui_cleanup_pending, ())

    async def test_application_exit_keeps_pending_voice_owner_and_status(self):
        from motedeck import app as app_module
        app = self.make_app()
        app.run_forever = mock.AsyncMock()
        app.clear_runtime_status = mock.Mock()
        app._voice_mode_toast.stop.return_value = False
        with self.assertRaises(app_runtime_status.BridgeCleanupPending) as caught:
            await app_module._run(app_factory=lambda: app, show_notification_icon=False)
        self.assertIs(caught.exception.owner, app)
        self.assertEqual(app._voice_ui_cleanup_pending, ("_voice_mode_toast",))
        app.clear_runtime_status.assert_not_called()
        app._voice_mode_toast.stop.return_value = True
        await app_module._run(app_factory=lambda: app, show_notification_icon=False)
        self.assertEqual(app._voice_ui_cleanup_pending, ())
        app.clear_runtime_status.assert_called_once()

    async def test_owner_exception_does_not_skip_other_owner_or_claim_ack(self):
        app = self.make_app()
        app._voice_mode_toast_watch.stop.side_effect = OSError("native cleanup")
        self.assertFalse(await app.stop())
        app._voice_mode_toast.stop.assert_called_once()
        self.assertEqual(app._voice_ui_cleanup_pending, ("_voice_mode_toast_watch",))

    async def test_mouse_close_error_still_collects_both_voice_owners(self):
        app = self.make_app()
        app._finish_mouse_input_shutdown.side_effect = RuntimeError("mouse close")
        self.assertFalse(await app.stop())
        app._voice_mode_toast_watch.stop.assert_called_once()
        app._voice_mode_toast.stop.assert_called_once()

    async def test_stop_unwind_still_collects_both_voice_owners(self):
        app = self.make_app()
        app._supervisor.stop.side_effect = RuntimeError("supervisor close")
        with self.assertRaisesRegex(RuntimeError, "supervisor close"):
            await app.stop()
        app._voice_mode_toast_watch.stop.assert_called_once()
        app._voice_mode_toast.stop.assert_called_once()

    async def test_run_forever_cleanup_failure_still_collects_both_owners_and_heartbeat(self):
        for failing in ("_stop_preset_switching", "_stop_input_channels"):
            with self.subTest(stage=failing):
                app = self.make_app()
                app._event_loop = asyncio.get_running_loop()
                async def heartbeat():
                    await asyncio.Event().wait()
                app._runtime_status_heartbeat = heartbeat
                app._register_mouse_input_owner = mock.Mock()
                app._publish_voice_mic_blocked_from_mapping = mock.Mock()
                app._active_voice_slot = lambda: 1
                app._set_runtime_voice_active_slot = mock.Mock()
                app._start_input_channels = mock.Mock()
                app._start_preset_switching = mock.Mock()
                app._stop_preset_switching = mock.AsyncMock()
                app._stop_input_channels = mock.Mock()
                app._diagnostic_trace = mock.Mock()
                app._voice_gesture_diag = mock.Mock()
                getattr(app, failing).side_effect = RuntimeError(failing)
                before = asyncio.all_tasks()
                with mock.patch.object(app_runtime_status.element_navigation_runtime, "clear_diagnostic_trace"):
                    with self.assertRaisesRegex(RuntimeError, failing):
                        await app.run_forever()
                app._voice_mode_toast_watch.stop.assert_called_once()
                app._voice_mode_toast.stop.assert_called_once()
                self.assertEqual(asyncio.all_tasks(), before)
