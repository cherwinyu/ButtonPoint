"""Exercises connection_supervisor.ConnectionSupervisor with fake async
connect/cleanup/sleep callables - no real BLE/HID/audio backend needed (see
XRBM-014 review RETRY P1 #2).
"""

import asyncio
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from motedeck.connection_supervisor import ConnectionSupervisor


def _run(coro):
    # Explicitly closing the loop (XRBM-014 review round 2 evidence: a
    # ResourceWarning for an unclosed test event loop) rather than letting
    # it be garbage-collected.
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _Recorder:
    def __init__(self):
        self.events = []

    def record(self, name):
        self.events.append(name)


class CleanupAlwaysRunsTests(unittest.TestCase):
    def test_cleanup_runs_after_a_successful_connect_once_stopped(self):
        recorder = _Recorder()

        async def connect():
            recorder.record("connect")

        async def cleanup():
            recorder.record("cleanup")

        async def fake_sleep(_seconds):
            recorder.record("sleep")

        async def scenario():
            supervisor = ConnectionSupervisor(connect, cleanup, sleep=fake_sleep)
            task = asyncio.ensure_future(supervisor.run_forever())
            await asyncio.sleep(0)  # let run_forever reach connect() + wait()
            await supervisor.stop()
            await task

        _run(scenario())
        self.assertEqual(recorder.events, ["connect", "cleanup"])

    def test_cleanup_runs_even_when_connect_raises(self):
        recorder = _Recorder()
        attempts = []

        async def connect():
            attempts.append(1)
            recorder.record("connect")
            raise RuntimeError("simulated connect failure")

        async def cleanup():
            recorder.record("cleanup")

        async def fake_sleep(_seconds):
            recorder.record("sleep")
            if len(attempts) >= 2:
                raise asyncio.CancelledError()  # stop the test after 2 attempts

        async def scenario():
            supervisor = ConnectionSupervisor(connect, cleanup, sleep=fake_sleep)
            with self.assertRaises(asyncio.CancelledError):
                await supervisor.run_forever()
            return supervisor

        supervisor = _run(scenario())
        self.assertEqual(supervisor.attempt_count, 2)
        self.assertEqual(supervisor.cleanup_count, 2)
        # Both attempts fully connect->cleanup before the second sleep call
        # is the one that raises CancelledError (ending the test scenario).
        self.assertEqual(
            recorder.events,
            ["connect", "cleanup", "sleep", "connect", "cleanup", "sleep"],
        )

    def test_request_reconnect_ends_the_wait_and_triggers_fresh_cleanup(self):
        recorder = _Recorder()
        connect_count = 0
        supervisor_ref = {}

        async def connect():
            nonlocal connect_count
            connect_count += 1
            recorder.record(f"connect{connect_count}")

        async def cleanup():
            recorder.record("cleanup")

        async def fake_sleep(_seconds):
            recorder.record("sleep")

        async def scenario():
            supervisor = ConnectionSupervisor(connect, cleanup, sleep=fake_sleep)
            supervisor_ref["supervisor"] = supervisor
            task = asyncio.ensure_future(supervisor.run_forever())
            await asyncio.sleep(0)
            supervisor.request_reconnect()  # simulate a BLE disconnect callback
            for _ in range(20):
                if connect_count >= 2:
                    break
                await asyncio.sleep(0)
            await supervisor.stop()
            await task

        _run(scenario())
        self.assertGreaterEqual(connect_count, 2)
        self.assertGreaterEqual(supervisor_ref["supervisor"].cleanup_count, 2)


class EventDrivenRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_cancellation_drains_the_owned_cleanup_before_exit(self):
        started, release, completed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def connect():
            raise TimeoutError("GATT still opening")

        async def cleanup():
            started.set()
            await release.wait()
            completed.set()

        supervisor = ConnectionSupervisor(connect, cleanup)
        task = asyncio.create_task(supervisor.run_forever(event_driven=True))
        try:
            await asyncio.wait_for(started.wait(), 1)
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                self.assertTrue(supervisor.stopping)
            supervisor.request_retry_now()
        finally:
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
        self.assertTrue(completed.is_set())
        self.assertEqual(supervisor.attempt_count, 1)

    async def test_stopped_watcher_disarms_timer_and_retains_manual_reconnect(self):
        attempts = asyncio.Queue()

        async def connect():
            attempts.put_nowait(supervisor.attempt_count)
            raise TimeoutError("GATT unavailable")

        supervisor = ConnectionSupervisor(connect, mock.AsyncMock())
        with mock.patch("motedeck.connection_supervisor._RC003_RETRY_SECONDS", 0.04):
            task = asyncio.create_task(supervisor.run_forever(event_driven=True))
            try:
                self.assertEqual(await asyncio.wait_for(attempts.get(), 1), 1)
                supervisor.notify_device_connected()
                self.assertEqual(await asyncio.wait_for(attempts.get(), 1), 2)
                supervisor.invalidate_device_readiness()
                await asyncio.sleep(0.12)
                self.assertTrue(attempts.empty())
                supervisor.request_retry_now()
                self.assertEqual(await asyncio.wait_for(attempts.get(), 1), 3)
                await asyncio.sleep(0.08)
                self.assertTrue(attempts.empty())
            finally:
                await supervisor.stop()
                await asyncio.wait_for(task, 1)

    async def test_fast_retries_only_run_during_a_recovery_window(self):
        attempts = asyncio.Queue()
        timer_requests = asyncio.Queue()
        signal_waits = asyncio.Queue()
        connected_wait = asyncio.Event()

        async def connect():
            attempts.put_nowait(supervisor.attempt_count)
            if supervisor.attempt_count < 5:
                raise TimeoutError("GATT still starting")

        async def wait_with_controlled_timeout(awaitable, delay):
            expiry = asyncio.get_running_loop().create_future()
            signal = asyncio.create_task(awaitable)
            timer_requests.put_nowait((delay, expiry))
            try:
                done, _ = await asyncio.wait((signal, expiry), return_when=asyncio.FIRST_COMPLETED)
                if signal in done:
                    return signal.result()
                raise TimeoutError
            finally:
                signal.cancel()
                expiry.cancel()
                await asyncio.gather(signal, return_exceptions=True)

        supervisor = ConnectionSupervisor(connect, mock.AsyncMock())
        retry_wait = supervisor._retry_now_event.wait
        disconnect_wait = supervisor._disconnect_event.wait

        async def observe_retry_wait():
            signal_waits.put_nowait(None)
            return await retry_wait()

        async def observe_disconnect_wait():
            connected_wait.set()
            return await disconnect_wait()

        async def next_item(queue):
            return await asyncio.wait_for(queue.get(), 1)

        async def online_timer():
            delay, expiry = await next_item(timer_requests)
            self.assertEqual(delay, 1.0)
            await next_item(signal_waits)
            self.assertTrue(attempts.empty())
            return expiry

        clock = SimpleNamespace(**{**vars(asyncio), "wait_for": wait_with_controlled_timeout})
        with (
            mock.patch("motedeck.connection_supervisor.asyncio", clock),
            mock.patch.object(supervisor._retry_now_event, "wait", observe_retry_wait),
            mock.patch.object(supervisor._disconnect_event, "wait", observe_disconnect_wait),
        ):
            task = asyncio.create_task(supervisor.run_forever(event_driven=True))
            try:
                self.assertEqual(await next_item(attempts), 1)
                await next_item(signal_waits)
                self.assertTrue(timer_requests.empty())
                self.assertTrue(attempts.empty())

                supervisor.notify_device_connected()
                self.assertEqual(await next_item(attempts), 2)
                (await online_timer()).set_result(None)
                self.assertEqual(await next_item(attempts), 3)
                cancelled_timer = await online_timer()
                supervisor.request_reconnect(device_lost=True)
                await next_item(signal_waits)
                self.assertTrue(cancelled_timer.cancelled())
                self.assertTrue(timer_requests.empty())
                self.assertTrue(attempts.empty())

                supervisor.notify_device_connected()
                self.assertEqual(await next_item(attempts), 4)
                (await online_timer()).set_result(None)
                self.assertEqual(await next_item(attempts), 5)
                await asyncio.wait_for(connected_wait.wait(), 1)
                self.assertTrue(timer_requests.empty())
                self.assertTrue(attempts.empty())
            finally:
                await supervisor.stop()
                await asyncio.wait_for(task, 1)

    async def test_disconnect_waits_for_notification_without_polling(self):
        attempts = asyncio.Queue()
        cleanups = asyncio.Queue()

        async def connect():
            attempts.put_nowait(supervisor.attempt_count)

        async def cleanup():
            cleanups.put_nowait(supervisor.attempt_count)

        sleep = mock.AsyncMock(side_effect=AssertionError("unexpected polling"))
        supervisor = ConnectionSupervisor(connect, cleanup, sleep=sleep)
        task = asyncio.create_task(supervisor.run_forever(event_driven=True))
        try:
            self.assertEqual(await asyncio.wait_for(attempts.get(), 1), 1)
            supervisor.notify_device_connected()  # an initial Windows snapshot
            await asyncio.sleep(0)
            supervisor.request_reconnect(device_lost=True)
            self.assertEqual(await asyncio.wait_for(cleanups.get(), 1), 1)
            self.assertTrue(attempts.empty())
            supervisor.notify_device_connected()
            supervisor.notify_device_connected()
            self.assertEqual(await asyncio.wait_for(attempts.get(), 1), 2)
        finally:
            await supervisor.stop()
            await asyncio.wait_for(task, 1)
        self.assertTrue(attempts.empty())
        sleep.assert_not_awaited()

    async def test_recovery_request_during_failed_cleanup_waits_for_old_owner(self):
        from motedeck.app_constants import CleanupIncompleteError

        cleanup_started = asyncio.Event()
        finish_cleanup = asyncio.Event()
        second_attempt = asyncio.Event()
        steps = []

        async def connect():
            steps.append("connect")
            if supervisor.attempt_count == 1:
                raise TimeoutError("open_device")
            second_attempt.set()

        async def cleanup():
            steps.append("cleanup")
            if len(steps) == 2:
                cleanup_started.set()
                await finish_cleanup.wait()
                raise CleanupIncompleteError("old owner retained")

        supervisor = ConnectionSupervisor(connect, cleanup)
        task = asyncio.create_task(supervisor.run_forever(event_driven=True))
        try:
            await asyncio.wait_for(cleanup_started.wait(), 1)
            supervisor.notify_device_connected()
            self.assertFalse(second_attempt.is_set())
            finish_cleanup.set()
            await asyncio.wait_for(second_attempt.wait(), 1)
            self.assertEqual(steps, ["connect", "cleanup", "cleanup", "connect"])
        finally:
            finish_cleanup.set()
            await supervisor.stop()
            await asyncio.wait_for(task, 1)

    async def test_stop_while_waiting_does_not_reopen_service(self):
        cleaned = asyncio.Event()

        async def connect():
            raise TimeoutError("open_device")

        async def cleanup():
            cleaned.set()

        supervisor = ConnectionSupervisor(connect, cleanup)
        task = asyncio.create_task(supervisor.run_forever(event_driven=True))
        await asyncio.wait_for(cleaned.wait(), 1)
        await supervisor.stop()
        supervisor.request_retry_now()
        await asyncio.wait_for(task, 1)
        self.assertEqual(supervisor.attempt_count, 1)


