"""Windows taskbar identity for the private ButtonPoint desktop process.

The process is pythonw.exe, so the taskbar would otherwise show "Python".
This module sets an AppUserModelID, a user-visible relaunch name, and
taskbar visibility before/after the Qt window is created. It does not change
config folder names or official MoteDeck paths.
"""

from __future__ import annotations

import ctypes
from contextlib import contextmanager
from ctypes import POINTER, Structure, byref, c_void_p, sizeof, wintypes

# Windows HRESULT is a signed 32-bit value, including on LP64 hosts.
HRESULT = ctypes.c_int32
import os
from pathlib import Path
import sys
import subprocess
from typing import Optional


AUMID = "CherwinYu.ClickPilot"
DISPLAY_NAME = "ButtonPoint"

_GWL_EXSTYLE = -20
_WS_EX_APPWINDOW = 0x00040000
_WS_EX_TOOLWINDOW = 0x00000080
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_VT_LPWSTR = 31

# {9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}
_FMTID_APPUSERMODEL = (
    0x9F4C2855,
    0x9F79,
    0x4B39,
    (0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3),
)
_PID_RELAUNCH_COMMAND = 2
_PID_RELAUNCH_ICON = 3
_PID_RELAUNCH_DISPLAY = 4
_PID_APPUSERMODEL_ID = 5

_IID_IPROPERTYSTORE = "{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}"
_CLSID_TASKBARLIST = "{56FDF344-FD6D-11D0-958A-006097C9A090}"
_IID_ITASKBARLIST = "{56FDF342-FD6D-11D0-958A-006097C9A090}"
_IID_ITASKBARLIST3 = "{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}"


class _GUID(Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]

    @classmethod
    def from_string(cls, value: str) -> "_GUID":
        hexpart = value.strip("{}").replace("-", "")
        data4 = (wintypes.BYTE * 8)(*[int(hexpart[i : i + 2], 16) for i in range(16, 32, 2)])
        return cls(
            int(hexpart[0:8], 16),
            int(hexpart[8:12], 16),
            int(hexpart[12:16], 16),
            data4,
        )


class _PROPERTYKEY(Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


class _PROPVARIANT(Structure):
    # 24 bytes on 64-bit Windows
    _fields_ = [
        ("vt", wintypes.USHORT),
        ("reserved1", wintypes.USHORT),
        ("reserved2", wintypes.USHORT),
        ("reserved3", wintypes.USHORT),
        ("pwszVal", ctypes.c_void_p),
        ("pad", ctypes.c_void_p),
    ]


def _appusermodel_key(pid: int) -> _PROPERTYKEY:
    data4 = (wintypes.BYTE * 8)(*_FMTID_APPUSERMODEL[3])
    return _PROPERTYKEY(
        _GUID(_FMTID_APPUSERMODEL[0], _FMTID_APPUSERMODEL[1], _FMTID_APPUSERMODEL[2], data4),
        pid,
    )


def _desktop_launcher() -> Optional[Path]:
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME")
    if not home:
        return None
    desktop = Path(home) / "Desktop"
    for name in ("ButtonPoint.exe", "ClickPilot.exe"):
        path = desktop / name
        if path.is_file():
            return path
    return None


def _relaunch_command() -> str:
    """Pin/relaunch the running distribution, never an unrelated desktop copy."""
    if getattr(sys, "frozen", False):
        return subprocess.list2cmdline([sys.executable, "--settings"])
    launcher = Path(__file__).resolve().parents[1] / "launcher.py"
    pythonw = Path(sys.prefix) / "Scripts" / "pythonw.exe"
    executable = str(pythonw) if pythonw.is_file() else sys.executable
    return subprocess.list2cmdline([executable, str(launcher), "--settings"])


def set_process_app_user_model_id(*, platform: Optional[str] = None) -> bool:
    """Call before QGuiApplication and any HWND is created."""

    current = sys.platform if platform is None else platform
    if current != "win32":
        return False
    try:
        shell32 = ctypes.WinDLL("shell32")
        func = shell32.SetCurrentProcessExplicitAppUserModelID
        func.argtypes = (wintypes.LPCWSTR,)
        func.restype = HRESULT
        return int(func(AUMID)) == 0
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def apply_application_display_name(app: object) -> bool:
    """Set the user-visible Qt display name without changing QSettings keys."""

    try:
        setter = getattr(app, "setApplicationDisplayName", None)
        if not callable(setter):
            return False
        setter(DISPLAY_NAME)
        return True
    except (AttributeError, TypeError, ValueError):
        return False


def _window_api():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    getter = user32.GetWindowLongPtrW
    setter = user32.SetWindowLongPtrW
    getter.argtypes = (wintypes.HWND, ctypes.c_int)
    getter.restype = ctypes.c_ssize_t
    setter.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
    setter.restype = ctypes.c_ssize_t
    user32.IsWindow.argtypes = (wintypes.HWND,)
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, POINTER(ctypes.c_uint32))
    user32.GetWindowThreadProcessId.restype = ctypes.c_uint32
    user32.SetWindowPos.argtypes = (
        wintypes.HWND,
        c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    )
    user32.SetWindowPos.restype = wintypes.BOOL
    return user32


