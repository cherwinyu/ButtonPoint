"""Core Audio helpers for the voice bridge.

``PlaybackMuteGuard`` still recovers only this process's own playback session.
``RenderSubscription`` is a separate one-shot render census used by the
playback-unmute guard. It does not change endpoint volume, the default device,
or capture policy, and it does not alter ``PlaybackMuteGuard``.
"""

from __future__ import annotations

import ctypes
import os
import sys
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Optional

_P = ctypes.c_void_p
_U = ctypes.c_uint32
_I = ctypes.c_int32
_GUID = ctypes.c_ubyte * 16


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", _U)]


class _VariantData(ctypes.Union):
    _fields_ = [
        ("text", ctypes.c_wchar_p),
        ("padding", ctypes.c_ubyte * (2 * ctypes.sizeof(_P))),
    ]


class _PropVariant(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_uint16),
        ("reserved", ctypes.c_uint16 * 3),
        ("data", _VariantData),
    ]


def _guid(value: str):
    return _GUID.from_buffer_copy(uuid.UUID(value).bytes_le)


def _check(result: int) -> None:
    if result < 0:
        raise OSError(f"Core Audio HRESULT 0x{result & 0xffffffff:08x}")


def _call(pointer, index: int, types: tuple, *args) -> None:
    if not pointer:
        raise OSError("Core Audio returned a null interface")
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(_P))).contents
    method = ctypes.WINFUNCTYPE(_I, _P, *types)(table[index])
    _check(int(method(pointer, *args)))


def _release(pointer) -> None:
    if pointer:
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(_P))).contents
        ctypes.WINFUNCTYPE(_U, _P)(table[2])(pointer)


class _Session:
    """Fail closed unless one active endpoint and one own session match."""

    def __init__(self, *, name: str = "", endpoint_id: str = "") -> None:
        self._name = name
        self._wanted_id = endpoint_id
        self._resources = ExitStack()
        self._volume = None
        self.endpoint_id = ""
        self.instance_id = ""
        self.muted: Optional[bool] = None

    def _pointer(self):
        pointer = _P()
        self._resources.callback(_release, pointer)
        return pointer

    def _string(self, pointer, index: int) -> str:
        value = _P()
        _call(pointer, index, (_P,), ctypes.byref(value))
        try:
            return ctypes.wstring_at(value) if value else ""
        finally:
            self._ole.CoTaskMemFree(value)

    def _device_name(self, device) -> str:
        store = self._pointer()
        _call(device, 4, (_U, _P), 0, ctypes.byref(store))
        key = _PropertyKey(_guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)
        value = _PropVariant()
        try:
            _call(store, 5, (_P, _P), ctypes.byref(key), ctypes.byref(value))
            return (value.data.text or "") if value.vt == 31 else ""
        finally:
            self._ole.PropVariantClear(ctypes.byref(value))

    def __enter__(self):
        if sys.platform != "win32":
            raise OSError("Core Audio playback sessions require Windows")
        try:
            self._ole = ctypes.WinDLL("ole32")
            self._ole.CoInitializeEx.argtypes = (_P, _U)
            self._ole.CoInitializeEx.restype = _I
            self._ole.CoUninitialize.argtypes = ()
            self._ole.CoUninitialize.restype = None
            self._ole.CoCreateInstance.argtypes = (_P, _P, _U, _P, _P)
            self._ole.CoCreateInstance.restype = _I
            self._ole.CoTaskMemFree.argtypes = (_P,)
            self._ole.CoTaskMemFree.restype = None
            self._ole.PropVariantClear.argtypes = (_P,)
            self._ole.PropVariantClear.restype = _I
            result = int(self._ole.CoInitializeEx(None, 0))
            if result >= 0:
                self._resources.callback(self._ole.CoUninitialize)
            elif result & 0xffffffff != 0x80010106:  # Already STA is also valid.
                _check(result)
            self._find()
            return self
        except Exception:
            self._resources.close()
            raise

    def __exit__(self, *_args) -> None:
        self._resources.close()

    def _find(self) -> None:
        enumerator = self._pointer()
        clsid = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
        _check(int(self._ole.CoCreateInstance(
            ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(enumerator)
        )))
        devices = self._pointer()
        _call(enumerator, 3, (_I, _U, _P), 0, 1, ctypes.byref(devices))
        count = _U()
        _call(devices, 3, (_P,), ctypes.byref(count))
        matches = []
        for index in range(count.value):
            device = self._pointer()
            _call(devices, 4, (_U, _P), index, ctypes.byref(device))
            identity = self._string(device, 5)
            if self._wanted_id:
                matched = identity == self._wanted_id
            else:
                matched = bool(self._name) and self._device_name(device) == self._name
            if matched:
                matches.append((device, identity))
        if len(matches) != 1:
            return
        device, self.endpoint_id = matches[0]
        manager = self._pointer()
        iid = _guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
        _call(device, 3, (_P, _U, _P, _P), ctypes.byref(iid), 23, None, ctypes.byref(manager))
        sessions = self._pointer()
        _call(manager, 5, (_P,), ctypes.byref(sessions))
        session_count = _I()
        _call(sessions, 3, (_P,), ctypes.byref(session_count))
        owned = []
        for index in range(session_count.value):
            control = self._pointer()
            control2 = self._pointer()
            _call(sessions, 4, (_I, _P), index, ctypes.byref(control))
            iid = _guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
            _call(control, 0, (_P, _P), ctypes.byref(iid), ctypes.byref(control2))
            pid = _U()
            state = _I()
            _call(control2, 14, (_P,), ctypes.byref(pid))
            _call(control2, 3, (_P,), ctypes.byref(state))
            if pid.value == os.getpid() and state.value == 1:
                owned.append(control2)
        if len(owned) != 1:
            return
        self.instance_id = self._string(owned[0], 13)
        self._volume = self._pointer()
        iid = _guid("87CE5498-68D6-44E5-9215-6DA47EF883D8")
        _call(owned[0], 0, (_P, _P), ctypes.byref(iid), ctypes.byref(self._volume))
        self.muted = self._read_mute()

    def _read_mute(self) -> bool:
        muted = _I()
        _call(self._volume, 6, (_P,), ctypes.byref(muted))
        return bool(muted.value)

    def unmute(self) -> None:
        context = _guid("AD39D42D-6B86-4BF7-90B1-C18E25035170")
        _call(self._volume, 5, (_I, _P), 0, ctypes.byref(context))
        if self._read_mute():
            raise OSError("Own playback session remained muted")


