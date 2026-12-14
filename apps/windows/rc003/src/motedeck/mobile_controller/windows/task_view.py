"""Identify the native Windows Task View and restore focus after cancellation."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import time
import traceback


class ControlUnavailable(RuntimeError):
    """The native task view could not be opened in the current desktop."""


def _user32():
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    user.FindWindowW.restype = wintypes.HWND
    user.GetShellWindow.argtypes = ()
    user.GetShellWindow.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.GetForegroundWindow.argtypes = ()
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.IsIconic.argtypes = (wintypes.HWND,)
    return user


def _identity(user, hwnd):
    pid = wintypes.DWORD()
    thread = user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return (hwnd, pid.value, thread)


def _class_name(user, hwnd):
    name = ctypes.create_unicode_buffer(80)
    user.GetClassNameW(hwnd, name, len(name))
    return name.value


@dataclass(frozen=True)
class OpenView:
    hwnd: int
    tray: int
    shell_pid: int
    origin: tuple

    def visible(self):
        user = _user32()
        return (user.GetForegroundWindow() == self.hwnd and
                _identity(user, self.hwnd)[1] == self.shell_pid and
                _class_name(user, self.hwnd) in _VIEW_CLASSES)


_VIEW_CLASSES = {"XamlExplorerHostIslandWindow", "MultitaskingViewFrame"}




def _with_automation(operation):
    import comtypes
    from comtypes.client import CreateObject, GetModule

    owns_com = False
    try:
        try:
            comtypes.CoInitializeEx(0)
            owns_com = True
        except OSError as exc:
            # comtypes may already have initialized its first importer as STA.
            if (getattr(exc, "winerror", 0) or 0) & 0xffffffff != 0x80010106:
                raise
        api = GetModule("UIAutomationCore.dll")
        client = CreateObject(api.CUIAutomation8, interface=api.IUIAutomation2)
        try:
            client.ConnectionTimeout = 750
            client.TransactionTimeout = 1000
            return operation(client, api)
        except Exception as exc:
            # Tracebacks retain the provider proxies in completed callback frames.
            traceback.clear_frames(exc.__traceback__)
            raise
        finally:
            del client
    finally:
        if owns_com:
            comtypes.CoUninitialize()


def open_task_view(require_desktop, owner):
    user = _user32()
    tray = user.FindWindowW("Shell_TrayWnd", None)
    pid = _identity(user, user.GetShellWindow())[1]
    if not tray or not pid or _identity(user, tray)[1] != pid:
        raise ControlUnavailable()
    origin = _identity(user, user.GetForegroundWindow())
    if not all(origin) or (origin[1] == pid and _class_name(user, origin[0]) in _VIEW_CLASSES):
        raise ControlUnavailable()
    hwnd = owner.activate(require_desktop, origin)
    if not hwnd:
        raise ControlUnavailable()
    opened = OpenView(hwnd, tray, pid, origin)
    if not opened.visible():
        raise ControlUnavailable()
    return opened


def restore_after_escape(view, require_desktop):
    # Task View can return focus to the taskbar after Esc. Only restore the
    # captured window if the shell still owns focus; respect a user's selection.
    user = _user32()
    hwnd, pid, thread = view.origin
    if not hwnd or not pid or not thread or hwnd in (view.tray, view.hwnd):
        return
    deadline = time.monotonic() + .55
    while time.monotonic() < deadline:
        foreground = user.GetForegroundWindow()
        if foreground == view.tray:
            break
        if foreground and foreground != view.hwnd and (
            _identity(user, foreground)[1] != view.shell_pid or
            _class_name(user, foreground) != "Windows.UI.Input.InputSite.WindowClass"
        ):
            return
        time.sleep(.015)
    else:
        return

    def restore(client, _):
        target = client.ElementFromHandle(hwnd)
        if target.CurrentProcessId != pid:
            return
        require_desktop()
        if (_identity(user, hwnd) == view.origin
                and user.IsWindowVisible(hwnd) and not user.IsIconic(hwnd)
                and user.GetForegroundWindow() == view.tray
                and _identity(user, view.tray)[1] == view.shell_pid):
            target.SetFocus()

    _with_automation(restore)
