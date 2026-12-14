"""Event-driven restore of render mute for one voice-key generation.

The settings UI owns the ``playback_unmute_on_voice`` key. A missing key
uses the factory default, which is on. An explicit false stays off, and
``start`` does not create a thread while the effective value is false.

Write order is fixed by ``deliver_hotkey_then_arm``: the hotkey callable
returns before ``commit`` is posted. ``commit`` is the only path that sets the
per-slot generation the native callback honors, so a mute observed before the
hotkey is delivered cannot call ``SetMute``. There is no audio polling loop.
"""

from __future__ import annotations

import json
import logging
import math
import sys
import threading
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Callable, Optional

from .playback_unmute_apps import PLAYBACK_UNMUTE_ALLOWLIST

PLAYBACK_UNMUTE_CONTEXT = "C7E2A1B4-6D08-4F3E-9A55-1B7E4D90C2A1"
UNVERIFIED_MEETING_IMAGES = frozenset({"wxwork.exe", "wecom.exe"})
SHUTDOWN_JOIN_SECONDS = 1.0
_RECHECK_DELAY_SECONDS = 0.15
_ACTIVE = 1


@dataclass(frozen=True)
class ObservedSession:
    key: str
    pid: int
    image: str
    state: int
    muted: bool
    volume: float
    system_sounds: bool = False
    flow: str = "Render"
    disconnected: bool = False


def baseline_block(session: ObservedSession, allowlist=PLAYBACK_UNMUTE_ALLOWLIST) -> Optional[str]:
    image = session.image.casefold()
    if session.flow != "Render":
        return "capture_flow"
    if session.system_sounds:
        return "system_sounds"
    if session.pid <= 0 or image not in allowlist:
        return "not_allowlisted"
    if session.state != _ACTIVE:
        return "inactive"
    if not (session.volume > 0.0):
        return "volume_zero"
    if session.muted:
        return "muted_before_baseline"
    if not session.key:
        return "identity_changed"
    return None


def restore_block(
    baseline: ObservedSession,
    current: Optional[ObservedSession],
    *,
    switch_on: bool,
    allowlist=PLAYBACK_UNMUTE_ALLOWLIST,
) -> Optional[str]:
    if not switch_on:
        return "switch_off_at_write"
    if current is None or current.disconnected:
        return "disconnected" if current is not None and current.disconnected else "identity_changed"
    if current.flow != "Render":
        return "capture_flow"
    if current.system_sounds:
        return "system_sounds"
    image = current.image.casefold()
    if (
        current.key != baseline.key
        or current.pid != baseline.pid
        or image != baseline.image.casefold()
    ):
        return "identity_changed"
    if image not in allowlist:
        return "not_allowlisted"
    if current.state != _ACTIVE:
        return "inactive"
    if not (current.volume > 0.0):
        return "volume_zero"
    if not current.muted:
        return "readback_not_muted"
    return None


def mute_transition(previous: bool, reported: bool) -> str:
    """Classify one copied mute value against the last known state.

    ``OnSimpleVolumeChanged`` can report ``NewMute=TRUE`` when only the volume
    changes while the session is already muted. That is not a mute edge.
    """

    if reported and not previous:
        return "edge"
    if reported and previous:
        return "mute_state_unchanged"
    return "readback_not_muted"


def read_playback_unmute_allowlist(path) -> Optional[frozenset[str]]:
    """Read the switch and effective allowlist from a single config snapshot."""
    if not path:
        return None
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
        data = json.loads(text)
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    from .config import playback_unmute_custom_processes, playback_unmute_on_voice

    if not playback_unmute_on_voice(data):
        return None
    return PLAYBACK_UNMUTE_ALLOWLIST.union(playback_unmute_custom_processes(data))


def read_playback_unmute_switch(path) -> bool:
    return read_playback_unmute_allowlist(path) is not None


def context_is_own(context: Optional[bytes], own: bytes) -> bool:
    """NULL is not our context. The comparison uses the bytes, not a saved pointer."""

    if context is None:
        return False
    return bytes(context) == bytes(own)


