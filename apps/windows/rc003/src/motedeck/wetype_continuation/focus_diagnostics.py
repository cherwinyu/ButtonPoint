"""Read GUI metadata on voice events. No hooks, screen images or window titles."""
import ctypes
from ctypes import wintypes
from functools import lru_cache
import sys

from .commit_witness import GuiThreadInfo


class _CursorInfo(ctypes.Structure):
    # Windows requires the complete structure. Only flags is inspected.
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("cursor", wintypes.HANDLE), ("position", wintypes.POINT)]


WM_IME_CONTROL = 0x0283
IMC_GETOPENSTATUS = 5
IME_QUERY_TIMEOUT_MS = 25


@lru_cache(maxsize=1)
def _user32():
    if sys.platform != "win32":
        return None
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetForegroundWindow.argtypes = []
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetClassNameW.restype = ctypes.c_int
    user.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GuiThreadInfo)]
    user.GetGUIThreadInfo.restype = wintypes.BOOL
    user.GetCursorInfo.argtypes = [ctypes.POINTER(_CursorInfo)]
    user.GetCursorInfo.restype = wintypes.BOOL
    user.GetKeyboardLayout.argtypes = [wintypes.DWORD]
    user.GetKeyboardLayout.restype = wintypes.HANDLE
    user.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    user.SendMessageTimeoutW.restype = wintypes.LPARAM
    return user


@lru_cache(maxsize=1)
def _default_ime_window():
    imm = ctypes.WinDLL("imm32")
    imm.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
    imm.ImmGetDefaultIMEWnd.restype = wintypes.HWND
    return imm.ImmGetDefaultIMEWnd


def _ime_state(user, window, thread, focus):
    layout = user.GetKeyboardLayout(thread)
    ime = _default_ime_window()(focus)
    value = ctypes.c_size_t()
    read = ime and user.SendMessageTimeoutW(
        ime, WM_IME_CONTROL, IMC_GETOPENSTATUS, 0,
        0x22,  # SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT
        IME_QUERY_TIMEOUT_MS, ctypes.byref(value),
    )
    after = GuiThreadInfo(size=ctypes.sizeof(GuiThreadInfo))
    if (window != user.GetForegroundWindow() or not user.GetGUIThreadInfo(thread, ctypes.byref(after))
            or after.focus != focus or layout != user.GetKeyboardLayout(thread)):
        return None, None
    return layout or None, bool(value.value) if read and value.value in (0, 1) else None


def snapshot(expected=None, *, sample_ime=False):
    """Return loggable metadata. None means unknown. expected is (window, pid, focus).

    Cursor flags refer to the system mouse pointer. Caret flags refer only to
    the native Windows text caret and can be absent in editable Chromium views.
    """
    fields = dict.fromkeys((
        "foreground_pid", "foreground_class", "foreground_stable", "same_foreground",
        "same_focus", "has_keyboard_focus", "in_menu", "in_move_size", "has_mouse_capture",
        "has_native_caret", "native_caret_in_focus", "cursor_showing", "cursor_suppressed",
    ))
    if sample_ime:
        fields.update(keyboard_layout=None, ime_open=None)
    try:
        user = _user32()
        if user is None:
            return fields
        cursor = _CursorInfo(size=ctypes.sizeof(_CursorInfo))
        if user.GetCursorInfo(ctypes.byref(cursor)) and cursor.flags in (0, 1, 2):
            fields["cursor_showing"] = cursor.flags == 1
            fields["cursor_suppressed"] = cursor.flags == 2
        window = user.GetForegroundWindow()
        if not window:
            return fields
        pid = wintypes.DWORD()
        thread = user.GetWindowThreadProcessId(window, ctypes.byref(pid))
        name = ctypes.create_unicode_buffer(256)
        has_class = user.GetClassNameW(window, name, len(name))
        gui = GuiThreadInfo(size=ctypes.sizeof(GuiThreadInfo))
        has_gui = thread and user.GetGUIThreadInfo(thread, ctypes.byref(gui))
        fields["foreground_stable"] = window == user.GetForegroundWindow()
        if not fields["foreground_stable"]:
            return fields
        fields["foreground_pid"] = pid.value or None
        if has_class:
            fields["foreground_class"] = "".join(c if c.isprintable() else "?" for c in name.value)
        if expected and pid.value:
            fields["same_foreground"] = (window, pid.value) == expected[:2]
        if has_gui:
            fields.update(
                has_keyboard_focus=bool(gui.focus),
                in_menu=bool(gui.flags & 0x1C or gui.menu),
                in_move_size=bool(gui.flags & 0x02),
                has_mouse_capture=bool(gui.capture),
                has_native_caret=bool(gui.caret),
                native_caret_in_focus=bool(gui.caret and gui.caret == gui.focus),
            )
            if expected and expected[2] and fields["same_foreground"] is not None:
                fields["same_focus"] = fields["same_foreground"] and gui.focus == expected[2]
            if sample_ime and fields["same_focus"]:
                fields["keyboard_layout"], fields["ime_open"] = _ime_state(user, window, thread, gui.focus)
    except Exception:
        # Diagnostics are best effort and must never disturb the delivery path.
        pass
    return fields