@dataclass(frozen=True)
class PlaybackMuteGuard:
    endpoint_id: str
    instance_id: str

    def restore_if_muted(self) -> str:
        with _Session(endpoint_id=self.endpoint_id) as session:
            if session.instance_id != self.instance_id or session.muted is None:
                return "session_changed"
            if not session.muted:
                return "waiting"
            session.unmute()
            return "restored"


def prepare_playback_mute_guard(endpoint_name: str) -> Optional[PlaybackMuteGuard]:
    if not endpoint_name:
        return None
    with _Session(name=endpoint_name) as session:
        if session.muted is not False or not session.instance_id:
            return None
        return PlaybackMuteGuard(session.endpoint_id, session.instance_id)


@dataclass(frozen=True)
class CaptureSession:
    """Read-only identity/state; no COM pointers cross threads."""
    endpoint_id: str
    instance_id: str
    pid: int
    state: int

    @property
    def identity(self) -> tuple[str, str, int]:
        return self.endpoint_id, self.instance_id, self.pid


class _CaptureSessions(_Session):
    """Reuse apartment/pointer ownership, never create a capture stream."""
    def __init__(self, pids: set[int]):
        super().__init__()
        self._pids = pids
        self.sessions: list[CaptureSession] = []

    def _find(self) -> None:
        enumerator = self._pointer()
        clsid = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
        _check(int(self._ole.CoCreateInstance(
            ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(enumerator)
        )))
        devices = self._pointer()
        _call(enumerator, 3, (_I, _U, _P), 1, 1, ctypes.byref(devices))  # Active capture endpoints.
        count = _U()
        _call(devices, 3, (_P,), ctypes.byref(count))
        if count.value > 256:
            raise OSError("capture endpoint enumeration exceeds safety limit")
        for index in range(count.value):
            device = self._pointer()
            _call(devices, 4, (_U, _P), index, ctypes.byref(device))
            endpoint = self._string(device, 5)
            manager = self._pointer()
            iid = _guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
            _call(device, 3, (_P, _U, _P, _P), ctypes.byref(iid), 23, None, ctypes.byref(manager))
            sessions = self._pointer()
            _call(manager, 5, (_P,), ctypes.byref(sessions))
            size = _I()
            _call(sessions, 3, (_P,), ctypes.byref(size))
            if not 0 <= size.value <= 512:
                raise OSError("capture session enumeration exceeds safety limit")
            for session_index in range(size.value):
                control, control2 = self._pointer(), self._pointer()
                _call(sessions, 4, (_I, _P), session_index, ctypes.byref(control))
                iid = _guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
                _call(control, 0, (_P, _P), ctypes.byref(iid), ctypes.byref(control2))
                pid = _U()
                _call(control2, 14, (_P,), ctypes.byref(pid))
                if pid.value not in self._pids:
                    continue
                state = _I()
                _call(control2, 3, (_P,), ctypes.byref(state))
                instance = self._string(control2, 13)
                if not endpoint or not instance or state.value not in (0, 1, 2):
                    raise OSError("capture session metadata is incomplete")
                self.sessions.append(CaptureSession(endpoint, instance, pid.value, state.value))