def _owned_window(user32, hwnd: int) -> bool:
    if hwnd <= 0 or not user32.IsWindow(wintypes.HWND(hwnd)):
        return False
    pid = ctypes.c_uint32()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), byref(pid))
    return pid.value == os.getpid()


def _taskbar_style(style: int, show_in_taskbar: bool) -> int:
    if show_in_taskbar:
        return (style | _WS_EX_APPWINDOW) & ~_WS_EX_TOOLWINDOW
    return (style | _WS_EX_TOOLWINDOW) & ~_WS_EX_APPWINDOW


def _write_exstyle(user32, hwnd: int, style: int) -> bool:
    user32.SetWindowLongPtrW(wintypes.HWND(hwnd), _GWL_EXSTYLE, style)
    updated = int(user32.GetWindowLongPtrW(wintypes.HWND(hwnd), _GWL_EXSTYLE)) == style
    refreshed = user32.SetWindowPos(
        wintypes.HWND(hwnd),
        None,
        0,
        0,
        0,
        0,
        _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
    )
    return updated and bool(refreshed)


def _set_ex_appwindow(hwnd: int, show_in_taskbar: bool = True) -> bool:
    user32 = _window_api()
    if not _owned_window(user32, hwnd):
        return False
    style = int(user32.GetWindowLongPtrW(wintypes.HWND(hwnd), _GWL_EXSTYLE))
    return _write_exstyle(user32, hwnd, _taskbar_style(style, show_in_taskbar))


@contextmanager
def _taskbar_list(iid_string):
    """Balance COM initialization and release the Shell interface on this thread."""
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.argtypes = (c_void_p, ctypes.c_uint32)
    ole32.CoInitializeEx.restype = HRESULT
    ole32.CoUninitialize.argtypes = ()
    ole32.CoUninitialize.restype = None
    ole32.CoCreateInstance.argtypes = (POINTER(_GUID), c_void_p, ctypes.c_uint32,
                                     POINTER(_GUID), POINTER(c_void_p))
    ole32.CoCreateInstance.restype = HRESULT
    initialized = int(ole32.CoInitializeEx(None, 2))
    if initialized < 0 and initialized != -2147417850:  # RPC_E_CHANGED_MODE
        raise OSError("Could not initialize the taskbar interface")
    obj = c_void_p()
    release = None
    try:
        clsid = _GUID.from_string(_CLSID_TASKBARLIST)
        iid = _GUID.from_string(iid_string)
        if int(ole32.CoCreateInstance(byref(clsid), None, 1, byref(iid), byref(obj))) != 0 or not obj.value:
            raise OSError("Could not create the taskbar interface")
        table = ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
        release = ctypes.WINFUNCTYPE(ctypes.c_uint32, c_void_p)(table[2])
        initialize = ctypes.WINFUNCTYPE(HRESULT, c_void_p)(table[3])
        if int(initialize(obj)) != 0:
            raise OSError("Could not initialize the taskbar list")
        yield obj, table
    finally:
        try:
            if release is not None:
                release(obj)
        finally:
            if initialized >= 0:
                ole32.CoUninitialize()


@contextmanager
def _taskbar_button_writer():
    with _taskbar_list(_IID_ITASKBARLIST) as (obj, table):
        add = ctypes.WINFUNCTYPE(HRESULT, c_void_p, wintypes.HWND)(table[4])
        remove = ctypes.WINFUNCTYPE(HRESULT, c_void_p, wintypes.HWND)(table[5])
        yield lambda hwnd, show: int((add if show else remove)(obj, wintypes.HWND(hwnd))) == 0


