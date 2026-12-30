"""ButtonPoint's passive, process-owned mobile-controller lifecycle."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from functools import partial
import hmac
import json
import logging
import os
import re
import secrets
import stat
from pathlib import Path
import tempfile
import threading
import time
from typing import Callable
from uuid import uuid4

from .devices import DeviceRegistry, device_key
from .rfcomm import SERVICE_UUID

_MAX_INVITE_SECONDS = 60
_MAX_SEEN = 32
_SECRET = re.compile(r"[0-9a-f]{64}")
LOG = logging.getLogger(__name__)


class ReceiverBusy(OSError):
    pass


class ReceiverOwner:
    """Keep one handle alive for the machine-wide SDP service.

    A handle, without thread mutex ownership, lets the stop worker close
    the same claim acquired by the start worker.
    """

    def __init__(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateMutexW
        create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        create.restype = wintypes.HANDLE
        self._close = kernel.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        self._close.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        self._handle = create(None, False, rf"Global\ClickPilot.PhoneReceiver.{SERVICE_UUID}")
        error = ctypes.get_last_error()
        if not self._handle:
            if error == 5:  # Another Windows user may own the object.
                raise ReceiverBusy("receiver ownership access denied")
            raise ctypes.WinError(error)
        if error == 183:
            self.close()
            raise ReceiverBusy("receiver already owned")

    def close(self):
        if self._handle:
            if not self._close(self._handle):
                raise ctypes.WinError(ctypes.get_last_error())
            self._handle = None


@dataclass(frozen=True)
class HostStatus:
    phase: str
    configured: bool
    problem: str
    invite: int | None
    voice_available: bool
    active: bool = False
    voice_phase: str = "idle"


class _Admission:
    """Server facade: no input outside this host's active ownership."""
    def __init__(self, host: PhoneHost):
        self._host = host

    def starting(self) -> bool:
        with self._host._lock:
            return self._host._phase == "starting" and not self._host._closing

    def authorize(self, device_id: str) -> bool:
        h = self._host
        with h._lock:
            return (not h._closing and h._phase == "listening"
                    and getattr(h._server, "running", True) is not False
                    and h._devices.authorize(device_id) is True)

    def lease(self, device_id: str):
        with self._host._lock:
            if not self.authorize(device_id):
                return None
            return self._host._devices.lease(device_id)

    def resume_token(self, device_id, grant):
        h = self._host
        with h._lock:
            if grant is None or self.lease(device_id) != grant:
                return None
            payload = f"clickpilot-rfcomm:{device_id}:{grant}".encode("ascii")
            return hmac.digest(bytes.fromhex(h._recovery_secret), payload, "sha256").hex()

    def execute_input(self, device_id, grant, operation):
        with self._host._lock:
            if grant is None or self.lease(device_id) != grant:
                raise PermissionError("device_state")
            return operation()

    def observe(self, device_id: str) -> None:
        h = self._host
        key = device_key(device_id)
        with h._lock:
            if (not h._closing and h._phase == "listening"
                    and h._current_invite() is not None and len(h._seen) < _MAX_SEEN):
                h._devices.observe(key)
                h._seen.add(key)

    def control_admission(self) -> str:
        path = self._host._control_policy
        _private_file(path, limit=127)
        try:
            with path.open("rb") as handle:
                raw = handle.read(128)
        except FileNotFoundError:
            return "accepting"
        if len(raw) == 128:
            raise ValueError("oversized control admission")
        value = json.loads(raw)
        if value not in ("accepting", "paused"):
            raise ValueError("invalid control admission")
        return value

    def save_control_admission(self, value: str) -> None:
        path = self._host._control_policy
        _private_file(path, limit=127)
        _save_private_json(path, value)

    def profile(self, device_id: str):
        with self._host._lock:
            if not self.authorize(device_id):
                raise PermissionError("device_not_approved")
            return self._host._devices.profile(device_id)

    def update_profile(self, device_id, revision, bindings):
        with self._host._lock:
            if not self.authorize(device_id):
                raise PermissionError("device_not_approved")
            return self._host._devices.update_profile(device_id, revision, bindings)