def deliver_hotkey_then_arm(guard, generation: int, deliver: Callable[[], bool]) -> tuple[bool, bool]:
    """Run the real hotkey delivery before opening the write gate.

    Returns ``(delivered, gate_opened)``. The gate method is called only after
    ``deliver`` returns true. A posted command name is not delivery. A missing
    subscription cancels that generation and still calls ``deliver`` without
    waiting.
    """

    if guard is None or not generation:
        return bool(deliver()), False
    if not guard.subscribed(generation):
        guard.cancel(generation)
        return bool(deliver()), False
    delivered = bool(deliver())
    if not delivered:
        guard.cancel(generation)
        return False, False
    guard.open_write_gate(generation)
    return True, True


class PhysicalPlaybackAuthority:
    """Physical write permission, separate from IME flush and KEY_UP debt.

    ``arm`` binds one generation to one physical owner. ``release`` revokes
    that generation only when the same owner is still armed. An owner that
    has already been released cannot be armed again, so an already-released
    handoff cannot reopen playback permission. A release for any other owner
    is remembered as closed and does not touch the owner that replaced it.
    """

    def __init__(self, remembered: int = 32) -> None:
        self._owner = None
        self._generation = 0
        self._armed = False
        self._closed: list = []
        self._remembered = max(1, int(remembered))

    def arm(self, owner, generation: int) -> bool:
        if not generation or self._is_closed(owner):
            return False
        self._owner = owner
        self._generation = int(generation)
        self._armed = True
        return True

    def release(self, owner) -> Optional[int]:
        if owner is not None:
            self._remember(owner)
        if not self._armed or self._owner is not owner:
            return None
        generation = self._generation
        self._armed = False
        self._owner = None
        self._generation = 0
        return generation

    def permits(self, owner, generation: int) -> bool:
        return bool(
            self._armed
            and generation
            and self._generation == int(generation)
            and self._owner is owner
            and not self._is_closed(owner)
        )

    def _is_closed(self, owner) -> bool:
        if owner is None:
            return False
        return any(item is owner for item in self._closed)

    def _remember(self, owner) -> None:
        if owner is None or self._is_closed(owner):
            return
        self._closed.append(owner)
        extra = len(self._closed) - self._remembered
        if extra > 0:
            del self._closed[:extra]


class _ThreadingWake:
    def __init__(self) -> None:
        self._event = threading.Event()
        self.handle = None

    def wake(self) -> None:
        self._event.set()

    def wait(self, timeout: Optional[float] = None) -> None:
        self._event.wait(timeout)
        self._event.clear()

    def close(self) -> None:
        self.wake()


class _Win32Wake:
    """Auto-reset event the native callback can signal without the GIL."""

    def __init__(self) -> None:
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateEventW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
        kernel.CreateEventW.restype = ctypes.c_void_p
        kernel.SetEvent.argtypes = (ctypes.c_void_p,)
        kernel.SetEvent.restype = ctypes.c_int
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel.WaitForSingleObject.restype = ctypes.c_uint32
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel.CloseHandle.restype = ctypes.c_int
        handle = kernel.CreateEventW(None, 0, 0, None)
        if not handle:
            raise OSError("playback unmute wake event was not created")
        self._kernel = kernel
        self.handle = handle

    def wake(self) -> None:
        self._kernel.SetEvent(self.handle)

    def wait(self, timeout: Optional[float] = None) -> None:
        milliseconds = 0xFFFFFFFF if timeout is None else math.ceil(timeout * 1000)
        self._kernel.WaitForSingleObject(self.handle, milliseconds)

    def close(self) -> None:
        if self.handle:
            self._kernel.CloseHandle(self.handle)
            self.handle = None


