"""Single-producer playback buffer for the capacity-bounded PortAudio callback."""
from __future__ import annotations

import threading
import time


class PlaybackGapError(RuntimeError):
    code = "voice_playback_gap"


class PcmOutputBuffer:
    def __init__(self, sample_rate, channels, finished_error, abort_error, *,
                 min_start_delay_ns=0, verified_end_ns=None):
        import numpy as np
        self._sample_rate = sample_rate
        self._verified_end_ns = verified_end_ns
        self._pending_tail = None  # (frozen written position, END deadline in host perf-counter ns)
        self.tail_frames = self.tail_padding_frames = 0
        self.confirmed_tail = None
        self.capacity = sample_rate * 120 // 1000
        self.prime = sample_rate * 60 // 1000
        self.frames = np.empty((self.capacity, channels), dtype="int16")
        self.finished_error, self.abort_error = finished_error, abort_error
        self.completed = threading.Event()
        self.written = self.played = 0
        self._min_start_delay_ns = min_start_delay_ns
        self._start_after_ns = 0
        self.cancelled = self.eof = self.started = self.gap = False

    @property
    def buffered(self):
        return self.written - self.played

    def check_continuity(self, *, final=False):
        tail = self._pending_tail
        if tail is not None and not self.cancelled and not self.gap:
            position, deadline = tail
            now = time.perf_counter_ns()
            verified = self._verified_end_ns()
            if self.written != position:
                self.gap = True
            elif verified is None:
                if final or now >= deadline:
                    self.gap = True
            elif verified > deadline:
                self.gap = True
        if self.gap:
            raise PlaybackGapError("the playback callback could not maintain continuous output")

    def confirm_drained(self):
        """Seal the partial callback receipt after the sink observes native completion."""
        if self._pending_tail is not None:
            position, deadline = self._pending_tail
            self.confirmed_tail = (position, self.tail_frames, self.tail_padding_frames,
                                   deadline, self._verified_end_ns(), time.perf_counter_ns())

    def put(self, pcm):
        deadline = time.monotonic() + .2
        count = len(pcm)
        if count > self.capacity:
            raise RuntimeError("audio frame exceeds playback capacity")
        while self.buffered + count > self.capacity and not (self.cancelled or self.gap):
            if time.monotonic() >= deadline:
                raise RuntimeError("audio callback capacity timed out")
            time.sleep(.002)
        if self.cancelled and not self.gap:
            return False
        if self._pending_tail is not None:
            self.gap = True
        self.check_continuity()
        start = self.written % self.capacity
        first = min(count, self.capacity - start)
        self.frames[start:start + first] = pcm[:first]
        if first < count:
            self.frames[:count - first] = pcm[first:]
        if self.cancelled:
            return False
        if self._min_start_delay_ns and not self.written and count:
            self._start_after_ns = time.perf_counter_ns() + self._min_start_delay_ns
        # Publish only after both copies. PortAudio reads only published data.
        self.written += count
        # A partial callback may have stopped the stream while this copy was in
        # flight. Its frozen position must still match after our publication.
        self.check_continuity()
        return True

    def render(self, output, frame_count, _time, status):
        # Anchor the phone END window before NumPy or thread scheduling can
        # consume part of this callback's period.
        entered_ns = time.perf_counter_ns() if self._verified_end_ns is not None else 0
        output.fill(0)
        if self.cancelled or self.gap:
            raise self.abort_error
        published = self.written
        queued = published - self.played
        was_started = self.started
        if not self.started:
            if not self.eof and (queued < self.prime or
                                 self._start_after_ns and time.perf_counter_ns() < self._start_after_ns):
                return
            self.started = True
        if status.output_underflow:
            self.gap = True
            raise self.abort_error
        if self._pending_tail is not None:
            # The native stream was already asked to stop. Never append samples
            # after the terminal padding, even if the backend calls us again.
            raise self.finished_error
        if queued < frame_count and not self.eof:
            if not was_started or queued == 0 or self._verified_end_ns is None:
                self.gap = True
                raise self.abort_error
            # At most one callback block can end in unconfirmed padding. The
            # callback stops immediately; only a timely, validated END for this
            # exact position can later qualify the drain.
            deadline = entered_ns + frame_count * 1_000_000_000 // self._sample_rate
            self._pending_tail = (published, deadline)
            self.tail_frames, self.tail_padding_frames = queued, frame_count - queued
        count = min(queued, frame_count)
        start = self.played % self.capacity
        first = min(count, self.capacity - start)
        output[:first] = self.frames[start:start + first]
        if first < count:
            output[first:count] = self.frames[:count - first]
        if self._pending_tail is not None and self.written != published:
            self.gap = True
            raise self.abort_error
        # The producer may reuse the copied region only after this update.
        self.played += count
        if self._pending_tail is not None or (self.eof and self.played == self.written):
            raise self.finished_error
