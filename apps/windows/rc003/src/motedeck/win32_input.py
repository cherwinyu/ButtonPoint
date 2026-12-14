"""Real Win32 input for ordinary actions and the voice shortcut.

Windows-only. Kept as thin as possible and separated from win32_keys.py's
pure VK-code resolution so the mapping logic stays unit-testable everywhere
while only the actual syscall needs ctypes/user32.

Batching/rollback contract (fixed after XRBM-014 review RETRY P1 #4 - see
XRBM-014's independent review; extended by XRBM-019/XRBM-020 - see
XRBM-019's independent review): a multi-key combo is submitted to
``SendInput`` as a single batched call (one array, one syscall) rather than
one call per key, so there is only one narrow window in which a partial
delivery could happen at all. If ``SendInput`` reports it queued fewer
events than requested, the exact keys that *did* go down are immediately
released before the failure is raised. A generic exception raised by the
sender AFTER submission is treated the same way - delivery is unknown, not
"nothing landed" - so every key that may still be down gets its own
best-effort release attempt before the failure is raised too. This applies
to all three combo helpers, including the cleanup-path ``send_key_combo_up``:
its failures (partial or generic) are best-effort retried and then RAISED as
an observable ``OSError``, never swallowed - the sole exception is
``Win32InputUnavailableError`` ("not running on Windows"), a pre-submission
platform-availability signal re-raised as-is with no rollback attempted,
since nothing could have landed.

The exact ordinary mapping ``Win+L`` is the one exception: Windows exposes a
dedicated ``LockWorkStation`` operation, and successful input submission does
not prove that the shell actually locked the session. Production dispatch
therefore calls that operation directly instead of pretending the key batch
itself is an outcome check.

Testability: every public function accepts an optional ``_sender`` keyword
(a callable matching ``RawSender``) used only by tests. Production callers
never pass it, so the real ``ctypes``/``user32.SendInput`` path is used -
but tests/test_win32_input_batching.py can inject a fake sender that
simulates partial delivery and assert the exact rollback calls that result,
without needing ``ctypes.windll`` (which does not exist off Windows) at all.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Callable, List, Optional, Sequence, Tuple

from . import cursor_ledger, diagnostic_trace, raw_input_windows, voice_key_physicalizer_windows, win32_keys

VOICE_EVENT_EXTRA_INFO = voice_key_physicalizer_windows.VOICE_EVENT_EXTRA_INFO
_VOICE_EVENT_CONFIRM_TIMEOUT_SECONDS = 1.0
_VOICE_RELEASE_SETTLE_TIMEOUT_SECONDS = 0.08
_VOICE_RELEASE_SETTLE_POLL_SECONDS = 0.005
# Per-process provenance, not an authorization/security boundary. Keep outside
# the legacy voice-physicalizer marker namespace and within ULONG_PTR on x86.
_INPUT_EVENT_EXTRA_INFO = 0xA7000000 | int.from_bytes(os.urandom(3), "little")


def is_own_input_event(extra_info: int) -> bool:
    return int(extra_info) == _INPUT_EVENT_EXTRA_INFO

_diagnostic_trace: Optional[diagnostic_trace.DiagnosticTrace] = None


def set_diagnostic_trace(trace: Optional[diagnostic_trace.DiagnosticTrace]) -> None:
    """Attach the optional trace sink without changing input semantics."""

    global _diagnostic_trace
    _diagnostic_trace = trace
    try:
        from . import task_switcher_diagnostics
        task_switcher_diagnostics.register_sendinput_marker(_INPUT_EVENT_EXTRA_INFO)
        task_switcher_diagnostics.set_modifier_reader(_diagnostic_switcher_modifier_reader)
        if trace is None:
            task_switcher_diagnostics.unbind()
        else:
            task_switcher_diagnostics.bind(trace)
    except Exception:
        pass

_INPUT_KEYBOARD = 1
_INPUT_MOUSE = 0
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_SCANCODE = 0x0008
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_XDOWN = 0x0080
_MOUSEEVENTF_XUP = 0x0100
_XBUTTON1 = 0x0001
_XBUTTON2 = 0x0002
_VK_LBUTTON = 0x01
_VK_RBUTTON = 0x02
_VK_MBUTTON = 0x04
_VK_XBUTTON1 = 0x05
_VK_XBUTTON2 = 0x06

# Real x64 Win32 ``INPUT`` struct shape (fixed after XRBM-014 review round 2
# P1 #1: the union previously declared only ``KEYBDINPUT``, so
# ``ctypes.sizeof(INPUT)`` was smaller than the real ``sizeof(INPUT)``
# Windows expects in ``SendInput``'s ``cbSize`` argument - Microsoft
# documents that ``SendInput`` fails outright when ``cbSize`` does not match
# the real struct size. The real ``INPUT`` union is
# ``MOUSEINPUT | KEYBDINPUT | HARDWAREINPUT`` (``MOUSEINPUT`` is the largest
# member, which is what actually determines ``sizeof(INPUT)`` on x64), and
# ``dwExtraInfo`` is a ``ULONG_PTR`` (a pointer-*sized* integer, not a
# pointer-to-``ULONG``) - using a pointer type there previously happened to
# be the same width on x64 but was the wrong C type and would have been
# wrong on x86.
#
# ``ctypes.wintypes`` is importable on any OS (it defines plain ctypes
# aliases, no ``windll`` linkage) - but ``wintypes.DWORD``/``LONG`` are
# aliases for ``ctypes.c_ulong``/``c_long``, whose *width* tracks the HOST
# platform's C ``long`` (4 bytes on Windows' LLP64 model, but 8 bytes on
# 64-bit macOS/Linux's LP64 model). Using them here would make
# ``ctypes.sizeof()`` correct only when actually run on Windows. These
# fields are therefore declared with explicit fixed-width types
# (``c_uint32``/``c_int32``/``c_uint16``) that match the real Win32 ABI on
# every host - which is also what makes it possible to assert
# ``ctypes.sizeof(INPUT) == 40`` in a cross-platform test (see
# tests/test_win32_input_abi.py), not only a Windows-only one.
_ULONG_PTR = ctypes.c_size_t  # pointer-sized on every host/target pair this
# project supports (32-bit ULONG_PTR on x86 Windows, 64-bit on x64 Windows).


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("union", _INPUT_UNION)]

# Keys Windows treats as "extended" for SendInput purposes.
_EXTENDED_KEYS = frozenset(
    {
        win32_keys.VK_CODES[name]
        for name in (
            "pageup",
            "pagedown",
            "up",
            "down",
            "left",
            "right",
            "rctrl",
            "ralt",
            "win",
            "lwin",
            "rwin",
            "volume_mute",
            "volume_down",
            "volume_up",
        )
    }
)

# Keys whose physical identity needs an explicit choice. MapVirtualKey can
# return the keypad variant for navigation keys and SysRq for PrintScreen.
# Generic modifiers keep their left-side identity; directional modifiers keep
# their exact side. The boolean records the E0 extended prefix.
_PHYSICAL_SCAN_CODES = {
    win32_keys.VK_CODES["pageup"]: (0x49, True),
    win32_keys.VK_CODES["pagedown"]: (0x51, True),
    win32_keys.VK_CODES["up"]: (0x48, True),
    win32_keys.VK_CODES["down"]: (0x50, True),
    win32_keys.VK_CODES["left"]: (0x4B, True),
    win32_keys.VK_CODES["right"]: (0x4D, True),
    win32_keys.VK_CODES["home"]: (0x47, True),
    win32_keys.VK_CODES["end"]: (0x4F, True),
    win32_keys.VK_CODES["insert"]: (0x52, True),
    win32_keys.VK_CODES["delete"]: (0x53, True),
    win32_keys.VK_CODES["apps"]: (0x5D, True),
    win32_keys.VK_CODES["numpad_divide"]: (0x35, True),
    win32_keys.VK_CODES["print_screen"]: (0x37, True),
    win32_keys.VK_CODES["ctrl"]: (0x1D, False),
    win32_keys.VK_CODES["lctrl"]: (0x1D, False),
    win32_keys.VK_CODES["rctrl"]: (0x1D, True),
    win32_keys.VK_CODES["shift"]: (0x2A, False),
    win32_keys.VK_CODES["lshift"]: (0x2A, False),
    win32_keys.VK_CODES["rshift"]: (0x36, False),
    win32_keys.VK_CODES["alt"]: (0x38, False),
    win32_keys.VK_CODES["lalt"]: (0x38, False),
    win32_keys.VK_CODES["ralt"]: (0x38, True),
    win32_keys.VK_CODES["win"]: (0x5B, True),
    win32_keys.VK_CODES["rwin"]: (0x5C, True),
}

# Preserve the existing virtual-key delivery for consumer controls. Their
# mapped scan codes are not a compatibility guarantee for media commands.
_MULTIMEDIA_VK_CODES = frozenset(
    {
        win32_keys.VK_CODES[name]
        for name in (
            "volume_mute",
            "volume_down",
            "volume_up",
            "media_next",
            "media_previous",
            "media_stop",
            "media_play_pause",
            "browser_back",
            "browser_forward",
        )
    }
)

# The physical codes a real keyboard emits for those consumer controls. They
# are all E0-prefixed entries of scan-code set 1. SendInput keeps sending the
# virtual key (see _MULTIMEDIA_VK_CODES), but the Interception backend can only
# inject raw scan codes, so it needs these to reproduce the same key at all.
_MULTIMEDIA_SCAN_CODES = {
    win32_keys.VK_CODES["volume_mute"]: (0x20, True),
    win32_keys.VK_CODES["volume_down"]: (0x2E, True),
    win32_keys.VK_CODES["volume_up"]: (0x30, True),
    win32_keys.VK_CODES["media_next"]: (0x19, True),
    win32_keys.VK_CODES["media_previous"]: (0x10, True),
    win32_keys.VK_CODES["media_stop"]: (0x24, True),
    win32_keys.VK_CODES["media_play_pause"]: (0x22, True),
    win32_keys.VK_CODES["browser_back"]: (0x6A, True),
    win32_keys.VK_CODES["browser_forward"]: (0x69, True),
}

# A scan-only keypad digit follows NumLock and can become a navigation key.
# Keep the requested VK while adding its physical code to the event.
_NUMPAD_NUMERIC_VK_CODES = frozenset(
    [win32_keys.VK_CODES[f"numpad{digit}"] for digit in range(10)]
    + [win32_keys.VK_CODES["numpad_decimal"]]
)

RawSender = Callable[[Sequence[Tuple[int, bool]]], int]
MouseEvent = Tuple[int, int]
MouseSender = Callable[[Sequence[MouseEvent]], int]
MouseButtonDownQuery = Callable[[str], bool]
PhysicalKeyDownQuery = Callable[[int], bool]
VoiceSender = Callable[[int, bool], None]
WorkstationLockSender = Callable[[], bool]

_MOUSE_BUTTON_EVENTS = {
    "left": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP, 0),
    "right": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP, 0),
    "middle": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP, 0),
    "x1": (_MOUSEEVENTF_XDOWN, _MOUSEEVENTF_XUP, _XBUTTON1),
    "x2": (_MOUSEEVENTF_XDOWN, _MOUSEEVENTF_XUP, _XBUTTON2),
}

_MOUSE_BUTTON_VK_CODES = {
    "left": _VK_LBUTTON,
    "right": _VK_RBUTTON,
    "middle": _VK_MBUTTON,
    "x1": _VK_XBUTTON1,
    "x2": _VK_XBUTTON2,
}

_voice_backend: Optional[str] = None


class Win32InputUnavailableError(Exception):
    """Raised when SendInput is invoked on a non-Windows platform."""


def _require_live_input_allowed() -> None:
    if os.environ.get("RC003_DISABLE_LIVE_INPUT") == "1":
        raise Win32InputUnavailableError(
            "live Windows input is disabled for this process"
        )


class InputCleanupIncompleteError(OSError):
    """Raised when delivery failed and a compensating input-up could not be
    confirmed.

    Callers must retain enough state to retry a release later. Treating this
    as an ordinary delivery failure can strand Alt/Ctrl/Win logically down
    while the application forgets that it still owes cleanup.
    """


class MouseButtonInUseError(OSError):
    """Raised when a real mouse already owns the requested button."""


class PhysicalKeyInUseError(OSError):
    """Raised before injection when a real keyboard key already owns a VK."""


_linux_native_owner = None


def select_linux_backend(owner):
    """Select native input only for the guarded Linux runtime's lifetime."""
    global _linux_native_owner
    if not sys.platform.startswith("linux"):
        raise Win32InputUnavailableError("Linux input is not available on this platform")
    if _linux_native_owner is not None and _linux_native_owner is not owner:
        raise RuntimeError("another input runtime still owns the native backend")
    _linux_native_owner = owner