class PlaybackUnmuteGuard:
    def __init__(
        self,
        *,
        switch_enabled: Callable[[], bool],
        logger: Optional[logging.Logger] = None,
        allowlist=PLAYBACK_UNMUTE_ALLOWLIST,
        catalog_factory: Optional[Callable] = None,
        sink_factory: Optional[Callable] = None,
        backend_available: Optional[bool] = None,
        synchronous: bool = False,
        switch_at_write: Optional[Callable[[], bool]] = None,
        allowlist_at_write: Optional[Callable[[], Optional[frozenset[str]]]] = None,
    ) -> None:
        self._switch_enabled = switch_enabled
        self._switch_at_write_fn = switch_at_write or switch_enabled
        self._allowlist_at_write_fn = allowlist_at_write
        self._logger = logger or logging.getLogger("motedeck.playback_unmute_guard")
        self._allowlist = frozenset(allowlist)
        self._catalog_factory = catalog_factory
        self._sink_factory = sink_factory
        self._backend_available = (
            _windows_backend_available() if backend_available is None else bool(backend_available)
        )
        self._synchronous = synchronous
        self._lock = threading.Lock()
        if synchronous or sink_factory is not None or sys.platform != "win32":
            self._wake = _ThreadingWake()
        else:
            self._wake = _Win32Wake()
        self._commands: list[tuple] = []
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._shutdown = False
        self._active = 0
        self._subscribed_gen = 0
        self._ended: set[int] = set()
        self._catalog = None
        self._sink = None
        self._eligible: list[ObservedSession] = []
        self._restored: set[str] = set()
        self._rechecks: dict[str, float] = {}
        self._last_muted: dict[str, bool] = {}
        self._gate_open = False
        self.decisions: list[str] = []
        self.writes: list[str] = []

    def subscribed(self, generation: int) -> bool:
        with self._lock:
            return (
                generation != 0
                and self._subscribed_gen == generation
                and generation not in self._ended
            )

    def thread_alive(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self, generation: int) -> None:
        if not self._switch_enabled():
            self._decide("switch_off")
            return
        if not self._backend_available:
            self._note_capability_gap()
            self._decide("sink_unavailable")
            return
        if self._synchronous:
            self._on_start(generation)
            return
        self._post(("start", generation))

    def open_write_gate(self, generation: int) -> None:
        """Allow SetMute for this generation. Caller must already have delivered KEY_DOWN."""

        if self._synchronous:
            self._on_open_gate(generation)
            return
        self._post(("gate", generation))

    def cancel(self, generation: int) -> None:
        self._end(generation, "cancelled")

    def stop(self, generation: int) -> None:
        self._end(generation, "key_up")

    def shutdown(self) -> None:
        if self._synchronous:
            self._shutdown = True
            self._teardown("shutdown")
            return
        self._post(("shutdown", 0))
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(SHUTDOWN_JOIN_SECONDS)
            if thread.is_alive():
                self._logger.info(
                    "playback unmute shutdown join exceeded; callback block leaked until process exit"
                )

    def inject_mute(self, index: int, context: Optional[str] = None) -> bool:
        sink = self._sink
        if sink is None:
            return False
        accepted = bool(sink.note_mute(index, True, context))
        if self._synchronous:
            self._drain_mutes()
        else:
            self._wake.wake()
        return accepted

    def _end(self, generation: int, reason: str) -> None:
        if not generation:
            return
        if self._synchronous:
            self._finish(generation, reason)
            return
        # Mark the generation ended and close its write gate before the worker
        # is scheduled. A drain that wins the race after stop() or cancel()
        # returns must not restore playback for a generation that is already
        # ending.
        with self._lock:
            self._ended.add(generation)
            if self._active == generation:
                self._gate_open = False
        self._post(("end", generation, reason))

    def _post(self, command: tuple) -> None:
        with self._lock:
            if self._shutdown and command[0] != "shutdown":
                return
            self._commands.append(command)
            if command[0] == "shutdown":
                self._shutdown = True
            if not self._running:
                self._running = True
                thread = threading.Thread(
                    target=self._loop,
                    name="playback-unmute",
                    daemon=True,
                )
                self._thread = thread
                thread.start()
        self._wake.wake()

    def _loop(self) -> None:
        try:
            while True:
                with self._lock:
                    if self._shutdown and not self._commands:
                        command = ("shutdown", 0)
                    elif self._commands:
                        command = self._commands.pop(0)
                    elif self._active == 0:
                        self._running = False
                        return
                    else:
                        command = None
                if command is None:
                    timeout = None
                    if self._rechecks:
                        timeout = max(0.0, min(self._rechecks.values()) - monotonic())
                    self._wake.wait(timeout)
                    # A native callback only sets the wake. If stop/cancel or
                    # shutdown arrived during the wait, process that command
                    # before draining mutes for a generation that is ending.
                    with self._lock:
                        has_command = bool(self._commands) or self._shutdown
                    if has_command:
                        continue
                    self._drain_mutes()
                    continue
                kind = command[0]
                if kind == "shutdown":
                    self._teardown("shutdown")
                    with self._lock:
                        self._running = False
                    return
                if kind == "start":
                    self._on_start(command[1])
                elif kind == "gate":
                    self._on_open_gate(command[1])
                elif kind == "end":
                    self._finish(command[1], command[2])
                self._drain_mutes()
        except Exception:
            self._logger.exception("playback unmute worker failed")
            self._teardown("worker_failed")
            with self._lock:
                self._running = False

    def _on_start(self, generation: int) -> None:
        with self._lock:
            if generation in self._ended or self._shutdown:
                return
        if self._active and self._active != generation:
            self._teardown("superseded")
        if not self._switch_enabled():
            self._decide("switch_off")
            return
        # Entries added after this snapshot can participate on the next hold.
        allowlist = self._allowlist
        if self._allowlist_at_write_fn is not None:
            allowlist = self._read_write_allowlist()
            if allowlist is None:
                self._decide("switch_off")
                return
        catalog = None
        sink = None
        try:
            catalog = self._make_catalog()
            catalog.open()
            observed = tuple(catalog.snapshot())
            eligible = []
            for session in observed:
                reason = baseline_block(session, allowlist)
                if reason is None:
                    eligible.append(session)
                    if session.image.casefold() in UNVERIFIED_MEETING_IMAGES:
                        self._decide("meeting_candidate_unverified")
            if not eligible:
                catalog.close()
                with self._lock:
                    if generation not in self._ended:
                        self._active = generation
                        self._subscribed_gen = generation
                        self._eligible = []
                        self._last_muted = {}
                        self._gate_open = False
                self._decide("subscribed_empty")
                return
            sink = self._make_sink(len(eligible))
            for index, session in enumerate(eligible):
                catalog.register(session.key, sink.slot_pointer(index))
        except Exception:
            self._logger.exception("playback unmute subscribe failed")
            self._release_subscription(sink, catalog)
            self._decide("register_failed")
            return
        with self._lock:
            if generation in self._ended or self._shutdown or not self._switch_enabled():
                self._release_subscription(sink, catalog)
                self._decide("cancelled" if generation in self._ended else "switch_off")
                return
            self._catalog = catalog
            self._sink = sink
            self._eligible = list(eligible)
            self._restored = set()
            self._last_muted = {session.key: False for session in eligible}
            self._active = generation
            self._subscribed_gen = generation
            self._gate_open = False
        self._decide("subscribed")

    def _on_open_gate(self, generation: int) -> None:
        with self._lock:
            if (
                generation in self._ended
                or self._active != generation
                or self._subscribed_gen != generation
                or self._shutdown
            ):
                self._decide("stale_generation")
                return
        if self._read_write_allowlist() is None:
            self._decide("switch_off_at_write")
            self._teardown("switch_off")
            return
        sink = self._sink
        if sink is not None:
            for index in range(len(self._eligible)):
                sink.set_generation(index, generation)
        self._gate_open = True
        self._decide("gate_open")
        for index, session in enumerate(list(self._eligible)):
            self._maybe_restore(index, session)
        self._drain_mutes()

    def _finish(self, generation: int, reason: str) -> None:
        with self._lock:
            self._ended.add(generation)
            if len(self._ended) > 64:
                self._ended = {item for item in self._ended if item >= generation - 8}
            active = self._active
        if active == generation:
            self._teardown(reason)
        else:
            self._decide(reason)

    def _drain_mutes(self) -> None:
        if self._shutdown or (self._active and self._active in self._ended):
            return
        sink = self._sink
        if sink is None or not self._gate_open:
            return
        for index, session in enumerate(list(self._eligible)):
            if sink.take_dead(index):
                self._eligible[index] = replace(session, disconnected=True)
                session = self._eligible[index]
                self._rechecks.pop(session.key, None)
                self._decide("disconnected")
            if sink.take_pending(index):
                self._maybe_restore(index, session)
            due = self._rechecks.get(session.key)
            if due is not None and monotonic() >= due:
                del self._rechecks[session.key]
                self._maybe_restore(index, session, recheck=True)

    def _maybe_restore(self, index: int, session: ObservedSession, *, recheck: bool = False) -> None:
        if self._shutdown or (self._active and self._active in self._ended):
            return
        if not self._gate_open:
            self._decide("before_hotkey")
            return
        if session.key in self._restored and not recheck:
            self._decide("already_restored")
            return
        if session.disconnected:
            self._decide("disconnected")
            return
        catalog = self._catalog
        current = catalog.read(session.key) if catalog is not None else None
        if current is None:
            self._decide("identity_changed")
            return
        # A recheck is scheduled only after unmute readback confirmed sound
        # was enabled. The native callback only queues mute notifications.
        previous = False if recheck else self._last_muted.get(session.key, False)
        kind = mute_transition(previous, bool(current.muted))
        if kind != "edge":
            self._last_muted[session.key] = bool(current.muted)
            self._decide("recheck_clear" if recheck else kind)
            return
        allowlist = self._read_write_allowlist()
        reason = restore_block(
            session,
            current,
            switch_on=allowlist is not None,
            allowlist=allowlist or (),
        )
        if reason:
            # This read is a real observation. Leaving the previous mute bit
            # unchanged would turn a later volume recovery into a new edge.
            self._last_muted[session.key] = bool(current.muted)
            self._decide(reason)
            return
        # The settings read can overlap physical release. Recheck the gate
        # before writing, including on the one-shot follow-up.
        if not self._gate_open or self._shutdown or self._active in self._ended:
            return
        # Claim the attempt before SetMute. A failed first write earns no
        # follow-up, and the due recheck was consumed before entering here.
        self._last_muted[session.key] = True
        self._restored.add(session.key)
        try:
            restored = bool(catalog.unmute(session.key))
        except Exception:
            self._logger.exception("playback unmute write failed")
            self._decide("write_failed")
            return
        if restored:
            self.writes.append(session.key)
            if not recheck:
                self._rechecks[session.key] = monotonic() + _RECHECK_DELAY_SECONDS
            self._decide("recheck_restored" if recheck else "restored")
        else:
            self._decide("readback_still_muted")

    def _read_write_allowlist(self) -> Optional[frozenset[str]]:
        try:
            if self._allowlist_at_write_fn is not None:
                return self._allowlist_at_write_fn()
            return self._allowlist if self._switch_at_write_fn() else None
        except Exception:
            self._decide("switch_unreadable")
            return None

    def _release_subscription(self, sink, catalog) -> None:
        """Clear generation, unregister, then drop the callback block once.

        Register's AddRef is released by Unregister, which catalog.close owns.
        destroy then drops only the creator reference. If a system reference or
        an in-flight callback remains, destroy returns nonzero and does not
        free. It is not called again: a second call is safe only after that
        external Release, and issuing it while the callback is still inside
        the block is the use-after-free this order exists to avoid.
        """

        if sink is not None:
            for index in range(getattr(sink, "count", 0)):
                try:
                    sink.clear_generation(index)
                except Exception:
                    self._logger.exception("playback unmute generation clear failed")
        if catalog is not None:
            try:
                closed = catalog.close()
            except Exception:
                closed = False
                self._logger.exception("playback unmute unregister failed")
            if closed is False:
                # The callback block can remain until process exit. This path
                # does not poll for the system Release and does not destroy again.
                self._decide("unregister_failed")
        if sink is None:
            return
        try:
            leaked = int(sink.destroy())
        except Exception:
            self._logger.exception("playback unmute sink destroy failed")
            self._decide("destroy_failed")
            return
        if leaked:
            self._decide("callback_leak")
            self._logger.info(
                "playback unmute callback block kept; destroy was not retried"
            )

    def _teardown(self, reason: str) -> None:
        sink = self._sink
        catalog = self._catalog
        self._sink = None
        self._catalog = None
        self._eligible = []
        self._rechecks.clear()
        self._last_muted = {}
        self._gate_open = False
        self._active = 0
        self._subscribed_gen = 0
        self._release_subscription(sink, catalog)
        self._decide(reason)

    def _make_catalog(self):
        if self._catalog_factory is not None:
            return self._catalog_factory()
        return WindowsRenderCatalog()

    def _make_sink(self, count: int):
        if self._sink_factory is not None:
            return self._sink_factory(count)
        return NativeSink(count, self._wake.handle)

    def _note_capability_gap(self) -> None:
        """Log a real component failure visibly. A verified file on a
        non-Windows host is not a corrupt install."""

        try:
            from .playback_unmute_component import describe_capability
            report = describe_capability()
        except Exception:
            self._logger.warning("playback unmute capability could not be read")
            return
        if report.ok:
            self._logger.info(
                "playback unmute component verified; this host did not load it (%s)",
                sys.platform,
            )
            return
        self._logger.warning(
            "playback unmute capability %s: %s",
            report.reason,
            report.detail,
        )

    def _decide(self, reason: str) -> None:
        self.decisions.append(reason)
        if len(self.decisions) > 64:
            del self.decisions[:-64]
        self._logger.info("playback unmute %s", reason)


