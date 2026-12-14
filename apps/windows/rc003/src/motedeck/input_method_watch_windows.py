"""Best-effort detection of a third-party input-method panel popping up.

搜狗、豆包、Chatterfly 这些输入法没有可以订阅的会话回调，只能看窗口。实测发现
它们的面板是**预先创建好、常驻隐藏**的顶层窗口（Chatterfly 的 ``VoiceBarWnd`` /
``OimeDirectUIWindow`` / ``ImeGuard`` 都是这样，hwnd 一直不变，样式也一直是
``WS_EX_LAYERED|NOACTIVATE|TOOLWINDOW|TOPMOST``），"弹出面板"只是把已有窗口从
不可见翻成可见，并不新建 hwnd。所以判据只能是"可见集合里冒出了之前不可见的
窗口"，而不是"出现了新的 hwnd"。

时序上还有一层错位：面板在物理键**按下**的瞬间就翻成可见，松手往往又翻回隐藏，
而气泡是松手之后才显示的。只在气泡显示的那一刻取基线，面板要么已被算进基线、
要么已经重新隐藏，两种情况都发现不了。因此：

* ``arm()`` 在注入快捷键**之前**取基线，并立刻开始后台累积"按下之后新翻成可见"
  的窗口；
* ``watch()`` 在气泡显示后接手：按下期间已经累积到面板就直接收掉，没累积到就
  继续盯着，气泡显示后才翻出来的面板同样会被立刻发现。

认不出来时什么都不做，气泡仍按自己的定时器消失，所以这里只影响观感，不影响
语音本身。
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable, Optional, Set

_WATCH_DURATION_MS = 2500
_WATCH_INTERVAL_MS = 40
# 按下时记的基线只在这一次按压里有效；放久了会把之后正常出现的窗口误判成面板。
_BASELINE_MAX_AGE_SECONDS = 3.0
_ENUM_CALLBACK = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _bind_user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = (_ENUM_CALLBACK, wintypes.LPARAM)
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    return user32


def _own_pid() -> int:
    return int(ctypes.windll.kernel32.GetCurrentProcessId())  # type: ignore[attr-defined]


def _visible_windows(user32, own_pid: int) -> Set[int]:
    """Hwnds of visible top-level windows that belong to other processes."""

    windows: Set[int] = set()

    def visit(hwnd, _param):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
                return True
            if int(pid.value) != own_pid:
                windows.add(int(hwnd))
        except BaseException:  # noqa: BLE001 - enumeration is best effort
            return True
        return True

    user32.EnumWindows(_ENUM_CALLBACK(visit), 0)
    return windows


class InputMethodWatch:
    """Watch briefly for a foreign window becoming visible and report it once."""

    def __init__(
        self,
        *,
        logger=None,
        duration_ms: int = _WATCH_DURATION_MS,
        interval_ms: int = _WATCH_INTERVAL_MS,
    ) -> None:
        self._logger = logger
        self._duration_ms = max(200, int(duration_ms))
        self._interval_ms = max(40, int(interval_ms))
        self._lock = threading.Lock()
        self._callbacks_done = threading.Condition(self._lock)
        self._callback_threads: dict[threading.Thread, int] = {}
        self._snapshot_threads: set[threading.Thread] = set()
        self._stopped = False
        self._arm_generation = 0
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._baseline: Optional[Set[int]] = None
        self._baseline_at = 0.0
        self._seen: Set[int] = set()
        self._on_popup: Optional[Callable[[], None]] = None
        self._watch_deadline = 0.0
        self._fired = False

    def arm(self) -> bool:
        """Capture before key injection; never replace a live cancelled owner."""
        return self._arm_token() is not None

    def _arm_token(self) -> Optional[threading.Event]:
        if sys.platform != "win32":
            return None
        with self._lock:
            if self._stopped:
                return None
            if self._callback_threads or (self._thread is not None and self._thread.is_alive()):
                return None if self._cancel.is_set() else self._cancel
            if self._snapshot_threads:
                return None
            generation = self._arm_generation
            current = threading.current_thread()
            self._snapshot_threads.add(current)
        try:
            baseline = self._snapshot()
        finally:
            with self._callbacks_done:
                self._snapshot_threads.discard(current)
                self._callbacks_done.notify_all()
        if baseline is None:
            return None
        token = threading.Event()
        thread = threading.Thread(
            target=self._run, args=(token,),
            name="remote-mic-input-method-watch", daemon=True,
        )
        # Snapshotting can race a cancel, terminal stop or another arm. Start
        # under the owner lock so stop never joins a not-yet-started thread.
        with self._lock:
            if self._stopped or generation != self._arm_generation:
                return None
            if self._callback_threads or (self._thread is not None and self._thread.is_alive()):
                return None if self._cancel.is_set() else self._cancel
            self._baseline = baseline
            self._baseline_at = time.monotonic()
            self._seen = set()
            self._on_popup = None
            self._watch_deadline = 0.0
            self._fired = False
            self._cancel = token
            self._thread = thread
            try:
                thread.start()
            except BaseException as exc:  # noqa: BLE001 - never break voice input
                token.set()
                self._thread = None
                self._warn("input method watch failed to start", exc)
                return None
        return token

    def watch(self, on_popup: Callable[[], None]) -> None:
        """Report once; immediate and worker callbacks share the stop receipt."""
        token = self._arm_token()
        if token is None:
            return
        with self._lock:
            if self._stopped or token is not self._cancel or token.is_set():
                return
            self._on_popup = on_popup
            self._watch_deadline = time.monotonic() + self._duration_ms / 1000.0
            self._fired = False
            already_seen = bool(self._seen)
        if already_seen:
            self._notify_popup(token)

    def _notify_popup(self, token: threading.Event) -> bool:
        current = threading.current_thread()
        with self._lock:
            if (self._stopped or token is not self._cancel or token.is_set()
                    or self._fired or self._on_popup is None):
                return False
            callback = self._on_popup
            self._fired = True
            self._callback_threads[current] = self._callback_threads.get(current, 0) + 1
        try:
            callback()
        finally:
            with self._callbacks_done:
                remaining = self._callback_threads[current] - 1
                if remaining:
                    self._callback_threads[current] = remaining
                else:
                    del self._callback_threads[current]
                self._callbacks_done.notify_all()
        return True

    def _cancel_watch(self, *, terminal: bool, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        current = threading.current_thread()
        with self._lock:
            if terminal:
                self._stopped = True
            token, thread = self._cancel, self._thread
            self._arm_generation += 1
            token.set()
            self._on_popup = None
            self._watch_deadline = 0.0
            self._baseline = None
            self._seen = set()
        if thread is not None and thread is not current:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        with self._callbacks_done:
            # A popup may synchronously cancel itself. It cannot acknowledge
            # its own completion; an external stop can collect it afterwards.
            if (current in self._callback_threads or current in self._snapshot_threads
                    or thread is current):
                return False
            while self._callback_threads or self._snapshot_threads:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._callbacks_done.wait(remaining)
            if thread is not None and thread.is_alive():
                return False
            if self._thread is thread:
                self._thread = None
            return True

    def cancel(self, timeout: float = 0.5) -> bool:
        """Cancel this gesture; retain pending owners and permit a later arm."""
        return self._cancel_watch(terminal=False, timeout=timeout)

    def stop(self, timeout: float = 0.5) -> bool:
        """Terminal shutdown; no new window enumeration or popup admission."""
        return self._cancel_watch(terminal=True, timeout=timeout)

    def _snapshot(self) -> Optional[Set[int]]:
        try:
            return _visible_windows(_bind_user32(), _own_pid())
        except BaseException as exc:  # noqa: BLE001 - the watch is best effort
            self._warn("input method watch snapshot failed", exc)
            return None

    def _warn(self, message: str, exc: Optional[BaseException] = None) -> None:
        if self._logger is None:
            return
        try:
            if exc is None:
                self._logger.warning("%s", message)
            else:
                self._logger.warning(
                    "%s: error_type=%s", message, type(exc).__name__
                )
        except Exception:  # noqa: BLE001 - logging must not raise
            pass

    def _run(self, token: threading.Event) -> None:
        try:
            user32 = _bind_user32()
            own_pid = _own_pid()
            interval = self._interval_ms / 1000.0
            while not token.is_set():
                with self._lock:
                    if token is not self._cancel or token.is_set():
                        return
                    baseline = self._baseline
                    watch_deadline = self._watch_deadline
                    baseline_at = self._baseline_at
                if baseline is None:
                    return
                fresh = _visible_windows(user32, own_pid) - baseline
                if fresh:
                    with self._lock:
                        if token is not self._cancel or token.is_set():
                            return
                        self._seen |= fresh
                    if self._notify_popup(token):
                        return
                now = time.monotonic()
                if (
                    watch_deadline <= now
                    and now - baseline_at >= _BASELINE_MAX_AGE_SECONDS
                ):
                    return
                if token.wait(interval):
                    return
        except BaseException as exc:  # noqa: BLE001 - the watch is best effort
            self._warn("input method watch failed", exc)