class ThreadSafetyTests(unittest.TestCase):
    """XRBM-014 review round 2 P1 #5: request_reconnect() must be safe to
    call from a thread other than the one running the event loop - exactly
    how WinRT/ATVV-worker-thread callbacks actually call it in app.py.
    """

    def test_request_reconnect_from_a_real_foreign_thread_wakes_the_loop(self):
        recorder = _Recorder()
        connect_count = 0

        async def connect():
            nonlocal connect_count
            connect_count += 1
            recorder.record(f"connect{connect_count}")

        async def cleanup():
            recorder.record("cleanup")

        async def fake_sleep(_seconds):
            recorder.record("sleep")

        async def scenario():
            supervisor = ConnectionSupervisor(connect, cleanup, sleep=fake_sleep)
            task = asyncio.ensure_future(supervisor.run_forever())
            await asyncio.sleep(0)  # let run_forever reach connect() + wait()

            called_from_another_thread = threading.Event()

            def call_from_a_real_os_thread():
                self.assertNotEqual(
                    threading.current_thread(), threading.main_thread(),
                    "this call must not happen on the event-loop thread itself, "
                    "or it would not exercise the call_soon_threadsafe path at all",
                )
                supervisor.request_reconnect()
                called_from_another_thread.set()

            worker = threading.Thread(target=call_from_a_real_os_thread)
            worker.start()
            worker.join(timeout=2.0)
            self.assertTrue(called_from_another_thread.is_set())

            # Give the loop a few ticks to run the call_soon_threadsafe
            # callback and let run_forever() react to it.
            for _ in range(10):
                await asyncio.sleep(0)

            await supervisor.stop()
            await task

        _run(scenario())
        self.assertGreaterEqual(connect_count, 2)

    def test_retry_now_from_a_foreign_thread_wakes_the_backoff(self):
        attempts = []
        delays = []

        async def connect():
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError("simulated device out of range")

        async def cleanup():
            pass

        async def blocking_sleep(seconds):
            delays.append(seconds)
            await asyncio.Event().wait()

        async def scenario():
            supervisor = ConnectionSupervisor(
                connect,
                cleanup,
                retry_delay=60.0,
                max_retry_delay=60.0,
                sleep=blocking_sleep,
            )
            task = asyncio.ensure_future(supervisor.run_forever())
            for _ in range(20):
                if delays:
                    break
                await asyncio.sleep(0)
            self.assertEqual(delays, [60.0])

            worker = threading.Thread(target=supervisor.request_retry_now)
            worker.start()
            worker.join(timeout=2.0)
            self.assertFalse(worker.is_alive())

            for _ in range(20):
                if len(attempts) >= 2:
                    break
                await asyncio.sleep(0)
            self.assertEqual(len(attempts), 2)
            await supervisor.stop()
            await task

        _run(scenario())

    def test_stop_wakes_a_retry_backoff(self):
        sleep_started = asyncio.Event()

        async def connect():
            raise RuntimeError("simulated device out of range")

        async def cleanup():
            pass

        async def blocking_sleep(_seconds):
            sleep_started.set()
            await asyncio.Event().wait()

        async def scenario():
            supervisor = ConnectionSupervisor(
                connect,
                cleanup,
                retry_delay=60.0,
                sleep=blocking_sleep,
            )
            task = asyncio.ensure_future(supervisor.run_forever())
            await asyncio.wait_for(sleep_started.wait(), timeout=1.0)
            await supervisor.stop()
            await asyncio.wait_for(task, timeout=1.0)

        _run(scenario())