def release_linux_backend(owner):
    global _linux_native_owner
    if _linux_native_owner is not owner:
        raise RuntimeError("cannot release another input runtime's backend")
    _linux_native_owner = None


def _require_windows() -> None:
    if sys.platform != "win32":
        raise Win32InputUnavailableError(
            "SendInput key injection is only available on Windows"
        )


def _virtual_key_to_scan_code(vk: int) -> int:
    """Return a scan code with its E0 prefix, or 0 for a safe VK fallback."""
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    except Exception:
        return 0
    try:
        user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
        user32.MapVirtualKeyW.restype = wintypes.UINT
        # MAPVK_VK_TO_VSC_EX retains E0/E1. KEYEVENTF_EXTENDEDKEY represents
        # E0 only; special E1 sequences (such as Pause) retain VK delivery.
        scan_code = int(user32.MapVirtualKeyW(vk, 4))
        if scan_code & 0xFF and scan_code >> 8 in (0, 0xE0):
            return scan_code
        return 0
    except Exception:
        return 0


def physical_scan_code(vk: int) -> Optional[Tuple[int, bool]]:
    """Return ``(scan_code, is_extended)`` for one VK, or ``None``.

    Used by the optional Interception backend, which can only inject raw
    scan codes (never a bare virtual key). ``None`` means the key has no
    stable physical code and must stay on ``SendInput``.

    Consumer controls keep their virtual-key delivery in the ``SendInput``
    path (see ``_MULTIMEDIA_VK_CODES``) but still report the code a real
    keyboard emits, so the Interception backend can reproduce them too.
    """

    physical = _PHYSICAL_SCAN_CODES.get(vk)
    if physical is not None:
        return physical
    if vk in _MULTIMEDIA_VK_CODES:
        return _MULTIMEDIA_SCAN_CODES.get(vk)
    mapped = _virtual_key_to_scan_code(vk)
    if mapped:
        return (mapped & 0xFF, mapped >> 8 == 0xE0)
    return None


def _build_input_array(events: Sequence[Tuple[int, bool]]):
    array = (INPUT * len(events))()
    for index, (vk, key_up) in enumerate(events):
        flags = _KEYEVENTF_KEYUP if key_up else 0
        if vk in _EXTENDED_KEYS:
            flags |= _KEYEVENTF_EXTENDEDKEY
        physical_scan = _PHYSICAL_SCAN_CODES.get(vk)
        if physical_scan is None and vk not in _MULTIMEDIA_VK_CODES:
            mapped_scan = _virtual_key_to_scan_code(vk)
            if mapped_scan:
                physical_scan = (mapped_scan & 0xFF, mapped_scan >> 8 == 0xE0)
        if physical_scan is not None:
            scan_code, is_extended = physical_scan
            use_scan_code = vk not in _NUMPAD_NUMERIC_VK_CODES
            if use_scan_code:
                flags |= _KEYEVENTF_SCANCODE
            if is_extended:
                flags |= _KEYEVENTF_EXTENDEDKEY
            keybd_input = KEYBDINPUT(
                wVk=0 if use_scan_code else vk,
                wScan=scan_code,
                dwFlags=flags,
                time=0,
                dwExtraInfo=0,
            )
        else:
            keybd_input = KEYBDINPUT(
                wVk=vk,
                wScan=0,
                dwFlags=flags,
                time=0,
                dwExtraInfo=0,
            )
        array[index] = INPUT(type=_INPUT_KEYBOARD, union=_INPUT_UNION(ki=keybd_input))
    return array, INPUT


def _build_virtual_key_input_array(events: Sequence[Tuple[int, bool]]):
    """Build wVk-based keyboard events for a configured shortcut."""

    array = (INPUT * len(events))()
    for index, (vk, key_up) in enumerate(events):
        flags = _KEYEVENTF_KEYUP if key_up else 0
        if vk in _EXTENDED_KEYS:
            flags |= _KEYEVENTF_EXTENDEDKEY
        keybd_input = KEYBDINPUT(
            wVk=vk,
            wScan=0,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        )
        array[index] = INPUT(type=_INPUT_KEYBOARD, union=_INPUT_UNION(ki=keybd_input))
    return array, INPUT


def _build_mouse_input_array(events: Sequence[MouseEvent]):
    array = (INPUT * len(events))()
    for index, (flags, mouse_data) in enumerate(events):
        mouse_input = MOUSEINPUT(
            dx=0,
            dy=0,
            mouseData=ctypes.c_uint32(mouse_data).value,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        )
        array[index] = INPUT(type=_INPUT_MOUSE, union=_INPUT_UNION(mi=mouse_input))
    return array, INPUT


def _real_send_input_batch_with_builder(events, builder) -> int:
    """Submit one input batch using the requested INPUT-array builder."""

    _require_live_input_allowed()
    _require_windows()
    if not events:
        return 0

    array, input_type = builder(events)
    trace_events = []
    for item in array:
        if int(item.type) == _INPUT_KEYBOARD:
            keyboard = item.union.ki
            keyboard.dwExtraInfo = _INPUT_EVENT_EXTRA_INFO
            trace_events.append(
                {
                    "type": "keyboard",
                    "vk": int(keyboard.wVk),
                    "scan_code": int(keyboard.wScan),
                    "flags": int(keyboard.dwFlags),
                    "key_up": bool(int(keyboard.dwFlags) & _KEYEVENTF_KEYUP),
                    "extended": bool(
                        int(keyboard.dwFlags) & _KEYEVENTF_EXTENDEDKEY
                    ),
                    "unicode": bool(int(keyboard.dwFlags) & _KEYEVENTF_UNICODE),
                    "extra_info": int(keyboard.dwExtraInfo),
                }
            )
        else:
            mouse = item.union.mi
            mouse.dwExtraInfo = _INPUT_EVENT_EXTRA_INFO
            trace_events.append(
                {
                    "type": "mouse",
                    "flags": int(mouse.dwFlags),
                    "mouse_data": int(mouse.mouseData),
                    "extra_info": int(mouse.dwExtraInfo),
                }
            )
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    # Declared explicitly (XRBM-014 review round 2 P1 #8) rather than left at
    # ctypes defaults: without an explicit restype, ctypes assumes a 32-bit
    # ``int`` return, and without argtypes the pointer/size arguments are
    # marshaled less predictably on 64-bit Windows.
    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(input_type), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT
    # XRBM-018 RETRY 1 P1 #1: with ``argtypes`` declared as
    # ``POINTER(INPUT)`` (a pointer to one element), ctypes only accepts the
    # array instance itself here (it implicitly decays to a pointer to its
    # first element, exactly like a C array passed where a pointer is
    # expected) - ``ctypes.byref(array)`` instead produces a pointer *to the
    # array object* (a distinct, incompatible pointer type from ctypes' point
    # of view: ``LP_INPUT_Array_N``, not ``LP_INPUT``) and raises
    # ``ArgumentError`` before the call ever reaches Windows. ``byref()`` is
    # only correct for a pointer to a single instance, never to an array.
    started_ms = time.monotonic_ns() // 1_000_000
    ctypes.set_last_error(0)
    sent = user32.SendInput(len(events), array, ctypes.sizeof(input_type))
    last_error = int(ctypes.get_last_error())
    finished_ms = time.monotonic_ns() // 1_000_000
    trace = _diagnostic_trace
    if trace is not None:
        try:
            trace.record_send_input(
                backend="SendInput",
                requested=len(events),
                returned=int(sent),
                last_error=last_error,
                events=trace_events,
                started_monotonic_ms=started_ms,
                finished_monotonic_ms=finished_ms,
            )
        except BaseException:
            pass
    return int(sent)


def _real_send_input_batch(events: Sequence[Tuple[int, bool]]) -> int:
    """Submit ordinary scan-aware keyboard events in one real SendInput call."""

    if _linux_native_owner is not None:
        from .linux_input import send_keys
        return send_keys(events)
    return _real_send_input_batch_with_builder(events, _build_input_array)


def _real_send_virtual_key_input_batch(
    events: Sequence[Tuple[int, bool]],
) -> int:
    """Submit one wVk-based keyboard batch through the real SendInput API."""

    if _linux_native_owner is not None:
        from .linux_input import send_keys
        return send_keys(events)
    return _real_send_input_batch_with_builder(events, _build_virtual_key_input_array)


def _is_workstation_lock_combo(tokens: Sequence[str]) -> bool:
    normalized = tuple(str(token).strip().lower() for token in tokens)
    return (
        len(normalized) == 2
        and normalized[0] in {"win", "lwin", "rwin", "left_win", "right_win"}
        and normalized[1] == "l"
    )


def _real_lock_workstation() -> bool:
    _require_live_input_allowed()
    _require_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LockWorkStation.argtypes = ()
    user32.LockWorkStation.restype = wintypes.BOOL
    return bool(user32.LockWorkStation())


def lock_workstation(
    *, _sender: Optional[WorkstationLockSender] = None
) -> None:
    """Lock the current Windows session through its dedicated system API."""

    sender = _sender or _real_lock_workstation
    try:
        delivered = bool(sender())
    except Win32InputUnavailableError:
        raise
    except Exception as exc:
        raise OSError(f"LockWorkStation failed: {exc}") from exc
    if not delivered:
        error_code = ctypes.get_last_error() if _sender is None else 0
        suffix = f" (Win32 error {error_code})" if error_code else ""
        raise OSError(f"LockWorkStation did not lock the session{suffix}")


def _real_send_mouse_input_batch(events: Sequence[MouseEvent]) -> int:
    """Submit ordinary mouse events in one real SendInput call."""

    if _linux_native_owner is not None:
        from .linux_input import send_mouse
        return send_mouse(events)
    return _real_send_input_batch_with_builder(events, _build_mouse_input_array)


def _mouse_button_event(button: str, *, key_up: bool) -> MouseEvent:
    try:
        down_flag, up_flag, mouse_data = _MOUSE_BUTTON_EVENTS[button]
    except KeyError as exc:
        raise ValueError(f"unsupported mouse button: {button}") from exc
    return (up_flag if key_up else down_flag, mouse_data)


def _real_mouse_button_is_down(button: str) -> bool:
    if _linux_native_owner is not None:
        from .linux_input import physical_button_is_down
        return physical_button_is_down(button)
    try:
        vk_code = _MOUSE_BUTTON_VK_CODES[button]
    except KeyError as exc:
        raise ValueError(f"unsupported mouse button: {button}") from exc
    _require_windows()
    _require_live_input_allowed()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    user32.GetAsyncKeyState.restype = ctypes.c_short
    return bool(user32.GetAsyncKeyState(vk_code) & 0x8000)


