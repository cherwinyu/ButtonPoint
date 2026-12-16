"""RC003 source adapter for the isolated, shared realtime dictation core.

The existing ATVV transport still decodes and orders notifications. A physical
release requests MIC_CLOSE; its matching AudioStopped is the source boundary
after the transport has delivered earlier decoded PCM. Missing that boundary is
an explicit cancellation, never a successful truncated utterance.
"""
from __future__ import annotations

import array
import queue
import sys
import threading
import time

from .mobile_controller.windows.voice import PCM_MAX_CHUNK, VoiceError

SOURCE_STOP_TIMEOUT = .5


def candidate_profile(owner, slot=None):
    """Memory-only QA admission; native profile/route checks remain in the core."""
    from . import config, remote_selection
    from .realtime_dictation import realtime_qa_enabled

    if not realtime_qa_enabled():
        return False
    if getattr(owner, "_remote_profile", None) != remote_selection.RC003_PROFILE:
        return False
    if slot is None:
        slot = owner._active_rc003_voice_slot()
    data = owner._config
    entry = config.voice_key_config(data, slot) if slot is not None else {}
    identified = bool(entry) and (
        entry.get("provider") == config.VOICE_PROVIDER_WETYPE
        or entry.get("name") == config.WETYPE_VOICE_KEY_NAME
        or (slot == 1 and data.get("voice_hotkey_source") == config.VOICE_HOTKEY_SOURCE_AUTO)
    )
    return bool(identified and not entry.get("plugin") and not entry.get("tsf_switch")
                and entry.get("source") == config.VOICE_INPUT_SOURCE_REMOTE)