def make_server(*, devices, private_root=None):
    # Explicit import path for packaged dependency discovery, but no native
    # lookup, endpoint initialization, or listener before local enablement.
    from .backend import BackendError, WindowsBackend
    from .rfcomm import RFCOMMListener
    from .server import MobileServer
    from .voice import PhoneDictation

    class NativePhoneBackend(WindowsBackend):
        # No cross-source hold owner exists for RC003 and native mouse edges.
        # A DOWN followed by someone else's DOWN cannot be safely released.
        drag_available = False

        def button(self, key, down):
            if down is True:
                raise BackendError("drag_unavailable_shared_ownership")
            return super().button(key, down)

    if private_root is None:
        from motedeck import config
        private_root = config.config_root()
    voice = PhoneDictation(private_root)
    voice.refresh()
    backend = NativePhoneBackend()
    server = MobileServer(RFCOMMListener(SERVICE_UUID), backend, devices, voice,
                          resume_token=devices.resume_token)
    from .control_service import ControlService

    server._control_factory = lambda computer_id, backend=backend, voice=voice: ControlService(
        devices, backend, computer_id, drag_available=False, voice=voice,
        initial_admission=devices.control_admission(), save_admission=devices.save_control_admission,
    )
    return server, voice


def _private_file(path, *, limit):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (not stat.S_ISREG(info.st_mode) or info.st_size > limit or
            (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))):
        raise ValueError("invalid private phone config path")


def _load_preference(path):
    _private_file(path, limit=511)
    try:
        with path.open("rb") as handle:
            raw = handle.read(512)
    except FileNotFoundError:
        return False, None
    if len(raw) == 512:
        raise ValueError("oversized preference")
    value = json.loads(raw)
    if type(value) is dict and type(value.get("schema")) is int and type(value.get("enabled")) is bool:
        if value["schema"] == 1 and set(value) == {"schema", "enabled"}:
            return value["enabled"], None
        if (value["schema"] == 2 and set(value) == {"schema", "enabled", "secret", "armed"}
                and type(value["armed"]) is bool and isinstance(value["secret"], str)
                and _SECRET.fullmatch(value["secret"])):
            return (False, None) if value["armed"] else (value["enabled"], value["secret"])
    raise ValueError("invalid preference")


def _save_preference(path, value, secret, armed):
    _save_private_json(path, {"schema": 2, "enabled": value, "secret": secret, "armed": armed})


def _save_private_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="ascii", dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(value, handle)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            os.replace(temp, path)
        finally:
            if not handle.closed:
                handle.close()
            temp.unlink(missing_ok=True)


