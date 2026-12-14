"""Bounded samples around one voice-gesture key edge.

Samples run only immediately before the recorded shortcut is sent, after that
native call returns, and after the matching release call returns. They do not
decide whether the target accepted the key: ``keybd_event`` is void, so
``target_response`` stays ``unknown``.

A short-lived window-event hook may observe show/hide for processes already
named by :data:`ime_capture_switch.IME_CAPTURE_IMAGE_NAMES`. Seeing one of
those windows is not evidence of the WeType voice panel. ``voice_ui`` stays
``unknown`` until a verified signature exists. An HKL value is the foreground
thread's layout only; it does not prove which input method is active.

Nothing here sends keys, changes audio devices, focuses a window, or walks
the window list on a timer.
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Callable, Optional

from .ime_capture_switch import IME_CAPTURE_IMAGE_NAMES

# Fixed modifier VKs. This is not a keyboard recorder.
_KEY_BITS = (
    ("rctrl", 0xA3),
    ("lctrl", 0xA2),
    ("ctrl", 0x11),
    ("lalt", 0xA4),
    ("ralt", 0xA5),
    ("lshift", 0xA0),
    ("rshift", 0xA1),
)
_ALLOWED_IMAGES = frozenset(name.casefold() for name in IME_CAPTURE_IMAGE_NAMES)
_retained_callbacks: list = []
_retained_guard = threading.Lock()
_unhook_failure_count = 0
_unhook_failure_note = ""
_DROPPED_FIELDS = frozenset(
    {"text", "title", "window_title", "clipboard", "audio", "payload", "path"}
)
_EVENT_SHOW = 0x8002
_EVENT_HIDE = 0x8003
_OBJID_WINDOW = 0
_WINEVENT_OUTOFCONTEXT = 0x0000
_WINEVENT_SKIPOWNPROCESS = 0x0002
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_QS_ALLINPUT = 0x04FF
# Show/hide hooks end at this deadline even if the gesture never releases.
# Key and foreground samples at the real KEY_UP are separate and still run.
# 30s covers the observed voice holds (under 14s) and is not a poll interval.
WINDOW_OBSERVER_LIMIT_SECONDS = 30.0
_OBSERVER_CLOSE_TIMEOUT_SECONDS = 0.2


def _clean(fields: dict) -> dict:
    return {
        key: value
        for key, value in fields.items()
        if key not in _DROPPED_FIELDS
    }


class OwnedEvent:
    """One kernel handle. ``set`` and ``close`` share one lock.

    ``close`` cannot run while ``set`` is inside the signal call, and ``set``
    after ``close`` does not touch the handle.
    """

    def __init__(self, create: Callable, signal: Callable, close: Callable) -> None:
        self._lock = threading.Lock()
        self._handle = create()
        self._signal = signal
        self._close_fn = close
        self.closed = False

    def set(self) -> bool:
        with self._lock:
            handle = self._handle
            if self.closed or not handle:
                return False
            self._signal(handle)
            return True

    def close(self) -> None:
        with self._lock:
            handle = self._handle
            self._handle = None
            self.closed = True
        if handle:
            self._close_fn(handle)

    def snapshot(self):
        with self._lock:
            if self.closed:
                return None
            return self._handle


class _Observer:
    """One hook lifetime. ``stop`` only signals; it does not join."""

    def __init__(
        self, generation: int, on_event: Callable[[int, dict], None],
        starter: Callable, on_finished: Callable[[_Observer], None],
    ) -> None:
        self.generation = generation
        self._on_event = on_event
        self._starter = starter
        self._on_finished = on_finished
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run,
            name=f"voice-gesture-diag-{self.generation}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float) -> None:
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def _run(self) -> None:
        hooks: list = []
        try:
            if not self.stopped:
                result = self._starter(self._stop, self._dispatch)
                # The native starter owns its handles and returns a status.
                if result is not None and not isinstance(result, bool):
                    hooks = list(result)
        except Exception:
            return
        finally:
            self.stop()
            for hook in hooks:
                unhook = getattr(hook, "unhook", None)
                if not callable(unhook):
                    continue
                try:
                    unhook()
                except Exception:
                    pass
            # A native unhook failure can retain this observer's dispatch.
            # Keep the thunk policy, without keeping the app/trace alive.
            on_finished = self._on_finished
            self._on_event = self._starter = self._on_finished = None
            on_finished(self)

    def _dispatch(self, payload: dict) -> None:
        on_event = self._on_event
        if self.stopped or on_event is None:
            return
        try:
            on_event(self.generation, payload)
        except Exception:
            return


class VoiceGestureDiag:
    """Records three samples and optional WeType-process window show/hide."""

    def __init__(
        self,
        trace,
        *,
        enabled: Callable[[], bool],
        key_state: Optional[Callable[[], dict]] = None,
        focus: Optional[Callable[[], dict]] = None,
        processes: Optional[Callable[[], list]] = None,
        observer_starter: Optional[Callable] = None,
    ) -> None:
        self._trace = trace
        self._enabled = enabled
        self._key_state = key_state or sample_system_modifier_down
        self._focus = focus or sample_foreground_metadata
        self._processes = processes or list_known_ime_processes
        self._observer_starter = observer_starter or start_window_observer
        self._lock = threading.Lock()
        self._generation = 0
        self._observer: Optional[_Observer] = None
        self._observers: set[_Observer] = set()
        self._closed = False
        self._context: dict[int, dict] = {}

    def close(self) -> bool:
        """Stop all observers with one shutdown budget, even if already closed.

        False means a worker is still cleaning up. Native handles always stay
        with their installing worker, including after this wait times out.
        """
        deadline = time.monotonic() + _OBSERVER_CLOSE_TIMEOUT_SECONDS
        with self._lock:
            self._closed = True
            self._context.clear()
            self._retire_observer_locked()
            observers = sorted(self._observers, key=lambda item: item.generation)
        for observer in observers:
            observer.join(max(0.0, deadline - time.monotonic()))
        with self._lock:
            return not self._observers

    def _retire_observer_locked(self) -> None:
        observer = self._observer
        self._observer = None
        if observer is not None:
            observer.stop()

    def _observer_finished(self, observer: _Observer) -> None:
        with self._lock:
            self._observers.discard(observer)
            if self._observer is observer:
                self._observer = None

    def note_before_press(self, context: Optional[dict] = None) -> Optional[int]:
        try:
            if not self._allow():
                return None
            fields = _clean(dict(context or {}))
            with self._lock:
                if self._closed:
                    return None
                self._generation += 1
                generation = self._generation
                self._context = {generation: fields}
                self._retire_observer_locked()
                observer = _Observer(
                    generation,
                    self._on_window,
                    lambda stop, dispatch: self._observer_starter(
                        stop, dispatch, self._safe_processes()
                    ),
                    self._observer_finished,
                )
                self._observer = observer
                self._observers.add(observer)
                try:
                    # Do not let close see a registered but unstarted worker.
                    observer.start()
                except Exception:
                    observer.stop()
                    self._observers.discard(observer)
                    self._observer = None
            self._emit(generation, "before_press", native_call_returned=False)
            return generation
        except Exception:
            return None

    def note_after_native_down(self, *, native_call_returned: bool) -> None:
        self._emit_active("after_native_down", native_call_returned)

    def note_after_native_up(self, *, native_call_returned: bool) -> None:
        generation = self._emit_active("after_native_up", native_call_returned)
        if generation is None:
            return
        with self._lock:
            observer = self._observer
            if observer is not None and observer.generation == generation:
                self._retire_observer_locked()

    def _allow(self) -> bool:
        try:
            if not self._enabled():
                return False
        except Exception:
            return False
        trace = self._trace
        return bool(getattr(trace, "enabled", False))

    def _safe_processes(self) -> list:
        try:
            rows = self._processes() or []
        except Exception:
            return []
        clean = []
        for row in rows:
            try:
                pid, image = int(row[0]), str(row[1])
            except (TypeError, ValueError, IndexError):
                continue
            if image.casefold() in _ALLOWED_IMAGES:
                clean.append((pid, image))
        return clean

    def _emit_active(self, phase: str, native_call_returned: bool) -> Optional[int]:
        try:
            with self._lock:
                generation = self._generation
                if generation <= 0 or generation not in self._context:
                    return None
            self._emit(generation, phase, native_call_returned=native_call_returned)
            return generation
        except Exception:
            return None

    def _on_window(self, generation: int, payload: dict) -> None:
        try:
            image = str(payload.get("image") or "")
            if image.casefold() not in _ALLOWED_IMAGES:
                return
            event = str(payload.get("event") or "")
            if event not in {"show", "hide"}:
                return
            pid = int(payload.get("pid") or 0)
            class_name = str(payload.get("class_name") or "")[:128]
            with self._lock:
                if self._closed or generation != self._generation:
                    return
                observer = self._observer
                if observer is None or observer.stopped or observer.generation != generation:
                    return
                self._trace.emit(
                    "voice_gesture_window",
                    **self._context[generation],
                    generation=generation,
                    window_change=event,
                    pid=pid,
                    class_name=class_name,
                    image=image,
                    voice_ui="unknown",
                    voice_ui_basis="no_verified_signature",
                )
        except Exception:
            return

    def _emit(self, generation: int, phase: str, *, native_call_returned: bool) -> None:
        try:
            keys = {}
            focus = {}
            try:
                keys = dict(self._key_state() or {})
            except Exception:
                keys = {}
            try:
                focus = dict(self._focus() or {})
            except Exception:
                focus = {}
            sample = dict(
                system_key_down={name: bool(keys.get(name, False)) for name, _vk in _KEY_BITS},
                foreground_pid=int(focus.get("foreground_pid") or 0),
                foreground_class=str(focus.get("foreground_class") or "")[:128],
                foreground_hkl=int(focus.get("foreground_hkl") or 0),
            )
            with self._lock:
                if self._closed or generation not in self._context:
                    return
                self._trace.emit(
                    "voice_gesture_diag",
                    **self._context[generation],
                    generation=generation,
                    phase=phase,
                    native_api="keybd_event",
                    native_call_returned=bool(native_call_returned),
                    target_response="unknown",
                    **sample,
                    ime_activation="unknown",
                    voice_ui="unknown",
                    voice_ui_basis="no_verified_signature",
                    window_observer_limit_seconds=WINDOW_OBSERVER_LIMIT_SECONDS,
                )
        except Exception:
            return


def sample_system_modifier_down() -> dict:
    """One ``GetAsyncKeyState`` snapshot of the fixed modifier set."""

    if sys.platform != "win32":
        return {}
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    user32.GetAsyncKeyState.restype = ctypes.c_short
    state = {}
    for name, vk in _KEY_BITS:
        state[name] = bool(user32.GetAsyncKeyState(vk) & 0x8000)
    return state


def sample_foreground_metadata() -> dict:
    """Foreground pid, class, and that thread's HKL via GetKeyboardLayout.

    No title and no text. The layout value is not evidence that WeType is the
    active input method.
    """

    from . import voice_interaction_diagnostics_windows

    snapshot = voice_interaction_diagnostics_windows.capture_focus_snapshot(
        include_text_length=False
    )
    return {
        "foreground_pid": int(getattr(snapshot, "foreground_pid", 0) or 0),
        "foreground_class": str(getattr(snapshot, "foreground_class", "") or ""),
        "foreground_hkl": int(getattr(snapshot, "keyboard_layout", 0) or 0),
    }


def list_known_ime_processes() -> list:
    from .ime_capture_switch import list_ime_processes

    return list_ime_processes()


def window_hook_failure_state() -> dict:
    """Bounded record of unhook failures. Callbacks stay in the retain list."""

    with _retained_guard:
        return {
            "count": int(_unhook_failure_count),
            "note": _unhook_failure_note,
            "retained": len(_retained_callbacks),
        }


def release_observer_hooks(unhook: Callable, handles: list, holder: list) -> bool:
    """Unhook once each. Only a True result may drop the callback.

    A False return or an exception keeps the callback until process exit,
    same as a playback callback block that could not be destroyed. There is
    no second unhook attempt.
    """

    pending = list(handles)
    handles.clear()
    released = True
    note = ""
    for handle in pending:
        if not handle:
            continue
        try:
            result = unhook(handle)
        except Exception:
            released = False
            note = "error"
            continue
        if result is not True:
            released = False
            note = note or "false"
    if released:
        holder.clear()
        return True
    _keep_callback(holder, note)
    return False


def _keep_callback(holder: list, note: str) -> None:
    global _unhook_failure_count, _unhook_failure_note
    with _retained_guard:
        _unhook_failure_count += 1
        _unhook_failure_note = note or "false"
        for item in holder:
            if item is not None and item not in _retained_callbacks:
                _retained_callbacks.append(item)
        holder.clear()


def drain_ready_messages(pull: Callable, stop: threading.Event, deadline: float, clock: Callable[[], float]) -> str:
    """Empty an already-queued message batch without passing the deadline.

    ``pull`` returns a message or None. Stop and the deadline are checked
    before every message. This does not wait for new messages.
    """

    while True:
        if stop.is_set():
            return "stop"
        if clock() >= deadline:
            return "deadline"
        item = pull()
        if item is None:
            return "drained"


def await_window_observer(stop: threading.Event, wait: Callable[[int], str], limit_seconds: float, clock: Callable[[], float]) -> str:
    """Block until stop or one deadline. A message wake uses the time still left.

    ``wait`` receives that remaining time in milliseconds. Returning
    ``timeout`` ends the watch. This is not a periodic window scan.
    """

    if limit_seconds <= 0 or stop.is_set():
        return "deadline" if limit_seconds <= 0 else "stop"
    deadline = clock() + float(limit_seconds)
    while True:
        if stop.is_set():
            return "stop"
        remaining = deadline - clock()
        if remaining <= 0:
            return "deadline"
        timeout_ms = int(remaining * 1000)
        if timeout_ms < 1:
            return "deadline"
        status = wait(timeout_ms)
        if stop.is_set() or status == "stop":
            return "stop"
        if status != "message":
            return "deadline"


def run_bounded_window_observer(
    pids,
    install: Callable,
    unhook: Callable,
    wait: Callable[[int], str],
    stop: threading.Event,
    *,
    limit_seconds: float = WINDOW_OBSERVER_LIMIT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    after_install: Optional[Callable[[], None]] = None,
    holder: Optional[list] = None,
) -> str:
    """Install hooks, wait until stop or the deadline, then unhook them.

    ``holder`` must contain the real hook callback and the objects it calls.
    A failed unhook keeps those objects until process exit. A placeholder is
    never substituted for the callback.
    """

    handles: list = []
    if holder is None:
        holder = []
    try:
        for pid in pids:
            if stop.is_set():
                return "stop"
            handle = install(pid)
            if handle:
                handles.append(handle)
        if after_install is not None:
            after_install()
        return await_window_observer(stop, wait, limit_seconds, clock)
    finally:
        release_observer_hooks(unhook, handles, holder)


class _WindowHookTarget:
    """Python target of the window hook. The thunk and this object travel together."""

    def __init__(self, dispatch, images, user32) -> None:
        self.dispatch = dispatch
        self.images = images
        self.user32 = user32

    def __call__(self, _hook, event, hwnd, id_object, _id_child, _thread, _time):
        try:
            if int(id_object) != _OBJID_WINDOW or not hwnd:
                return
            if int(event) == _EVENT_SHOW:
                name = "show"
            elif int(event) == _EVENT_HIDE:
                name = "hide"
            else:
                return
            import ctypes
            from ctypes import wintypes
            pid = wintypes.DWORD(0)
            self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            image = self.images.get(int(pid.value))
            if not image:
                return
            buffer = ctypes.create_unicode_buffer(128)
            copied = self.user32.GetClassNameW(hwnd, buffer, len(buffer))
            class_name = buffer.value if copied else ""
            if any(ord(char) < 32 for char in class_name):
                class_name = ""
            self.dispatch({
                "event": name,
                "pid": int(pid.value),
                "image": image,
                "class_name": class_name,
            })
        except Exception:
            return


def _bind_hook_callback(user32, target):
    """Return the callback object actually passed to SetWinEventHook."""

    bind = getattr(user32, "bind_hook", None)
    if callable(bind):
        return bind(target)
    import ctypes
    from ctypes import wintypes

    proc_type = ctypes.WINFUNCTYPE(
        None,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.HWND,
        ctypes.c_long,
        ctypes.c_long,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    return proc_type(target)


def start_window_observer(
    stop: threading.Event,
    dispatch: Callable[[dict], None],
    processes: list,
    *,
    user32=None,
    kernel32=None,
):
    """Install show/hide hooks for the given pids and wait until ``stop``.

    The wait is one ``MsgWaitForMultipleObjects`` budget of
    ``WINDOW_OBSERVER_LIMIT_SECONDS``. A message wake continues with the
    time still left. There is no window enumeration and no infinite wait.
    """

    if stop.is_set():
        return False
    if not processes:
        stop.wait(WINDOW_OBSERVER_LIMIT_SECONDS)
        return False
    if user32 is None or kernel32 is None:
        if sys.platform != "win32":
            stop.wait(WINDOW_OBSERVER_LIMIT_SECONDS)
            return False
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    else:
        import ctypes
        from ctypes import wintypes

    class _Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _Msg(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", _Point),
        ]

    images = {int(pid): str(image) for pid, image in processes}
    user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
    )
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetClassNameW.restype = ctypes.c_int
    target = _WindowHookTarget(dispatch, images, user32)
    callback = _bind_hook_callback(user32, target)
    holder = [callback, target, user32, images, dispatch]
    user32.SetWinEventHook.argtypes = (
        wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    )
    user32.SetWinEventHook.restype = ctypes.c_void_p
    user32.UnhookWinEvent.argtypes = (ctypes.c_void_p,)
    user32.UnhookWinEvent.restype = wintypes.BOOL
    flags = _WINEVENT_OUTOFCONTEXT | _WINEVENT_SKIPOWNPROCESS
    kernel32.CreateEventW.argtypes = (
        ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR
    )
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    user32.MsgWaitForMultipleObjects.argtypes = (
        wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL,
        wintypes.DWORD, wintypes.DWORD,
    )
    user32.MsgWaitForMultipleObjects.restype = wintypes.DWORD
    user32.PeekMessageW.argtypes = (
        ctypes.POINTER(_Msg), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
    )
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = (ctypes.POINTER(_Msg),)
    user32.DispatchMessageW.argtypes = (ctypes.POINTER(_Msg),)
    owned = None
    signal = None
    failure_count_before = window_hook_failure_state()["count"]
    try:
        owned = OwnedEvent(
            lambda: kernel32.CreateEventW(None, True, False, None),
            lambda handle: kernel32.SetEvent(handle),
            lambda handle: kernel32.CloseHandle(handle),
        )

        def install(pid):
            return user32.SetWinEventHook(
                _EVENT_SHOW, _EVENT_HIDE, None, callback, pid, 0, flags
            )

        def unhook(handle):
            return bool(user32.UnhookWinEvent(handle))

        deadline = time.monotonic() + WINDOW_OBSERVER_LIMIT_SECONDS

        def wait(timeout_ms: int) -> str:
            handle = owned.snapshot()
            if not handle:
                if stop.wait(min(timeout_ms / 1000.0, WINDOW_OBSERVER_LIMIT_SECONDS)):
                    return "stop"
                return "timeout"
            waiting = (wintypes.HANDLE * 1)(handle)
            status = int(user32.MsgWaitForMultipleObjects(
                1, waiting, False, int(timeout_ms), _QS_ALLINPUT
            ))

            def pull():
                message = _Msg()
                if not user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    return None
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
                return True

            drained = drain_ready_messages(pull, stop, deadline, time.monotonic)
            if drained == "stop" or stop.is_set() or status == _WAIT_OBJECT_0:
                return "stop"
            if drained == "deadline" or status == _WAIT_TIMEOUT:
                return "timeout"
            if status == _WAIT_OBJECT_0 + 1:
                return "message"
            return "timeout"

        def _signal_stop():
            stop.wait(WINDOW_OBSERVER_LIMIT_SECONDS)
            owned.set()

        signal = threading.Thread(
            target=_signal_stop, name="voice-gesture-diag-stop", daemon=True
        )
        signal.start()
        run_bounded_window_observer(
            list(images), install, unhook, wait, stop, holder=holder
        )
    finally:
        if owned is not None:
            owned.close()
        stop.set()
        # Drop the local names only after a fully successful unhook. A failed
        # unhook has already stored this same callback in the process retain list.
        if window_hook_failure_state()["count"] == failure_count_before:
            holder.clear()
            callback = None
            target = None
    return failure_count_before == window_hook_failure_state()["count"]
