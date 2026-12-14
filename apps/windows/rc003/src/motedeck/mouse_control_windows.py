# Copyright (C) 2026 MoteDeck contributors
# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""Windows process port for the mouse-control supervisor.

Uses documented Toolhelp, OpenMutex, creation-bound Job Objects and
SendInput. Managed shutdown uses the owned Job, never a global exit chord. It does not call taskkill, does not open winlogon, and does
not change UIAccess itself. Mousemaster performs its own documented
``--windows-ui-access-respawn=true`` relaunch.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes

from . import win32_input
from .mouse_control import EXIT_COMBO_VKS, EXECUTABLE_NAME, ProcessInfo
from .owned_job_windows import OwnedJob

_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_ERROR_FILE_NOT_FOUND = 2
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_CREATE_NEW_CONSOLE = 0x00000010
_CREATE_NO_WINDOW = 0x08000000
_MAX_PATH = 260
_STILL_ACTIVE = 259
_LAST_WAKE_TIME = 14  # POWER_INFORMATION_LEVEL.LastWakeTime
_LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800


def classify_query(opened: bool, exit_code: int | None) -> int | None:
    """Return None when the process is still running, otherwise an exit code.

    Failure to open the pid is not "still running". That mistake kept a dead
    engine looking alive, and the following TerminateProcess then raised and
    stopped the supervisor thread.
    """

    if not opened or exit_code is None:
        return 1
    if int(exit_code) == _STILL_ACTIVE:
        return None
    return int(exit_code)


def sendinput_struct_size() -> int:
    """Documented INPUT size: 40 bytes on 64-bit Windows, 28 on 32-bit."""

    return 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28


class _ProcessEntry32W(ctypes.Structure):
    _fields_ = (
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * _MAX_PATH),
    )


class _MouseInput(ctypes.Structure):
    # ULONG_PTR-sized extra info. The union must be as large as MOUSEINPUT
    # or SendInput rejects the buffer (28 bytes on x86, 40 on x64).
    _fields_ = (
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_void_p),
    )


class _KeybdInput(ctypes.Structure):
    _fields_ = (
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_void_p),
    )


class _HardwareInput(ctypes.Structure):
    _fields_ = (
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    )


class _InputUnion(ctypes.Union):
    _fields_ = (
        ("mi", _MouseInput),
        ("ki", _KeybdInput),
        ("hi", _HardwareInput),
    )


class _Input(ctypes.Structure):
    _fields_ = (("type", ctypes.c_uint32), ("union", _InputUnion))


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _user32():
    return ctypes.WinDLL("user32", use_last_error=True)


