"""Bound ATVV recovery without touching HID, audio or native BLE resources."""
import asyncio
import logging
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from motedeck import app_chromecast_voice as voice
from motedeck.app_input_channels import InputChannelsMixin


class GattRecoveryTimeoutTests(unittest.TestCase):
    def make_app(self):
        return SimpleNamespace(
            _voice_shortcut=SimpleNamespace(lock=threading.RLock()),
            _ble_callback_generation=0,
            _accept_ble_events=False,
            _runtime_status_lock=threading.Lock(),
            _runtime_battery_level=None,
            _selected_remote_key="test-remote",
            _config={"gain_db": 10},
            _logger=logging.getLogger("test.voice.gatt-recovery"),
            _publish_runtime_status=mock.Mock(),
            _set_runtime_voice_active=mock.Mock(),
        )

    def run_connect(self, connect, timeout=0.02):
        app = self.make_app()
        session = SimpleNamespace(connect=connect)
        return app, session, mock.patch.multiple(
            voice.ble_transport_winrt,
            discover_candidates=mock.AsyncMock(return_value=["candidate"]),
            select_connectable_candidate=mock.AsyncMock(return_value="candidate"),
            RC003BleSession=mock.Mock(return_value=session),
        ), mock.patch.object(voice, "_GATT_CONNECT_TIMEOUT_SECONDS", timeout)

    def test_stalled_gatt_is_cancelled_and_publishes_retry(self):
        cancelled = []

        async def stalled(candidate):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(candidate)

        app, session, transport, limit = self.run_connect(stalled)

        async def scenario():
            with transport, limit:
                with self.assertRaises(TimeoutError):
                    # Outer guard only prevents the OLD unbounded code hanging QA.
                    await asyncio.wait_for(
                        voice.ChromecastVoiceMixin._connect_once(app), 0.15
                    )
                await asyncio.sleep(0)  # observe cooperative cancellation acknowledgement
                self.assertEqual(cancelled, ["candidate"])
                self.assertEqual(
                    app._publish_runtime_status.call_args.args[0],
                    voice.bridge_runtime_status.BridgeConnectionState.RETRY_WAIT,
                )
        asyncio.run(scenario())

    def test_successful_gatt_still_connects(self):
        connect = mock.AsyncMock()
        app, session, transport, limit = self.run_connect(connect)
        with transport, limit:
            asyncio.run(voice.ChromecastVoiceMixin._connect_once(app))
        connect.assert_awaited_once_with("candidate")
        self.assertEqual(
            app._publish_runtime_status.call_args.args[0],
            voice.bridge_runtime_status.BridgeConnectionState.CONNECTED,
        )

    def test_external_cancel_remains_cancel_not_retry(self):
        async def cancelled(candidate):
            raise asyncio.CancelledError()

        app, session, transport, limit = self.run_connect(cancelled)
        with transport, limit:
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(voice.ChromecastVoiceMixin._connect_once(app))
        self.assertNotIn(
            mock.call(voice.bridge_runtime_status.BridgeConnectionState.RETRY_WAIT),
            app._publish_runtime_status.call_args_list,
        )


    def test_cancel_resistant_connect_keeps_owner_without_holding_caller(self):
        async def scenario():
            release = asyncio.Event()
            async def stubborn(candidate):
                while not release.is_set():
                    try:
                        await release.wait()
                    except asyncio.CancelledError:
                        pass
            app, session, transport, limit = self.run_connect(stubborn)
            try:
                with transport, limit:
                    with self.assertRaises(TimeoutError):
                        await asyncio.wait_for(
                            voice.ChromecastVoiceMixin._connect_once(app), 0.15
                        )
                self.assertIsNotNone(app._ble_connect_task)
                self.assertFalse(app._ble_connect_task.done())
            finally:
                release.set()
                if getattr(app, "_ble_connect_task", None) is not None:
                    await app._ble_connect_task
        asyncio.run(scenario())


