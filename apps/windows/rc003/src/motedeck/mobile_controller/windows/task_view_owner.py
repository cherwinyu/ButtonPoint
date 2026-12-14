"""Private Win+Tab owner. The child owns one keyboard-only Raw Input registration."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

from . import task_view
from .ime_key import _pipe_state, _read_command

KEYS = ("win", "tab")


class CleanupUnconfirmed(RuntimeError):
    code = "cleanup_unconfirmed"


class Owner:
    def __init__(self):
        self.process = None
        self.requested = False

    def activate(self, require_access, origin):
        env = os.environ.copy()
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--phone-task-view"]
        else:
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[3])
            command = [sys.executable, "-B", "-m", "motedeck", "--phone-task-view"]
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0, env=env,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        p = self.process
        try:
            ready = _read_command(p.stdout.fileno(), 32, .70)
        except (ValueError, RuntimeError, OSError):
            raise task_view.ControlUnavailable() from None
        if ready != b"ready\n":
            raise task_view.ControlUnavailable()
        require_access()
        # The parent never queues input behind a stale helper or a stale lease.
        message = (json.dumps([*origin, time.monotonic() + .15]) + "\n").encode("ascii")
        self.requested = True
        if p.stdin.write(message) != len(message):
            raise CleanupUnconfirmed()

        def still_allowed():
            require_access()
            return True

        response = _read_command(p.stdout.fileno(), 48, .68, still_focused=still_allowed)
        return self._confirmed(response)

    def _confirmed(self, response):
        if not response.startswith(b"released "):
            raise CleanupUnconfirmed()
        hwnd = int(response[9:].strip())
        self.requested = False
        return hwnd

    def close(self):
        p = self.process
        if p is None:
            return
        if not p.stdin.closed:
            p.stdin.close()
        if self.requested:
            try:
                response = _read_command(p.stdout.fileno(), 48, .28)
            except (ValueError, RuntimeError, OSError):
                raise CleanupUnconfirmed() from None
            self._confirmed(response)
        p.stdout.close()
        self.process = None


def _stroke(native, raw, user, origin, shell, deadline, permitted):
    from .backend import _eligible
    vks = dict(zip(KEYS, native.win32_keys.resolve_vk_codes(KEYS)))
    tokens = {key: raw.physical_key_release_token(vk) for key, vk in vks.items()}
    other_modifiers = native.win32_keys.resolve_vk_codes(("ctrl", "alt", "shift", "rwin"))
    if (not all(tokens.values()) or not _eligible(native)
            or any(native._physical_key_is_down_before_injection(vk) for vk in other_modifiers)
            or task_view._identity(user, user.GetForegroundWindow()) != origin
            or time.monotonic() >= deadline or not permitted()):
        return 0
    held = ()
    rollback_attempted = False
    hwnd = 0
    try:
        try:
            native.send_key_combo_down(KEYS)
            held = KEYS
        except OSError as exc:
            # A partial batch can have submitted only its prefix. The native
            # primitive already attempted rollback; verify the submitted keys.
            possibly_down = getattr(exc, "submitted_vks", ())
            held = tuple(key for key, vk in vks.items() if vk in possibly_down)
            rollback_attempted = True
            return 0
        except native.Win32InputUnavailableError:
            # The native preflight rejected the request before submission.
            return 0
        end = time.monotonic() + .30
        while permitted() and time.monotonic() < end:
            candidate = user.GetForegroundWindow()
            if candidate and candidate != origin[0]:
                if task_view._identity(user, candidate)[1] != shell:
                    break
                name = task_view._class_name(user, candidate)
                if name in task_view._VIEW_CLASSES:
                    hwnd = candidate
                    break
                if name not in ("Shell_TrayWnd", "Windows.UI.Input.InputSite.WindowClass"):
                    break
            time.sleep(.008)
    finally:
        if held:
            _release_owned(native, raw, vks, tokens, held, rollback_attempted=rollback_attempted)
    return hwnd


def _release_owned(native, raw, vks, tokens, held, *, rollback_attempted=False):
    # An intervening physical edge or tracker replacement invalidates our right
    # to inject a corrective UP. Wait for the user's actual release in that case.
    def protected(vk):
        key = next(key for key, code in vks.items() if code == vk)
        return raw.physical_key_release_token(vk) != tokens[key]

    from .backend import _eligible
    pending = list(held)
    release = [] if rollback_attempted else pending.copy()
    while pending:
        try:
            if release and _eligible(native):
                native.send_key_combo_up(tuple(release), _key_down_query=protected)
        except Exception:
            pass
        # A submitted UP is not repeated just because its postcondition was
        # unobservable. Only a fresh, owner-checked DOWN justifies a retry.
        release = []
        time.sleep(.045)
        try:
            if _eligible(native):
                unresolved, down = [], []
                for key in pending:
                    vk = vks[key]
                    try:
                        state = native._real_async_key_state_observation(vk)
                    except Exception:
                        state = None
                    if state is not False:
                        unresolved.append(key)
                    if state is True and not protected(vk):
                        down.append(key)
                if _eligible(native):
                    pending = unresolved
                    release = down
        except Exception:
            pass
        if pending:
            time.sleep(.05)


def child_main(args):
    if args or sys.platform != "win32":
        return 2
    from motedeck import raw_input_windows as raw, win32_input as native
    from motedeck.ble_candidate_probe_process import _pipe_fd
    incoming = _pipe_fd("stdin", -10, os.O_RDONLY)
    outgoing = _pipe_fd("stdout", -11, os.O_WRONLY)
    listener = raw.RawInputButtonListener(lambda *_: None)
    try:
        listener.start(None, start_timeout=.6)
        os.write(outgoing, b"ready\n")
        request = json.loads(_read_command(incoming, 160, 2))
        if (not isinstance(request, list) or len(request) != 4
                or any(type(n) is not int or n <= 0 for n in request[:3])
                or type(request[3]) is not float):
            return 2
        user = task_view._user32()
        shell = task_view._identity(user, user.GetShellWindow())[1]
        hwnd = 0
        if shell and 0 < request[3] - time.monotonic() <= .16:
            try:
                hwnd = _stroke(native, raw, user, tuple(request[:3]), shell, request[3],
                               lambda: _pipe_state(incoming) == 0)
            except (OSError, RuntimeError, native.Win32InputUnavailableError):
                # _stroke returns or raises only after disposing its hold.
                pass
        os.write(outgoing, f"released {hwnd}\n".encode("ascii"))
        return 0
    finally:
        listener.stop()