def _desktop_name(user32: object, desktop: int) -> Optional[str]:
    UOI_NAME = 2
    needed = wintypes.DWORD(0)
    user32.GetUserObjectInformationW(
        desktop,
        UOI_NAME,
        None,
        0,
        ctypes.byref(needed),
    )
    if needed.value <= ctypes.sizeof(ctypes.c_wchar):
        return None
    buffer = ctypes.create_unicode_buffer(
        max(2, needed.value // ctypes.sizeof(ctypes.c_wchar))
    )
    if not user32.GetUserObjectInformationW(
        desktop,
        UOI_NAME,
        buffer,
        ctypes.sizeof(buffer),
        ctypes.byref(needed),
    ):
        return None
    return str(buffer.value)


def _real_input_desktop_name_with_key_state_access() -> Optional[str]:
    """Return the active desktop name only with the documented access rights."""

    _require_windows()
    _require_live_input_allowed()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenInputDesktop.argtypes = (
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    )
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.GetThreadDesktop.argtypes = (wintypes.DWORD,)
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    user32.GetUserObjectInformationW.restype = wintypes.BOOL
    user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
    user32.CloseDesktop.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = ()
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    # GetAsyncKeyState documents zero when the active desktop does not grant
    # hook or journal-record access.  Request those exact rights together with
    # READOBJECTS; success is used only as a validity check.
    input_desktop = user32.OpenInputDesktop(0, False, 0x0001 | 0x0008 | 0x0010)
    if not input_desktop:
        return None
    try:
        thread_desktop = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        if not thread_desktop:
            return None
        input_name = _desktop_name(user32, input_desktop)
        thread_name = _desktop_name(user32, thread_desktop)
        if not input_name or input_name != thread_name:
            return None
        return str(input_name)
    finally:
        user32.CloseDesktop(input_desktop)


def _process_integrity_level(process: int) -> Optional[int]:
    """Read one process mandatory integrity RID without changing its token."""

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = (("Sid", wintypes.LPVOID), ("Attributes", wintypes.DWORD))

    class TOKEN_MANDATORY_LABEL(ctypes.Structure):
        _fields_ = (("Label", SID_AND_ATTRIBUTES),)

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.GetSidSubAuthorityCount.argtypes = (wintypes.LPVOID,)
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthority.argtypes = (wintypes.LPVOID, wintypes.DWORD)
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
        return None
    try:
        needed = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(needed))
        if needed.value < ctypes.sizeof(TOKEN_MANDATORY_LABEL):
            return None
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(
            token,
            25,
            buffer,
            needed.value,
            ctypes.byref(needed),
        ):
            return None
        label = ctypes.cast(
            buffer,
            ctypes.POINTER(TOKEN_MANDATORY_LABEL),
        ).contents
        if not label.Label.Sid:
            return None
        count_ptr = advapi32.GetSidSubAuthorityCount(label.Label.Sid)
        if not count_ptr or not count_ptr.contents.value:
            return None
        rid_ptr = advapi32.GetSidSubAuthority(
            label.Label.Sid,
            count_ptr.contents.value - 1,
        )
        return int(rid_ptr.contents.value) if rid_ptr else None
    finally:
        kernel32.CloseHandle(token)


def _real_current_process_integrity_level() -> Optional[int]:
    _require_windows()
    _require_live_input_allowed()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = ()
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    return _process_integrity_level(kernel32.GetCurrentProcess())


def _real_foreground_process_context() -> Optional[tuple[int, int, int]]:
    """Return HWND, PID, and integrity RID for a queryable foreground process."""

    _require_windows()
    _require_live_input_allowed()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetForegroundWindow.argtypes = ()
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    kernel32.OpenProcess.argtypes = (
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    )
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    foreground = user32.GetForegroundWindow()
    if not foreground:
        return None
    process_id = wintypes.DWORD(0)
    if not user32.GetWindowThreadProcessId(
        foreground,
        ctypes.byref(process_id),
    ) or not process_id.value:
        return None
    process = kernel32.OpenProcess(0x1000, False, process_id.value)
    if not process:
        return None
    try:
        integrity = _process_integrity_level(process)
    finally:
        kernel32.CloseHandle(process)
    if integrity is None:
        return None
    return (int(foreground), int(process_id.value), int(integrity))


def query_foreground_app() -> tuple[str, str]:
    """Best-effort foreground executable path and window title.

    This is a read-only identity probe, not a key injection, so it does not
    require the live-input guard. Failures return empty strings.
    """

    if sys.platform != "win32":
        return "", ""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = ()
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        )
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        kernel32.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""
        title = ""
        length = int(user32.GetWindowTextLengthW(hwnd) or 0)
        if length > 0:
            buffer = ctypes.create_unicode_buffer(length + 1)
            if user32.GetWindowTextW(hwnd, buffer, length + 1):
                title = buffer.value or ""
        process_id = wintypes.DWORD(0)
        if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id)) or not process_id.value:
            return "", title
        process = kernel32.OpenProcess(0x1000, False, process_id.value)
        if not process:
            return "", title
        try:
            size = wintypes.DWORD(32768)
            image = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(process, 0, image, ctypes.byref(size)):
                return image.value or "", title
        finally:
            kernel32.CloseHandle(process)
        return "", title
    except Exception:
        return "", ""


def _real_key_state_query_context(
    *,
    _desktop_query: Callable[
        [], Optional[str]
    ] = _real_input_desktop_name_with_key_state_access,
    _current_integrity_query: Callable[
        [], Optional[int]
    ] = _real_current_process_integrity_level,
    _foreground_query: Callable[
        [], Optional[tuple[int, int, int]]
    ] = _real_foreground_process_context,
) -> Optional[tuple[str, int, int, int, int]]:
    """Return context only when desktop rights and UIPI direction are safe."""

    desktop = _desktop_query()
    current_integrity = _current_integrity_query()
    foreground = _foreground_query()
    if desktop is None or current_integrity is None or foreground is None:
        return None
    foreground_hwnd, process_id, foreground_integrity = foreground
    if foreground_integrity > current_integrity:
        return None
    return (
        str(desktop),
        int(foreground_hwnd),
        int(process_id),
        int(current_integrity),
        int(foreground_integrity),
    )


def _real_get_async_key_state(vk_code: int) -> int:
    _require_windows()
    _require_live_input_allowed()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    user32.GetAsyncKeyState.restype = ctypes.c_short
    return int(user32.GetAsyncKeyState(int(vk_code)))


def _real_async_key_state_observation(
    vk_code: int,
    *,
    _context_query: Callable[
        [], Optional[tuple[str, int, int, int, int]]
    ] = _real_key_state_query_context,
    _query: Callable[[int], int] = _real_get_async_key_state,
) -> Optional[bool]:
    before = _context_query()
    if before is None:
        _trace_voice_release_postcondition("observation_context_unavailable_before", vk=int(vk_code))
        return None
    state = int(_query(int(vk_code)))
    after = _context_query()
    if after is None or after != before:
        _trace_voice_release_postcondition("observation_context_changed", vk=int(vk_code),
                                          after_available=after is not None)
        return None
    return bool(state & 0x8000)


def _right_ctrl_owner():
    """Only a continuously observed, physically free key can authorize a retry."""
    vk = win32_keys.VK_CODES["rctrl"]
    raw = raw_input_windows.physical_key_release_token(vk)
    hook = voice_key_physicalizer_windows.snapshot_physical_release_guard(vk)
    if (raw is None and hook is None) or _physical_key_is_down(vk):
        return None
    if raw_input_windows.physical_key_has_ambiguous_owners(vk):
        # Do not reject an otherwise free key based on device history. Keep
        # native preflight and the matching UP, but never inject an extra UP.
        raw = None
    # The hook's callback revision is specific to right Alt. Ctrl continuity
    # is tracked by Raw Input's per-key revision, not by unrelated Alt edges.
    return raw, (hook.generation, hook.installation_epoch) if hook is not None else None


@dataclass
class RightCtrlRelease:
    """One tracked, marked voice hold. The shortcut lock serializes all calls."""

    owner: tuple
    attempted: bool = False
    retries: int = 0

    @classmethod
    def begin(cls):
        if _linux_native_owner is not None:
            return None
        owner = _right_ctrl_owner()
        if owner is not None:
            return cls(owner)
        vk = win32_keys.VK_CODES["rctrl"]
        if (raw_input_windows.physical_keyboard_tracking_available()
                or voice_key_physicalizer_windows.physical_key_tracking_available(vk)):
            if _physical_key_is_down(vk):
                raise PhysicalKeyInUseError("right Ctrl already held")
            return cls((None, None))
        # No tracker at all: the native tracked-hold preflight rejects this.
        # Synthetic transports that bypass that preflight need no Windows probe.
        return None

    def _observe(self):
        vk = win32_keys.VK_CODES["rctrl"]
        try:
            before = _right_ctrl_owner()
            down = _real_async_key_state_observation(vk)
            if before != _right_ctrl_owner() or (before is None and _physical_key_is_down(vk)):
                down = None
        except Exception:
            before, down = None, None
        _trace_voice_release_postcondition(
            "observation_unknown" if down is None else "still_down" if down else "released",
            vk=vk, retry_count=self.retries,
        )
        return down, before

    def release(self, send_up: Callable[[], None]) -> None:
        if self.attempted or (self.owner != (None, None) and _right_ctrl_owner() != self.owner):
            down, owner = self._observe()
            if down is False:
                return
            # Raw Input tracks individual changes to this side of Ctrl. A hook
            # alone can show the current state but cannot prove continuity.
            if (down is not True or owner != self.owner or self.owner[0] is None
                    or self.retries >= 2 or _right_ctrl_owner() != owner):
                raise InputCleanupIncompleteError("right Ctrl retry not authorized")
            self.retries += 1
        self.attempted = True
        send_up()  # The normal transport still checks both physical trackers.
        if self._observe()[0] is not False:
            raise InputCleanupIncompleteError("right Ctrl release not confirmed")


def _wait_for_logical_key_up(
    vk_code: int,
    *,
    _confirmation: voice_key_physicalizer_windows.VoiceEventConfirmation,
    _query: Callable[[int], Optional[bool]] = _real_async_key_state_observation,
    _guard_query: Callable[
        [int], Optional[voice_key_physicalizer_windows.PhysicalReleaseGuard]
    ] = voice_key_physicalizer_windows.snapshot_physical_release_guard,
    _ambiguous_owner_query: Callable[
        [int], bool
    ] = raw_input_windows.physical_key_has_ambiguous_owners,
    _sleep: Callable[[float], None] = time.sleep,
    _clock: Callable[[], float] = time.monotonic,
    _timeout: float = _VOICE_RELEASE_SETTLE_TIMEOUT_SECONDS,
) -> Optional[bool]:
    deadline = _clock() + max(0.0, float(_timeout))
    while True:
        guard_before = _guard_query(int(vk_code))
        if (
            guard_before is None
            or guard_before.generation != int(_confirmation.generation)
            or guard_before.installation_epoch
            != int(_confirmation.installation_epoch)
            or _ambiguous_owner_query(int(vk_code))
        ):
            return None
        observed_down = _query(int(vk_code))
        guard_after = _guard_query(int(vk_code))
        if (
            guard_after != guard_before
            or _ambiguous_owner_query(int(vk_code))
        ):
            _trace_voice_release_postcondition("observation_guard_changed", vk=int(vk_code))
            return None
        if observed_down is False:
            return True
        remaining = deadline - _clock()
        if remaining <= 0:
            return None if observed_down is None else False
        if observed_down is None:
            # A foreground/desktop context can change across GetAsyncKeyState.
            # Re-observe within the EXISTING settle deadline. Never inject an
            # extra UP or treat unknown/physical ownership as release success.
            _trace_voice_release_postcondition("observation_retry", vk=int(vk_code),
                                              reason="key_state_context_unknown")
        _sleep(min(_VOICE_RELEASE_SETTLE_POLL_SECONDS, remaining))


def _trace_voice_release_postcondition(result: str, **fields: object) -> None:
    trace = _diagnostic_trace
    if trace is None or not trace.enabled:
        return
    try:
        trace.emit(
            "voice_release_postcondition",
            **trace.current_context(),
            result=str(result),
            **fields,
        )
    except Exception:
        pass


def _ensure_right_alt_release_completed(
    vk_code: int,
    confirmation: voice_key_physicalizer_windows.VoiceEventConfirmation,
    *,
    _state_query: Callable[
        [int], Optional[bool]
    ] = _real_async_key_state_observation,
    _guard_query: Callable[
        [int], Optional[voice_key_physicalizer_windows.PhysicalReleaseGuard]
    ] = voice_key_physicalizer_windows.snapshot_physical_release_guard,
    _ambiguous_owner_query: Callable[
        [int], bool
    ] = raw_input_windows.physical_key_has_ambiguous_owners,
    _sleep: Callable[[float], None] = time.sleep,
    _clock: Callable[[], float] = time.monotonic,
) -> None:
    """Prove an owned RAlt UP reached Windows, or retain cleanup ownership.

    The marked edge gets a short bounded settle window.  The observation must
    stay on the receipt's live tracker generation and active input desktop,
    with no physical or ambiguous device owner.  This function deliberately
    does not inject another edge: an explicit cleanup retry owns any later UP.
    """

    try:
        released = _wait_for_logical_key_up(
            vk_code,
            _confirmation=confirmation,
            _query=_state_query,
            _guard_query=_guard_query,
            _ambiguous_owner_query=_ambiguous_owner_query,
            _sleep=_sleep,
            _clock=_clock,
        )
    except Exception as exc:
        _trace_voice_release_postcondition("state_query_failed")
        raise InputCleanupIncompleteError(
            "right-Alt release state could not be confirmed"
        ) from exc
    if released:
        _trace_voice_release_postcondition(
            "released",
            vk=int(vk_code),
        )
        return
    _trace_voice_release_postcondition(
        "observation_unknown" if released is None else "still_down",
        vk=int(vk_code),
    )
    raise InputCleanupIncompleteError(
        "right-Alt release state could not be safely confirmed"
    )