def read_capture_sessions(pids: set[int]) -> tuple[CaptureSession, ...]:
    """Failed/partial enumeration raises; do not interpret it as empty."""
    if not pids:
        return ()
    with _CaptureSessions(pids) as snapshot:
        return tuple(snapshot.sessions)


# Public vtable slots checked against mingw-w64 audiopolicy.h and wine's
# audiopolicy.idl / audioclient.idl. GetProcessId at 14 is the slot this
# module already calls for capture metadata; the register slot is the same
# IAudioSessionControl2 prefix, ten methods after QueryInterface.
RENDER_FLOW = 0
DEVICE_STATE_ACTIVE = 1
AUDIO_SESSION_STATE_ACTIVE = 1
INDEX_GET_STATE = 3
INDEX_GET_MASTER_VOLUME = 4
INDEX_SET_MUTE = 5
INDEX_GET_MUTE = 6
INDEX_REGISTER_NOTIFICATION = 10
INDEX_UNREGISTER_NOTIFICATION = 11
INDEX_GET_INSTANCE_ID = 13
INDEX_GET_PROCESS_ID = 14
INDEX_IS_SYSTEM_SOUNDS = 15
S_OK = 0
S_FALSE = 1
# audiopolicy.h: #define AUDCLNT_S_NO_SINGLE_PROCESS AUDCLNT_SUCCESS(0x00d)
# Success severity, so a negative-only HRESULT check treats it as success.
# The PID is only the session creator and is not a unique owner.
AUDCLNT_S_NO_SINGLE_PROCESS = 0x0889000D
MAX_RENDER_ENDPOINTS = 256
MAX_RENDER_SESSIONS = 512


def interpret_system_sounds(hr: int) -> Optional[bool]:
    """Map IsSystemSoundsSession's HRESULT. There is no output parameter.

    S_OK means the system-sounds session. S_FALSE means it is not. Any other
    code, including failures, is not a usable answer.
    """

    if hr == S_OK:
        return True
    if hr == S_FALSE:
        return False
    return None


def interpret_process_id(hr: int, pid: int) -> Optional[int]:
    """Return a PID only when GetProcessId reports a single owning process."""

    if hr == AUDCLNT_S_NO_SINGLE_PROCESS:
        return None
    if hr != S_OK or pid <= 0:
        return None
    return int(pid)


def _hr(pointer, index: int, types: tuple = (), *args: object) -> int:
    if not pointer:
        raise OSError("Core Audio returned a null interface")
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(_P))).contents
    method = ctypes.WINFUNCTYPE(_I, _P, *types)(table[index])
    return int(method(pointer, *args))


