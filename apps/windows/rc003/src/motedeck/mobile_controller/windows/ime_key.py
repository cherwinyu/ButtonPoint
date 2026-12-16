"""Temporary owner of one verified WeType hold key using standard Windows Raw Input.

Windows maps each Raw Input usage to one HWND per process. A private worker
preserves the existing receiver and settings keyboard tester and can release
its key even if the audio thread stalls. Its pipes carry no keyboard events.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from .voice import PCM_MAX_SECONDS, VoiceError

FLAG = "--phone-wetype-hold"


class TrackedHold:
    def __init__(self, keys, target):
        self.keys, self.target = keys, target
        self.process = None
        self.replies = queue.Queue(maxsize=4)
        self.requested = False

    def prepare(self):
        env = os.environ.copy()
        if getattr(sys, "frozen", False):
            command = [sys.executable, FLAG]
        else:
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[3])
            command = [sys.executable, "-B", "-m", "motedeck", FLAG]
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env=env, bufsize=0,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        process = self.process
        def read_replies():
            try:
                while reply := process.stdout.readline(32):
                    self.replies.put_nowait(reply)
            finally:
                self.replies.put_nowait(b"")
        threading.Thread(target=read_replies, name="ButtonPoint-key-owner-replies", daemon=True).start()
        self._send(json.dumps([self.keys[0], list(self.target)]).encode("ascii") + b"\n")
        self._expect(b"ready\n")

    def _send(self, message):
        if self.process.stdin.write(message) != len(message):
            raise VoiceError("voice_route_unavailable")

    def _expect(self, expected):
        try:
            reply = self.replies.get(timeout=4)
        except queue.Empty:
            raise VoiceError("voice_route_unavailable") from None
        if reply != expected:
            raise VoiceError("voice_focus_changed" if reply == b"focus\n" else "voice_route_unavailable")

    def press(self):
        self.check()
        self.requested = True
        self._send(b"hold\n")
        self._expect(b"held\n")

    def check(self):
        if self.process is not None:
            try:
                reply = self.replies.get_nowait()
            except queue.Empty:
                return
            raise VoiceError("voice_focus_changed" if reply == b"focus\n" else "voice_route_unavailable")

    def request_release(self):
        process = self.process
        if process is not None and not process.stdin.closed:
            process.stdin.close()

    def close(self):
        if self.process:
            self.request_release()
            try:
                # RawInputButtonListener.stop joins its message loop for up
                # to two seconds. Allow the interpreter to exit afterwards.
                result = self.process.wait(timeout=2.5)
            except subprocess.TimeoutExpired:
                raise VoiceError("voice_cleanup_unconfirmed") from None
            if result != 0 and self.requested:
                raise VoiceError("voice_cleanup_unconfirmed")
            self.process.stdout.close()
            self.process = None


@lru_cache(maxsize=1)
def _peek_pipe():
    import ctypes
    from ctypes import wintypes
    peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
    peek.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                     ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
    peek.restype = wintypes.BOOL
    return peek


def _pipe_state(fd):
    import ctypes
    from ctypes import wintypes
    import msvcrt
    available = wintypes.DWORD()
    if _peek_pipe()(msvcrt.get_osfhandle(fd), None, 0, None, ctypes.byref(available), None):
        return available.value
    if ctypes.get_last_error() in (109, 232, 233):
        return -1
    raise OSError("phone key control pipe unavailable")


def _read_command(fd, limit, timeout, *, still_focused=lambda: True):
    deadline = time.monotonic() + timeout
    data = bytearray()
    while time.monotonic() < deadline:
        if not still_focused():
            raise VoiceError("voice_focus_changed")
        count = _pipe_state(fd)
        if count < 0:
            return b""
        if count:
            data.extend(os.read(fd, min(count, limit - len(data))))
            if data.endswith(b"\n"):
                return bytes(data)
            if len(data) >= limit:
                raise ValueError("invalid phone key command")
        time.sleep(.04)
    raise VoiceError("voice_limit")


def _native_edit(hwnd):
    import ctypes
    from ctypes import wintypes
    get_class = ctypes.WinDLL("user32").GetClassNameW
    get_class.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    name = ctypes.create_unicode_buffer(64)
    if not get_class(hwnd, name, len(name)):
        return False
    native_class = name.value.casefold()
    # WinForms creates a separate child HWND with its wrapped control class
    # embedded in names such as WindowsForms10.EDIT.app.0.<assembly suffix>.
    if native_class.startswith("windowsforms10.") and ".app." in native_class:
        native_class = native_class.split(".", 2)[1]
    return native_class in {"edit", "richedit", "richedit20a", "richedit20w", "richedit50w"}


class _ElementIdentity:
    """Used only on the observation thread. Keep a focus change latched."""

    def __init__(self):
        import comtypes
        import comtypes.client
        self.com = comtypes
        self.client = None
        self.owns_com = False
        try:
            try:
                comtypes.CoInitializeEx(0)
                self.owns_com = True
            except OSError as exc:
                if (getattr(exc, "winerror", 0) or 0) & 0xffffffff != 0x80010106:
                    raise
            types = comtypes.client.GetModule("UIAutomationCore.dll")
            self.client = comtypes.client.CreateObject(types.CUIAutomation8, interface=types.IUIAutomation2)
            self.client.ConnectionTimeout = self.client.TransactionTimeout = 150
        except Exception:
            self.close()
            raise

    def reset(self):
        self.identity = None
        self.lost = False

    def sample(self, _window_pid):
        # UIA providers can live in a different process from the top HWND.
        # Store the original provider PID alongside its opaque identity.
        if not self.lost:
            try:
                element = self.client.GetFocusedElement()
                if (not element or not element.CurrentHasKeyboardFocus
                        or element.CurrentControlType not in (50003, 50004, 50030)):
                    self.lost = True
                else:
                    identity = (int(element.CurrentProcessId), tuple(element.GetRuntimeId()))
                    if not identity[0] or not identity[1]:
                        self.lost = True
                    elif self.identity is None:
                        self.identity = identity
                    else:
                        self.lost = self.identity != identity
            except Exception:
                self.lost = True
        return {"status": "changed" if self.lost else "same"}

    def close(self):
        self.client = None
        if self.owns_com:
            self.com.CoUninitialize()
            self.owns_com = False


class _FocusGuard:
    def __init__(self, target):
        from motedeck.voice_edit_diagnostics_worker import AsyncEditableProbe
        self.target = target
        self.probe = None if _native_edit(target[1]) else AsyncEditableProbe(_ElementIdentity)

    def _native_matches(self):
        from .ime_session import focused_target
        return focused_target() == self.target

    def confirm(self):
        """Require a new result before arming and immediately before key down."""
        if self.probe is None:
            return self._native_matches()
        started = time.monotonic()
        while time.monotonic() - started < 1.3 and self._native_matches():
            result = self.probe.sample(self.target[2])
            if result["status"] not in ("pending", "same"):
                return False
            if (result["status"] == "same" and result["query_started_monotonic_ms"] >= int(started * 1000)
                    and result["query_duration_ms"] <= 250):
                return self._native_matches()
            time.sleep(.012)
        return False

    def matches(self):
        if not self._native_matches():
            return False
        if self.probe is None:
            return True
        result = self.probe.sample(self.target[2])
        return (result["status"] == "same" and result["sample_age_ms"] <= 250
                and result["query_duration_ms"] <= 250)

    def close(self):
        if self.probe is not None:
            self.probe.close(timeout=.05)


def child_main(args):
    if args or sys.platform != "win32":
        return 2
    from motedeck import raw_input_windows, wetype_voice_hotkey_windows, win32_input
    from motedeck.ble_candidate_probe_process import _pipe_fd

    incoming = _pipe_fd("stdin", -10, os.O_RDONLY)
    outgoing = _pipe_fd("stdout", -11, os.O_WRONLY)
    listener = focus = None
    held = False
    with os.fdopen(os.dup(incoming), "rb", buffering=0) as pipe:
        try:
            request = json.loads(_read_command(pipe.fileno(), 192, 5))
            key = wetype_voice_hotkey_windows.detect_wetype_hold_shortcut().hotkey
            if (not key or not isinstance(request, list) or len(request) != 2
                    or request[0] != key or not isinstance(request[1], list)
                    or len(request[1]) != 3 or any(type(n) is not int or n <= 0 for n in request[1])):
                return 2
            target = tuple(request[1])
            if not win32_input.can_begin_tracked_hold((key,)):
                listener = raw_input_windows.RawInputButtonListener(lambda *_: None)
                listener.start(None, start_timeout=2)
            focus = _FocusGuard(target)
            if not focus.confirm():
                raise VoiceError("voice_focus_changed")
            os.write(outgoing, b"ready\n")
            if _read_command(pipe.fileno(), 8, PCM_MAX_SECONDS + 10, still_focused=focus.matches) != b"hold\n":
                return 0
            if not focus.confirm():
                os.write(outgoing, b"focus\n")
                return 0
            try:
                win32_input.send_key_combo_down((key,))
                held = True
            except win32_input.InputCleanupIncompleteError:
                held = True
                raise
            os.write(outgoing, b"held\n")
            _read_command(pipe.fileno(), 8, PCM_MAX_SECONDS + 15, still_focused=focus.matches)
        except Exception as exc:
            try:
                os.write(outgoing, b"focus\n" if getattr(exc, "code", None) == "voice_focus_changed"
                         else b"unavailable\n")
            except OSError:
                pass
        finally:
            # Do not terminate an owner that might still hold the key.
            while held:
                try:
                    win32_input.send_key_combo_up((key,))
                    held = False
                except Exception:
                    time.sleep(.1)
            if listener is not None:
                while True:
                    try:
                        listener.stop()
                        break
                    except Exception:
                        time.sleep(.1)
            if focus is not None:
                focus.close()
    return 0