def _best_effort_mouse_release(button: str, sender: MouseSender) -> bool:
    try:
        sent = sender([_mouse_button_event(button, key_up=True)])
    except Exception:
        return False
    return sent == 1


def send_mouse_button_click(
    button: str,
    *,
    _sender: Optional[MouseSender] = None,
    _button_down_query: Optional[MouseButtonDownQuery] = None,
) -> None:
    """Click one physical mouse button at the current pointer position.

    Down and up are submitted together. If submission is partial or raises
    after it may have reached Windows, a separate up is attempted immediately.
    An incomplete compensating release is surfaced distinctly so the caller
    can retain ownership and retry before another action.
    """

    sender = _sender or _real_send_mouse_input_batch
    events = [
        _mouse_button_event(button, key_up=False),
        _mouse_button_event(button, key_up=True),
    ]
    button_down_query = _button_down_query
    if button_down_query is None and _sender is None:
        button_down_query = _real_mouse_button_is_down
    if button_down_query is not None and button_down_query(button):
        raise MouseButtonInUseError(
            f"mouse {button} is already held by physical input"
        )
    try:
        sent = sender(events)
    except Win32InputUnavailableError:
        raise
    except Exception as exc:
        cleanup_complete = _best_effort_mouse_release(button, sender)
        error_type = _delivery_error_type(cleanup_complete)
        raise error_type(f"mouse {button} click delivery failed: {exc}") from exc
    if sent < len(events):
        cleanup_complete = sent == 0 or _best_effort_mouse_release(button, sender)
        error_type = _delivery_error_type(cleanup_complete)
        raise error_type(
            f"SendInput delivered only {sent}/{len(events)} events for mouse "
            f"{button} click; safety release attempted"
        )


def send_mouse_button_down(
    button: str, *, _sender: Optional[MouseSender] = None,
    _button_down_query: Optional[MouseButtonDownQuery] = None,
) -> None:
    """Start a hold; uncertain delivery retains the caller's cleanup duty."""
    sender = _sender or _real_send_mouse_input_batch
    event = _mouse_button_event(button, key_up=False)
    query = _button_down_query
    if query is None and _sender is None:
        query = _real_mouse_button_is_down
    if query is not None and query(button):
        raise MouseButtonInUseError(f"mouse {button} is already held")
    try:
        sent = sender([event])
    except Win32InputUnavailableError:
        raise
    except Exception as exc:
        complete = _best_effort_mouse_release(button, sender)
        raise _delivery_error_type(complete)(f"mouse {button} down failed") from exc
    if sent != 1:
        complete = sent == 0 or _best_effort_mouse_release(button, sender)
        raise _delivery_error_type(complete)(f"mouse {button} down was not delivered")


def send_mouse_button_up(
    button: str, *, _sender: Optional[MouseSender] = None
) -> None:
    """Release one mouse button, retrying once if delivery is uncertain."""

    sender = _sender or _real_send_mouse_input_batch
    event = _mouse_button_event(button, key_up=True)
    try:
        sent = sender([event])
    except Win32InputUnavailableError:
        raise
    except Exception as exc:
        cleanup_complete = _best_effort_mouse_release(button, sender)
        error_type = _delivery_error_type(cleanup_complete)
        raise error_type(f"mouse {button} up delivery failed: {exc}") from exc
    if sent < 1:
        cleanup_complete = _best_effort_mouse_release(button, sender)
        error_type = _delivery_error_type(cleanup_complete)
        raise error_type(
            f"SendInput did not deliver mouse {button} up; retry attempted"
        )



def input_desktop_available() -> bool:
    """Check that Windows can read the pointer on this input desktop."""
    if sys.platform != "win32" or os.environ.get("RC003_DISABLE_LIVE_INPUT") == "1":
        return True
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    get_cursor_pos = user32.GetCursorPos
    get_cursor_pos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    get_cursor_pos.restype = wintypes.BOOL
    cursor = wintypes.POINT()
    return bool(get_cursor_pos(ctypes.byref(cursor)))


def send_mouse_move_pixels(dx: int, dy: int) -> None:
    """Move the cursor by a pixel offset without sending keyboard keys."""

    if not dx and not dy:
        return
    _require_live_input_allowed()
    if _linux_native_owner is not None:
        from .linux_input import move
        move(dx,dy)
        return
    ledger = cursor_ledger.current_cursor_ledger()
    if ledger is not None:
        ledger.move(dx, dy)
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class _POINT(ctypes.Structure):
        _fields_ = (("x", ctypes.c_long), ("y", ctypes.c_long))

    point = _POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        raise OSError("GetCursorPos failed")
    if not user32.SetCursorPos(int(point.x) + int(dx), int(point.y) + int(dy)):
        raise OSError("SetCursorPos failed")


def _best_effort_release(
    vk_codes: Sequence[int],
    sender: RawSender,
    key_down_query: Optional[PhysicalKeyDownQuery] = None,
) -> bool:
    """Attempt every requested key-up and report whether all were confirmed.

    The caller still owns the observable delivery exception. This helper
    deliberately continues after a failed release so one stuck modifier does
    not prevent the remaining keys from being released too.
    """

    complete = True
    for vk in vk_codes:
        if key_down_query is not None:
            try:
                if key_down_query(vk):
                    continue
            except Exception:
                complete = False
                continue
        try:
            sent = sender([(vk, True)])
        except Exception:
            complete = False
        else:
            if sent != 1:
                complete = False
    return complete


def _delivery_error_type(cleanup_complete: bool):
    return OSError if cleanup_complete else InputCleanupIncompleteError


def _ensure_keys_not_physically_down(
    vk_codes: Sequence[int],
    query: PhysicalKeyDownQuery,
) -> None:
    try:
        held = [vk for vk in dict.fromkeys(vk_codes) if query(vk)]
    except Exception as exc:
        raise Win32InputUnavailableError(
            "physical keyboard state is unavailable"
        ) from exc
    if held:
        trace = _diagnostic_trace
        if trace is not None and trace.enabled:
            try:
                trace.emit(
                    "input_preflight_rejected",
                    held_vks=held,
                    state_after_rejection=[
                        {
                            "vk": vk,
                            "raw_down": raw_input_windows.physical_key_is_down(vk),
                            "hook_down": voice_key_physicalizer_windows.physical_key_is_down(vk),
                            "windows_down": raw_input_windows._real_async_key_is_down(vk),
                            "ambiguous_owners": raw_input_windows.physical_key_has_ambiguous_owners(vk),
                        }
                        for vk in held
                    ],
                )
            except Exception:
                pass
        formatted = ",".join(f"0x{vk:02x}" for vk in held)
        raise PhysicalKeyInUseError(
            f"physical keyboard input already holds requested key(s): {formatted}"
        )


def _physical_query_for_sender(
    sender_was_injected: bool,
    query: Optional[PhysicalKeyDownQuery],
    *,
    before_injection: bool = False,
) -> Optional[PhysicalKeyDownQuery]:
    if query is not None:
        return query
    if sender_was_injected:
        return None
    if before_injection:
        return _physical_key_is_down_before_injection
    return _physical_key_is_down


def _physical_key_is_down(vk_code: int) -> bool:
    if _linux_native_owner is not None:
        from .linux_input import physical_key_is_down
        return physical_key_is_down(vk_code)
    return bool(
        raw_input_windows.physical_key_is_down(vk_code)
        or voice_key_physicalizer_windows.physical_key_is_down(vk_code)
    )


def _physical_key_is_down_before_injection(vk_code: int) -> bool:
    if _linux_native_owner is not None:
        return _physical_key_is_down(vk_code)
    if _physical_key_is_down(vk_code):
        return True
    return raw_input_windows.physical_key_is_down_before_injection(vk_code)


_APP_SWITCHER_TOKENS = ("ctrl", "alt", "tab")


def _reconcile_stale_physical_owner(vk_code: int) -> bool:
    """Drop provably stale Raw Input owners after Windows confirms release.

    Raw Input stores the physical side of a generic modifier, so the generic
    token is expanded before looking the owner up.
    """

    variants = raw_input_windows._GENERIC_KEY_VARIANTS.get(
        int(vk_code), (int(vk_code),)
    )
    changed = False
    for variant in variants:
        try:
            if raw_input_windows._real_async_key_is_down(variant):
                continue
            snapshot = raw_input_windows.snapshot_stale_physical_owner(variant)
        except Exception:
            continue
        if snapshot is None:
            continue
        if not raw_input_windows.clear_stale_physical_owner_if_unchanged(snapshot):
            continue
        changed = True
        trace = _diagnostic_trace
        if trace is not None:
            try:
                trace.emit(
                    "input_physical_state_reconciled",
                    vk=int(variant),
                    owner_count=1,
                    age_ms=int(snapshot.age_ms),
                    windows_down=False,
                    reason="stale_raw_owner",
                )
            except Exception:
                pass
    return changed


def recover_app_switcher_input() -> bool:
    """Recover the Ctrl+Alt+Tab preflight for the app-switcher action only.

    The preflight in ``_ensure_keys_not_physically_down`` keeps its fail-closed
    policy for every other action.  This helper is called after an
    app-switcher delivery was rejected and returns True only when it actually
    changed input state, so the caller can retry exactly once.

    Recovery only clears stale tracker records after Windows reports key-up.
    Missing physical owners do not prove synthetic ownership, so this helper
    never injects key-up events. Outstanding synthetic releases remain the
    responsibility of the existing cleanup coordinator.
    """

    vk_codes = win32_keys.resolve_vk_codes(_APP_SWITCHER_TOKENS)
    changed = False
    for vk_code in vk_codes:
        if _reconcile_stale_physical_owner(vk_code):
            changed = True
    if voice_key_physicalizer_windows.reconcile_stale_physical_owners(vk_codes):
        changed = True
    return changed


def can_begin_tracked_hold(tokens: Sequence[str]) -> bool:
    """Return whether every key can retain physical ownership after injection."""

    vk_codes = win32_keys.resolve_vk_codes(tokens)
    if _linux_native_owner is not None:
        from .linux_input import tracking_available
        return tracking_available(vk_codes)
    raw_tracking = raw_input_windows.physical_keyboard_tracking_available()
    return all(
        raw_tracking
        or voice_key_physicalizer_windows.physical_key_tracking_available(vk)
        for vk in vk_codes
    )


def _ensure_tracked_hold_available(vk_codes: Sequence[int]) -> None:
    if _linux_native_owner is not None:
        from .linux_input import tracking_available
        if not tracking_available(vk_codes):
            raise Win32InputUnavailableError('Linux physical keyboard state is unavailable')
        return
    raw_tracking = raw_input_windows.physical_keyboard_tracking_available()
    unavailable = [
        vk
        for vk in dict.fromkeys(vk_codes)
        if not raw_tracking
        and not voice_key_physicalizer_windows.physical_key_tracking_available(vk)
    ]
    if unavailable:
        formatted = ",".join(f"0x{vk:02x}" for vk in unavailable)
        raise Win32InputUnavailableError(
            "physical keyboard tracking is unavailable for held key(s): "
            f"{formatted}"
        )