class CleanupFailureFailsClosedTests(unittest.TestCase):
    """XRBM-019 In-scope item 5 / changed threat model: "A cleanup timeout
    is an ownership failure, not a log-only event ... no replacement
    generation may start." A cleanup() failure (e.g. app.py's
    _cleanup_once() raising CleanupIncompleteError because it could not
    release a still-live HID listener or BLE session) must end
    run_forever() entirely, not be swallowed with the loop continuing to a
    fresh connect() over resources that might still be live.

    No change to connection_supervisor.py itself was needed for this: a
    cleanup() exception raised inside run_forever()'s `finally` block
    already propagates out of the whole loop by ordinary Python semantics -
    this test is the standing regression proof of that existing structural
    guarantee, since nothing previously exercised a raising cleanup().
    """

    def test_cleanup_raising_ends_run_forever_without_a_second_connect(self):
        recorder = _Recorder()
        boom = RuntimeError("simulated retained-owner cleanup failure")

        async def connect():
            recorder.record("connect")

        async def cleanup():
            recorder.record("cleanup")
            raise boom

        async def fake_sleep(_seconds):
            recorder.record("sleep")  # must never be reached

        async def scenario():
            supervisor = ConnectionSupervisor(connect, cleanup, sleep=fake_sleep)
            task = asyncio.ensure_future(supervisor.run_forever())
            await asyncio.sleep(0)  # let run_forever reach connect() + wait()
            # Unblock the wait() (a disconnect/protocol-error notification
            # in production) so the loop actually reaches its finally block
            # and calls cleanup() - request_reconnect() itself never raises.
            supervisor.request_reconnect()
            with self.assertRaises(RuntimeError) as ctx:
                await task
            self.assertIs(ctx.exception, boom)
            return supervisor

        supervisor = _run(scenario())
        self.assertEqual(supervisor.attempt_count, 1)
        # Exactly one connect, one cleanup, and critically no "sleep" (which
        # would have preceded a second connect attempt) - the loop ended
        # the instant cleanup() raised, never looping back around.
        self.assertEqual(recorder.events, ["connect", "cleanup"])


