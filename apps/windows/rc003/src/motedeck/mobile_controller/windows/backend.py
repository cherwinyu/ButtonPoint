"""Bounded semantic Windows actions using ButtonPoint's existing input backend."""
from __future__ import annotations

import importlib
import sys
import threading

from . import task_view, task_view_owner

_POINTER_STEP = 32
_MAX_MOVE = 128
_MAX_SCROLL = 8
_WHEEL_DELTA = 120
_WHEEL = 0x0800
_HWHEEL = 0x1000
_DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
_BUTTONS = ("left", "middle", "right")
_TAPS = {
    **{f"keyboard.arrow.{key}": (key,) for key in _DIRECTIONS},
    "keyboard.enter": ("enter",),
    "keyboard.ctrl_enter": ("ctrl", "enter"),
    "keyboard.shift_enter": ("shift", "enter"),
    "keyboard.backspace": ("backspace",),
    "keyboard.escape": ("escape",),
    "keyboard.tab": ("tab",),
    "keyboard.context_menu": ("apps",),
    "keyboard.copy": ("ctrl", "c"),
    "keyboard.paste": ("ctrl", "v"),
    "keyboard.page_up": ("page_up",),
    "keyboard.page_down": ("page_down",),
    "window.show_desktop": ("win", "m"),
    "media.volume_down": ("volume_down",),
    "media.volume_up": ("volume_up",),
    "media.mute": ("volume_mute",),
    "media.play_pause": ("media_play_pause",),
    "media.previous": ("media_previous",),
    "media.next": ("media_next",),
}
_MOVES = {f"pointer.move.{key}": value for key, value in _DIRECTIONS.items()}
_CLICKS = {f"pointer.click.{key}": key for key in _BUTTONS}
ACTIONS = frozenset({*_TAPS, *_MOVES, *_CLICKS, "window.minimize_foreground", "window.switch_app"})


