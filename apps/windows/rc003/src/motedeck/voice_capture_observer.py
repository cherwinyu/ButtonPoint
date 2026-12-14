"""Bounded, per-dictation witness for the actual WeType capture route."""
from __future__ import annotations

from dataclasses import dataclass
import threading
import time


@dataclass(frozen=True)
class CaptureRouteSnapshot:
    generation: object
    processes: tuple[tuple[int, str], ...]
    endpoint: str
    state: str
    started: float
    finished: float
    valid_until: float


class CaptureRouteObserver:
    INTERVAL = .16
    QUERY_LIMIT = .12
    VALID_FOR = .28

    def __init__(self, query, processes, endpoint, routed):
        self.generation = object()
        self.processes = tuple(sorted(processes.items()))
        self.endpoint = endpoint
        self._query = query
        self._routed = frozenset(routed)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._started = None
        self._result = None
        self._confirmed = False
        self._failed = False
        self._thread = threading.Thread(target=self._run, name="voice-capture-route", daemon=True)
        self._thread.start()

    def _run(self):
        current_generation = self.generation
        processes = dict(self.processes)
        while not self._stop.is_set():
            with self._lock:
                if self._failed:
                    return
                started = self._started = time.monotonic()
            try:
                state = self._query(processes, self.endpoint, routed=self._routed)
            except Exception:
                state = "failed"
            finished = time.monotonic()
            with self._lock:
                if self._stop.is_set() or self._failed:
                    return
                self._started = None
                if finished - started >= self.QUERY_LIMIT:
                    state = "timeout"
                self._result = CaptureRouteSnapshot(current_generation, self.processes, self.endpoint,
                                                     state, started, finished, started + self.VALID_FOR)
                self._failed = state not in ("idle", "cable") or (self._confirmed and state != "cable")
                self._confirmed |= state == "cable"
                self._ready.set()
                if self._failed:
                    return
            delay = self.INTERVAL if self._confirmed else .04
            self._stop.wait(max(0., started + delay - time.monotonic()))

    def status(self):
        """Never use an expired witness, even if a native query is still blocked."""
        with self._lock:
            now = time.monotonic()
            result = self._result
            if (self._started is not None and now - self._started >= self.QUERY_LIMIT
                    or self._confirmed and now >= result.valid_until):
                self._failed = True
            if self._stop.is_set() or self._failed:
                return "failed"
            return result.state if result and result.generation is self.generation else "idle"

    def wait(self, timeout):
        self._ready.wait(timeout)
        self._ready.clear()

    def close(self, timeout=0.):
        self._stop.set()
        self._thread.join(timeout)
        return not self._thread.is_alive()