def send_key_combo_down(
    tokens: Sequence[str],
    *,
    _sender: Optional[RawSender] = None,
    _key_down_query: Optional[PhysicalKeyDownQuery] = None,
    _release_key_down_query: Optional[PhysicalKeyDownQuery] = None,
) -> None:
    """Presses every key in ``tokens`` down, in one batched call.

    On partial delivery, releases exactly the keys that did go down, then
    raises - callers must not assume the combo is active after an exception.

    XRBM-020 (fixing the XRBM-019 REPLAN gap - see
    XRBM-019's independent review round 2): a generic exception
    raised by the sender AFTER submission does not prove zero events reached
    Windows - delivery is unknown, not "nothing landed". Every key in the
    batch is therefore treated as possibly down and gets its own best-effort
    release attempt before the failure is surfaced as ``OSError`` chained
    from the original exception. ``Win32InputUnavailableError`` is a
    PRE-submission platform-availability signal (raised by
    ``_require_windows()`` before any event is built), so it is re-raised
    as-is with no rollback attempted - nothing could have landed.
    """

    vk_codes = win32_keys.resolve_vk_codes(tokens)
    if (
        _sender is None
        and _key_down_query is None
        and _release_key_down_query is None
    ):
        _ensure_tracked_hold_available(vk_codes)
    preflight_query = _physical_query_for_sender(
        _sender is not None,
        _key_down_query,
        before_injection=True,
    )
    release_query = _physical_query_for_sender(
        _sender is not None,
        (
            _release_key_down_query
            if _release_key_down_query is not None
            else _key_down_query
        ),
    )
    if preflight_query is not None:
        _ensure_keys_not_physically_down(vk_codes, preflight_query)
    sender = _sender or _real_send_input_batch
    events: List[Tuple[int, bool]] = [(vk, False) for vk in vk_codes]
    try:
        sent = sender(events)
    except Win32InputUnavailableError:
        raise
    except Exception as exc:
        cleanup_complete = _best_effort_release(
            list(reversed(vk_codes)), sender, release_query
        )
        error_type = _delivery_error_type(cleanup_complete)
        error = error_type(f"key-down delivery failed: {exc}")
        error.submitted_vks = tuple(vk_codes)  # Failure after submission, count unknown.
        raise error from exc
    if sent < len(events):
        stuck_down = [vk for vk, _key_up in events[:sent]]
        cleanup_complete = _best_effort_release(
            list(reversed(stuck_down)), sender, release_query
        )
        error_type = _delivery_error_type(cleanup_complete)
        error = error_type(
            f"SendInput delivered only {sent}/{len(events)} key-down events; rolled back"
        )
        error.submitted_vks = tuple(stuck_down)
        raise error


def send_key_combo_up(
    tokens: Sequence[str],
    *,
    _sender: Optional[RawSender] = None,
    _key_down_query: Optional[PhysicalKeyDownQuery] = None,
) -> None:
    """Releases every key in ``tokens`` (reverse order), in one batched call.

    This is a cleanup-path primitive: besides "SendInput is not available on
    this OS" (``Win32InputUnavailableError``, re-raised so callers can log
    it once), every other failure still gets a best-effort retry of whatever
    key(s) may not have landed - but (XRBM-019 review round 1 P1 #4) it now
    RAISES ``OSError`` afterward instead of swallowing the failure, generic
    or partial. A caller doing multi-step cleanup (see app.py's
    ``_cleanup_once``) must still be able to attempt its other independent
    steps after this raises - that is done by wrapping this call, not by
    this function silently reporting success it cannot back up. Silently
    swallowing a failed key-up here previously meant a host key could be
    left physically down while the caller's own state already recorded it as
    released.

    XRBM-020 (fixing the XRBM-019 REPLAN gap - see
    XRBM-019's independent review round 2): the generic-exception
    branch used to raise immediately with no rollback attempt at all - an
    exception raised by the sender AFTER submission does not prove zero
    key-ups landed, so every key in the batch is now given its own
    best-effort release attempt (matching the partial-delivery branch)
    before ``OSError`` is raised, chained from the original exception.
    """

    sender = _sender or _real_send_input_batch
    vk_codes = list(reversed(win32_keys.resolve_vk_codes(tokens)))
    key_down_query = _physical_query_for_sender(
        _sender is not None,
        _key_down_query,
    )
    physical_query_complete = True
    if key_down_query is not None:
        releasable = []
        for vk in vk_codes:
            try:
                held_physically = bool(key_down_query(vk))
            except Exception:
                physical_query_complete = False
                continue
            if not held_physically:
                releasable.append(vk)
        vk_codes = releasable
    if not vk_codes:
        if not physical_query_complete:
            raise InputCleanupIncompleteError(
                "physical keyboard state could not be confirmed for key-up"
            )
        return
    events: List[Tuple[int, bool]] = [(vk, True) for vk in vk_codes]
    try:
        sent = sender(events)
    except Win32InputUnavailableError:
        raise
    except Exception as exc:
        cleanup_complete = _best_effort_release(vk_codes, sender, key_down_query)
        error_type = _delivery_error_type(cleanup_complete)
        raise error_type(f"key-up delivery failed: {exc}") from exc
    if sent < len(events):
        remaining = [vk for vk, _key_up in events[sent:]]
        cleanup_complete = _best_effort_release(remaining, sender, key_down_query)
        error_type = _delivery_error_type(cleanup_complete)
        raise error_type(
            f"SendInput delivered only {sent}/{len(events)} key-up events; "
            "best-effort release attempted for the rest"
        )
    if not physical_query_complete:
        raise InputCleanupIncompleteError(
            "some key-ups were deferred because physical keyboard state "
            "could not be confirmed"
        )


def send_key_combo_tap(
    tokens: Sequence[str],
    *,
    _sender: Optional[RawSender] = None,
    _key_down_query: Optional[PhysicalKeyDownQuery] = None,
    _lock_sender: Optional[WorkstationLockSender] = None,
) -> None:
    """Presses and releases every key in ``tokens`` as ONE batched SendInput
    call (all key-downs in order, then all key-ups in reverse order).

    On partial delivery, rolls back whichever keys are still down (either
    because the down half didn't fully land, or because the down half fully
    landed but part of the up half didn't) before raising.

    XRBM-020 (fixing the XRBM-019 REPLAN gap - see
    XRBM-019's independent review round 2): a generic exception
    raised by the sender AFTER submission does not prove zero events
    (either half) reached Windows - every key in this tap is treated as
    possibly still down and gets its own best-effort release attempt before
    ``OSError`` is raised, chained from the original exception.
    ``Win32InputUnavailableError`` is re-raised as-is with no rollback, same
    as the other two helpers - it is a pre-submission signal.
    """

    # Win+L is a Windows shell/security action rather than an ordinary
    # application shortcut. SendInput reports only submitted events, not a
    # confirmed lock outcome; the user's failing path reached the foreground
    # app as L without locking. Use the system operation for production;
    # injected senders keep the ordinary batch path for rollback tests.
    if _sender is None and _is_workstation_lock_combo(tokens):
        lock_workstation(_sender=_lock_sender)
        return

    vk_codes = win32_keys.resolve_vk_codes(tokens)
    preflight_query = _physical_query_for_sender(
        _sender is not None,
        _key_down_query,
        before_injection=True,
    )
    release_query = _physical_query_for_sender(
        _sender is not None,
        _key_down_query,
    )
    if preflight_query is not None:
        _ensure_keys_not_physically_down(vk_codes, preflight_query)
    sender = _sender or _real_send_input_batch
    down_events: List[Tuple[int, bool]] = [(vk, False) for vk in vk_codes]
    up_events: List[Tuple[int, bool]] = [(vk, True) for vk in reversed(vk_codes)]
    events = down_events + up_events
    try:
        sent = sender(events)
    except Win32InputUnavailableError:
        raise
    except Exception as exc:
        cleanup_complete = _best_effort_release(
            list(reversed(vk_codes)), sender, release_query
        )
        error_type = _delivery_error_type(cleanup_complete)
        raise error_type(f"key tap delivery failed: {exc}") from exc
    if sent < len(events):
        if sent < len(down_events):
            # Not every key-down made it; release exactly the ones that did.
            stuck_down = [vk for vk, _key_up in down_events[:sent]]
            cleanup_complete = _best_effort_release(
                list(reversed(stuck_down)), sender, release_query
            )
        else:
            # All key-downs landed; finish releasing whatever key-ups didn't.
            remaining_index = sent - len(down_events)
            remaining_ups = [vk for vk, _key_up in up_events[remaining_index:]]
            cleanup_complete = _best_effort_release(
                remaining_ups, sender, release_query
            )
        error_type = _delivery_error_type(cleanup_complete)
        raise error_type(
            f"SendInput delivered only {sent}/{len(events)} events for a key tap; rolled back"
        )


def _real_keybd_event(
    vk: int,
    key_up: bool,
    *,
    _extra_info: int = VOICE_EVENT_EXTRA_INFO,
) -> None:
    """Emit one voice shortcut edge through the legacy Win32 keyboard API.

    The upstream RC003 bridge uses ``keybd_event`` with the virtual key
    populated; a scan-code-only ``SendInput`` event is accepted by Windows
    but is not recognized reliably by every target.
    """

    _require_live_input_allowed()
    if _linux_native_owner is not None:
        from .linux_input import send_keys
        if send_keys([(vk,key_up)]) != 1:
            raise OSError("Linux key injection incomplete")
        return
    _require_windows()
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.keybd_event.argtypes = (
        wintypes.BYTE,
        wintypes.BYTE,
        wintypes.DWORD,
        _ULONG_PTR,
    )
    user32.keybd_event.restype = None

    scan_code = int(user32.MapVirtualKeyW(vk, 0))
    flags = _KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_KEYS else 0
    if key_up:
        flags |= _KEYEVENTF_KEYUP
    def record(phase: str, error: str = "") -> None:
        trace = _diagnostic_trace
        if trace is None or not trace.enabled:
            return
        try:
            trace.emit("voice_native_edge", **trace.current_context(),
                       phase=phase, vk=int(vk), scan_code=scan_code, flags=flags,
                       edge="up" if key_up else "down", marker=int(_extra_info),
                       backend="keybd_event", error_type=error,
                       target_response="unknown", context_source="attempt_and_timeline")
        except Exception:
            pass
    record("requested")
    try:
        user32.keybd_event(vk, scan_code, flags, int(_extra_info))
    except BaseException as exc:
        record("native_call_failed", type(exc).__name__)
        raise
    record("native_call_returned")  # This void API does not acknowledge target handling.


def voice_backend_name() -> str:
    """Return the transport selected for the current voice session."""

    return _voice_backend or "unselected"