class PhoneHost:
    """One in-process server; false close retains that exact server for retry."""

    def __init__(self, private_root: Path, *, server_factory=None, owner_factory=None,
                 registry_factory=DeviceRegistry, clock: Callable[[], float] = time.monotonic):
        self._lock = threading.RLock()
        self._prefs = Path(private_root) / "phone-controller-settings.json"
        self._control_policy = Path(private_root) / "phone-controller-admission.json"
        self._factory = server_factory or partial(make_server, private_root=Path(private_root))
        self._owner_factory = ReceiverOwner if owner_factory is None else owner_factory
        self._owner = None
        self._clock = clock
        self._server = self._voice = self._worker = self._devices = None
        self._gate = _Admission(self)
        self._phase, self._problem = "off", ""
        self._configured, self._closing = False, False
        self._panic_start_ns = None
        self._recovery_secret = secrets.token_hex(32)
        self._interrupt_start = False
        self._invitation = self._generation = 0
        self._deadline = 0.
        self._seen: set[str] = set()
        try:
            self._configured, secret = _load_preference(self._prefs)
            self._gate.control_admission()
            if secret is not None:
                self._recovery_secret = secret
            device_path = Path(private_root) / "phone-controller-devices.json"
            _private_file(device_path, limit=256 * 1024)
            self._devices = registry_factory(device_path)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError):
            self._configured, self._phase, self._problem = False, "unavailable", "config"
            self._devices = None

    def _current_invite(self):
        if self._invitation and self._clock() >= self._deadline:
            self._clear_invite()
        return self._invitation or None

    def _clear_invite(self):
        self._invitation = 0
        self._deadline = 0.
        if self._devices is not None:
            self._devices.clear_pending()
        self._seen.clear()

    def status(self) -> HostStatus:
        with self._lock:
            if self._phase == "listening" and getattr(self._server, "running", True) is False:
                self._phase, self._problem = "blocked", "listen_lost"
                self._clear_invite()
            active, voice_phase = getattr(self._server, "activity", (False, "idle"))
            return HostStatus(self._phase, self._configured, self._problem,
                              self._current_invite(),
                              self._phase == "listening" and
                              getattr(self._voice, "available", False) is True,
                              self._phase == "listening" and active, voice_phase)

    def control_surface(self):
        with self._lock:
            server = self._server
        control = getattr(server, "control", None) if server is not None else None
        if control is None:
            return None
        return control.snapshot()

    def note_control_shown(self, shown: bool, request_id: str | None = None, display_generation: int | None = None) -> None:
        with self._lock:
            server = self._server
        control = getattr(server, "control", None) if server is not None else None
        if control is not None:
            control.note_shown(bool(shown), request_id, display_generation)

    def decide_control(self, decision: str, request_id: str | None = None, display_generation: int | None = None) -> bool:
        with self._lock:
            server = self._server
        control = getattr(server, "control", None) if server is not None else None
        if control is None:
            return False
        surface = control.snapshot()
        target = request_id or surface.request_id
        if not target:
            return False
        control.local_decision(target, decision, display_generation=display_generation)
        return True

    def physical_picker_service(self):
        with self._lock:
            server = self._server if self._phase == "listening" else None
        return getattr(server, "control", None)

    def can_request_phone(self, phone_id: str) -> bool:
        with self._lock:
            server = self._server if self._phase == "listening" else None
        control = getattr(server, "control", None)
        return control is not None and control.can_request_phone(phone_id)

    def request_phone(self, phone_id: str) -> bool:
        with self._lock:
            server = self._server if self._phase == "listening" else None
        control = getattr(server, "control", None)
        if control is None:
            return False
        surface = control.request_phone(phone_id, str(uuid4()))
        return surface.phase == "waiting_phone"

    def can_end_current_control(self) -> bool:
        with self._lock:
            server = self._server if self._phase == "listening" else None
        control = getattr(server, "control", None)
        return control is not None and control.can_end_current_control()

    def end_current_control(self) -> bool:
        with self._lock:
            server = self._server if self._phase == "listening" else None
        control = getattr(server, "control", None)
        return control is not None and control.end_current_control()

    def set_control_admission(self, admission: str) -> bool:
        with self._lock:
            server = self._server if self._phase == "listening" else None
        control = getattr(server, "control", None)
        if control is None:
            return False
        # ControlService may consult the host admission gate while it holds
        # its own lock. Do not hold the host lock on this entry.
        control.set_admission(admission)
        return True

    def start_configured(self) -> bool:
        """Run once after app initialization; no dependency on an RC003."""
        with self._lock:
            if not self._configured:
                return False
        return self._request(True, persist=False)

    def set_enabled(self, value: bool) -> bool:
        if type(value) is not bool:
            raise TypeError("enabled must be bool")
        return self._request(value, persist=True)

    def emergency_stop(self) -> bool:
        received = time.perf_counter_ns()
        with self._lock:
            if self._closing or self._devices is None or self._phase not in {"listening", "starting", "blocked"}:
                return False
            starting = self._phase == "starting"
            self._recovery_secret = secrets.token_hex(32)
            self._panic_start_ns = received
            self._phase, self._problem = "stopping", ""
            self._clear_invite()
            LOG.info("phone panic received_ns=%d admission_closed_ns=%d", received, time.perf_counter_ns())
            if starting:
                self._interrupt_start = True
                return True
            return self._spawn(self._operate, False, True)

    def _request(self, enabled, *, persist):
        with self._lock:
            if (self._closing or self._devices is None or
                (self._worker is not None and self._worker.is_alive())):
                return False
            if enabled and (self._server is not None or self._owner is not None):
                return False
            self._phase, self._problem = ("starting" if enabled else "stopping"), ""
            self._clear_invite()
            return self._spawn(self._operate, enabled, persist)

    def _spawn(self, fn, *args):
        # Caller holds _lock; a worker cannot publish state until installed.
        worker = threading.Thread(target=fn, args=args, name="ButtonPoint-phone-host",
                                  daemon=False)
        self._worker = worker
        try:
            worker.start()
        except RuntimeError:
            self._worker = None
            self._phase = "blocked" if self._server is not None or self._owner is not None else "error"
            self._problem = "worker"
            return False
        return True

    def _close_server(self):
        with self._lock:
            server, owner = self._server, self._owner
        try:
            if server is not None:
                if server.close() is not True:
                    return False
                with self._lock:
                    self._server = self._voice = None
            if owner is not None:
                owner.close()
                with self._lock:
                    self._owner = None
        except Exception:
            return False
        return True

    def _remember(self, value, *, armed):
        with self._lock:
            secret = self._recovery_secret
        try:
            _save_preference(self._prefs, value, secret, armed)
        except OSError:
            return False
        with self._lock:
            self._configured = value
        return True

    def _operate(self, enabled, persist):
        if not enabled:
            self._finish_stop(persist)
            return
        problem = "start"
        try:
            owner = self._owner_factory()
            with self._lock:
                self._owner = owner
                if self._closing:
                    raise RuntimeError("closing")
            server, voice = self._factory(devices=self._gate)
            with self._lock:
                self._server, self._voice = server, voice
                if self._closing or self._interrupt_start:
                    raise RuntimeError("closing")
            saved = self._remember(True, armed=True)
            if saved and server.start() is False:
                raise RuntimeError("start not confirmed")
        except ReceiverBusy:
            saved = None
            problem = "receiver_busy"
        except Exception:
            saved = None
        with self._lock:
            interrupted = self._interrupt_start
            self._interrupt_start = False
            if saved is True and not self._closing and not interrupted:
                self._phase = "listening"
                return
            closing = self._closing
        if interrupted or closing:
            self._finish_stop(interrupted)
            return
        complete = self._close_server()
        with self._lock:
            interrupted = self._interrupt_start
            self._interrupt_start = False
            self._configured = False
            self._phase = ("off" if self._closing else "error") if complete else "blocked"
            self._problem = "" if self._closing and complete else (
                "stop" if not complete else "preference" if saved is False else problem)
        if interrupted:
            self._finish_stop(True)

    def _finish_stop(self, disable):
        closed = self._close_server()
        with self._lock:
            previous = self._configured
            requested = self._panic_start_ns
        closed_ns = time.perf_counter_ns()
        # A dirty marker is only cleared after verified cleanup. An interrupted
        # or failed stop therefore cannot restore control at process startup.
        saved = self._remember(False if disable else previous, armed=not closed)
        with self._lock:
            if not saved:
                self._configured = False
            self._phase = ("off" if saved else "error") if closed else "blocked"
            self._problem = "" if saved and closed else "stop" if saved else "preference"
            self._panic_start_ns = None
            if requested is not None:
                LOG.info("phone panic received_ns=%d server_closed_ns=%d confirmed_ns=%d closed=%s saved=%s",
                         requested, closed_ns, time.perf_counter_ns(), closed, saved)

    def shutdown(self, *, timeout: float = .8) -> bool:
        """Close admission before waiting. Timeouts never discard ownership."""
        deadline = time.monotonic() + max(0., timeout)
        with self._lock:
            self._closing = True
            self._clear_invite()
            worker = self._worker
            if ((worker is None or not worker.is_alive()) and
                    (self._server is not None or self._owner is not None)):
                self._phase = "stopping"
                if not self._spawn(self._operate, False, False):
                    return False
                worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(max(0., deadline - time.monotonic()))
        with self._lock:
            return ((self._worker is None or not self._worker.is_alive())
                    and self._server is None and self._owner is None)

    def invite(self) -> int:
        with self._lock:
            if self._closing or self._phase != "listening":
                raise PermissionError("not_listening")
            self._clear_invite()
            self._generation += 1
            self._invitation = self._generation
            self._deadline = self._clock() + _MAX_INVITE_SECONDS
            return self._invitation

    def cancel_invite(self) -> None:
        with self._lock:
            self._clear_invite()

    def devices(self):
        with self._lock:
            if self._devices is None:
                return []
            active = self._current_invite()
            return [
                {**device, "invite": active if device["device_id"] in self._seen
                 and device["state"] in {"pending", "revoked"} else None}
                for device in self._devices.snapshot()
                if device["state"] != "pending" or device["device_id"] in self._seen
            ]

    def approve(self, device_id, invitation, *, name=None):
        with self._lock:
            # True is not a valid integer invitation even though bool subclasses int.
            if (type(invitation) is not int or invitation != self._current_invite()
                    or self._closing or self._phase != "listening"
                    or device_id not in self._seen):
                raise PermissionError("invite_expired_or_mismatched")
            result = self._devices.approve(device_id, name)
            self._clear_invite()
            return result

    def permission(self, device_id, action):
        if action not in {"pause", "resume", "revoke"}:
            raise ValueError("unsupported_permission_change")
        with self._lock:
            if self._closing or self._devices is None or self._phase in {"starting", "stopping"}:
                raise PermissionError("permission_unavailable")
            try:
                result = getattr(self._devices, action)(device_id)
            except OSError:
                self.emergency_stop()
                self._problem = "preference"
                return False
            self._clear_invite()  # any prior offer requires a fresh local intent
            server = self._server
        if server is not None and action in {"pause", "revoke"}:
            try:
                if server.invalidate(device_id) is False:
                    raise RuntimeError("close not confirmed")
            except Exception:
                # Persisted authorization remains revoked/paused; never roll it back.
                with self._lock:
                    self._problem = "session_invalidation"
                return False
        return result is not None
