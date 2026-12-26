"""Bounded phone PCM admission and asynchronous foreground dictation."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import threading
import time
from typing import Protocol

PCM_SAMPLE_RATE = 16_000
PCM_MAX_CHUNK = 1920
PCM_MAX_SECONDS = 60
PCM_MAX_BYTES = PCM_SAMPLE_RATE * 2 * PCM_MAX_SECONDS


class VoiceError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class HostVoiceSession(Protocol):
    def write(self, pcm: bytes) -> None: ...
    def finish(self, *, cancel: bool) -> None: ...


@dataclass
class _Capture:
    source: str
    session: HostVoiceSession
    deadline: float
    bytes_received: int = 0
    cleanup_pending: bool = False


class VoiceBackend:
    """One live source with bounded PCM16LE mono at 16000Hz.

    Successful factory call transfers session ownership. The host factory must
    be transactional on failure, own arbitration with other capture devices,
    avoid persistent PCM, and keep cancellation retryable if cleanup fails.
    Calls are synchronous and the integration must not block its event loop
    with a host session whose methods may wait.
    """

    def __init__(self, open_session: Callable[[str, str | None], HostVoiceSession] | None = None,
                 *, clock: Callable[[], float] = time.monotonic):
        self._factory = open_session
        self._clock = clock
        self._lock = threading.RLock()
        self._capture: _Capture | None = None

    @property
    def available(self):
        return self._factory is not None

    @property
    def cleanup_pending(self):
        with self._lock:
            return bool(self._capture is not None and self._capture.cleanup_pending)

    def start(self, source: str, profile: str | None):
        if type(source) is not str or not source or (profile is not None and
                (type(profile) is not str or not profile)):
            raise VoiceError("invalid_voice_context")
        with self._lock:
            if self._capture is not None:
                raise VoiceError("voice_cleanup_unconfirmed" if self._capture.cleanup_pending
                                 else "voice_busy")
            if self._factory is None:
                raise VoiceError("voice_unavailable")
            try:
                session = self._factory(source, profile)
                if not (callable(getattr(session, "write", None)) and
                        callable(getattr(session, "finish", None))):
                    raise TypeError("invalid host voice session")
            except VoiceError:
                raise
            except Exception:
                raise VoiceError("voice_start_failed") from None
            self._capture = _Capture(source, session, self._clock() + PCM_MAX_SECONDS)

    def _finish(self, capture: _Capture, cancel: bool):
        try:
            capture.session.finish(cancel=cancel)
        except Exception:
            capture.cleanup_pending = True
            raise VoiceError("voice_cleanup_unconfirmed") from None
        self._capture = None

    def write(self, source: str, pcm: bytes):
        with self._lock:
            capture = self._capture
            if capture is None or capture.source != source:
                raise VoiceError("voice_not_owned")
            if capture.cleanup_pending:
                raise VoiceError("voice_cleanup_unconfirmed")
            if type(pcm) is not bytes or not 0 < len(pcm) <= PCM_MAX_CHUNK or len(pcm) % 2:
                self._finish(capture, True)
                raise VoiceError("invalid_pcm16")
            if self._clock() >= capture.deadline or capture.bytes_received + len(pcm) > PCM_MAX_BYTES:
                self._finish(capture, True)
                raise VoiceError("voice_limit")
            try:
                capture.session.write(pcm)
            except Exception:
                self._finish(capture, True)
                raise VoiceError("voice_write_failed") from None
            capture.bytes_received += len(pcm)

    def end(self, source: str, *, cancel: bool):
        if type(cancel) is not bool:
            raise VoiceError("invalid_voice_context")
        with self._lock:
            capture = self._capture
            if capture is None:
                return
            if capture.source != source:
                raise VoiceError("voice_not_owned")
            expired = self._clock() >= capture.deadline
            self._finish(capture, cancel or capture.cleanup_pending or expired)
            if expired and not cancel:
                raise VoiceError("voice_limit")

# A normal endpoint may block on COM, PortAudio or the IME. One worker owns
# each attempt and all cleanup while the RFCOMM reader continues serving pings,
# cancellation, admission changes and ordinary remote-control actions.
class PhoneDictation:
    def __init__(self, root, *, session_factory=None):
        if session_factory is None:
            from .ime_session import WeTypeSession
            session_factory = WeTypeSession
        self.root, self.session_factory = root, session_factory
        self._available = False
        self._refresh_at = float("inf")
        self._job = None
        self._lock = threading.Lock()
        self._realtime = None

    @property
    def available(self):
        with self._lock:
            if time.monotonic() >= self._refresh_at:
                # HostStatus is read by the Qt GUI. Device enumeration belongs
                # on a worker, never under a GUI or RFCOMM lock.
                self._refresh_at = float("inf")
                threading.Thread(target=self.refresh, name="ButtonPoint-phone-routes", daemon=True).start()
            return self._available

    def refresh(self):
        import sys
        from .ime_session import phone_endpoint, selected_profile
        from motedeck import ime_capture_switch as routing
        try:
            if sys.platform != "win32":
                raise VoiceError("voice_route_unavailable")
            data, _, _ = selected_profile(self.root)
            phone_endpoint(data)
            snapshot = routing.snapshot_ime_capture()
            rows = snapshot.processes
            available = bool(rows and (data.get("ime_capture_switch") is True
                             or any(routing._all_roles_are([row], snapshot.cable_endpoint) for row in rows)))
        except Exception:
            available = False
        with self._lock:
            self._available = available
            self._refresh_at = time.monotonic() + 15
        return available

    def begin(self, source, profile, admitted, *, streaming=False):
        with self._lock:
            if self._job and not self._job.closed.is_set():
                raise VoiceError("voice_cleanup_unconfirmed" if self._job.cleanup_pending else "voice_busy")
            if streaming:
                from motedeck.realtime_dictation import RealtimeDictationCore
                if self._realtime is None:
                    self._realtime = RealtimeDictationCore(
                        self.root, session_factory=self.session_factory)
                job = self._realtime.begin(source, profile, admitted, phone_v2=True)
            else:
                job = _DictationJob(self, source, profile, admitted)
                job.thread.start()
            self._job = job
            return job

    def cancel_active(self):
        with self._lock:
            job = self._job
            if job is None or job.closed.is_set():
                return None
            job.end(cancel=True)
            job.retry.set()
            return job

    def cleanup(self):
        job = self.cancel_active()
        return job is None or job.closed.wait(.35)


class _DictationJob:
    def __init__(self, backend, source, profile, admitted):
        import queue
        self.backend, self.source, self.profile = backend, source, profile
        self.admitted = admitted
        self.events = queue.SimpleQueue()
        self.release, self.cancelled = threading.Event(), threading.Event()
        self.retry, self.closed = threading.Event(), threading.Event()
        self.lock = threading.Lock()
        self.buffer = bytearray()
        self.recording = self.cleanup_pending = False
        self.capture_started = False
        self.thread = threading.Thread(target=self._run, name="ButtonPoint-phone-dictation", daemon=True)

    def allowed(self):
        return not self.cancelled.is_set() and self.admitted()

    def write(self, pcm):
        with self.lock:
            if not self.recording or self.release.is_set():
                raise VoiceError("voice_not_current")
            if type(pcm) is not bytes or not 0 < len(pcm) <= PCM_MAX_CHUNK or len(pcm) % 2:
                raise VoiceError("invalid_pcm16")
            if len(self.buffer) + len(pcm) > PCM_MAX_BYTES:
                raise VoiceError("voice_limit")
            self.buffer.extend(pcm)

    def end(self, *, cancel):
        if cancel:
            self.cancelled.set()
        self.release.set()

    def _run(self):
        session = None
        error = None
        try:
            session = self.backend.session_factory(self.backend.root, self.profile, self.allowed)
            session.prepare()
            if not self.allowed() or self.release.is_set():
                raise VoiceError("voice_cancelled")
            with self.lock:
                self.recording = True
                self.capture_started = True
            self.events.put(("voice_ready", None))
            # The reader publishes ready on its next bounded socket poll.
            # The byte cap still limits PCM to exactly sixty seconds.
            deadline = time.monotonic() + PCM_MAX_SECONDS + 1
            while not self.release.wait(.12):
                if time.monotonic() >= deadline:
                    raise VoiceError("voice_limit")
                session.check()
            with self.lock:
                self.recording = False
            if self.allowed():
                session.deliver(self.buffer)
        except Exception as exc:
            error = exc.code if isinstance(exc, VoiceError) else "voice_route_unavailable"
        finally:
            with self.lock:
                self.recording = False
                self.buffer.clear()
            if session is not None:
                while True:
                    try:
                        session.close()
                        break
                    except Exception:
                        if not self.cleanup_pending:
                            self.cleanup_pending = True
                            self.events.put(("voice_error", "voice_cleanup_unconfirmed"))
                        self.retry.wait(1.)
                        self.retry.clear()
            if not self.cleanup_pending:
                if self.cancelled.is_set() or error == "voice_cancelled":
                    self.events.put(("voice_done", None))
                elif error:
                    self.events.put(("voice_error", error))
                else:
                    self.events.put(("voice_done", None))
            # A cleanup error was already reported once. A successful retry
            # releases the local owner without emitting a second terminal.
            self.cleanup_pending = False
            self.closed.set()
