"""Opt-in QA ledger for Windows pointer moves, disabled unless explicitly enabled.

Set ``CLICKPILOT_CURSOR_LEDGER_FILE`` to a new JSONL path to record, for every
``send_mouse_move_pixels`` call, the coordinates Windows reported before and
after the call.  The recorder never changes the target, drops a frame, or
compensates the final position; it only observes the same Get/Set calls the
production move already makes plus one read-back.  Rows stay in memory and are
written on ``flush`` or at normal exit, so the input thread performs no disk I/O.

Row fields (``kind == "move"``): ``n`` ledger ordinal, ``tag`` caller sequence
(``set_tag``), ``t_ns`` perf-counter time, ``pre``/``target``/``post`` as
``[x, y]``, ``dx``/``dy`` requested, ``ok``/``err`` for SetCursorPos, ``applied``
(post - pre), ``residual`` (target - post), ``ext`` (pre - previous post, a
non-zero value means another input source or a system hook moved the cursor
between two ledger frames), ``virtual`` and ``monitor`` rectangles
``[left, top, right, bottom]``, ``clip`` (ClipCursor rectangle or ``null``),
``dpi`` awareness label, and the running ``cum_req``/``cum_applied`` sums.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Optional

from .pointer_candidate import PointerCandidate

ENV_MODE = "CLICKPILOT_QA_POINTER_MODE"
ENV_FILE = "CLICKPILOT_CURSOR_LEDGER_FILE"
CAPACITY = 262144

_LOG = logging.getLogger(__name__)
_tag = threading.local()
_ledger: Optional["CursorLedger"] = None
_resolved = False
_lock = threading.Lock()


def set_tag(value) -> None:
    """Attach the caller's frame sequence to the next ledger rows on this thread."""

    _tag.value = value


def record_wheel_submission(dx, dy, frames, submitted):
    ledger = current_cursor_ledger()
    if ledger is not None:
        ledger.record_w2(event="wheel_submit", seq=getattr(_tag, "value", None),
                         dx=dx, dy=dy, frames=frames, submitted=submitted)


class CursorLedger:
    def __init__(self, output, api, clock: Callable[[], int] = time.perf_counter_ns, *, mode="W0"):
        self.output = Path(output) if output else None
        self.api = api
        self.clock = clock
        self.candidate = None if mode == "W0" else PointerCandidate(
            mode, api.get_cursor_pos, api.set_cursor_pos, api.inject_motion,
        )
        self.rows = deque(maxlen=CAPACITY)
        self.count = 0
        self.cum_req = [0, 0]
        self.cum_applied = [0, 0]
        self._last_post = None
        self._lock = threading.Lock()

    def move(self, dx: int, dy: int) -> None:
        """Perform the production Get/Set move and record the evidence."""

        api = self.api
        t_ns = self.clock()
        pre = api.get_cursor_pos()
        if pre is None:
            raise OSError("GetCursorPos failed")
        if self.candidate is None:
            target = (pre[0] + int(dx), pre[1] + int(dy))
            ok, err = api.set_cursor_pos(*target)
            post = api.get_cursor_pos()
            env = api.environment(pre)
        else:
            env = api.environment(pre)
            if env["dpi"] != "per_monitor":
                raise OSError("pointer experiment requires per-monitor DPI awareness")
            target, (ok, err) = self.candidate.move(
                dx, dy, virtual=env["virtual"], clip=env["clip"],
            )
            post = api.get_cursor_pos()
        with self._lock:
            self.count += 1
            applied = None if post is None else (post[0] - pre[0], post[1] - pre[1])
            ext = None if self._last_post is None else (pre[0] - self._last_post[0], pre[1] - self._last_post[1])
            self.cum_req[0] += int(dx)
            self.cum_req[1] += int(dy)
            if applied is not None:
                self.cum_applied[0] += applied[0]
                self.cum_applied[1] += applied[1]
            if self.candidate is not None:
                self.candidate.begin()
            self._last_post = post
            self.rows.append({
                "kind": "move", "n": self.count, "tag": getattr(_tag, "value", None), "t_ns": t_ns,
                "pre": list(pre), "dx": int(dx), "dy": int(dy), "target": None if target is None else list(target),
                "ok": bool(ok), "err": err, "post": None if post is None else list(post),
                "applied": None if applied is None else list(applied),
                "residual": None if post is None or target is None else [target[0] - post[0], target[1] - post[1]],
                "ext": None if ext is None else list(ext),
                "cum_req": list(self.cum_req), "cum_applied": list(self.cum_applied), **env,
            })
        if not ok:
            raise OSError("native pointer submission failed")

    def record_w2(self, **fields):
        with self._lock:
            self.rows.append({"kind": "w2", "t_ns": self.clock(), **fields})

    def mark(self, name: str) -> None:
        """Record a trajectory boundary such as ``start`` or ``end`` with the live cursor."""

        pos = self.api.get_cursor_pos()
        with self._lock:
            if self.candidate is not None:
                self.candidate.begin()
            self._last_post = pos
            self.rows.append({"kind": "mark", "name": str(name), "t_ns": self.clock(),
                              "pos": None if pos is None else list(pos), **self.api.environment(pos)})

    def flush(self) -> None:
        if self.output is None:
            return
        with self._lock:
            rows = list(self.rows)
            overflow = self.count - sum(1 for r in rows if r["kind"] == "move")
        try:
            with self.output.open("x", encoding="utf-8") as stream:
                for row in rows:
                    stream.write(json.dumps(row, separators=(",", ":")) + "\n")
                stream.write(json.dumps({"kind": "summary", "moves": self.count, "overflow": overflow,
                                         "cum_req": self.cum_req, "cum_applied": self.cum_applied}) + "\n")
        except OSError:
            _LOG.exception("Cursor ledger export failed")