class StopBehaviorTests(unittest.TestCase):
    def test_stop_before_run_forever_starts_means_nothing_happens(self):
        recorder = _Recorder()

        async def connect():
            recorder.record("connect")

        async def cleanup():
            recorder.record("cleanup")

        async def scenario():
            supervisor = ConnectionSupervisor(connect, cleanup)
            await supervisor.stop()
            await supervisor.run_forever()

        _run(scenario())
        self.assertEqual(recorder.events, [])

    def test_last_error_is_recorded_for_diagnostics(self):
        boom = RuntimeError("boom")

        async def connect():
            raise boom

        async def cleanup():
            pass

        async def fake_sleep(_seconds):
            raise asyncio.CancelledError()

        async def scenario():
            supervisor = ConnectionSupervisor(connect, cleanup, sleep=fake_sleep)
            with self.assertRaises(asyncio.CancelledError):
                await supervisor.run_forever()
            return supervisor

        supervisor = _run(scenario())
        self.assertIs(supervisor.last_error, boom)


class RetryBackoffTests(unittest.TestCase):
    def test_duplicate_input_wakes_are_coalesced_across_a_failed_retry(self):
        async def scenario():
            waiting = asyncio.Queue()

            async def connect():
                raise OSError("simulated device still unavailable")

            async def cleanup():
                pass

            async def sleep(delay):
                waiting.put_nowait(delay)
                await asyncio.Future()

            supervisor = ConnectionSupervisor(
                connect, cleanup, retry_delay=15, max_retry_delay=60, sleep=sleep,
            )
            task = asyncio.create_task(supervisor.run_forever())
            try:
                self.assertEqual(await asyncio.wait_for(waiting.get(), 1), 15)
                supervisor.wake_retry_backoff_from_input()
                self.assertEqual(await asyncio.wait_for(waiting.get(), 1), 30)
                supervisor.wake_retry_backoff_from_input()
                for _ in range(5):
                    await asyncio.sleep(0)
                self.assertEqual(supervisor.attempt_count, 2)
                supervisor.request_retry_now()
                self.assertEqual(await asyncio.wait_for(waiting.get(), 1), 60)
            finally:
                await supervisor.stop()
                await asyncio.wait_for(task, 1)

        _run(scenario())

    def test_consecutive_connect_failures_back_off_until_the_configured_cap(self):
        attempts = []
        delays = []

        async def connect():
            attempts.append(1)
            raise RuntimeError("simulated connect failure")

        async def cleanup():
            pass

        async def fake_sleep(seconds):
            delays.append(seconds)
            if len(delays) >= 4:
                raise asyncio.CancelledError()

        async def scenario():
            supervisor = ConnectionSupervisor(
                connect,
                cleanup,
                retry_delay=5.0,
                max_retry_delay=20.0,
                sleep=fake_sleep,
            )
            with self.assertRaises(asyncio.CancelledError):
                await supervisor.run_forever()

        _run(scenario())
        self.assertEqual(delays, [5.0, 10.0, 20.0, 20.0])

    def test_successful_connection_resets_the_next_retry_delay_to_base(self):
        delays = []
        supervisor_ref = {}
        connect_count = 0

        async def connect():
            nonlocal connect_count
            connect_count += 1
            if connect_count <= 2:
                raise RuntimeError("simulated connect failure")
            supervisor_ref["supervisor"].request_reconnect()

        async def cleanup():
            pass

        async def fake_sleep(seconds):
            delays.append(seconds)
            if len(delays) >= 4:
                raise asyncio.CancelledError()

        async def scenario():
            supervisor = ConnectionSupervisor(
                connect,
                cleanup,
                retry_delay=5.0,
                max_retry_delay=20.0,
                sleep=fake_sleep,
            )
            supervisor_ref["supervisor"] = supervisor
            with self.assertRaises(asyncio.CancelledError):
                await supervisor.run_forever()

        _run(scenario())
        self.assertEqual(delays, [5.0, 10.0, 5.0, 5.0])

    def test_reconnect_notification_after_loop_close_is_a_safe_noop(self):
        loop = asyncio.new_event_loop()
        supervisor = ConnectionSupervisor(
            lambda: None,
            lambda: None,
            loop=loop,
        )
        loop.close()

        supervisor.request_reconnect()


if __name__ == "__main__":
    unittest.main()