class WindowsRenderCatalog:
    """Adapt ``RenderSubscription`` to the guard's catalog interface."""

    def __init__(self) -> None:
        from . import voice_playback_session_windows as audio

        self._audio = audio
        self._subscription = audio.RenderSubscription()
        self._images: dict[str, str] = {}

    def open(self) -> None:
        self._subscription.open()
        for reading in self._subscription.readings:
            self._images[reading.key] = self._audio.process_image_name(reading.pid)

    def snapshot(self) -> tuple[ObservedSession, ...]:
        return tuple(self._observe(reading) for reading in self._subscription.readings)

    def register(self, key: str, events) -> None:
        self._subscription.register(key, events)

    def read(self, key: str) -> Optional[ObservedSession]:
        reading = self._subscription.read(key)
        if reading is None:
            return None
        return self._observe(reading)

    def unmute(self, key: str) -> bool:
        return self._subscription.unmute(key, PLAYBACK_UNMUTE_CONTEXT)

    def close(self) -> bool:
        return self._subscription.close()

    def _observe(self, reading) -> ObservedSession:
        # A failed lookup must not reuse the name cached at press time.
        # PID reuse would otherwise pass the identity check.
        image = self._audio.process_image_name(reading.pid)
        return ObservedSession(
            key=reading.key,
            pid=reading.pid,
            image=image,
            state=reading.state,
            muted=reading.muted,
            volume=reading.volume,
            system_sounds=reading.system_sounds,
            flow=reading.flow,
        )