def set_skin_taskbar_badge(hwnd: int, icon_path: Path | None) -> bool:
    """Set or clear the decorative overlay of our own running taskbar button."""
    if sys.platform != "win32":
        return False
    icon = None
    try:
        user32 = _window_api()
        if not _owned_window(user32, hwnd):
            return False
        if icon_path is not None:
            load = user32.LoadImageW
            load.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                             ctypes.c_int, ctypes.c_int, wintypes.UINT)
            load.restype = wintypes.HICON
            user32.DestroyIcon.argtypes = (wintypes.HICON,)
            user32.DestroyIcon.restype = wintypes.BOOL
            dpi = getattr(user32, "GetDpiForWindow", None)
            if dpi is not None:
                dpi.argtypes = (wintypes.HWND,)
                dpi.restype = wintypes.UINT
            size = max(16, round(16 * (dpi(hwnd) if dpi else 96) / 96))
            icon = load(None, str(icon_path), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            if not icon:
                return False
        with _taskbar_list(_IID_ITASKBARLIST3) as (obj, table):
            overlay = ctypes.WINFUNCTYPE(
                HRESULT, c_void_p, wintypes.HWND, wintypes.HICON, wintypes.LPCWSTR,
            )(table[18])
            return int(overlay(obj, hwnd, icon, "ButtonPoint skin badge" if icon else None)) == 0
    except (AttributeError, OSError, TypeError, ValueError, ctypes.ArgumentError):
        return False
    finally:
        if icon:
            user32.DestroyIcon(icon)


def set_window_taskbar_visibility(
    hwnd: int, show_in_taskbar: bool, *, platform: Optional[str] = None
) -> bool:
    """Change only this process's taskbar button; never hide or recreate the HWND."""
    current = sys.platform if platform is None else platform
    if current != "win32":
        return False
    try:
        hwnd = int(hwnd)
        user32 = _window_api()
        if not _owned_window(user32, hwnd):
            return False
        style = int(user32.GetWindowLongPtrW(wintypes.HWND(hwnd), _GWL_EXSTYLE))
        visible = bool(user32.IsWindowVisible(wintypes.HWND(hwnd)))
        previous_button = visible and not bool(style & _WS_EX_TOOLWINDOW)
        with _taskbar_button_writer() as write_button:
            try:
                if not _write_exstyle(user32, hwnd, _taskbar_style(style, bool(show_in_taskbar))):
                    raise OSError("Taskbar style update failed")
                # A window hidden to the tray must never gain a ghost taskbar button.
                if not write_button(hwnd, visible and bool(show_in_taskbar)):
                    raise OSError("Taskbar button update failed")
                return True
            except (OSError, TypeError, ValueError):
                _write_exstyle(user32, hwnd, style)
                write_button(hwnd, previous_button)
                return False
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def _set_hwnd_relaunch_props(
    hwnd: int,
    *,
    icon_path: Optional[str],
) -> bool:
    shell32 = ctypes.WinDLL("shell32")
    ole32 = ctypes.WinDLL("ole32")
    get_store = shell32.SHGetPropertyStoreForWindow
    get_store.argtypes = (wintypes.HWND, POINTER(_GUID), POINTER(c_void_p))
    get_store.restype = HRESULT
    prop_clear = ole32.PropVariantClear
    prop_clear.argtypes = (POINTER(_PROPVARIANT),)
    prop_clear.restype = HRESULT

    store = c_void_p()
    iid = _GUID.from_string(_IID_IPROPERTYSTORE)
    hr = get_store(wintypes.HWND(hwnd), byref(iid), byref(store))
    if hr != 0 or not store.value:
        return False

    # IPropertyStore vtable: QI, AddRef, Release, GetCount, GetAt, GetValue, SetValue, Commit
    vptr = ctypes.cast(store, POINTER(c_void_p))
    vtbl = ctypes.cast(vptr[0], POINTER(c_void_p))
    SetValue = ctypes.WINFUNCTYPE(
        HRESULT, c_void_p, POINTER(_PROPERTYKEY), POINTER(_PROPVARIANT)
    )(vtbl[6])
    Commit = ctypes.WINFUNCTYPE(HRESULT, c_void_p)(vtbl[7])
    Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(vtbl[2])

    values = [
        (_PID_APPUSERMODEL_ID, AUMID),
        (_PID_RELAUNCH_DISPLAY, DISPLAY_NAME),
        (_PID_RELAUNCH_COMMAND, _relaunch_command()),
    ]
    if icon_path:
        values.append((_PID_RELAUNCH_ICON, icon_path))
    elif getattr(sys, "frozen", False):
        values.append((_PID_RELAUNCH_ICON, f"{sys.executable},0"))

    ok = True
    kept = []
    try:
        for pid, text in values:
            buf = ctypes.create_unicode_buffer(text)
            kept.append(buf)
            pv = _PROPVARIANT()
            pv.vt = _VT_LPWSTR
            pv.pwszVal = ctypes.cast(buf, c_void_p).value
            key = _appusermodel_key(pid)
            if SetValue(store, byref(key), byref(pv)) != 0:
                ok = False
            # Do not PropVariantClear: we did not CoTaskMemAlloc the string.
        if Commit(store) != 0:
            ok = False
    except (OSError, TypeError, ValueError):
        ok = False
    finally:
        try:
            Release(store)
        except (OSError, TypeError, ValueError):
            pass
    return ok


def apply_taskbar_app_identity(
    window: object,
    *,
    icon_path: Optional[str] = None,
    show_in_taskbar: bool = True,
    platform: Optional[str] = None,
) -> bool:
    """Mark the already-created Qt window as ButtonPoint on the taskbar."""

    current = sys.platform if platform is None else platform
    if current != "win32":
        return False
    try:
        hwnd = int(window.winId())  # type: ignore[attr-defined]
        if not _set_ex_appwindow(hwnd, show_in_taskbar):
            return False
        return _set_hwnd_relaunch_props(hwnd, icon_path=icon_path)
    except (AttributeError, OSError, TypeError, ValueError):
        return False