class BackendError(RuntimeError):
    """Stable refusal category (never include physical input or window details)."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _position(dx, dy, bound):
    if any(type(x) is not int or not -bound <= x <= bound for x in (dx, dy)):
        raise BackendError("invalid_delta")


def _native():
    if sys.platform != "win32":
        raise BackendError("backend_unavailable")
    return importlib.import_module("motedeck.win32_input")


def _eligible(native):
    # Prefer the full gate if the remote integration is present; older main
    # versions must still prove access to the active Default input desktop.
    name = native._real_input_desktop_name_with_key_state_access()
    if not isinstance(name, str) or name.casefold() != "default":
        return False
    try:
        guard = importlib.import_module("motedeck.remote_windows.interactive_session")
    except ModuleNotFoundError as exc:
        if exc.name not in {
            "motedeck.remote_windows", "motedeck.remote_windows.interactive_session"
        }:
            raise
        return True
    return guard.interactive_session_eligible() is True


def interactive_desktop_available() -> bool:
    """Use the same input-desktop gate for physical selection and presentation."""
    try:
        return _eligible(_native())
    except Exception:
        return False


class WindowsBackend:
    def __init__(self, *, native=None, eligible=None):
        self._native = native
        self._eligible = eligible
        self._lock = threading.RLock()
        self._left = False
        self._task_view = None
        self._task_view_owner = None

    def _require_desktop(self, native):
        try:
            allowed = _eligible(native) if self._eligible is None else self._eligible()
        except Exception:
            raise BackendError("desktop_ineligible") from None
        if allowed is not True:
            raise BackendError("desktop_ineligible")

    def _task_view_action(self, native, ident, source, check_session):
        def require_access():
            self._require_desktop(native)
            if check_session is not None:
                check_session()

        previous = self._task_view
        ours = previous is not None and previous[0] == source and previous[1].visible()
        if ident == "window.switch_app":
            if ours:
                require_access()
                return
            self._task_view = None
            owner = task_view_owner.Owner()
            self._task_view_owner = (source, owner)
            try:
                opened = task_view.open_task_view(require_access, owner)
            except task_view.ControlUnavailable:
                require_access()
                raise BackendError("task_view_open_failed") from None
            finally:
                self.cleanup_task_view(source)
            if not opened:
                raise BackendError("action_unavailable")
            self._task_view = (source, opened)
        else:
            self._task_view = None
            require_access()
            native.send_key_combo_tap(("escape",))
            if ours:
                task_view.restore_after_escape(previous[1], require_access)

    def cleanup_task_view(self, source):
        with self._lock:
            if self._task_view_owner is not None and self._task_view_owner[0] == source:
                try:
                    self._task_view_owner[1].close()
                except (OSError, task_view_owner.CleanupUnconfirmed):
                    raise BackendError("cleanup_unconfirmed") from None
                self._task_view_owner = None

    def _call(self, operation):
        try:
            native = self._native if self._native is not None else _native()
            self._require_desktop(native)
            return operation(native)
        except BackendError:
            raise
        except (ImportError, AttributeError):
            raise BackendError("backend_unavailable") from None
        except Exception as exc:
            category = {
                "Win32InputUnavailableError": "desktop_ineligible",
                "MouseButtonInUseError": "physical_input_in_use",
                "PhysicalKeyInUseError": "physical_input_in_use",
                "InputCleanupIncompleteError": "cleanup_unconfirmed",
            }.get(type(exc).__name__, "delivery_failed")
            raise BackendError(category) from None

    def action(self, id: str, *, source=None, check_session=None):
        if type(id) is not str or id not in ACTIONS:
            raise BackendError("unknown_action")
        with self._lock:
            if self._task_view_owner is not None:
                raise BackendError("cleanup_unconfirmed")
            if id in ("window.switch_app", "keyboard.escape"):
                return self._call(lambda n: self._task_view_action(n, id, source, check_session))
            if id in ("keyboard.enter", "pointer.click.left"):
                self._task_view = None  # Selecting a thumbnail ends our right to restore focus.
            if id in _MOVES:
                dx, dy = _MOVES[id]
                return self.move(dx * _POINTER_STEP, dy * _POINTER_STEP)
            if id in _CLICKS:
                key = _CLICKS[id]
                if key == "left" and self._left:
                    raise BackendError("input_already_held")
                return self._call(lambda n: n.send_mouse_button_click(key))
            if id == "keyboard.shift_enter":
                return self._call(
                    lambda n: n.send_shift_enter()
                    if callable(getattr(n, "send_shift_enter", None))
                    else n.send_key_combo_tap(_TAPS[id])
                )
            if id in _TAPS:
                return self._call(lambda n: n.send_key_combo_tap(_TAPS[id]))
            result = self._call(lambda n: n.minimize_foreground_window())
            if result != "minimized":
                raise BackendError("window_not_minimized")

    def new_owned_pointer(self):
        import os

        if os.environ.get("CLICKPILOT_W2_CANDIDATE") != "1":
            return None
        from motedeck.cursor_ledger import _WinApi
        from motedeck.pointer_candidate import OwnedAbsolutePointer

        return OwnedAbsolutePointer(_WinApi())

    def run_owned_pointer(self, operation):
        with self._lock:
            return self._call(lambda _native: operation())

    def move(self, dx: int, dy: int):
        _position(dx, dy, _MAX_MOVE)
        if dx or dy:
            with self._lock:
                self._call(lambda n: n.send_mouse_move_pixels(dx, dy))

    def scroll(self, dx: int, dy: int):
        _position(dx, dy, _MAX_SCROLL)
        # Protocol coordinates follow pointer convention: down/right positive.
        frames = []
        if dy:
            frames.append((_WHEEL, -dy * _WHEEL_DELTA))
        if dx:
            frames.append((_HWHEEL, dx * _WHEEL_DELTA))
        if frames:
            with self._lock:
                submitted = self._call(lambda n: n._real_send_mouse_input_batch(frames))
                from motedeck.cursor_ledger import record_wheel_submission

                record_wheel_submission(dx, dy, frames, submitted)
                if submitted != len(frames):
                    raise BackendError("delivery_failed")

    @property
    def cleanup_pending(self):
        with self._lock:
            return self._left

    def button(self, key: str, down: bool):
        if key != "left" or type(down) is not bool:
            raise BackendError("invalid_button")
        with self._lock:
            if down:
                if self._left:
                    raise BackendError("input_already_held")
                try:
                    self._call(lambda n: n.send_mouse_button_down("left"))
                except BackendError as exc:
                    if exc.code == "cleanup_unconfirmed":
                        self._left = True
                    raise
                self._left = True
            elif self._left:
                self._call(lambda n: n.send_mouse_button_up("left"))
                self._left = False