class BleCloseOwnershipTests(unittest.TestCase):
    def test_cleanup_does_not_interrupt_the_only_native_acknowledgement(self):
        async def scenario():
            running, awaiting_ack, native_ack = (asyncio.Event() for _ in range(3))

            async def native_operation():
                try:
                    running.set()
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    # PyWinRT's first cancel waits for the native callback.
                    # A second cancel would end that wait immediately.
                    awaiting_ack.set()
                    await native_ack.wait()
                    raise

            connect = asyncio.create_task(native_operation())
            await running.wait()
            connect.cancel()
            await awaiting_ack.wait()
            close = mock.AsyncMock()
            app = SimpleNamespace(
                _ble_session=SimpleNamespace(close=close),
                _ble_connect_task=connect, _logger=mock.Mock(),
            )
            real_wait = asyncio.wait

            async def short_wait(tasks, **_kwargs):
                return await real_wait(tasks, timeout=0.01)

            try:
                with mock.patch("motedeck.app_input_channels.asyncio.wait", side_effect=short_wait):
                    with self.assertRaisesRegex(RuntimeError, "cancellation pending"):
                        await InputChannelsMixin._close_ble_session_bounded(app)
                self.assertEqual(connect.cancelling(), 1)
                self.assertFalse(connect.done())
                self.assertIs(app._ble_connect_task, connect)
                close.assert_not_awaited()
            finally:
                native_ack.set()
                await asyncio.gather(connect, return_exceptions=True)
            await InputChannelsMixin._close_ble_session_bounded(app)
            close.assert_awaited_once_with()
            self.assertIsNone(app._ble_connect_task)

        asyncio.run(scenario())

    def test_attempt_cleanup_waits_for_the_retained_ble_operation(self):
        from motedeck.app_constants import CleanupIncompleteError

        async def scenario():
            started, release = asyncio.Event(), asyncio.Event()
            native_operation = asyncio.create_task(release.wait())

            async def cleanup():
                started.set()
                if not native_operation.done():
                    raise CleanupIncompleteError("native cancellation pending")

            app = SimpleNamespace(
                _ble_connect_task=native_operation,
                _cleanup_with_desktop_wait=mock.AsyncMock(side_effect=cleanup),
                _supervisor=SimpleNamespace(stopping=False),
                _logger=mock.Mock(),
            )
            attempt = asyncio.create_task(InputChannelsMixin._cleanup_once(app))
            try:
                await asyncio.wait_for(started.wait(), 1)
                self.assertFalse(attempt.done())
                self.assertEqual(app._cleanup_with_desktop_wait.await_count, 1)
            finally:
                release.set()
                await asyncio.wait_for(attempt, 1)
            self.assertEqual(app._cleanup_with_desktop_wait.await_count, 2)

        asyncio.run(scenario())

    def test_stalled_owner_returns_to_supervisor_and_wakes_retry_once(self):
        from motedeck.app_constants import CleanupIncompleteError

        async def scenario(attr):
            app = InputChannelsMixin()
            app._supervisor = mock.Mock(stopping=False)
            app._logger = mock.Mock()
            release = asyncio.Event()
            owner = asyncio.create_task(release.wait())
            setattr(app, attr, owner)
            app._cleanup_with_desktop_wait = mock.AsyncMock(side_effect=CleanupIncompleteError("retained"))
            try:
                with mock.patch("motedeck.app_input_channels._BLE_CLEANUP_GRACE_SECONDS", 0.01):
                    for _ in range(2):
                        with self.assertRaises(CleanupIncompleteError):
                            await asyncio.wait_for(app._cleanup_once(), 0.5)
                self.assertIs(getattr(app, attr), owner)
                self.assertEqual(owner.cancelling(), 0)
                app._supervisor.request_retry_now.assert_not_called()
            finally:
                release.set()
                await owner
            app._supervisor.request_retry_now.assert_called_once_with()

        for attr in ("_ble_connect_task", "_ble_cleanup_task"):
            with self.subTest(attr=attr):
                asyncio.run(scenario(attr))

    def test_cancelled_caller_retains_close_task_and_retry_reuses_it(self):
        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            calls = []
            async def close():
                calls.append(1)
                entered.set()
                await release.wait()
            a = SimpleNamespace(_ble_session=SimpleNamespace(close=close), _logger=mock.Mock())
            first = asyncio.create_task(InputChannelsMixin._close_ble_session_bounded(a))
            await entered.wait()
            owner = a._ble_cleanup_task
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            self.assertIs(a._ble_cleanup_task, owner)
            self.assertFalse(owner.done())
            release.set()
            await InputChannelsMixin._close_ble_session_bounded(a)
            self.assertEqual(calls, [1])
            self.assertIsNone(a._ble_session)
            self.assertIsNone(a._ble_cleanup_task)
        asyncio.run(scenario())

    def test_stalled_close_deadline_retains_session_and_task(self):
        async def scenario():
            release = asyncio.Event()
            async def close():
                await release.wait()
            session = SimpleNamespace(close=close)
            a = SimpleNamespace(_ble_session=session, _logger=mock.Mock())
            real_wait = asyncio.wait
            async def short_wait(tasks, **kw):
                return await real_wait(tasks, timeout=0.01)
            with mock.patch("motedeck.app_input_channels.asyncio.wait", side_effect=short_wait):
                with self.assertRaises(TimeoutError):
                    await InputChannelsMixin._close_ble_session_bounded(a)
            self.assertIs(a._ble_session, session)
            self.assertFalse(a._ble_cleanup_task.done())
            release.set()
            await InputChannelsMixin._close_ble_session_bounded(a)
            self.assertIsNone(a._ble_session)
        asyncio.run(scenario())

    def test_connect_must_acknowledge_cancel_before_close(self):
        async def scenario():
            started, release = asyncio.Event(), asyncio.Event()
            async def stubborn():
                started.set()
                while not release.is_set():
                    try:
                        await release.wait()
                    except asyncio.CancelledError:
                        pass
            connect = asyncio.create_task(stubborn())
            await started.wait()
            close = mock.AsyncMock()
            a = SimpleNamespace(_ble_session=SimpleNamespace(close=close), _ble_connect_task=connect, _logger=mock.Mock())
            real_wait = asyncio.wait
            async def short_wait(tasks, **kw):
                return await real_wait(tasks, timeout=0.01)
            with mock.patch("motedeck.app_input_channels.asyncio.wait", side_effect=short_wait):
                with self.assertRaisesRegex(RuntimeError, "cancellation pending"):
                    await InputChannelsMixin._close_ble_session_bounded(a)
            close.assert_not_awaited()
            self.assertIs(a._ble_connect_task, connect)
            release.set()
            await connect
            await InputChannelsMixin._close_ble_session_bounded(a)
            close.assert_awaited_once()
        asyncio.run(scenario())
