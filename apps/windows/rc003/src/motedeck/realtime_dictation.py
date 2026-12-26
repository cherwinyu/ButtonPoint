"""Shared, isolated live PCM lifecycle for the phone and physical remote.

The source owns its cutoff and proves its own END summary before calling end.
This core owns the bounded output queue, WeType hold, drain and native cleanup.
``voice_done`` proves local audio cleanup only. It does not prove that an input
method cannot submit a late result after the Windows input focus changes.
"""
from __future__ import annotations

import array
from collections import deque
import hashlib
import os
import queue
import threading
import time

from .audio_playback_worker import PlaybackWriteWorker
from .audio_pcm_output_buffer import PlaybackGapError
from .mobile_controller.windows.voice import (
    PCM_MAX_BYTES, PCM_MAX_CHUNK, PCM_MAX_SECONDS, PCM_SAMPLE_RATE, VoiceError,
)


MAX_PENDING_BYTES = PCM_SAMPLE_RATE  # PCM16 mono: 500 ms, including native output.


def realtime_qa_enabled() -> bool:
    """One explicit process-local opt-in shared by both real source adapters."""
    return os.environ.get("CLICKPILOT_REALTIME_DICTATION_QA") == "1"


class RealtimeDictationCore:
    """One source at a time; all calls from source/input threads are bounded.

    Separate bridge/receiver processes additionally share WeTypeSession's
    VoiceLease. A failed or incomplete native close retains that lease and the
    active job; a second source must not steal it while cleanup is pending.
    """

    def __init__(self, root, *, session_factory=None):
        if session_factory is None:
            from .mobile_controller.windows.ime_session import WeTypeSession
            session_factory = WeTypeSession
        self.root = root
        self.session_factory = session_factory
        self._job = None
        self._lock = threading.Lock()

    def begin(self, source, profile, admitted, *, allow_preroll=False, phone_v2=False):
        if not isinstance(source, str) or not source or not callable(admitted):
            raise VoiceError("invalid_voice_context")
        with self._lock:
            if self._job is not None and not self._job.closed.is_set():
                raise VoiceError("voice_cleanup_unconfirmed" if self._job.cleanup_pending
                                 else "voice_busy")
            job = RealtimeDictationJob(self, source, profile, admitted,
                                       allow_preroll=allow_preroll, phone_v2=phone_v2)
            self._job = job
            try:
                job.thread.start()
            except Exception:
                self._job = None
                raise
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