class RC003RealtimeAdapter:
    """Translate real PTT/ATVV source edges into one shared-core job.

    Public source calls run under the application's existing voice lock, passed
    as ``lock``. The watcher takes it before the adapter lock too. The existing
    voice lock is non-reentrant, so source calls must not acquire it again.
    The core owns native keys, routing, playback, exclusivity and cleanup; this
    adapter owns only the remote producer and its bounded source-end deadline.
    """

    def __init__(self, core, *, admitted, mic_open, mic_close, status,
                 source_drops=lambda: None, source_drop_baseline=None,
                 lock=None, clock=time.monotonic, thread_factory=threading.Thread):
        self.core = core
        self.admitted = admitted
        self.mic_open, self.mic_close, self.status = mic_open, mic_close, status
        self.source_drops = source_drops
        self.source_drop_baseline = source_drop_baseline
        self.owner_lock = lock
        self.lock = threading.RLock()
        self.clock, self.thread_factory = clock, thread_factory
        self.job = None
        self.press_owner = None
        self.ble_generation = None
        self.source_started = self.source_stopped = False
        self.released = self.ended = self.cancelled = False
        self.source_samples = 0
        self.stop_deadline = None
        self.request_mic_open = False
        self._terminal_reported = False
        self._wake = threading.Event()

    @property
    def closed(self):
        return self.job is None or self.job.closed.is_set()

    def begin(self, *, press_owner, ble_generation, request_mic_open=True,
              preroll=(), already_started=False, profile="current"):
        with self.lock:
            if self.job is not None:
                raise VoiceError("voice_busy")
            self.press_owner, self.ble_generation = press_owner, ble_generation
            self.request_mic_open = bool(request_mic_open)
            self.source_started = bool(already_started)
            if self.source_drop_baseline is None:
                self.source_drop_baseline = self.source_drops()
            self.job = self.core.begin("rc003", profile, self.admitted, allow_preroll=True)
            try:
                for frame in preroll:
                    self.write(frame)
                worker = self.thread_factory(target=self._watch, name="ButtonPoint-rc003-realtime", daemon=True)
                worker.start()
            except Exception:
                self.cancel("voice_source_start_failed")
                raise
            self.status("preparing", None)

    def write(self, samples):
        with self.lock:
            if self.closed or self.ended or self.cancelled:
                return False
            if not self._source_intact():
                return False
            frame = array.array("h", samples)
            if sys.byteorder != "little":
                frame.byteswap()
            pcm = frame.tobytes()
            if not pcm:
                return True
            try:
                for offset in range(0, len(pcm), PCM_MAX_CHUNK):
                    chunk = pcm[offset:offset + PCM_MAX_CHUNK]
                    self.job.write(chunk)
                    self.source_samples += len(chunk) // 2
            except Exception as exc:
                self.cancel(getattr(exc, "code", "voice_source_write_failed"))
                return False
            return True

    def device_started(self):
        with self.lock:
            if self.closed:
                return
            self.source_started, self.source_stopped = True, False
            if self.released or self.cancelled:
                self._close_mic()

    def device_stopped(self, *, physical_down):
        with self.lock:
            self.source_started, self.source_stopped = False, True
            if self.closed or self.ended:
                return
            # A device stream can restart while one real physical hold remains.
            if physical_down and not self.released:
                return
            self.released = True
            self._finish_source()

    def release(self):
        with self.lock:
            if self.closed or self.ended or self.released:
                return
            self.released = True
            self._close_mic()
            if self.cancelled:
                return
            if self.source_stopped or (not self.source_started and not self.source_samples):
                self._finish_source()
            else:
                self.stop_deadline = self.clock() + SOURCE_STOP_TIMEOUT
                self.status("source_finishing", None)
                self._wake.set()

    def _finish_source(self):
        if self.ended:
            return
        if not self._source_intact():
            return
        self.ended, self.stop_deadline = True, None
        self.job.end(cancel=False)
        self.status("draining", None)

    def _source_intact(self):
        count = self.source_drops()
        if self.source_drop_baseline is not None and count != self.source_drop_baseline:
            self.cancel("voice_source_gap")
            return False
        return True

    def _close_mic(self):
        try:
            self.mic_close()
        except Exception:
            if not self.cancelled:
                self.cancelled, self.ended, self.stop_deadline = True, True, None
                self.job.end(cancel=True)
                self.status("voice_error", "voice_source_close_failed")

    def cancel(self, reason="voice_cancelled"):
        with self.lock:
            if self.job is None:
                return
            first = not self.cancelled
            self.cancelled, self.ended, self.released = True, True, True
            self.stop_deadline = None
            # END is only input-end. An emergency cancel still reaches a job
            # that is already draining or waiting for native cleanup.
            self.job.end(cancel=True)
            self.job.retry.set()
            self._close_mic()
            if first:
                self.status("voice_error", reason)
            self._wake.set()

    def poll(self):
        """Process bounded core events and the source deadline; no native wait."""
        with self.lock:
            if self.job is None:
                return
            core_cancelled = getattr(self.job, "cancelled", None)
            if core_cancelled is not None and core_cancelled.is_set() and not self.cancelled:
                self.cancel("voice_cancelled")
            if not self.closed and not self.cancelled and not self.admitted():
                self.cancel("voice_source_revoked")
            if not self.ended:
                self._source_intact()
            if self.stop_deadline is not None and self.clock() >= self.stop_deadline:
                self.cancel("voice_source_end_unconfirmed")
            for _ in range(32):
                try:
                    kind, payload = self.job.events.get_nowait()
                except queue.Empty:
                    break
                if kind == "voice_ready":
                    if not self.released and not self.cancelled and self.request_mic_open and not self.source_started:
                        try:
                            self.mic_open()
                        except Exception:
                            self.cancel("voice_source_open_failed")
                    if not self.cancelled:
                        self.status(kind, payload)
                elif kind == "voice_error":
                    self.cancel(str(payload or "voice_route_unavailable"))
                elif kind == "voice_done":
                    # The core can finish cancellation before this observer
                    # runs. CLOSED must not turn that terminal fact into done.
                    if core_cancelled is not None and core_cancelled.is_set() and not self.cancelled:
                        self.cancel("voice_cancelled")
                    if not self.cancelled:
                        self.status(kind, payload)
            if self.closed and not self._terminal_reported:
                self._terminal_reported = True
                self._close_mic()
                self.status("closed", getattr(self.job, "audio_summary", None))

    def _watch(self):
        while True:
            if self.owner_lock is None:
                self.poll()
            else:
                with self.owner_lock:
                    self.poll()
            if self.closed:
                return
            self._wake.wait(.05)
            self._wake.clear()