class _WinApi:
    """ctypes access to the same coordinate domain used by ``send_mouse_move_pixels``."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self._c = ctypes
        self._w = wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        self.user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
        self.user32.GetClipCursor.argtypes = (ctypes.POINTER(wintypes.RECT),)
        self.user32.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
        self.user32.MonitorFromPoint.restype = wintypes.HANDLE
        self.user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.c_void_p)

    def get_cursor_pos(self):
        point = self._w.POINT()
        return (int(point.x), int(point.y)) if self.user32.GetCursorPos(self._c.byref(point)) else None

    def set_cursor_pos(self, x, y):
        self._c.set_last_error(0)
        ok = bool(self.user32.SetCursorPos(int(x), int(y)))
        return ok, int(self._c.get_last_error())

    def inject_motion(self, x, y, flags):
        from .win32_input import INPUT, MOUSEINPUT, _INPUT_UNION, _real_send_input_batch_with_builder

        def build(events):
            mouse = MOUSEINPUT(dx=x, dy=y, dwFlags=flags, dwExtraInfo=0x43504158)
            return (INPUT * 1)(INPUT(type=0, union=_INPUT_UNION(mi=mouse))), INPUT

        self._c.set_last_error(0)
        sent = _real_send_input_batch_with_builder((None,), build)
        return sent == 1, self._c.get_last_error()

    def environment(self, pos):
        c, w, user32 = self._c, self._w, self.user32
        left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
        env = {"virtual": [left, top, left + user32.GetSystemMetrics(78), top + user32.GetSystemMetrics(79)]}
        clip = w.RECT()
        env["clip"] = [clip.left, clip.top, clip.right, clip.bottom] if user32.GetClipCursor(c.byref(clip)) else None
        env["monitor"] = None
        if pos is not None:
            class _Info(c.Structure):
                _fields_ = (("size", w.DWORD), ("monitor", w.RECT), ("work", w.RECT), ("flags", w.DWORD))

            info = _Info()
            info.size = c.sizeof(_Info)
            handle = user32.MonitorFromPoint(w.POINT(int(pos[0]), int(pos[1])), 2)
            if handle and user32.GetMonitorInfoW(handle, c.byref(info)):
                m = info.monitor
                env["monitor"] = [m.left, m.top, m.right, m.bottom]
        env["dpi"] = self._dpi_label()
        return env

    def _dpi_label(self):
        try:
            get_ctx = self.user32.GetThreadDpiAwarenessContext
            get_ctx.restype = self._c.c_void_p
            ctx = get_ctx()
            get_awareness = self.user32.GetAwarenessFromDpiAwarenessContext
            get_awareness.argtypes = (self._c.c_void_p,)
            return {0: "unaware", 1: "system", 2: "per_monitor"}.get(int(get_awareness(ctx)), "unknown")
        except (AttributeError, OSError):
            return "unavailable"


def current_cursor_ledger() -> Optional[CursorLedger]:
    """Return the process ledger when the QA environment variable is set."""

    global _ledger, _resolved
    if _resolved:
        return _ledger
    with _lock:
        if not _resolved:
            output = os.environ.get(ENV_FILE)
            if output:
                try:
                    _ledger = CursorLedger(output, _WinApi(), mode=os.environ.get(ENV_MODE, "W0"))
                    atexit.register(_ledger.flush)
                except (OSError, ImportError, AttributeError):
                    _LOG.exception("Cursor ledger unavailable")
            _resolved = True
    return _ledger