class NativeSink:
    def __init__(self, count: int, event_handle) -> None:
        import ctypes
        library = _load_sink_library()
        if library is None:
            raise OSError("playback unmute sink library is unavailable")
        self._ctypes = ctypes
        self._context = ctypes.create_string_buffer(
            uuid.UUID(PLAYBACK_UNMUTE_CONTEXT).bytes_le, 16
        )
        self._library = library
        self.count = count
        self._table = library.playback_unmute_table_create(
            count,
            event_handle,
            ctypes.cast(self._context, ctypes.c_void_p),
        )
        if not self._table:
            raise OSError("playback unmute sink table was not created")

    def slot_pointer(self, index: int):
        return self._library.playback_unmute_table_slot(self._table, index)

    def set_generation(self, index: int, generation: int) -> None:
        self._library.playback_unmute_table_set_generation(self._table, index, generation)

    def clear_generation(self, index: int) -> None:
        self._library.playback_unmute_table_clear_generation(self._table, index)

    def note_mute(self, index: int, muted: bool, context: Optional[str]) -> bool:
        raw = None
        if context is not None:
            raw = self._ctypes.cast(
                self._ctypes.create_string_buffer(uuid.UUID(context).bytes_le, 16),
                self._ctypes.c_void_p,
            )
        return bool(self._library.playback_unmute_note_mute(
            self._table, index, int(bool(muted)), raw
        ))

    def take_pending(self, index: int) -> bool:
        return bool(self._library.playback_unmute_table_take_pending(self._table, index))

    def take_dead(self, index: int) -> bool:
        return bool(self._library.playback_unmute_table_take_dead(self._table, index))

    def destroy(self) -> int:
        result = int(self._library.playback_unmute_table_destroy(self._table))
        self._table = None
        return result