def _real_voice_event(vk: int, key_up: bool) -> None:
    """Emit a marked voice edge through the legacy ``keybd_event`` path.

    Only right Alt takes this path; the hook must acknowledge its exact
    ticket.
    """

    global _voice_backend
    if _linux_native_owner is not None:
        _voice_backend = "linux_uinput"
        _real_keybd_event(vk, key_up)
        return
    if _voice_backend is None:
        _voice_backend = "keybd_event_physicalized"
    if int(vk) != win32_keys.VK_CODES["ralt"]:
        _real_keybd_event(vk, key_up)
        return
    trace = _diagnostic_trace
    started = time.monotonic()
    context = diagnostic_trace.foreground_context() if trace is not None and trace.enabled else {}
    def record(
        success: bool,
        reason: str,
        marker: int = 0,
        *,
        confirmation=None,
        health_snapshot=None,
        health_invalidated: bool = False,
    ) -> None:
        if trace is None or not trace.enabled:
            return
        try:
            health_fields = (
                health_snapshot.trace_fields()
                if health_snapshot is not None
                else {}
            )
            binding_fields = {
                "physicalizer_binding": "unbound",
                "physicalizer_generation": -1,
                "physicalizer_installation_epoch": -1,
                "physicalizer_marker_seen": False,
                "physicalizer_downstream_completed": False,
                "physicalizer_downstream_result": 0,
                "physicalizer_downstream_error": False,
            }
            if confirmation is not None:
                binding_fields = {
                    "physicalizer_binding": "bound",
                    "physicalizer_generation": int(confirmation.generation),
                    "physicalizer_installation_epoch": int(
                        confirmation.installation_epoch
                    ),
                    "physicalizer_marker_seen": bool(
                        getattr(confirmation, "marker_seen", False)
                    ),
                    "physicalizer_downstream_completed": bool(
                        getattr(confirmation, "downstream_completed", False)
                    ),
                    "physicalizer_downstream_result": int(
                        getattr(confirmation, "downstream_result", 0)
                    ),
                    "physicalizer_downstream_error": bool(
                        getattr(confirmation, "downstream_error", False)
                    ),
                }
            trace.emit("voice_edge_confirmation", **trace.current_context(),
                       edge="up" if key_up else "down", backend=_voice_backend,
                       vk=int(vk), marker=marker, success=success, reason=reason,
                       health_invalidated=bool(health_invalidated),
                       elapsed_ms=round((time.monotonic() - started) * 1000, 2),
                       timeout_ms=int(_VOICE_EVENT_CONFIRM_TIMEOUT_SECONDS * 1000),
                       **binding_fields, **health_fields, **context)
        except Exception:
            pass  # A diagnostic sink cannot change input ownership or cleanup.
    try:
        confirmation = voice_key_physicalizer_windows.begin_marked_voice_event(key_up)
    except voice_key_physicalizer_windows.VoiceKeyPhysicalizerUnavailableError as exc:
        record(False, "physicalizer_unavailable")
        raise Win32InputUnavailableError(
            "marked voice key physicalizer is unavailable"
        ) from exc
    try:
        _real_keybd_event(
            vk,
            key_up,
            _extra_info=confirmation.marker,
        )
    except BaseException:
        voice_key_physicalizer_windows.cancel_marked_voice_event(confirmation)
        record(
            False,
            "native_send_raised",
            confirmation.marker,
            confirmation=confirmation,
        )
        raise
    if not voice_key_physicalizer_windows.wait_for_marked_voice_event(
        confirmation,
        _VOICE_EVENT_CONFIRM_TIMEOUT_SECONDS,
    ):
        health_invalidated, health_snapshot = (
            voice_key_physicalizer_windows.mark_required_confirmation_failed(
                confirmation
            )
        )
        failure_reason = "local_hook_confirmation_timeout"
        if getattr(confirmation, "marker_seen", False) is True:
            failure_reason = (
                "downstream_hook_failed"
                if confirmation.downstream_error
                else "downstream_hook_timeout"
            )
        record(
            False,
            failure_reason,
            confirmation.marker,
            confirmation=confirmation,
            health_snapshot=health_snapshot,
            health_invalidated=health_invalidated,
        )
        raise InputCleanupIncompleteError(
            "marked voice edge was not confirmed by the physicalizer hook"
        )
    if key_up and int(vk) == win32_keys.VK_CODES["ralt"]:
        try:
            _ensure_right_alt_release_completed(vk, confirmation)
        except InputCleanupIncompleteError:
            record(
                False,
                "release_postcondition_failed",
                confirmation.marker,
                confirmation=confirmation,
            )
            raise
    record(
        True,
        (
            "release_postcondition_confirmed"
            if key_up and int(vk) == win32_keys.VK_CODES["ralt"]
            else "local_hook_and_downstream_completed"
        ),
        confirmation.marker,
        confirmation=confirmation,
    )


def _best_effort_voice_up(
    vk_codes: Sequence[int],
    sender: VoiceSender,
    key_down_query: Optional[PhysicalKeyDownQuery] = None,
) -> bool:
    complete = True
    for vk in reversed(vk_codes):
        if key_down_query is not None:
            try:
                if key_down_query(vk):
                    complete = False
                    continue
            except Exception:
                complete = False
                continue
        try:
            sender(vk, True)
        except Exception:
            complete = False
    return complete


def _voice_physical_query_for_sender(
    sender_was_injected: bool,
    query: Optional[PhysicalKeyDownQuery],
    *,
    before_injection: bool = False,
) -> Optional[PhysicalKeyDownQuery]:
    fallback = _physical_query_for_sender(
        sender_was_injected, query, before_injection=before_injection
    )
    if _linux_native_owner is not None or fallback is None or query is not None:
        return fallback

    def voice_query(vk_code: int) -> bool:
        # A consumed native RAlt UP can leave Raw Input permanently down.
        # Its marked voice path already requires the low-level modifier hook;
        # use that physical owner for both sending and owed-UP cleanup.
        if vk_code == win32_keys.VK_CODES["ralt"]:
            if raw_input_windows.physical_key_has_ambiguous_owners(vk_code):
                return fallback(vk_code)
            if before_injection:
                return voice_key_physicalizer_windows.physical_key_is_down_before_injection(
                    vk_code
                )
            return voice_key_physicalizer_windows.physical_key_is_down(vk_code)
        return fallback(vk_code)

    return voice_query


def send_voice_key_combo_down(
    tokens: Sequence[str],
    *,
    _sender: Optional[VoiceSender] = None,
    _key_down_query: Optional[PhysicalKeyDownQuery] = None,
    require_tracked_hold: bool = True,
) -> None:
    """Press a voice shortcut through the marked virtual-key path."""

    vk_codes = win32_keys.resolve_vk_codes(tokens)
    if require_tracked_hold and _sender is None and _key_down_query is None:
        _ensure_tracked_hold_available(vk_codes)
    preflight_query = _voice_physical_query_for_sender(
        _sender is not None,
        _key_down_query,
        before_injection=True,
    )
    release_query = _voice_physical_query_for_sender(
        _sender is not None,
        _key_down_query,
    )
    if preflight_query is not None:
        _ensure_keys_not_physically_down(vk_codes, preflight_query)
    sender = _sender or _real_voice_event
    delivered: List[int] = []
    for vk in vk_codes:
        try:
            sender(vk, False)
        except Win32InputUnavailableError as exc:
            if delivered and not _best_effort_voice_up(
                delivered, sender, release_query
            ):
                raise InputCleanupIncompleteError(
                    "voice backend became unavailable and delivered keys could not be released"
                ) from exc
            raise
        except InputCleanupIncompleteError as exc:
            _best_effort_voice_up(
                [*delivered, vk], sender, release_query
            )
            raise InputCleanupIncompleteError(
                "voice key-down delivery could not be confirmed"
            ) from exc
        except Exception as exc:
            # A sender can raise after the native call returned control but
            # before the wrapper could prove whether this current edge
            # landed. Treat the current key as possibly down too.
            cleanup_complete = _best_effort_voice_up(
                [*delivered, vk], sender, release_query
            )
            error_type = _delivery_error_type(cleanup_complete)
            raise error_type(f"voice key-down delivery failed: {exc}") from exc
        delivered.append(vk)


def send_voice_key_combo_up(
    tokens: Sequence[str],
    *,
    _sender: Optional[VoiceSender] = None,
    _key_down_query: Optional[PhysicalKeyDownQuery] = None,
) -> None:
    """Release a voice shortcut through the selected voice transport."""

    sender = _sender or _real_voice_event
    resolved_vk_codes = win32_keys.resolve_vk_codes(tokens)
    key_down_query = _voice_physical_query_for_sender(
        _sender is not None,
        _key_down_query,
    )
    vk_codes = list(reversed(resolved_vk_codes))
    physical_query_complete = True
    delivery_complete = True
    first_error: Optional[BaseException] = None
    for vk in vk_codes:
        if key_down_query is not None:
            try:
                if key_down_query(vk):
                    physical_query_complete = False
                    continue
            except Exception:
                physical_query_complete = False
                continue
        try:
            sender(vk, True)
        except Win32InputUnavailableError as exc:
            delivery_complete = False
            if first_error is None:
                first_error = exc
            continue
        except InputCleanupIncompleteError as exc:
            # This edge may already have reached Windows.  Do not retry it
            # inside the same release operation; continue with the other owed
            # keys and leave the explicit cleanup coordinator to retry later.
            delivery_complete = False
            if first_error is None:
                first_error = exc
            continue
        except Exception as exc:
            # Every edge in this release operation is attempted once.  A
            # whole-combo rollback here would repeat an earlier unresolved UP.
            delivery_complete = False
            if first_error is None:
                first_error = exc
            continue
    if not physical_query_complete or not delivery_complete:
        raise InputCleanupIncompleteError(
            "some voice key-ups remain pending"
        ) from first_error


def send_voice_key_combo_repeat(
    tokens: Sequence[str],
    *,
    _sender: Optional[VoiceSender] = None,
) -> None:
    """Re-send the held key of a shortcut without releasing the chord.

    Windows does not auto-repeat injected key-down events, so a remote hold
    looks like one long key press unless its owner re-sends the key-down at the
    typematic rate.  Only the final key repeats, exactly like a physical
    keyboard holding a key while modifiers stay down.  No preflight check is
    performed here: the previous key-down was injected by this same process and
    would otherwise be mistaken for a physically held key.
    """

    vk_codes = win32_keys.resolve_vk_codes(tokens)
    if not vk_codes:
        return
    sender = _sender or _real_voice_event
    sender(vk_codes[-1], False)


def send_voice_key_combo_tap(
    tokens: Sequence[str],
    *,
    _sender: Optional[VoiceSender] = None,
    _key_down_query: Optional[PhysicalKeyDownQuery] = None,
) -> None:
    """Send a completed voice shortcut with the upstream 70 ms hold window."""

    sender = _sender or _real_voice_event
    vk_codes = win32_keys.resolve_vk_codes(tokens)
    if _sender is None and _key_down_query is None:
        _ensure_tracked_hold_available(vk_codes)
    preflight_query = _voice_physical_query_for_sender(
        _sender is not None,
        _key_down_query,
        before_injection=True,
    )
    release_query = _voice_physical_query_for_sender(
        _sender is not None,
        _key_down_query,
    )
    if preflight_query is not None:
        _ensure_keys_not_physically_down(vk_codes, preflight_query)
    send_voice_key_combo_down(
        tokens,
        _sender=sender,
        _key_down_query=lambda _vk: False,
    )
    try:
        time.sleep(0.07)
        send_voice_key_combo_up(
            tokens,
            _sender=sender,
            _key_down_query=release_query,
        )
    except BaseException as exc:
        if isinstance(exc, InputCleanupIncompleteError):
            # send_voice_key_combo_up already attempted every safe owed edge.
            # A nested rollback would repeat the same unresolved RAlt release.
            raise InputCleanupIncompleteError(
                "voice key tap delivery could not be confirmed"
            ) from exc
        cleanup_complete = _best_effort_voice_up(
            vk_codes, sender, release_query
        )
        if not cleanup_complete:
            raise InputCleanupIncompleteError(
                "voice key tap failed and final key-up could not be confirmed"
            ) from exc
        raise


def send_volume_up(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("volume_up",), _sender=_sender)


def send_volume_down(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("volume_down",), _sender=_sender)


# Semantic Windows actions.  These wrappers deliberately keep the action
# vocabulary out of ``app.py``'s platform plumbing: a configured ``方向上``
# action is an arrow action, not a UI string that happens to be translated to
# the token ``up``.  Tests can inject the same sender used by the low-level
# helpers, while production still emits one atomic SendInput batch.
def _send_semantic_tap(
    tokens: Sequence[str], *, _sender: Optional[RawSender] = None
) -> None:
    # Calling the default path without a keyword keeps these wrappers
    # compatible with simple injected senders used by callers/tests; the
    # explicit sender path remains available for ABI/batch tests.
    if _sender is None:
        send_key_combo_tap(tokens)
    else:
        send_key_combo_tap(tokens, _sender=_sender)


def send_escape(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("escape",), _sender=_sender)


def send_return(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("enter",), _sender=_sender)


SHIFT_ENTER_PRE_KEY_DELAY_SECONDS = 0.015
SHIFT_ENTER_KEY_HOLD_SECONDS = 0.010
SHIFT_ENTER_POST_KEY_DELAY_SECONDS = 0.015
SHIFT_ENTER_IME_SETTLE_SECONDS = 0.030

_WM_IME_CONTROL = 0x0283
_IMC_GETOPENSTATUS = 0x0005
_IMC_SETOPENSTATUS = 0x0006
_SMTO_ABORTIFHUNG_ERRORONEXIT = 0x0022
_IME_CONTROL_TIMEOUT_MS = 25


class _ImeGuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