def process_image_name(pid: int) -> str:
    """Basename of a process, or empty when it cannot be read."""
    if sys.platform != "win32" or pid <= 0:
        return ""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (_U, _I, _U)
    kernel32.OpenProcess.restype = _P
    kernel32.QueryFullProcessImageNameW.argtypes = (
        _P, _U, ctypes.c_wchar_p, ctypes.POINTER(_U),
    )
    kernel32.QueryFullProcessImageNameW.restype = _I
    kernel32.CloseHandle.argtypes = (_P,)
    kernel32.CloseHandle.restype = _I
    handle = kernel32.OpenProcess(0x1000, 0, int(pid))
    if not handle:
        return ""
    try:
        size = _U(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return os.path.basename(buffer.value)
    finally:
        kernel32.CloseHandle(handle)


@dataclass(frozen=True)
class RenderReading:
    """One render session observed on the calling COM thread."""

    key: str
    endpoint_id: str
    instance_id: str
    pid: int
    state: int
    muted: bool
    volume: float
    system_sounds: bool

    @property
    def flow(self) -> str:
        return "Render"


class RenderSubscription:
    """Enumerate active render sessions once and register caller-owned sinks.

    The caller thread must be the only user of the returned pointers. This
    object never writes master volume and never opens a capture endpoint.
    """

    def __init__(self) -> None:
        self._ole = None
        self._owns_apartment = False
        self._owned: list[ctypes.c_void_p] = []
        self._controls: dict[str, ctypes.c_void_p] = {}
        self._volumes: dict[str, ctypes.c_void_p] = {}
        self._endpoints: dict[str, str] = {}
        self._registered: dict[str, tuple[ctypes.c_void_p, object]] = {}
        self.readings: list[RenderReading] = []
        self._closed = False
        self._unregister_failed = False

    def open(self) -> None:
        if sys.platform != "win32":
            raise OSError("Core Audio render sessions require Windows")
        ole = ctypes.WinDLL("ole32")
        ole.CoInitializeEx.argtypes = (_P, _U)
        ole.CoInitializeEx.restype = _I
        ole.CoUninitialize.argtypes = ()
        ole.CoUninitialize.restype = None
        ole.CoCreateInstance.argtypes = (_P, _P, _U, _P, _P)
        ole.CoCreateInstance.restype = _I
        ole.CoTaskMemFree.argtypes = (_P,)
        ole.CoTaskMemFree.restype = None
        result = int(ole.CoInitializeEx(None, 0))
        if result >= 0:
            self._owns_apartment = True
        elif result & 0xFFFFFFFF != 0x80010106:
            _check(result)
        self._ole = ole
        try:
            self._enumerate()
        except Exception:
            self.close()
            raise

    def close(self) -> bool:
        """Unregister, then release. False means at least one unregister failed.

        ``_hr`` returns a negative unregister code without raising. Treating
        that as success and then Release'ing the session control would drop
        our last strong reference while the callback is still registered.
        On failure the controls, managers and COM apartment stay alive for
        the rest of the process. Nothing here frees the callback block, and
        nothing here calls destroy again.
        """

        if self._closed:
            return not self._unregister_failed
        self._closed = True
        # Only sessions whose Register call succeeded are present. Failed
        # registrations were not AddRef'd by the session manager and must not
        # be unregistered.
        failed = False
        for key, (control, events) in list(self._registered.items()):
            hr = _hr(control, INDEX_UNREGISTER_NOTIFICATION, (_P,), events)
            if hr < 0:
                failed = True
                continue
            self._registered.pop(key, None)
        if failed:
            self._unregister_failed = True
            return False
        self._registered.clear()
        for pointer in reversed(self._owned):
            _release(pointer)
        self._owned.clear()
        self._controls.clear()
        self._volumes.clear()
        self._endpoints.clear()
        ole = self._ole
        self._ole = None
        if ole is not None and self._owns_apartment:
            ole.CoUninitialize()
            self._owns_apartment = False
        return True

    def register(self, key: str, events) -> None:
        control = self._controls.get(key)
        if not control:
            raise OSError("render session is no longer registered")
        hr = _hr(control, INDEX_REGISTER_NOTIFICATION, (_P,), events)
        if hr < 0:
            raise OSError(f"Core Audio HRESULT 0x{hr & 0xFFFFFFFF:08x}")
        self._registered[key] = (control, events)

    def read(self, key: str) -> Optional[RenderReading]:
        control = self._controls.get(key)
        volume = self._volumes.get(key)
        endpoint = self._endpoints.get(key, "")
        if not control or not volume or not endpoint:
            return None
        try:
            return self._reading(control, volume, endpoint)
        except OSError:
            return None

    def unmute(self, key: str, context: str) -> bool:
        volume = self._volumes.get(key)
        if not volume:
            return False
        guid = _guid(context)
        hr = _hr(volume, INDEX_SET_MUTE, (_I, _P), 0, ctypes.byref(guid))
        if hr < 0:
            raise OSError(f"Core Audio HRESULT 0x{hr & 0xFFFFFFFF:08x}")
        return not self._muted(volume)

    def _own(self) -> ctypes.c_void_p:
        pointer = _P()
        self._owned.append(pointer)
        return pointer

    def _wide(self, pointer, index: int) -> str:
        value = _P()
        _check(_hr(pointer, index, (_P,), ctypes.byref(value)))
        try:
            return ctypes.wstring_at(value) if value else ""
        finally:
            self._ole.CoTaskMemFree(value)

    def _enumerate(self) -> None:
        enumerator = self._own()
        clsid = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
        _check(int(self._ole.CoCreateInstance(
            ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(enumerator)
        )))
        devices = self._own()
        _check(_hr(enumerator, 3, (_I, _U, _P), RENDER_FLOW, DEVICE_STATE_ACTIVE, ctypes.byref(devices)))
        count = _U()
        _check(_hr(devices, 3, (_P,), ctypes.byref(count)))
        if count.value > MAX_RENDER_ENDPOINTS:
            raise OSError("render endpoint enumeration exceeds safety limit")
        seen = 0
        for index in range(count.value):
            device = self._own()
            _check(_hr(devices, 4, (_U, _P), index, ctypes.byref(device)))
            endpoint = self._wide(device, 5)
            manager = self._own()
            manager_iid = _guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
            _check(_hr(
                device, 3, (_P, _U, _P, _P),
                ctypes.byref(manager_iid), 23, None, ctypes.byref(manager),
            ))
            sessions = self._own()
            _check(_hr(manager, 5, (_P,), ctypes.byref(sessions)))
            size = _I()
            _check(_hr(sessions, 3, (_P,), ctypes.byref(size)))
            if not 0 <= size.value <= MAX_RENDER_SESSIONS:
                raise OSError("render session enumeration exceeds safety limit")
            for session_index in range(size.value):
                seen += 1
                if seen > MAX_RENDER_SESSIONS:
                    raise OSError("render session enumeration exceeds safety limit")
                control = self._own()
                control2 = self._own()
                _check(_hr(sessions, 4, (_I, _P), session_index, ctypes.byref(control)))
                control_iid = _guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
                _check(_hr(control, 0, (_P, _P), ctypes.byref(control_iid), ctypes.byref(control2)))
                instance = self._wide(control2, INDEX_GET_INSTANCE_ID)
                if not endpoint or not instance:
                    continue
                key = endpoint + "|" + instance
                volume = self._own()
                volume_iid = _guid("87CE5498-68D6-44E5-9215-6DA47EF883D8")
                _check(_hr(control2, 0, (_P, _P), ctypes.byref(volume_iid), ctypes.byref(volume)))
                reading = self._reading(control2, volume, endpoint)
                if reading is None:
                    continue
                self._controls[reading.key] = control2
                self._volumes[reading.key] = volume
                self._endpoints[reading.key] = endpoint
                self.readings.append(reading)

    def _reading(self, control, volume, endpoint: str) -> Optional[RenderReading]:
        pid = _U()
        state = _I()
        pid_hr = _hr(control, INDEX_GET_PROCESS_ID, (_P,), ctypes.byref(pid))
        owned_pid = interpret_process_id(pid_hr, int(pid.value))
        if owned_pid is None:
            return None
        state_hr = _hr(control, INDEX_GET_STATE, (_P,), ctypes.byref(state))
        if state_hr < 0:
            return None
        instance = self._wide(control, INDEX_GET_INSTANCE_ID)
        if not instance:
            return None
        system = interpret_system_sounds(_hr(control, INDEX_IS_SYSTEM_SOUNDS))
        if system is None:
            return None
        return RenderReading(
            key=endpoint + "|" + instance,
            endpoint_id=endpoint,
            instance_id=instance,
            pid=owned_pid,
            state=int(state.value),
            muted=self._muted(volume),
            volume=self._volume(volume),
            system_sounds=system,
        )

    def _muted(self, volume) -> bool:
        muted = _I()
        _check(_hr(volume, INDEX_GET_MUTE, (_P,), ctypes.byref(muted)))
        return bool(muted.value)

    def _volume(self, volume) -> float:
        level = ctypes.c_float()
        _check(_hr(volume, INDEX_GET_MASTER_VOLUME, (_P,), ctypes.byref(level)))
        return float(level.value)
