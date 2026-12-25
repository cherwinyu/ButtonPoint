"""Generic connect/run/cleanup/retry loop, decoupled from any concrete BLE,
HID, or audio backend so it is unit-testable with fake async callables (see
tests/test_connection_supervisor.py) rather than requiring real hardware or
a live WinRT/hidapi/PortAudio runtime.

Added after XRBM-014 review RETRY P1 #2: the previous app.py connected once
and waited forever, with no reconnect loop and no guarantee that cleanup ran
on every failure path. This module makes both properties structural:

- ``cleanup`` always runs after every ``connect``/``wait`` attempt, whether
  that attempt succeeded, raised, or was ended by ``request_reconnect()`` -
  it is the only ``finally`` in the loop body.
- Backoff is the default. Windows RC003 waits for a notification offline
  and retries at one-second intervals while the device is available.

Thread safety (fixed after XRBM-014 review round 2 P1 #5): ``asyncio.Event``
is documented as not thread-safe - only code running on the event loop's own
thread may call ``.set()`` directly. ``request_reconnect()`` is invoked from
WinRT/worker-thread callbacks (a BLE disconnect notification, an ATVV
protocol error decoded on ble_transport_winrt.py's worker thread, a failed
audio-playback write), so it now always hops onto the owning loop via
``loop.call_soon_threadsafe()`` instead of mutating the event directly.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

from .app_constants import CleanupIncompleteError

ConnectFn = Callable[[], Awaitable[None]]
CleanupFn = Callable[[], Awaitable[None]]
SleepFn = Callable[[float], Awaitable[None]]
_RC003_RETRY_SECONDS = 1.0
_INPUT_RETRY_COALESCE_SECONDS = 1.0


class VoiceHotkeyCleanupPending(CleanupIncompleteError):
    """The voice owner still owes key-up after other resources closed."""


class ConnectionSupervisor:
    def __init__(
        self,
        connect: ConnectFn,
        cleanup: CleanupFn,
        retry_delay: float = 2.0,
        max_retry_delay: Optional[float] = None,
        logger: Optional[logging.Logger] = None,
        sleep: SleepFn = asyncio.sleep,
        loop: Optional[asyncio.AbstractEventLoop] = None,
    ) -> None:
        self._connect = connect
        self._cleanup = cleanup
        self._retry_delay = max(0.0, retry_delay)
        if max_retry_delay is None:
            max_retry_delay = self._retry_delay
        self._max_retry_delay = max(self._retry_delay, max_retry_delay)
        self._next_retry_delay = self._retry_delay
        self._logger = logger
        self._sleep = sleep
        # Captured at construction time (must happen on the loop that will
        # run run_forever()/stop()) so request_reconnect() can safely hop
        # back onto it from any other thread - see module docstring.
        self._loop = loop or asyncio.get_event_loop()
        self._disconnect_event = asyncio.Event()
        self._retry_now_event = asyncio.Event()
        self._event_driven = False
        self._device_online = False
        self._device_retry_pending = False
        self._manual_retry_pending = False
        self._active_connection = False
        self._in_retry_backoff = False
        self._last_input_retry_wake = float("-inf")
        self._stopping = False

        # Exposed for tests to assert on, without needing to intercept the
        # injected connect/cleanup callables themselves.
        self.attempt_count = 0
        self.cleanup_count = 0
        self.last_error: Optional[BaseException] = None

    @property
    def stopping(self) -> bool:
        return self._stopping

    def request_reconnect(self, *, device_lost: bool = False) -> None:
        """Call from any callback (a BLE disconnect notification, a protocol
        error, a dead HID listener, a failed playback write) to end the
        current attempt early and start a fresh connect/cleanup cycle.

        Safe to call from ANY thread, not only the event loop's own thread
        (XRBM-014 review round 2 P1 #5): hops onto the owning loop via
        ``call_soon_threadsafe`` rather than setting the ``asyncio.Event``
        directly, which is only safe from the loop thread itself.
        """

        if self._stopping or self._loop.is_closed():
            return
        try:
            self._loop.call_soon_threadsafe(self._mark_disconnected, device_lost)
        except RuntimeError:
            # The event loop can close between is_closed() and the scheduling
            # call during process teardown. There is no live attempt left to
            # reconnect in that state, so this notification is safely stale.
            return

    def _mark_disconnected(self, device_lost: bool) -> None:
        self._active_connection = False
        if device_lost:
            self._clear_device_readiness()
        self._disconnect_event.set()

    def invalidate_device_readiness(self) -> None:
        """Forget the watcher's last online report without interrupting GATT."""
        if self._stopping or self._loop.is_closed():
            return
        try:
            self._loop.call_soon_threadsafe(self._clear_device_readiness)
        except RuntimeError:
            return

    def _clear_device_readiness(self) -> None:
        self._device_online = False
        self._device_retry_pending = False
        if self._event_driven:
            self._retry_now_event.set()

    def notify_device_connected(self) -> None:
        """A Windows connection event can wake a waiting attempt."""
        if self._stopping or self._loop.is_closed():
            return
        try:
            self._loop.call_soon_threadsafe(self._wake_device_waiter)
        except RuntimeError:
            return

    def _wake_device_waiter(self) -> None:
        self._device_online = True
        if not self._active_connection:
            self._device_retry_pending = True
            self._retry_now_event.set()

    def request_retry_now(self) -> None:
        """Wake the current retry backoff without starting a parallel attempt."""

        if self._stopping or self._loop.is_closed():
            return
        try:
            self._loop.call_soon_threadsafe(self._mark_manual_retry)
        except RuntimeError:
            return

    def _mark_manual_retry(self) -> None:
        self._manual_retry_pending = True
        self._retry_now_event.set()

    def wake_retry_backoff_from_input(self) -> None:
        """Let selected-device input shorten a generic retry delay."""
        try:
            self._loop.call_soon_threadsafe(self._wake_input_waiter)
        except RuntimeError:
            return

    def _wake_input_waiter(self) -> None:
        if self._stopping or not self._in_retry_backoff or self._retry_now_event.is_set():
            return
        now = self._loop.time()
        if now - self._last_input_retry_wake < _INPUT_RETRY_COALESCE_SECONDS:
            return
        self._last_input_retry_wake = now
        self._retry_now_event.set()

    async def _wait_for_rc003_retry(self) -> None:
        while not self._stopping:
            if self._manual_retry_pending or self._device_retry_pending:
                self._manual_retry_pending = False
                self._device_retry_pending = False
                return
            self._retry_now_event.clear()
            if not self._device_online:
                if self._logger is not None:
                    self._logger.info("RC003 service waiting for a Windows connection notification")
                await self._retry_now_event.wait()
                continue
            try:
                await asyncio.wait_for(self._retry_now_event.wait(), _RC003_RETRY_SECONDS)
            except TimeoutError:
                if self._device_online:
                    self._manual_retry_pending = False
                    self._device_retry_pending = False
                    return

    async def _wait_before_retry(self, delay: float, *, allow_input: bool = True) -> None:
        """Wait for backoff, a retry request, or selected-device activity."""

        if delay <= 0.0:
            return
        sleep_task = asyncio.ensure_future(self._sleep(delay))
        retry_task = asyncio.ensure_future(self._retry_now_event.wait())
        tasks = (sleep_task, retry_task)
        self._in_retry_backoff = allow_input
        try:
            done, _pending = await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if retry_task in done:
                self._retry_now_event.clear()
            if sleep_task in done:
                await sleep_task
        finally:
            self._in_retry_backoff = False
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _drain_owned_cleanup(self) -> None:
        if asyncio.current_task().cancelling():
            self._stopping = True
        cleanup_task = asyncio.create_task(self._cleanup())
        cancelled = False
        while not cleanup_task.done():
            try:
                await asyncio.wait({cleanup_task})
            except asyncio.CancelledError:
                # A stop request cannot release the bridge or let asyncio.run
                # cancel the native owner while it is acknowledging cleanup.
                self._stopping = True
                cancelled = True
        cleanup_task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def _clean_attempt(self, event_driven: bool) -> bool:
        try:
            if event_driven:
                await self._drain_owned_cleanup()
            else:
                await self._cleanup()
        except CleanupIncompleteError as exc:
            recoverable = event_driven or isinstance(exc, VoiceHotkeyCleanupPending)
            if not recoverable or self._stopping or asyncio.current_task().cancelling():
                raise
            if self._logger is not None:
                self._logger.warning("connection cleanup incomplete; awaiting recovery request")
            return False
        self.cleanup_count += 1
        return True

    async def run_forever(self, *, event_driven: bool = False) -> None:
        self._event_driven = event_driven
        while not self._stopping:
            self.attempt_count += 1
            self._disconnect_event.clear()
            connected = False
            try:
                self.last_error = None
                await self._connect()
                connected = True
                if not event_driven or not self._disconnect_event.is_set():
                    self._retry_now_event.clear()
                    self._device_retry_pending = False
                    self._manual_retry_pending = False
                    self._device_online = True
                    self._active_connection = True
                await self._disconnect_event.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - deliberately broad: any
                # connect()/wait() failure must still fall through to cleanup
                # and a retry, never propagate out of the supervisor.
                self.last_error = exc
                if self._logger is not None:
                    self._logger.info(
                        "connection attempt failed: error_type=%s",
                        type(exc).__name__,
                    )
            finally:
                self._active_connection = False
                clean = await self._clean_attempt(event_driven)

            # Keep the service alive when cleanup retains a resource. A
            # request retries cleanup first and can open exactly one new
            # session only after the old owner has finished.
            if not clean:
                while not self._stopping:
                    if event_driven:
                        await self._wait_for_rc003_retry()
                    else:
                        await self._wait_before_retry(max(0.1, self._retry_delay), allow_input=False)
                    if not self._stopping and await self._clean_attempt(event_driven):
                        break
                continue

            if self._stopping:
                break
            if event_driven:
                await self._wait_for_rc003_retry()
                continue
            if connected:
                delay = self._retry_delay
                self._next_retry_delay = self._retry_delay
            else:
                delay = self._next_retry_delay
                self._next_retry_delay = min(
                    self._max_retry_delay,
                    max(self._retry_delay, self._next_retry_delay * 2),
                )
            await self._wait_before_retry(delay)

    async def stop(self) -> None:
        """Ends the loop after its current cleanup finishes. Safe to call
        even if run_forever() was never started or already finished.
        """

        self._stopping = True
        self._disconnect_event.set()
        self._retry_now_event.set()