_SINK_LIBRARY_NAMES = ("playback_unmute_sink.dll", "playback_unmute_sink.pyd")


def sink_library_candidates(package: Path, meipass: str = "") -> tuple[Path, ...]:
    """Directories that may hold the callback DLL.

    Source checkout layout is ``<rc003>/src/motedeck``. ``prepare-cython-core.py``
    writes the DLL under ``<rc003>/build/cython-stage/src/motedeck``. A frozen
    build looks in ``_MEIPASS/motedeck`` because the spec copies it there when
    the stage is the PyInstaller source root. ``src/build`` is not a search
    directory.
    """

    directories = []
    if meipass:
        directories.append(Path(meipass) / "motedeck")
    directories.append(package)
    if package.name == "motedeck" and package.parent.name == "src":
        product = package.parent.parent
        directories.append(product / "build" / "cython-stage" / "src" / "motedeck")
        directories.append(product / "build")
    return tuple(directories)


def sink_library_path() -> Optional[Path]:
    package = Path(__file__).resolve().parent
    for directory in sink_library_candidates(package, getattr(sys, "_MEIPASS", "")):
        for name in _SINK_LIBRARY_NAMES:
            path = directory / name
            if path.is_file():
                return path
    return None


def _load_sink_library():
    import ctypes

    from .playback_unmute_component import describe_capability, open_library
    report = describe_capability()
    if not report.loadable or report.dll_path is None:
        return None
    library = open_library(report.dll_path)
    library.playback_unmute_table_create.argtypes = (
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
    )
    library.playback_unmute_table_create.restype = ctypes.c_void_p
    library.playback_unmute_table_slot.argtypes = (ctypes.c_void_p, ctypes.c_int)
    library.playback_unmute_table_slot.restype = ctypes.c_void_p
    library.playback_unmute_table_set_generation.argtypes = (
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int64,
    )
    library.playback_unmute_table_set_generation.restype = None
    library.playback_unmute_table_clear_generation.argtypes = (ctypes.c_void_p, ctypes.c_int)
    library.playback_unmute_table_clear_generation.restype = None
    library.playback_unmute_note_mute.argtypes = (
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
    )
    library.playback_unmute_note_mute.restype = ctypes.c_int
    library.playback_unmute_table_take_pending.argtypes = (ctypes.c_void_p, ctypes.c_int)
    library.playback_unmute_table_take_pending.restype = ctypes.c_int
    library.playback_unmute_table_take_dead.argtypes = (ctypes.c_void_p, ctypes.c_int)
    library.playback_unmute_table_take_dead.restype = ctypes.c_int
    library.playback_unmute_table_destroy.argtypes = (ctypes.c_void_p,)
    library.playback_unmute_table_destroy.restype = ctypes.c_int
    return library


def _windows_backend_available() -> bool:
    from .playback_unmute_component import describe_capability
    return describe_capability().loadable


# Re-export replace for callers that mutate observations in tests.
_replace = replace