def _probe_foreground_ime_open_status() -> Optional[Tuple[int, int, Optional[bool]]]:
    """Read ``(foreground_hwnd, focus_hwnd, ime_open)`` with bounded timeout.

    Returns ``None`` off Windows or when the foreground focus cannot be stably
    confirmed. Never hangs on an unresponsive target window.
    """

    if sys.platform != "win32" or _linux_native_owner is not None:
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        imm32 = ctypes.WinDLL("imm32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = ()
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        )
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetGUIThreadInfo.argtypes = (
            wintypes.DWORD,
            ctypes.POINTER(_ImeGuiThreadInfo),
        )
        user32.GetGUIThreadInfo.restype = wintypes.BOOL
        user32.SendMessageTimeoutW.argtypes = (
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        )
        user32.SendMessageTimeoutW.restype = wintypes.LPARAM
        imm32.ImmGetDefaultIMEWnd.argtypes = (wintypes.HWND,)
        imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND

        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            return None
        tid = int(user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None) or 0)
        if not tid:
            return None
        gui = _ImeGuiThreadInfo(cbSize=ctypes.sizeof(_ImeGuiThreadInfo))
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(gui)):
            return None
        focus = int(gui.hwndFocus or 0)
        if not focus:
            return None
        ime_hwnd = int(imm32.ImmGetDefaultIMEWnd(wintypes.HWND(focus)) or 0)
        if not ime_hwnd:
            return (hwnd, focus, None)
        value = ctypes.c_size_t()
        ok = user32.SendMessageTimeoutW(
            wintypes.HWND(ime_hwnd),
            _WM_IME_CONTROL,
            _IMC_GETOPENSTATUS,
            0,
            _SMTO_ABORTIFHUNG_ERRORONEXIT,
            _IME_CONTROL_TIMEOUT_MS,
            ctypes.byref(value),
        )
        after = _ImeGuiThreadInfo(cbSize=ctypes.sizeof(_ImeGuiThreadInfo))
        if (
            int(user32.GetForegroundWindow() or 0) != hwnd
            or not user32.GetGUIThreadInfo(tid, ctypes.byref(after))
            or int(after.hwndFocus or 0) != focus
        ):
            return None
        ime_open = bool(value.value) if ok and value.value in (0, 1) else None
        return (hwnd, focus, ime_open)
    except Exception:
        return None


def _restore_foreground_ime_open_status(expected_target: Tuple[int, int]) -> bool:
    """Reopen Chinese IME mode via ``IMC_SETOPENSTATUS`` on the same focus target.

    Uses a bounded Win32 IME message rather than synthetic Shift keys so it
    never types text or triggers hotkeys. Only acts if the foreground window
    and focused control still match ``expected_target``.
    """

    if sys.platform != "win32" or _linux_native_owner is not None:
        return False
    expected_hwnd, expected_focus = expected_target
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        imm32 = ctypes.WinDLL("imm32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = ()
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        )
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetGUIThreadInfo.argtypes = (
            wintypes.DWORD,
            ctypes.POINTER(_ImeGuiThreadInfo),
        )
        user32.GetGUIThreadInfo.restype = wintypes.BOOL
        user32.SendMessageTimeoutW.argtypes = (
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        )
        user32.SendMessageTimeoutW.restype = wintypes.LPARAM
        imm32.ImmGetDefaultIMEWnd.argtypes = (wintypes.HWND,)
        imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND

        hwnd = int(user32.GetForegroundWindow() or 0)
        if hwnd != expected_hwnd:
            return False
        tid = int(user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None) or 0)
        if not tid:
            return False
        gui = _ImeGuiThreadInfo(cbSize=ctypes.sizeof(_ImeGuiThreadInfo))
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(gui)):
            return False
        if int(gui.hwndFocus or 0) != expected_focus:
            return False
        ime_hwnd = int(imm32.ImmGetDefaultIMEWnd(wintypes.HWND(expected_focus)) or 0)
        if not ime_hwnd:
            return False
        result = ctypes.c_size_t()
        ok = user32.SendMessageTimeoutW(
            wintypes.HWND(ime_hwnd),
            _WM_IME_CONTROL,
            _IMC_SETOPENSTATUS,
            1,
            _SMTO_ABORTIFHUNG_ERRORONEXIT,
            _IME_CONTROL_TIMEOUT_MS,
            ctypes.byref(result),
        )
        if not ok:
            return False
        verified = _probe_foreground_ime_open_status()
        return bool(
            verified is not None
            and verified[:2] == expected_target
            and verified[2] is True
        )
    except Exception:
        return False


def send_shift_enter(
    *,
    _sender: Optional[RawSender] = None,
    _key_down_query: Optional[PhysicalKeyDownQuery] = None,
    _sleep: Callable[[float], None] = time.sleep,
    _ime_probe: Optional[Callable[[], Optional[Tuple[int, int, Optional[bool]]]]] = None,
    _ime_restore: Optional[Callable[[Tuple[int, int]], bool]] = None,
) -> None:
    """Send ``Shift+Enter`` with short inter-edge spacing and IME open-state guard.

    Injecting all four edges of ``Shift+Enter`` in one zero-delay ``SendInput``
    batch can race with Chinese IMEs (such as WeType) that toggle English mode
    on a lone Shift tap, causing ``Enter`` to be missed by the IME's Shift
    detector and leaving the editor in English mode. Separating the four edges
    by short pauses lets the IME observe ``Enter`` while Shift is held; if the
    same focus still flips from Chinese (open=True) to English (open=False),
    this helper attempts a non-keystroke ``IMC_SETOPENSTATUS`` restore.
    """

    tokens = ("shift", "enter")
    vk_codes = win32_keys.resolve_vk_codes(tokens)
    vk_shift, vk_enter = vk_codes[0], vk_codes[1]
    preflight_query = _physical_query_for_sender(
        _sender is not None,
        _key_down_query,
        before_injection=True,
    )
    release_query = _physical_query_for_sender(
        _sender is not None,
        _key_down_query,
    )
    if preflight_query is not None:
        _ensure_keys_not_physically_down(vk_codes, preflight_query)

    use_ime_guard = (
        _ime_probe is not None
        or _ime_restore is not None
        or (_sender is None and sys.platform == "win32" and _linux_native_owner is None)
    )
    probe = _ime_probe or _probe_foreground_ime_open_status
    restore = _ime_restore or _restore_foreground_ime_open_status
    ime_before = probe() if use_ime_guard else None

    sender = _sender or _real_send_input_batch
    steps = (
        (vk_shift, False, SHIFT_ENTER_PRE_KEY_DELAY_SECONDS),
        (vk_enter, False, SHIFT_ENTER_KEY_HOLD_SECONDS),
        (vk_enter, True, SHIFT_ENTER_POST_KEY_DELAY_SECONDS),
        (vk_shift, True, 0.0),
    )
    held: List[int] = []
    for index, (vk, key_up, delay) in enumerate(steps):
        try:
            sent = sender([(vk, key_up)])
        except Win32InputUnavailableError:
            if not held:
                raise
            cleanup_complete = _best_effort_release(
                list(reversed(held)), sender, release_query
            )
            error_type = _delivery_error_type(cleanup_complete)
            raise error_type("Shift+Enter delivery interrupted: backend unavailable") from None
        except Exception as exc:
            owed = list(reversed(held)) if key_up else [vk, *reversed(held)]
            # Deduplicate while preserving reverse release order.
            unique_owed = list(dict.fromkeys(owed))
            cleanup_complete = _best_effort_release(
                unique_owed, sender, release_query
            )
            error_type = _delivery_error_type(cleanup_complete)
            raise error_type(f"Shift+Enter key tap delivery failed: {exc}") from exc
        if sent < 1:
            owed = list(reversed(held))
            if key_up and vk not in owed:
                owed.insert(0, vk)
            cleanup_complete = _best_effort_release(owed, sender, release_query)
            error_type = _delivery_error_type(cleanup_complete)
            raise error_type(
                f"SendInput delivered 0/1 events at Shift+Enter step {index + 1}; rolled back"
            )
        if not key_up:
            held.append(vk)
        elif vk in held:
            held.remove(vk)
        if delay > 0.0:
            _sleep(delay)

    if use_ime_guard and ime_before is not None and ime_before[2] is True:
        target = (ime_before[0], ime_before[1])
        if SHIFT_ENTER_IME_SETTLE_SECONDS > 0.0:
            _sleep(SHIFT_ENTER_IME_SETTLE_SECONDS)
        ime_after = probe()
        if ime_after is not None and ime_after[:2] == target and ime_after[2] is False:
            restored = bool(restore(target))
            logging.getLogger("motedeck").info(
                "shift_enter ime open status dropped on same focus; restore_applied=%s",
                restored,
            )
            trace = _diagnostic_trace
            if trace is not None and trace.enabled:
                try:
                    trace.emit(
                        "shift_enter_ime_guard",
                        before_open=True,
                        after_open=False,
                        restored=restored,
                    )
                except Exception:
                    pass


def send_arrow_up(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("up",), _sender=_sender)


def send_arrow_down(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("down",), _sender=_sender)


def send_arrow_left(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("left",), _sender=_sender)


def send_arrow_right(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("right",), _sender=_sender)


def send_delete_backward(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("backspace",), _sender=_sender)


# Top-level shell windows. A real Explorer folder uses CabinetWClass and is
# a normal minimize target; these classes are the desktop and taskbars.
_SHELL_WINDOW_CLASSES = frozenset(
    {
        "Progman",
        "WorkerW",
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
    }
)
_GA_ROOT = 2
_GW_OWNER = 4
_SW_MINIMIZE = 6
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True)
class ForegroundWindow:
    """Identity of one top-level window, with no title or path attached."""

    hwnd: int
    is_window: bool = True
    visible: bool = True
    iconic: bool = False
    shell: bool = False
    own_process: bool = False
    own_main_settings: bool = False
    own_modal: bool = False


_own_main_settings_hwnd = 0
_own_settings_modal_checker: Optional[Callable[[], bool]] = None


def register_own_main_settings_window(
    hwnd: int = 0,
    *,
    modal_checker: Optional[Callable[[], bool]] = None,
) -> None:
    """Remember the normal settings window so Home can minimize it.

    Pass ``hwnd=0`` to clear the registration. Other own windows, the
    desktop, and taskbars stay protected. A modal checker, when given,
    must return True while a modal or unsaved dialog is visible.
    """

    global _own_main_settings_hwnd, _own_settings_modal_checker
    resolved = int(hwnd or 0)
    _own_main_settings_hwnd = resolved if resolved > 0 else 0
    _own_settings_modal_checker = (
        modal_checker if _own_main_settings_hwnd else None
    )


def is_visible_modal_popup(
    *,
    modal: object = False,
    visible: object = False,
    opened: object = None,
) -> bool:
    """True when a QML Dialog or Popup is modal and currently open."""

    if not modal:
        return False
    if opened is None:
        return bool(visible)
    return bool(opened)


def _own_window_roles(
    hwnd: int,
    *,
    own_process: bool,
    owner_hwnd: int = 0,
    modal_visible: Optional[bool] = None,
) -> Tuple[bool, bool]:
    """Return ``(own_main_settings, own_modal)`` for one own-process window."""

    if not own_process:
        return False, False
    own_main = (
        _own_main_settings_hwnd > 0 and int(hwnd) == _own_main_settings_hwnd
    )
    if int(owner_hwnd or 0) > 0 and not own_main:
        return False, True
    if own_main and modal_visible:
        return True, True
    return own_main, False


def _window_minimize_block(window: Optional[ForegroundWindow]) -> Optional[str]:
    """Return why this window must not be minimized, or None when it may."""

    if window is None or window.hwnd <= 0 or not window.is_window:
        return "no_target"
    if window.shell:
        return "shell"
    if window.own_modal:
        return "own_modal"
    if window.own_process and not window.own_main_settings:
        return "own_process"
    if not window.visible or window.iconic:
        return "no_target"
    return None


def _same_minimize_target(
    before: ForegroundWindow, after: Optional[ForegroundWindow]
) -> bool:
    return (
        after is not None
        and after.hwnd == before.hwnd
        and _window_minimize_block(after) is None
    )