class WindowsProcessPort:
    """Launch and observe mousemaster.exe. Terminate only a handle we still hold."""

    requires_input_owner = True

    def __init__(self) -> None:
        self._job = None

    def cursor_available(self) -> bool:
        """Match Mousemaster's startup dependency without recording the position."""
        return win32_input.input_desktop_available()

    def last_wake_at(self) -> float | None:
        """Best-effort Unix timestamp from the last wake's interrupt-time count."""
        try:
            power = ctypes.WinDLL("powrprof.dll", winmode=_LOAD_LIBRARY_SEARCH_SYSTEM32)
            query = power.CallNtPowerInformation
            query.argtypes = (ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                              ctypes.c_void_p, wintypes.ULONG)
            query.restype = ctypes.c_long
            wake = ctypes.c_ulonglong()
            if query(_LAST_WAKE_TIME, None, 0, ctypes.byref(wake), ctypes.sizeof(wake)) != 0:
                return None
            ticks = _kernel32().GetTickCount64
            ticks.argtypes = ()
            ticks.restype = ctypes.c_ulonglong
            # GetTickCount64 and LastWakeTime both include time spent asleep.
            current = ticks() * 10_000
            if 0 < wake.value <= current:
                return round(time.time() - (current - wake.value) / 10_000_000, 3)
        except (OSError, AttributeError):
            pass
        return None

    def command_line(self, pid: int) -> str | None:
        """Command lines of other processes are not read.

        Toolhelp does not include them. ``NtQueryInformationProcess`` is not
        a documented API for this build, so callers must treat None as
        "unknown" rather than "not the UIAccess child".
        """

        del pid
        return None

    def has_kill_handle(self, pid: int) -> bool:
        return bool(self._job and pid in self._job.handles)

    def is_owned(self, pid: int) -> bool:
        return bool(self._job and self._job.contains(pid))

    def adopt(self, pid: int) -> None:
        if not self._job:
            raise OSError("No owned job")
        self._job.adopt(pid)

    def snapshot(self) -> list[ProcessInfo]:
        if sys.platform != "win32":
            raise OSError("process snapshot is only available on Windows")
        kernel32 = _kernel32()
        kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_ProcessEntry32W),
        )
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_ProcessEntry32W),
        )
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            raise OSError("无法枚举进程。")
        found: list[ProcessInfo] = []
        try:
            entry = _ProcessEntry32W()
            entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
            if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
                return []
            while True:
                name = entry.szExeFile.split("\0", 1)[0]
                if name.casefold() == EXECUTABLE_NAME:
                    found.append(
                        ProcessInfo(
                            pid=int(entry.th32ProcessID),
                            image_name=name,
                            parent_pid=int(entry.th32ParentProcessID),
                        )
                    )
                entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
                if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
        finally:
            kernel32.CloseHandle(snapshot)
        return found

    def spawn(self, argv: list[str], cwd: str, hide_console: bool = True) -> int:
        if self._job:
            if self._job.active_count():
                raise OSError("Previous owned job still has active processes")
            self._job.close()
            self._job = None
        self._job = OwnedJob()
        return self._job.spawn(argv, cwd, hide_console)

    def poll(self, pid: int) -> int | None:
        if not self._job:
            raise OSError("No owned job")
        return self._job.poll(pid)

    def terminate(self, pid: int) -> None:
        if not self.is_owned(pid):
            raise OSError("Refusing termination of external process")
        self._job.terminate()

    def owned_active_count(self) -> int:
        return self._job.active_count() if self._job else 0

    def stop_owned(self) -> None:
        if self._job:
            self._job.terminate()
            self._job.close()
            self._job = None

    def mutex_exists(self, name: str) -> bool | None:
        if sys.platform != "win32":
            raise OSError("mutex probe is only available on Windows")
        kernel32 = _kernel32()
        kernel32.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.OpenMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenMutexW(_SYNCHRONIZE, False, name)
        if handle:
            kernel32.CloseHandle(handle)
            return True
        error = ctypes.get_last_error()
        if error == _ERROR_FILE_NOT_FOUND:
            return False
        return None

    def send_exit_combo(self) -> None:
        if sys.platform != "win32":
            raise OSError("退出组合键只能在 Windows 上发送。")
        events = []
        for vk in EXIT_COMBO_VKS:
            events.append(_key_event(vk, up=False))
        for vk in reversed(EXIT_COMBO_VKS):
            events.append(_key_event(vk, up=True))
        array = (_Input * len(events))(*events)
        user32 = _user32()
        user32.SendInput.argtypes = (
            wintypes.UINT,
            ctypes.POINTER(_Input),
            ctypes.c_int,
        )
        user32.SendInput.restype = wintypes.UINT
        sent = int(user32.SendInput(len(events), array, ctypes.sizeof(_Input)))
        if sent != len(events):
            # A short write can leave Ctrl/Alt/Shift down. Always send the ups.
            ups = [_key_event(vk, up=True) for vk in reversed(EXIT_COMBO_VKS)]
            up_array = (_Input * len(ups))(*ups)
            user32.SendInput(len(ups), up_array, ctypes.sizeof(_Input))
            raise OSError("退出组合键没有完整送达。")

    def _open_process(self, access: int, pid: int):
        kernel32 = _kernel32()
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        return kernel32.OpenProcess(access, False, int(pid))

    def _exit_code(self, handle) -> int | None:
        kernel32 = _kernel32()
        kernel32.GetExitCodeProcess.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return None
        return int(code.value)

    def _close_handle(self, handle) -> None:
        kernel32 = _kernel32()
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(handle)


def _key_event(vk: int, *, up: bool) -> _Input:
    flags = _KEYEVENTF_KEYUP if up else 0
    event = _Input()
    event.type = _INPUT_KEYBOARD
    event.union.ki = _KeybdInput(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    return event
