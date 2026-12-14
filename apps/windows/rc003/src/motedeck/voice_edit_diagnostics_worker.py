"""One bounded, thread-owned UIA probe, independent of microphone polling."""
from __future__ import annotations

import threading
import time

_GATE = threading.Lock()


class AsyncEditableProbe:
    """Never wait for UIA on the host sampler; reject results from old attempts.

    A stalled native call retains the process-wide gate until it really exits.
    There is no timeout replacement thread and no COM object crosses threads.
    """
    def __init__(self, factory, *, emit=None, gate=_GATE, repeat_seconds=None):
        self.factory = factory
        self.emit = emit
        self.gate = gate
        self.repeat_seconds = repeat_seconds
        self.repeating = None
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.thread = None
        self.generation = 0
        self.context = None
        self.pending = None
        self.result = None
        self.busy_since = None
        self.failure = None

    def reset(self, context=None):
        with self.lock:
            self.generation += 1
            self.context = dict(context) if context else None
            self.pending = self.result = self.repeating = None
            self.wake.set()

    def _change_observer(self, generation, context):
        def notify(event, **fields):
            with self.lock:
                if generation == self.generation and not self.stop.is_set():
                    self.emit(event, **context, **fields)
        return notify

    def sample(self, pid):
        with self.lock:
            if self.stop.is_set():
                return dict(status="diagnostics_stopped", content_observed=False)
            if self.failure is not None:
                return dict(self.failure)
            if self.thread is None:
                if not self.gate.acquire(blocking=False):
                    return dict(status="previous_edit_probe_still_running", content_observed=False)
                self.thread = threading.Thread(target=self._run, name="voice-edit-diagnostics", daemon=True)
                try:
                    self.thread.start()
                except Exception:
                    self.thread = None
                    self.gate.release()
                    return dict(status="worker_start_failed", content_observed=False)
            now = time.monotonic()
            # One pending request replaces another; a slow UIA call cannot grow a queue.
            if self.repeat_seconds is not None:
                self.repeating = pid
            self.pending = pid
            self.wake.set()
            result = dict(self.result or dict(status="pending", content_observed=False))
            if self.result is not None:
                result["sample_age_ms"] = max(0, int(now * 1000) - result["query_finished_monotonic_ms"])
            result["probe_busy_ms"] = (max(0, int((now - self.busy_since) * 1000))
                                       if self.busy_since is not None else 0)
            return result

    def _run(self):
        probe, current_generation = None, None
        try:
            if self.stop.is_set():
                return
            probe = self.factory()
            while not self.stop.is_set():
                self.wake.wait(self.repeat_seconds if self.repeat_seconds is not None else .1)
                if self.stop.is_set():
                    break
                with self.lock:
                    pid = self.pending if self.pending is not None else self.repeating
                    self.pending = None
                    generation, context = self.generation, self.context
                    self.wake.clear()
                    if pid is not None:
                        self.busy_since = time.monotonic()
                if current_generation != generation:
                    probe.reset()
                    if self.emit is not None:
                        probe.observe_changes(self._change_observer(generation, context) if context else None)
                    current_generation = generation
                if pid is None:
                    continue
                started = time.monotonic()
                try:
                    result = probe.sample(pid)
                except Exception as exc:
                    result = dict(status="query_failed", error_type=type(exc).__name__, content_observed=False)
                finished = time.monotonic()
                with self.lock:
                    self.busy_since = None
                    if generation == self.generation and not self.stop.is_set():
                        self.result = dict(result, query_started_monotonic_ms=int(started * 1000),
                            query_finished_monotonic_ms=int(finished * 1000),
                            query_duration_ms=int((finished - started) * 1000))
        except Exception as exc:
            with self.lock:
                self.failure = dict(status="worker_failed", error_type=type(exc).__name__, content_observed=False)
                self.busy_since = None
        finally:
            try:
                if probe is not None:
                    probe.close()
            finally:
                self.gate.release()

    def close(self, timeout=.2):
        """Return acknowledgement, not merely that the join deadline elapsed."""
        with self.lock:
            self.stop.set()
            self.wake.set()
            thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, float(timeout)))
        return thread is None or not thread.is_alive()