def executable_is_this_product(image_path: str) -> bool:
    """True for this app's installed executable, not for an arbitrary Python."""

    name = PureWindowsPath(str(image_path or "")).name.casefold()
    if name in {"remotemicrc003.exe"}:
        return True
    for prefix in (
        "motedeck ",
        "miopention+ win版 ",
        "miopention+ ",
        "miopention ",
    ):
        if name.startswith(prefix) and name.endswith(".exe"):
            return True
    return False


def minimize_foreground_window(
    *,
    _query: Optional[Callable[[], Optional[ForegroundWindow]]] = None,
    _minimize: Optional[Callable[[int], bool]] = None,
) -> str:
    """Minimize the current foreground application window once.

    Shell windows (desktop and taskbars) and this app's other windows
    are skipped. The normal settings main window may be minimized, the
    same way the title-bar minimize control uses ``showMinimized()``,
    unless a modal or unsaved dialog is open. The foreground window is
    read again immediately before the minimize call; if it changed,
    nothing is minimized. This never sends Win+D, Win+M, or a
    minimize-all command.
    """

    query = _query or _query_foreground_window
    minimize = _minimize or _minimize_hwnd
    if _query is None:
        _require_windows()
    before = query()
    blocked = _window_minimize_block(before)
    if blocked is not None or before is None:
        return blocked or "no_target"
    after = query()
    if not _same_minimize_target(before, after):
        return "focus_changed"
    if not minimize(before.hwnd):
        return "invalid"
    return "minimized"


def _query_foreground_window() -> Optional[ForegroundWindow]:
    _require_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.argtypes = ()
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetAncestor.argtypes = (wintypes.HWND, ctypes.c_uint)
    user32.GetAncestor.restype = wintypes.HWND
    user32.IsWindow.argtypes = (wintypes.HWND,)
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = (wintypes.HWND,)
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetShellWindow.argtypes = ()
    user32.GetShellWindow.restype = wintypes.HWND
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindow.argtypes = (wintypes.HWND, ctypes.c_uint)
    user32.GetWindow.restype = wintypes.HWND

    raw = user32.GetForegroundWindow()
    if not raw:
        return None
    root = user32.GetAncestor(raw, _GA_ROOT) or raw
    if not user32.IsWindow(root):
        return ForegroundWindow(hwnd=int(root or 0), is_window=False, visible=False)
    class_name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(root, class_name, len(class_name))
    process_id = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(root, ctypes.byref(process_id))
    shell = user32.GetShellWindow()
    pid = int(process_id.value)
    own_process = pid == os.getpid() or _process_is_this_product(pid)
    owner_hwnd = 0
    modal_visible = None
    if own_process:
        owner_hwnd = int(user32.GetWindow(root, _GW_OWNER) or 0)
        if (
            _own_main_settings_hwnd > 0
            and int(root) == _own_main_settings_hwnd
            and _own_settings_modal_checker is not None
        ):
            try:
                modal_visible = bool(_own_settings_modal_checker())
            except Exception:
                modal_visible = True
    own_main_settings, own_modal = _own_window_roles(
        int(root),
        own_process=own_process,
        owner_hwnd=owner_hwnd,
        modal_visible=modal_visible,
    )
    return ForegroundWindow(
        hwnd=int(root),
        is_window=True,
        visible=bool(user32.IsWindowVisible(root)),
        iconic=bool(user32.IsIconic(root)),
        shell=(
            class_name.value in _SHELL_WINDOW_CLASSES
            or bool(shell and int(shell) == int(root))
        ),
        own_process=own_process,
        own_main_settings=own_main_settings,
        own_modal=own_modal,
    )


def _process_is_this_product(pid: int) -> bool:
    if pid <= 0:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    )
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(
            handle, 0, buffer, ctypes.byref(size)
        ):
            return False
        return executable_is_this_product(buffer.value)
    finally:
        kernel32.CloseHandle(handle)


def _minimize_hwnd(hwnd: int) -> bool:
    _require_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = (wintypes.HWND,)
    user32.IsWindow.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.ShowWindow.restype = wintypes.BOOL
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    user32.ShowWindow(hwnd, _SW_MINIMIZE)
    return True


def send_show_desktop(*, _sender: Optional[RawSender] = None) -> None:
    # Win+D is a toggle, so duplicate remote-button reports can immediately
    # restore every window. Win+M is idempotent for this action: repeating it
    # keeps windows minimized instead of making the desktop flash back.
    _send_semantic_tap(("win", "m"), _sender=_sender)


def send_context_menu(*, _sender: Optional[RawSender] = None) -> None:
    """Invoke the native Windows application/context-menu key."""

    _send_semantic_tap(("apps",), _sender=_sender)


_SWITCHER_MODIFIER_VKS = (
    ("lctrl", 0xA2),
    ("rctrl", 0xA3),
    ("lalt", 0xA4),
    ("ralt", 0xA5),
    ("lwin", 0x5B),
    ("rwin", 0x5C),
    ("tab", 0x09),
)


def _diagnostic_switcher_modifier_reader() -> dict:
    """Best-effort Ctrl/Alt/Win/Tab down-state for diagnostics only."""

    snapshot = {name: "unknown" for name, _vk in _SWITCHER_MODIFIER_VKS}
    if sys.platform != "win32":
        return snapshot
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        user32.GetAsyncKeyState.restype = ctypes.c_short
    except Exception:
        return snapshot
    for name, vk_code in _SWITCHER_MODIFIER_VKS:
        try:
            snapshot[name] = (
                "down" if int(user32.GetAsyncKeyState(int(vk_code))) & 0x8000 else "up"
            )
        except Exception:
            snapshot[name] = "unknown"
    return snapshot


def send_app_switcher(*, _sender: Optional[RawSender] = None) -> None:
    # Ctrl+Alt+Tab leaves the Windows task switcher open after all keys are
    # released, so a remote can choose with arrows and confirm with Enter.
    try:
        from . import task_switcher_diagnostics
        context = (
            _diagnostic_trace.current_context()
            if _diagnostic_trace is not None
            else {"gesture_id": "", "attempt_id": ""}
        )
        modifiers_before = task_switcher_diagnostics.snapshot_modifiers()
        task_switcher_diagnostics.notify_injection(
            phase="attempt",
            action="app_switcher",
            source_call="win32_input.send_app_switcher",
            keys="ctrl+alt+tab",
            modifiers_before=modifiers_before,
            gesture_id=str(context.get("gesture_id") or ""),
            attempt_id=str(context.get("attempt_id") or ""),
            marker_class=task_switcher_diagnostics.MARKER_SENDINPUT_APP,
        )
    except Exception:
        modifiers_before = None
        context = {"gesture_id": "", "attempt_id": ""}
    try:
        _send_semantic_tap(("ctrl", "alt", "tab"), _sender=_sender)
    except Exception as exc:
        try:
            from . import task_switcher_diagnostics
            task_switcher_diagnostics.notify_injection(
                phase="result",
                action="app_switcher",
                source_call="win32_input.send_app_switcher",
                keys="ctrl+alt+tab",
                modifiers_before=modifiers_before,
                modifiers_after=task_switcher_diagnostics.snapshot_modifiers(),
                success=False,
                error_type=type(exc).__name__,
                gesture_id=str(context.get("gesture_id") or ""),
                attempt_id=str(context.get("attempt_id") or ""),
                marker_class=task_switcher_diagnostics.MARKER_SENDINPUT_APP,
            )
        except Exception:
            pass
        raise
    else:
        try:
            from . import task_switcher_diagnostics
            task_switcher_diagnostics.notify_injection(
                phase="result",
                action="app_switcher",
                source_call="win32_input.send_app_switcher",
                keys="ctrl+alt+tab",
                modifiers_before=modifiers_before,
                modifiers_after=task_switcher_diagnostics.snapshot_modifiers(),
                success=True,
                gesture_id=str(context.get("gesture_id") or ""),
                attempt_id=str(context.get("attempt_id") or ""),
                marker_class=task_switcher_diagnostics.MARKER_SENDINPUT_APP,
            )
        except Exception:
            pass


def send_copy(*, _sender: Optional[RawSender] = None) -> None:
    """Send Ctrl+C to the foreground app. Does not read the clipboard."""

    _send_semantic_tap(("ctrl", "c"), _sender=_sender)


def send_paste(*, _sender: Optional[RawSender] = None) -> None:
    """Send Ctrl+V to the foreground app. Does not read the clipboard."""

    _send_semantic_tap(("ctrl", "v"), _sender=_sender)


def send_volume_mute(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("volume_mute",), _sender=_sender)


def send_play_pause(*, _sender: Optional[RawSender] = None) -> None:
    _send_semantic_tap(("media_play_pause",), _sender=_sender)


# --- Keyboard auto-repeat rate --------------------------------------------
#
# Windows applies its own typematic auto-repeat to keys held on a real
# keyboard, but keys injected through SendInput never repeat on their own.
# The RC003 gadget clears the keyboard usages of every report before Windows
# translates it, so a held remote button has no native repeat to fall back on
# and the app has to re-send the tap itself.  Mirroring the machine's own
# repeat rate keeps a held remote button as smooth as a held physical key.
_SPI_GETKEYBOARDSPEED = 0x000A
# SystemParametersInfoW reports a 0..31 index; the documented curve runs from
# 2.5 to 30 characters per second across that range.
_KEYBOARD_SPEED_MIN_INDEX = 0
_KEYBOARD_SPEED_MAX_INDEX = 31
_KEYBOARD_SPEED_MIN_CPS = 2.5
_KEYBOARD_SPEED_MAX_CPS = 30.0
# Clamp into a band that is never slower than the previous fixed cadence and
# never so fast that re-sent taps start queueing up.
MIN_KEYBOARD_REPEAT_INTERVAL_SECONDS = 0.020
MAX_KEYBOARD_REPEAT_INTERVAL_SECONDS = 0.065
DEFAULT_KEYBOARD_REPEAT_INTERVAL_SECONDS = 0.065


def _keyboard_repeat_interval_for_index(index: int) -> float:
    """Convert an ``SPI_GETKEYBOARDSPEED`` index into a repeat interval."""

    clamped = max(
        _KEYBOARD_SPEED_MIN_INDEX,
        min(_KEYBOARD_SPEED_MAX_INDEX, int(index)),
    )
    chars_per_second = _KEYBOARD_SPEED_MIN_CPS + clamped * (
        _KEYBOARD_SPEED_MAX_CPS - _KEYBOARD_SPEED_MIN_CPS
    ) / _KEYBOARD_SPEED_MAX_INDEX
    return 1.0 / chars_per_second


def _real_keyboard_repeat_interval() -> Optional[float]:
    """Return the live keyboard auto-repeat interval, or ``None`` if unreadable."""

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SystemParametersInfoW.argtypes = (
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
            wintypes.UINT,
        )
        user32.SystemParametersInfoW.restype = wintypes.BOOL
        speed = wintypes.DWORD()
        if not user32.SystemParametersInfoW(
            _SPI_GETKEYBOARDSPEED, 0, ctypes.byref(speed), 0
        ):
            return None
    except Exception:  # noqa: BLE001 - a missing/odd user32 just means "unknown"
        return None
    return _keyboard_repeat_interval_for_index(speed.value)


def keyboard_repeat_interval(
    *, _reader: Optional[Callable[[], Optional[float]]] = None
) -> float:
    """Return the interval to use when re-sending a held remote button.

    Injected keys do not auto-repeat, so the app repeats them itself.  This
    follows the user's own keyboard repeat rate (``SPI_GETKEYBOARDSPEED``) so a
    held remote button feels like a held physical key, clamped to a sane range
    and falling back to ``DEFAULT_KEYBOARD_REPEAT_INTERVAL_SECONDS`` whenever
    the setting cannot be read (for example, off Windows).
    """

    reader = _reader or _real_keyboard_repeat_interval
    try:
        interval = reader()
    except Exception:  # noqa: BLE001 - any failure means "use the default"
        interval = None
    if interval is None:
        return DEFAULT_KEYBOARD_REPEAT_INTERVAL_SECONDS
    return max(
        MIN_KEYBOARD_REPEAT_INTERVAL_SECONDS,
        min(MAX_KEYBOARD_REPEAT_INTERVAL_SECONDS, float(interval)),
    )