class RealtimeDictationJob:
    """FIFO output worker with a distinct normal END and destructive cancel."""

    def __init__(self, core, source, profile, admitted, *, allow_preroll, phone_v2=False):
        self.core, self.source, self.profile = core, source, profile
        self.admitted, self.allow_preroll = admitted, allow_preroll
        self.events = queue.SimpleQueue()
        self.release, self.cancelled = threading.Event(), threading.Event()
        self.retry, self.closed = threading.Event(), threading.Event()
        self.lock = threading.Lock()
        self.streaming = True
        self.capture_started = False
        self.state = "PREPARING"
        self.recording = self.cleanup_pending = False
        self.session = self.writer = None
        self._phone_v2 = phone_v2
        self._verified_phone_end_ns = None
        self.generation = object()
        self.pending_times = deque()
        self._preroll = deque()
        self._received_hash = hashlib.sha256()
        self.received_bytes = self.written_bytes = 0
        self.queued_bytes = self.in_flight_bytes = 0
        self.maximum_queue_age = 0.0
        self.stream_error = None
        self.drained = False
        self.buffered_bytes = lambda: 0
        self.thread = threading.Thread(target=self._run,
                                       name="ButtonPoint-realtime-dictation", daemon=True)

    @property
    def audio_summary(self):
        with self.lock:
            return {
                # Phone ownership includes transport identity; never expose it
                # in reports or wire replies. This is only a safe source kind.
                "source_kind": "rc003" if self.source == "rc003" else "phone",
                "received_samples": self.received_bytes // 2,
                "received_pcm_sha256": self._received_hash.hexdigest(),
                "written_samples": self.written_bytes // 2,
                "drained": self.drained,
                "state": self.state,
                "cancelled": self.cancelled.is_set(),
            }

    def allowed(self):
        if self.cancelled.is_set():
            return False
        if not self.admitted():
            # Revocation is terminal even if a later authorization check would
            # succeed again. A connection or source generation cannot revive.
            self.cancelled.set()
            self.release.set()
            return False
        return True

    def _fail_locked(self, code):
        if self.stream_error is None:
            self.stream_error = code
        self.cancelled.set()
        self.release.set()
        self.state = "CANCELLING"

    def _request_abort(self):
        request = getattr(self.session, "request_abort", None)
        if request is not None:
            try:
                request()
            except Exception:
                # close() remains the authoritative owner and retries any debt.
                pass

    def write(self, pcm):
        """Admit immutable PCM without waiting for a native audio write.

        The phone waits for voice_ready. The remote may opt into a bounded
        pre-ready spool because ATVV starts independently of route preparation.
        Neither source gets an unbounded utterance buffer on this path.
        """
        failure = None
        with self.lock:
            if self.release.is_set() or self.cancelled.is_set() or self.closed.is_set():
                raise VoiceError("voice_not_current")
            if not self.recording and not (self.allow_preroll and self.state == "PREPARING"):
                raise VoiceError("voice_not_current")
            if type(pcm) is not bytes or not 0 < len(pcm) <= PCM_MAX_CHUNK or len(pcm) % 2:
                failure = "invalid_pcm16"
            elif self.received_bytes + len(pcm) > PCM_MAX_BYTES:
                failure = "voice_limit"
            elif (self.queued_bytes + self.in_flight_bytes + self.buffered_bytes()
                  + len(pcm) > MAX_PENDING_BYTES):
                failure = "voice_playback_backlog"
            else:
                now = time.monotonic()
                if self.writer is None:
                    self._preroll.append((pcm, now))
                elif not self.writer.submit(memoryview(pcm).cast("h"),
                                            generation=self.generation, block_timeout=0.):
                    failure = "voice_playback_backlog"
                else:
                    self.pending_times.append(now)
                if failure is None:
                    self.queued_bytes += len(pcm)
                    self.received_bytes += len(pcm)
                    self._received_hash.update(pcm)
            if failure is not None:
                self._fail_locked(failure)
        if failure is not None:
            self._request_abort()
            raise VoiceError(failure)

    def confirm_phone_end(self):
        """Called by the v2 receiver only after this job's source ledger verifies."""
        self._verified_phone_end_ns = time.perf_counter_ns()

    def end(self, *, cancel):
        if type(cancel) is not bool:
            raise VoiceError("invalid_voice_context")
        with self.lock:
            if self.closed.is_set():
                return
            if cancel:
                self.cancelled.set()
                self.state = "CANCELLING"
            self.release.set()
        if cancel:
            # This remains valid during prepare, writer flush and native drain.
            self._request_abort()

    def _start_writer(self, session):
        def write(samples):
            pcm = array.array("h", samples).tobytes()
            with self.lock:
                if self.cancelled.is_set():
                    raise VoiceError("voice_cancelled")
                self.maximum_queue_age = max(
                    self.maximum_queue_age, time.monotonic() - self.pending_times.popleft())
                self.queued_bytes -= len(pcm)
                self.in_flight_bytes = len(pcm)
            session.write_frame(pcm)
            with self.lock:
                self.written_bytes += len(pcm)
                self.in_flight_bytes = 0

        def failed(error):
            with self.lock:
                if not self.cancelled.is_set():
                    self._fail_locked(getattr(error, "code", "voice_route_unavailable"))
            self._request_abort()

        # Admission callbacks may take the source controller's lock. Never
        # call one while holding the queue lock used by its PCM callback.
        if not self.allowed():
            raise VoiceError("voice_cancelled")
        with self.lock:
            if self.cancelled.is_set():
                raise VoiceError("voice_cancelled")
            self.buffered_bytes = getattr(session, "buffered_bytes", lambda: 0)
            self.writer = PlaybackWriteWorker(write, failed,
                                              thread_name="ButtonPoint-realtime-playback")
            self.writer.set_output_generation(self.generation)
            self.writer.start()
            while self._preroll:
                pcm, received_at = self._preroll.popleft()
                if not self.writer.submit(memoryview(pcm).cast("h"),
                                          generation=self.generation, block_timeout=0.):
                    self._fail_locked("voice_playback_backlog")
                    raise VoiceError("voice_playback_backlog")
                self.pending_times.append(received_at)
            self.recording = not self.release.is_set()
            self.state = "STREAMING"

    def _stream(self, session):
        deadline = time.monotonic() + PCM_MAX_SECONDS + 1
        while not self.release.wait(.04):
            if not self.allowed():
                raise VoiceError("voice_cancelled")
            if time.monotonic() >= deadline:
                raise VoiceError("voice_limit")
            session.check()
        if not self.allowed():
            return
        with self.lock:
            self.recording = False
            self.state = "DRAINING"
        result = self.writer.flush(timeout=.55, cancelled=self.cancelled)
        if not self.allowed():
            return
        if not result.ok:
            raise VoiceError(getattr(result.error, "code", "voice_playback_backlog"))
        if self.written_bytes != self.received_bytes:
            raise VoiceError("voice_playback_gap")
        session.drain()
        if not self.allowed():
            return
        with self.lock:
            if self.cancelled.is_set():
                return
            self.drained = True
            # This is local teardown, not a provider-result terminal witness.
            self.state = "PROVIDER_FINISHING"

    def _run(self):
        session = None
        error = None
        try:
            self.session = session = self.core.session_factory(
                self.core.root, self.profile, self.allowed)
            if self._phone_v2 and hasattr(session, "verified_phone_end_ns"):
                session.verified_phone_end_ns = lambda: self._verified_phone_end_ns
            session.prepare()
            if not self.allowed():
                raise VoiceError("voice_cancelled")
            # start_stream may press the provider key before raising. Only
            # failures strictly before this boundary can retire without IME proof.
            self.capture_started = True
            session.start_stream()
            if not self.allowed():
                raise VoiceError("voice_cancelled")
            self._start_writer(session)
            self.events.put(("voice_ready", None))
            self._stream(session)
        except Exception as exc:
            error = exc.code if isinstance(exc, (VoiceError, PlaybackGapError)) else "voice_route_unavailable"
            if error == "voice_cancelled":
                self.cancelled.set()
                self.release.set()
        finally:
            with self.lock:
                self.recording = False
                self._preroll.clear()
            if self.cancelled.is_set() or error is not None:
                self._request_abort()
            if self.writer is not None:
                self.writer.set_output_generation(object())
            cleanup_reported = False
            retry_deadline = time.monotonic() + .4
            if session is not None:
                while True:
                    try:
                        if self.writer is not None and not self.writer.stop(timeout=.04):
                            raise VoiceError("voice_cleanup_unconfirmed")
                        session.close()
                        break
                    except Exception:
                        with self.lock:
                            self.cleanup_pending = True
                            self.state = "CLEANUP_BLOCKED"
                        quick_retry = time.monotonic() < retry_deadline
                        if not quick_retry and not cleanup_reported:
                            cleanup_reported = True
                            self.events.put(("voice_error", "voice_cleanup_unconfirmed"))
                        self.retry.wait(.025 if quick_retry else 1.)
                        self.retry.clear()
            with self.lock:
                self.pending_times.clear()
                self.queued_bytes = self.in_flight_bytes = 0
                self.cleanup_pending = False
                self.state = "CLOSED"
            if not cleanup_reported:
                if self.stream_error:
                    self.events.put(("voice_error", self.stream_error))
                elif self.cancelled.is_set() or error == "voice_cancelled":
                    self.events.put(("voice_done", None))
                elif error:
                    self.events.put(("voice_error", error))
                else:
                    self.events.put(("voice_done", None))
            self.closed.set()
