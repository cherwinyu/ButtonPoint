"""Per-app IME capture routing via Windows.Media.Internal.AudioPolicyConfig.

This helper snapshots and temporarily sets the persisted capture endpoint for
IME processes (WeType by image name). It never changes the Windows system
default playback or recording devices.

Runnable as ``python -m motedeck.ime_capture_switch``.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import tempfile
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional


LOGGER = logging.getLogger("motedeck.ime_capture_switch")

IME_CAPTURE_IMAGE_NAMES = (
    "wetype_update.exe",
    "wetype_server.exe",
    "wetype_service.exe",
    "wetype_renderer.exe",
)

# Hint only: used when more than one live endpoint name contains CABLE and Output.
CABLE_OUTPUT_ENDPOINT_HINT = "{0.0.1.00000000}.{1e8f94d7-6726-4b86-9ee1-5c87e13fb78f}"

POLICY_CONFIG_CLASS_ID = "Windows.Media.Internal.AudioPolicyConfig"
IID_POLICY_CONFIG_DOWNLEVEL = "{2a59116d-6c4f-45e0-a74f-707e3fef9258}"
IID_POLICY_CONFIG_21H2 = "{ab3d4648-e242-459f-b02f-541c70306324}"
BUILD_WINDOWS_10_1803 = 17134
BUILD_21H2 = 21390

MMDEVAPI_TOKEN = r"\\?\SWD#MMDEVAPI#"
DEVINTERFACE_AUDIO_CAPTURE = "#{2eef81be-33fa-4800-9670-1cd474972c3f}"

INDEX_RELEASE = 2
INDEX_SET_PERSISTED_DEFAULT_ENDPOINT = 25
INDEX_GET_PERSISTED_DEFAULT_ENDPOINT = 26
HR_ERROR_NOT_FOUND = 0x80070490
# Windows also returns E_INVALIDARG when the process has no persisted capture route.
HR_PROCESS_NO_AUDIO = 0x80070057

E_CAPTURE = 1
E_CONSOLE = 0
E_MULTIMEDIA = 1
E_COMMUNICATIONS = 2
CAPTURE_ROLES = (
    ("console", E_CONSOLE),
    ("multimedia", E_MULTIMEDIA),
    ("communications", E_COMMUNICATIONS),
)

DEVICE_STATE_ACTIVE = 0x00000001
STGM_READ = 0
VT_LPWSTR = 31
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

CLSID_MMDEVICE_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDEVICE_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
PKEY_DEVICE_FRIENDLY_NAME_FMTID = "{A45C254E-DF1C-4EFD-8020-67D146A850E0}"
PKEY_DEVICE_FRIENDLY_NAME_PID = 14

DEFAULT_SNAPSHOT_NAME = "clickpilot-ime-capture-snapshot.json"
IME_CAPTURE_SESSION_INACTIVE_REASON = "wetype_ime_inactive"
WETYPE_ACTIVE_CAPTURE_IMAGE = "wetype_update.exe"
WETYPE_INACTIVE_ACTIONABLE_HINT = (
    "Switch the active Windows input method to WeChat IME (WeType) in the target editor "
    "so wetype_update.exe is running, then retry."
)


class ImeCaptureSwitchError(RuntimeError):
    """Raised when per-app capture routing cannot be completed."""


class ImeCaptureSessionInactiveError(ImeCaptureSwitchError):
    """Raised when WeType background processes exist but WeType is not active."""

    reason_code = IME_CAPTURE_SESSION_INACTIVE_REASON
    actionable_hint = WETYPE_INACTIVE_ACTIONABLE_HINT


@dataclass(frozen=True)
class CaptureEndpoint:
    endpoint: str
    name: str


@dataclass(frozen=True)
class ProcessSwitchResult:
    """One IME process SetPersistedDefaultAudioEndpoint attempt."""

    pid: int
    image: str
    applied: bool
    reason: str
    roles: tuple[tuple[str, str], ...] = ()

    @property
    def result(self) -> str:
        return "applied" if self.applied else "skipped"


@dataclass(frozen=True)
class ProcessCapture:
    pid: int
    image: str
    console: Optional[str] = None
    multimedia: Optional[str] = None
    communications: Optional[str] = None

    def as_dict(self) -> dict:
        return {
            "pid": self.pid,
            "image": self.image,
            "console": self.console,
            "multimedia": self.multimedia,
            "communications": self.communications,
        }


@dataclass
class CaptureSnapshot:
    processes: list[ProcessCapture] = field(default_factory=list)
    cable_endpoint: str = ""
    cable_name: str = ""
    system_default_endpoint: str = ""
    system_default_name: str = ""
    backend: str = "audio_policy_config"
    # Fresh snapshots own nothing. None is legacy/unknown ownership and must
    # conservatively restore every remembered role. Attempts are recorded
    # before native calls, so an exception cannot silently lose partial debt.
    restore_roles: Optional[dict[int, set[str]]] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "processes": [item.as_dict() for item in self.processes],
            "cable_endpoint": self.cable_endpoint,
            "cable_name": self.cable_name,
            "system_default_endpoint": self.system_default_endpoint,
            "system_default_name": self.system_default_name,
            "backend": self.backend,
            "restore_roles": None if self.restore_roles is None else {
                str(pid): sorted(roles) for pid, roles in self.restore_roles.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CaptureSnapshot":
        processes = [
            ProcessCapture(
                pid=int(item["pid"]),
                image=str(item["image"]),
                console=item.get("console"),
                multimedia=item.get("multimedia"),
                communications=item.get("communications"),
            )
            for item in data.get("processes", [])
        ]
        raw_roles = data.get("restore_roles")
        restore_roles = None if raw_roles is None else {
            int(pid): set(roles) for pid, roles in raw_roles.items()
        }
        if restore_roles is not None:
            known = {item.pid for item in processes}
            if any(pid not in known or not roles or not roles <= {"console", "multimedia", "communications"}
                   for pid, roles in restore_roles.items()):
                raise ImeCaptureSwitchError("invalid snapshot restoration ownership")
        return cls(
            processes=processes,
            cable_endpoint=str(data.get("cable_endpoint") or ""),
            cable_name=str(data.get("cable_name") or ""),
            system_default_endpoint=str(data.get("system_default_endpoint") or ""),
            system_default_name=str(data.get("system_default_name") or ""),
            backend=str(data.get("backend") or "audio_policy_config"),
            restore_roles=restore_roles,
        )


def required_restore_roles(snapshot: CaptureSnapshot) -> dict[int, set[str]]:
    if snapshot.restore_roles is None:
        return {item.pid: {label for label, _role in CAPTURE_ROLES} for item in snapshot.processes}
    return {pid: set(roles) for pid, roles in snapshot.restore_roles.items()}


class CaptureSwitchIncomplete(ImeCaptureSwitchError):
    """An attempted native switch has retained restoration ownership."""
    def __init__(self, snapshot: CaptureSnapshot):
        super().__init__("capture switch incomplete; restoration ownership retained")
        self.snapshot = snapshot


def default_snapshot_path() -> Path:
    return Path.home() / "AppData" / "Local" / "Temp" / DEFAULT_SNAPSHOT_NAME


def pack_capture_endpoint(endpoint: Optional[str]) -> Optional[str]:
    if not endpoint:
        return None
    packed = endpoint
    if not packed.startswith(MMDEVAPI_TOKEN):
        packed = f"{MMDEVAPI_TOKEN}{packed}"
    if not packed.endswith(DEVINTERFACE_AUDIO_CAPTURE):
        packed = f"{packed}{DEVINTERFACE_AUDIO_CAPTURE}"
    return packed


def unpack_capture_endpoint(packed: Optional[str]) -> Optional[str]:
    if not packed:
        return None
    endpoint = packed
    if endpoint.startswith(MMDEVAPI_TOKEN):
        endpoint = endpoint[len(MMDEVAPI_TOKEN) :]
    if endpoint.endswith(DEVINTERFACE_AUDIO_CAPTURE):
        endpoint = endpoint[: -len(DEVINTERFACE_AUDIO_CAPTURE)]
    return endpoint or None


def is_cable_output_name(name: str) -> bool:
    folded = name.casefold()
    return "cable" in folded and "output" in folded


def ime_image_names() -> tuple[str, ...]:
    return IME_CAPTURE_IMAGE_NAMES


# --- process listing -------------------------------------------------------


class _ProcessEntry32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("cntUsage", ctypes.c_ulong),
        ("th32ProcessID", ctypes.c_ulong),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", ctypes.c_ulong),
        ("cntThreads", ctypes.c_ulong),
        ("th32ParentProcessID", ctypes.c_ulong),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_ulong),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def list_ime_processes(image_names: Optional[tuple[str, ...]] = None) -> list[tuple[int, str]]:
    if sys.platform != "win32":
        raise ImeCaptureSwitchError("per-app capture switching is only available on Windows")
    wanted = {name.casefold() for name in (image_names or ime_image_names())}
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = (ctypes.c_ulong, ctypes.c_ulong)
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.Process32FirstW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_ProcessEntry32W))
    kernel32.Process32FirstW.restype = ctypes.c_int
    kernel32.Process32NextW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_ProcessEntry32W))
    kernel32.Process32NextW.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.restype = ctypes.c_int
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
        raise ImeCaptureSwitchError("could not enumerate processes")
    found: list[tuple[int, str]] = []
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            image = entry.szExeFile.split("\0", 1)[0]
            if image.casefold() in wanted:
                found.append((int(entry.th32ProcessID), image))
            entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    found.sort(key=lambda item: (item[1].casefold(), item[0]))
    return found


# --- COM / WinRT helpers ---------------------------------------------------


def _guid(value: str):
    from comtypes import GUID

    return GUID(value)


def _ensure_com() -> None:
    import comtypes

    comtypes.CoInitialize()


class _CombaseApi:
    def __init__(self) -> None:
        combase = ctypes.WinDLL("combase")
        self.windows_create_string = combase.WindowsCreateString
        self.windows_create_string.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self.windows_create_string.restype = ctypes.c_long
        self.windows_delete_string = combase.WindowsDeleteString
        self.windows_delete_string.argtypes = [ctypes.c_void_p]
        self.windows_delete_string.restype = ctypes.c_long
        self.windows_get_string_raw_buffer = combase.WindowsGetStringRawBuffer
        self.windows_get_string_raw_buffer.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self.windows_get_string_raw_buffer.restype = ctypes.c_wchar_p
        self.ro_get_activation_factory = combase.RoGetActivationFactory
        self.ro_get_activation_factory.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        # IID is passed as POINTER(GUID); ctypes.byref(guid) is compatible.
        self.ro_get_activation_factory.restype = ctypes.c_long


_COMBINE = None


def _combase() -> _CombaseApi:
    global _COMBINE
    if _COMBINE is None:
        _COMBINE = _CombaseApi()
    return _COMBINE


def _check_hr(hr: int, context: str) -> None:
    if hr < 0:
        raise ImeCaptureSwitchError(f"{context} failed with HRESULT 0x{hr & 0xFFFFFFFF:08X}")


class _HString:
    def __init__(self, value: Optional[str]) -> None:
        self._handle = ctypes.c_void_p()
        if value is None:
            return
        api = _combase()
        hr = api.windows_create_string(value, len(value), ctypes.byref(self._handle))
        _check_hr(hr, "WindowsCreateString")

    def __enter__(self) -> ctypes.c_void_p:
        return self._handle

    def __exit__(self, *_exc: object) -> None:
        if self._handle:
            _combase().windows_delete_string(self._handle)
            self._handle = ctypes.c_void_p()


def _hstring_to_str(handle: ctypes.c_void_p) -> Optional[str]:
    if not handle:
        return None
    length = ctypes.c_uint32()
    raw = _combase().windows_get_string_raw_buffer(handle, ctypes.byref(length))
    if raw is None:
        return None
    return ctypes.wstring_at(raw, length.value)


def _policy_config_iid():
    build = sys.getwindowsversion().build
    if build < BUILD_WINDOWS_10_1803:
        raise ImeCaptureSwitchError("per-app capture routing requires Windows 10 1803 or newer")
    return _guid(IID_POLICY_CONFIG_21H2 if build >= BUILD_21H2 else IID_POLICY_CONFIG_DOWNLEVEL)


class PolicyConfigFactory:
    """Raw WinRT factory for Windows.Media.Internal.AudioPolicyConfig."""

    def __init__(self) -> None:
        api = _combase()
        iid = _policy_config_iid()
        self._ptr = ctypes.c_void_p()
        with _HString(POLICY_CONFIG_CLASS_ID) as class_id:
            hr = api.ro_get_activation_factory(class_id, ctypes.byref(iid), ctypes.byref(self._ptr))
        _check_hr(hr, "RoGetActivationFactory(AudioPolicyConfig)")

    def close(self) -> None:
        if not self._ptr:
            return
        vtable = ctypes.cast(self._ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[INDEX_RELEASE])
        release(self._ptr)
        self._ptr = ctypes.c_void_p()

    def __enter__(self) -> "PolicyConfigFactory":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def set_persisted_capture(self, process_id: int, role: int, endpoint: Optional[str]) -> bool:
        accepted, _reason = self.set_persisted_capture_result(process_id, role, endpoint)
        return accepted

    def set_persisted_capture_result(
        self, process_id: int, role: int, endpoint: Optional[str]
    ) -> tuple[bool, str]:
        packed = pack_capture_endpoint(endpoint)
        vtable = ctypes.cast(self._ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        func = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
        )(vtable[INDEX_SET_PERSISTED_DEFAULT_ENDPOINT])
        with _HString(packed) as handle:
            hr = int(func(self._ptr, process_id, E_CAPTURE, role, handle))
        # 0x80070057 means this process has no capturable session / no policy slot.
        if (hr & 0xFFFFFFFF) == HR_PROCESS_NO_AUDIO:
            return False, format_capture_switch_reason(hr)
        _check_hr(hr, "SetPersistedDefaultAudioEndpoint")
        return True, "ok"

    def get_persisted_capture(
        self, process_id: int, role: int, *, allow_missing_session: bool = True
    ) -> Optional[str]:
        vtable = ctypes.cast(self._ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        func = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )(vtable[INDEX_GET_PERSISTED_DEFAULT_ENDPOINT])
        handle = ctypes.c_void_p()
        hr = int(func(self._ptr, process_id, E_CAPTURE, role, ctypes.byref(handle)))
        if ((hr & 0xFFFFFFFF) == HR_ERROR_NOT_FOUND
                or allow_missing_session and (hr & 0xFFFFFFFF) == HR_PROCESS_NO_AUDIO):
            return None
        _check_hr(hr, "GetPersistedDefaultAudioEndpoint")
        if not handle:
            return None
        try:
            return unpack_capture_endpoint(_hstring_to_str(handle))
        finally:
            _combase().windows_delete_string(handle)


# --- MMDevice enumeration --------------------------------------------------


class _PROPERTYKEY(ctypes.Structure):
    # Windows ULONG is 32 bits even on Win64 (unlike c_ulong on LP64 hosts).
    _fields_ = [("fmtid", ctypes.c_byte * 16), ("pid", ctypes.c_uint32)]


class _PROPVARIANT_COUNTED_ARRAY(ctypes.Structure):
    _fields_ = [("cElems", ctypes.c_uint32), ("pElems", ctypes.c_void_p)]


class _PROPVARIANT_VALUE(ctypes.Union):
    # Include the counted-array storage, not just the pointer we read. The
    # native union is 16 bytes on Win64, 8 on Win32; GetValue writes the full
    # PROPVARIANT even when the requested property is a string.
    # https://learn.microsoft.com/windows/win32/api/propidlbase/ns-propidlbase-propvariant
    _fields_ = [
        ("pwszVal", ctypes.c_void_p),
        ("uhVal", ctypes.c_uint64),
        ("ca", _PROPVARIANT_COUNTED_ARRAY),
    ]


class _PROPVARIANT(ctypes.Structure):
    _anonymous_ = ("value",)
    _fields_ = [
        ("vt", ctypes.c_uint16),
        ("reserved1", ctypes.c_uint16),
        ("reserved2", ctypes.c_uint16),
        ("reserved3", ctypes.c_uint16),
        ("value", _PROPVARIANT_VALUE),
    ]


_CLSCTX_INPROC_SERVER = 1


def _vtable(ptr: ctypes.c_void_p):
    return ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents


def _release(ptr: ctypes.c_void_p) -> None:
    if not ptr:
        return
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(_vtable(ptr)[INDEX_RELEASE])(ptr)


def _ole32():
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoCreateInstance.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    ole32.PropVariantClear.argtypes = [ctypes.POINTER(_PROPVARIANT)]
    ole32.PropVariantClear.restype = ctypes.c_long
    return ole32


def _friendly_name_key() -> _PROPERTYKEY:
    from comtypes import GUID

    key = _PROPERTYKEY()
    guid = GUID(PKEY_DEVICE_FRIENDLY_NAME_FMTID)
    ctypes.memmove(ctypes.addressof(key.fmtid), ctypes.addressof(guid), 16)
    key.pid = PKEY_DEVICE_FRIENDLY_NAME_PID
    return key


def _create_mmdevice_enumerator() -> ctypes.c_void_p:
    from comtypes import GUID

    clsid = GUID(CLSID_MMDEVICE_ENUMERATOR)
    iid = GUID(IID_IMMDEVICE_ENUMERATOR)
    ptr = ctypes.c_void_p()
    hr = _ole32().CoCreateInstance(
        ctypes.byref(clsid),
        None,
        _CLSCTX_INPROC_SERVER,
        ctypes.byref(iid),
        ctypes.byref(ptr),
    )
    _check_hr(hr, "CoCreateInstance(MMDeviceEnumerator)")
    return ptr


def _device_id_and_name(device_ptr: ctypes.c_void_p) -> tuple[str, str]:
    ole32 = _ole32()
    raw = ctypes.c_wchar_p()
    get_id = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)
    )(_vtable(device_ptr)[5])
    _check_hr(int(get_id(device_ptr, ctypes.byref(raw))), "IMMDevice.GetId")
    try:
        raw_id = raw.value or ""
        endpoint = unpack_capture_endpoint(raw_id) or raw_id
    finally:
        if raw:
            ole32.CoTaskMemFree(raw)

    store = ctypes.c_void_p()
    open_store = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)
    )(_vtable(device_ptr)[4])
    _check_hr(int(open_store(device_ptr, STGM_READ, ctypes.byref(store))), "IMMDevice.OpenPropertyStore")
    name = ""
    try:
        variant = _PROPVARIANT()
        get_value = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(_PROPERTYKEY),
            ctypes.POINTER(_PROPVARIANT),
        )(_vtable(store)[5])
        key = _friendly_name_key()
        _check_hr(int(get_value(store, ctypes.byref(key), ctypes.byref(variant))), "IPropertyStore.GetValue")
        try:
            if variant.vt == VT_LPWSTR and variant.pwszVal:
                name = ctypes.wstring_at(variant.pwszVal)
        finally:
            ole32.PropVariantClear(ctypes.byref(variant))
    finally:
        _release(store)
    return endpoint, name


def list_capture_endpoints() -> list[CaptureEndpoint]:
    enumerator = _create_mmdevice_enumerator()
    try:
        collection = ctypes.c_void_p()
        enum_endpoints = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_void_p),
        )(_vtable(enumerator)[3])
        _check_hr(
            int(enum_endpoints(enumerator, E_CAPTURE, DEVICE_STATE_ACTIVE, ctypes.byref(collection))),
            "EnumAudioEndpoints",
        )
        try:
            count = ctypes.c_uint()
            get_count = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)
            )(_vtable(collection)[3])
            _check_hr(int(get_count(collection, ctypes.byref(count))), "IMMDeviceCollection.GetCount")
            item = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)
            )(_vtable(collection)[4])
            endpoints: list[CaptureEndpoint] = []
            for index in range(int(count.value)):
                device = ctypes.c_void_p()
                _check_hr(int(item(collection, index, ctypes.byref(device))), "IMMDeviceCollection.Item")
                try:
                    endpoint, name = _device_id_and_name(device)
                    endpoints.append(CaptureEndpoint(endpoint=endpoint, name=name))
                finally:
                    _release(device)
            return endpoints
        finally:
            _release(collection)
    finally:
        _release(enumerator)


def get_system_default_capture() -> CaptureEndpoint:
    enumerator = _create_mmdevice_enumerator()
    try:
        device = ctypes.c_void_p()
        get_default = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )(_vtable(enumerator)[4])
        _check_hr(
            int(get_default(enumerator, E_CAPTURE, E_MULTIMEDIA, ctypes.byref(device))),
            "GetDefaultAudioEndpoint",
        )
        try:
            endpoint, name = _device_id_and_name(device)
            return CaptureEndpoint(endpoint=endpoint, name=name)
        finally:
            _release(device)
    finally:
        _release(enumerator)


def resolve_cable_output(endpoints: Optional[list[CaptureEndpoint]] = None) -> CaptureEndpoint:
    present = endpoints if endpoints is not None else list_capture_endpoints()
    matches = [item for item in present if is_cable_output_name(item.name)]
    if not matches:
        raise ImeCaptureSwitchError("no active capture endpoint name contains CABLE and Output")
    if len(matches) == 1:
        return matches[0]
    hinted = [item for item in matches if item.endpoint.casefold() == CABLE_OUTPUT_ENDPOINT_HINT.casefold()]
    if len(hinted) == 1:
        return hinted[0]
    raise ImeCaptureSwitchError(
        f"{len(matches)} capture endpoints match CABLE Output; cannot choose one safely"
    )


def endpoint_name_map(endpoints: Optional[list[CaptureEndpoint]] = None) -> dict[str, str]:
    present = endpoints if endpoints is not None else list_capture_endpoints()
    return {item.endpoint.casefold(): item.name for item in present}


# --- snapshot / switch / restore -------------------------------------------


def _process_capture(factory: PolicyConfigFactory, pid: int, image: str) -> ProcessCapture:
    values: dict[str, Optional[str]] = {}
    for label, role in CAPTURE_ROLES:
        values[label] = factory.get_persisted_capture(pid, role)
    return ProcessCapture(pid=pid, image=image, **values)


def snapshot_ime_capture() -> CaptureSnapshot:
    _ensure_com()
    processes = list_ime_processes()
    endpoints = list_capture_endpoints()
    cable = resolve_cable_output(endpoints)
    system_default = get_system_default_capture()
    with PolicyConfigFactory() as factory:
        rows = [_process_capture(factory, pid, image) for pid, image in processes]
    return CaptureSnapshot(
        processes=rows,
        cable_endpoint=cable.endpoint,
        cable_name=cable.name,
        system_default_endpoint=system_default.endpoint,
        system_default_name=system_default.name,
        backend="audio_policy_config",
    )


def format_capture_switch_reason(hr: int) -> str:
    code = hr & 0xFFFFFFFF
    if code == HR_PROCESS_NO_AUDIO:
        return "no capturable session (HRESULT 0x80070057)"
    return f"HRESULT 0x{code:08X}"


def _read_confirmed_capture_route(
    factory: PolicyConfigFactory, pid: int, role: int
) -> tuple[bool, Optional[str]]:
    try:
        return True, factory.get_persisted_capture(pid, role, allow_missing_session=False)
    except (ImeCaptureSwitchError, OSError):
        # A process with no policy session does not prove a default route.
        return False, None


def switch_process_roles(
    factory: PolicyConfigFactory,
    item: ProcessCapture,
    endpoint: Optional[str],
    *,
    snapshot: Optional[CaptureSnapshot] = None,
) -> ProcessSwitchResult:
    """Set every capture role on one IME process and keep the per-role reason."""

    role_results: list[tuple[str, str]] = []
    accepted = False
    reasons: list[str] = []
    for label, role in CAPTURE_ROLES:
        known, current = _read_confirmed_capture_route(factory, item.pid, role)
        if known and _same_endpoint(current, endpoint):
            accepted = True
            role_results.append((label, "ok"))
            continue
        ledger = None if snapshot is None else snapshot.restore_roles
        previously_owned = ledger is None or label in ledger.get(item.pid, set())
        if ledger is not None:
            ledger.setdefault(item.pid, set()).add(label)
        ok, reason = factory.set_persisted_capture_result(item.pid, role, endpoint)
        # The policy API's explicit no-session HRESULT means no mutation.
        # It may retire only this new attempt, never a prior successful debt.
        if (not ok and reason == format_capture_switch_reason(HR_PROCESS_NO_AUDIO)
                and ledger is not None and not previously_owned):
            ledger[item.pid].discard(label)
            if not ledger[item.pid]:
                del ledger[item.pid]
        role_results.append((label, reason))
        if ok:
            accepted = True
        elif reason not in reasons:
            reasons.append(reason)
    if accepted:
        summary = "accepted"
    elif reasons:
        summary = reasons[0]
    else:
        summary = "not accepted"
    return ProcessSwitchResult(
        pid=item.pid,
        image=item.image,
        applied=accepted,
        reason=summary,
        roles=tuple(role_results),
    )


def log_process_switch_results(action: str, results: list[ProcessSwitchResult]) -> None:
    for item in results:
        LOGGER.info(
            "ime capture %s process: pid=%s image=%s result=%s reason=%s",
            action,
            item.pid,
            item.image,
            item.result,
            item.reason,
        )


def is_wetype_session_inactive(
    processes: list[ProcessCapture],
    results: list[ProcessSwitchResult],
) -> bool:
    """Return True when only non-capture WeType helpers ran and all lacked audio sessions.

    On WeType 3.0.4+, ``wetype_update.exe`` owns the WASAPI capture session and
    spawns only once WeType's TSF profile is activated in a target editor. When
    another input method is active, background helpers such as
    ``wetype_server.exe`` or ``wetype_service.exe`` remain running without an
    audio session and return ``HRESULT 0x80070057``.
    """

    if not processes or not results:
        return False
    no_session = format_capture_switch_reason(HR_PROCESS_NO_AUDIO)
    if any(item.applied or item.reason != no_session for item in results):
        return False
    images = {item.image.lower() for item in processes}
    return WETYPE_ACTIVE_CAPTURE_IMAGE not in images and any(
        image.startswith("wetype") for image in images
    )


def set_ime_capture_to_cable(
    snapshot: Optional[CaptureSnapshot] = None,
    *,
    factory: Optional[PolicyConfigFactory] = None,
) -> tuple[CaptureSnapshot, list[int], list[int], list[ProcessSwitchResult]]:
    current = snapshot or snapshot_ime_capture()
    if not current.processes:
        raise ImeCaptureSwitchError("no WeType / IME processes are running")
    _ensure_com()
    results: list[ProcessSwitchResult] = []
    context = factory if factory is not None else PolicyConfigFactory()
    try:
        with context as active_factory:
            for item in current.processes:
                results.append(switch_process_roles(
                    active_factory, item, current.cable_endpoint, snapshot=current))
    except Exception as exc:
        if required_restore_roles(current):
            raise CaptureSwitchIncomplete(current) from exc
        raise
    applied = [item.pid for item in results if item.applied]
    skipped = [item.pid for item in results if not item.applied]
    log_process_switch_results("switch", results)
    if not applied:
        if required_restore_roles(current):
            raise CaptureSwitchIncomplete(current)
        if is_wetype_session_inactive(current.processes, results):
            raise ImeCaptureSessionInactiveError(
                "AudioPolicyConfig did not accept a capture route for any IME process; "
                f"WeType appears inactive ({WETYPE_ACTIVE_CAPTURE_IMAGE} is not running). "
                f"{WETYPE_INACTIVE_ACTIONABLE_HINT}"
            )
        raise ImeCaptureSwitchError(
            "AudioPolicyConfig did not accept a capture route for any IME process"
        )
    LOGGER.info("ime capture switched for %s processes", len(applied))
    return current, applied, skipped, results


def retry_ime_capture_to_cable(
    snapshot: CaptureSnapshot,
    *,
    factory: Optional[PolicyConfigFactory] = None,
    list_processes=list_ime_processes,
) -> tuple[CaptureSnapshot, list[int], list[int], list[ProcessSwitchResult]]:
    """Retry Set for processes that had no session, and adopt newly appeared PIDs.

    Already-tracked original routes stay in ``snapshot`` so restore can still
    put them back. This does not change the Windows system default device.
    """

    if not snapshot.cable_endpoint:
        raise ImeCaptureSwitchError("snapshot has no CABLE endpoint to apply")
    _ensure_com()
    known = {item.pid: item for item in snapshot.processes}
    context = factory if factory is not None else PolicyConfigFactory()
    results: list[ProcessSwitchResult] = []
    with context as active_factory:
        for pid, image in list_processes():
            item = known.get(pid)
            if item is None:
                item = _process_capture(active_factory, pid, image)
                snapshot.processes.append(item)
                known[pid] = item
            # Existing matching routes are confirmed without another policy write.
            results.append(switch_process_roles(active_factory, item, snapshot.cable_endpoint, snapshot=snapshot))
    applied = [item.pid for item in results if item.applied]
    skipped = [item.pid for item in results if not item.applied]
    log_process_switch_results("retry", results)
    LOGGER.info("ime capture retried after hotkey for %s processes", len(results))
    return snapshot, applied, skipped, results


def restore_ime_capture(
    snapshot: CaptureSnapshot,
    *,
    factory: Optional[PolicyConfigFactory] = None,
    preserve_newer_route: bool = False,
) -> tuple[list[int], list[int], list[ProcessSwitchResult]]:
    required = required_restore_roles(snapshot)
    if not required:
        if snapshot.restore_roles is None:
            raise ImeCaptureSwitchError("unknown snapshot has no processes to restore")
        return [], [], []
    known = {item.pid: item for item in snapshot.processes}
    if not set(required) <= set(known):
        raise ImeCaptureSwitchError("restoration owner missing original process snapshot")
    # Materialize legacy debt once; confirmed role restoration retires it even
    # when a later role raises. Retrying must not overwrite already-paid roles.
    snapshot.restore_roles = {pid: set(roles) for pid, roles in required.items()}
    _ensure_com()
    results: list[ProcessSwitchResult] = []
    context = factory if factory is not None else PolicyConfigFactory()
    with context as active_factory:
        for pid, roles in required.items():
            item = known[pid]
            role_results: list[tuple[str, str]] = []
            accepted = False
            reasons: list[str] = []
            for label, role in CAPTURE_ROLES:
                if label not in roles:
                    continue
                endpoint = getattr(item, label)
                confirmed, current = _read_confirmed_capture_route(active_factory, pid, role)
                if confirmed and _same_endpoint(current, endpoint):
                    ok, reason = True, "ok"
                elif (preserve_newer_route and confirmed and snapshot.cable_endpoint
                      and not _same_endpoint(current, snapshot.cable_endpoint)):
                    LOGGER.info("kept a newer IME capture route: pid=%s role=%s", pid, label)
                    ok, reason = True, "ok"
                else:
                    ok, reason = active_factory.set_persisted_capture_result(pid, role, endpoint)
                role_results.append((label, reason))
                if ok:
                    accepted = True
                    snapshot.restore_roles[pid].discard(label)
                    if not snapshot.restore_roles[pid]:
                        del snapshot.restore_roles[pid]
                elif reason not in reasons:
                    reasons.append(reason)
            results.append(ProcessSwitchResult(
                pid=pid, image=item.image, applied=accepted,
                reason=("accepted" if accepted else (reasons[0] if reasons else "not accepted")),
                roles=tuple(role_results),
            ))
    applied = [item.pid for item in results if item.applied]
    skipped = [item.pid for item in results if not item.applied]
    log_process_switch_results("restore", results)
    LOGGER.info("ime capture restored for %s processes", len(applied))
    return applied, skipped, results


def read_process_captures(pids: Optional[list[tuple[int, str]]] = None) -> list[ProcessCapture]:
    _ensure_com()
    targets = pids if pids is not None else list_ime_processes()
    with PolicyConfigFactory() as factory:
        return [_process_capture(factory, pid, image) for pid, image in targets]


def save_snapshot(snapshot: CaptureSnapshot, path: Optional[Path] = None) -> Path:
    target = path or default_snapshot_path()
    # Preserve the previous recovery receipt if a write is interrupted.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                         prefix=target.name + ".", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(snapshot.as_dict(), indent=2))
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


def load_snapshot(path: Optional[Path] = None) -> CaptureSnapshot:
    target = path or default_snapshot_path()
    if not target.is_file():
        raise ImeCaptureSwitchError(f"snapshot file not found: {target}")
    return CaptureSnapshot.from_dict(json.loads(target.read_text(encoding="utf-8")))


# --- CLI -------------------------------------------------------------------


def _name_for(endpoint: Optional[str], names: dict[str, str]) -> str:
    if not endpoint:
        return "(none, follows default)"
    return names.get(endpoint.casefold(), "")


def format_status(
    *,
    processes: list[ProcessCapture],
    cable: Optional[CaptureEndpoint] = None,
    system_default: Optional[CaptureEndpoint] = None,
    backend: str = "audio_policy_config",
    names: Optional[dict[str, str]] = None,
) -> str:
    names = names or {}
    lines = [f"backend: {backend}"]
    if system_default is not None:
        lines.append(
            f"system_default_capture: {system_default.name} [{system_default.endpoint}]"
        )
    if cable is not None:
        lines.append(f"cable_output: {cable.name} [{cable.endpoint}]")
    if not processes:
        lines.append("ime_processes: none running")
        return "\n".join(lines)
    for item in processes:
        lines.append(f"pid={item.pid} image={item.image}")
        for label in ("console", "multimedia", "communications"):
            endpoint = getattr(item, label)
            label_name = _name_for(endpoint, names)
            shown = endpoint or "(none, follows default)"
            extra = f"  name={label_name}" if endpoint and label_name else ""
            lines.append(f"  {label}: {shown}{extra}")
    return "\n".join(lines)


def _load_live_context() -> tuple[list[CaptureEndpoint], dict[str, str], CaptureEndpoint, CaptureEndpoint]:
    _ensure_com()
    endpoints = list_capture_endpoints()
    names = endpoint_name_map(endpoints)
    return endpoints, names, resolve_cable_output(endpoints), get_system_default_capture()


def _print_process_results(results: list[ProcessSwitchResult]) -> None:
    for item in results:
        print(f"process: pid={item.pid} image={item.image} result={item.result} reason={item.reason}")


def cmd_status(_args: argparse.Namespace) -> int:
    _endpoints, names, cable, system_default = _load_live_context()
    processes = read_process_captures()
    print(
        format_status(
            processes=processes,
            cable=cable,
            system_default=system_default,
            names=names,
        )
    )
    return 0


def cmd_switch(args: argparse.Namespace) -> int:
    snapshot = snapshot_ime_capture()
    before = list(snapshot.processes)
    # Before native writes, the durable receipt must conservatively cover a
    # hard stop mid-call. Runtime ownership remains the precise fresh ledger.
    path = save_snapshot(replace(snapshot, restore_roles=None), Path(args.snapshot) if args.snapshot else None)
    try:
        snapshot, applied, skipped, results = set_ime_capture_to_cable(snapshot)
    finally:
        save_snapshot(snapshot, path)
    after = read_process_captures([(item.pid, item.image) for item in snapshot.processes])
    _endpoints, names, cable, system_default = _load_live_context()
    print("action: snapshot + set to CABLE Output")
    print(f"snapshot_path: {path}")
    print(f"applied_pids: {applied}")
    print(f"skipped_pids: {skipped}")
    _print_process_results(results)
    print("--- before ---")
    print(format_status(processes=before, cable=cable, system_default=system_default, names=names, backend=snapshot.backend))
    print("--- after ---")
    print(format_status(processes=after, cable=cable, system_default=system_default, names=names, backend=snapshot.backend))
    return _evaluate_switch(snapshot, after, applied, system_default)


def cmd_restore(args: argparse.Namespace) -> int:
    path = Path(args.snapshot) if args.snapshot else default_snapshot_path()
    snapshot = load_snapshot(path)
    try:
        applied, skipped, results = restore_ime_capture(snapshot)
    finally:
        save_snapshot(snapshot, path)
    after = read_process_captures([(item.pid, item.image) for item in snapshot.processes])
    _endpoints, names, cable, system_default = _load_live_context()
    print("action: restore snapshot")
    print(f"applied_pids: {applied}")
    print(f"skipped_pids: {skipped}")
    _print_process_results(results)
    print("--- restored ---")
    print(format_status(processes=after, cable=cable, system_default=system_default, names=names, backend=snapshot.backend))
    return _evaluate_restore(snapshot, after, system_default)


def cmd_cycle(args: argparse.Namespace) -> int:
    snapshot = snapshot_ime_capture()
    before = list(snapshot.processes)
    path = Path(args.snapshot) if args.snapshot else None
    if path is not None:
        save_snapshot(replace(snapshot, restore_roles=None), path)
    try:
        snapshot, applied, skipped, results = set_ime_capture_to_cable(snapshot)
        switched = read_process_captures([(item.pid, item.image) for item in snapshot.processes])
        restore_ime_capture(snapshot)
    finally:
        if path is not None:
            save_snapshot(snapshot, path)
    restored = read_process_captures([(item.pid, item.image) for item in snapshot.processes])
    _endpoints, names, cable, system_default = _load_live_context()
    print("action: snapshot, set to CABLE Output, restore")
    print(f"applied_pids: {applied}")
    print(f"skipped_pids: {skipped}")
    _print_process_results(results)
    print("--- before ---")
    print(format_status(processes=before, cable=cable, system_default=system_default, names=names, backend=snapshot.backend))
    print("--- after switch ---")
    print(format_status(processes=switched, cable=cable, system_default=system_default, names=names, backend=snapshot.backend))
    print("--- after restore ---")
    print(format_status(processes=restored, cable=cable, system_default=system_default, names=names, backend=snapshot.backend))
    status = _evaluate_switch(snapshot, switched, applied, system_default)
    restore_status = _evaluate_restore(snapshot, restored, system_default)
    if restore_status:
        status = restore_status
    if status == 0:
        print("result: switch and restore read back correctly; system default capture unchanged")
    return status


def _evaluate_switch(
    snapshot: CaptureSnapshot,
    after: list[ProcessCapture],
    applied: list[int],
    system_default: CaptureEndpoint,
) -> int:
    if system_default.endpoint.casefold() != snapshot.system_default_endpoint.casefold():
        print("WARNING: system default capture changed; this helper does not set it")
        return 2
    applied_set = set(applied)
    switched = [item for item in after if item.pid in applied_set]
    skipped = [item for item in after if item.pid not in applied_set]
    expected_skipped = [item for item in snapshot.processes if item.pid not in applied_set]
    if switched and not _all_roles_are(switched, snapshot.cable_endpoint):
        print("WARNING: persisted capture did not read back as CABLE Output for applied processes")
        return 3
    if not _matches_snapshot(skipped, expected_skipped):
        print("WARNING: skipped processes changed even though Set was not accepted")
        return 3
    return 0


def _evaluate_restore(
    snapshot: CaptureSnapshot,
    after: list[ProcessCapture],
    system_default: CaptureEndpoint,
) -> int:
    if system_default.endpoint.casefold() != snapshot.system_default_endpoint.casefold():
        print("WARNING: system default capture changed; this helper does not set it")
        return 2
    if not _matches_snapshot(after, snapshot.processes):
        print("WARNING: restored persisted capture does not match the snapshot")
        return 3
    return 0


def _all_roles_are(processes: list[ProcessCapture], endpoint: str) -> bool:
    wanted = endpoint.casefold()
    return all(
        (item.console or "").casefold() == wanted
        and (item.multimedia or "").casefold() == wanted
        and (item.communications or "").casefold() == wanted
        for item in processes
    )


def _same_endpoint(left: Optional[str], right: Optional[str]) -> bool:
    return (left or "").casefold() == (right or "").casefold()


def _matches_snapshot(actual: list[ProcessCapture], expected: list[ProcessCapture]) -> bool:
    by_pid = {item.pid: item for item in actual}
    if len(by_pid) != len(expected):
        return False
    for item in expected:
        got = by_pid.get(item.pid)
        if got is None:
            return False
        if not (
            _same_endpoint(got.console, item.console)
            and _same_endpoint(got.multimedia, item.multimedia)
            and _same_endpoint(got.communications, item.communications)
        ):
            return False
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m motedeck.ime_capture_switch",
        description=(
            "Show, snapshot, switch, and restore per-app capture devices for "
            "WeType processes. Never changes the Windows system default devices."
        ),
    )
    parser.add_argument(
        "--snapshot",
        help=f"snapshot JSON path (default: %%TEMP%%\\{DEFAULT_SNAPSHOT_NAME})",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="print current per-app capture for IME processes").set_defaults(func=cmd_status)
    sub.add_parser("switch", help="snapshot, then set IME processes to CABLE Output").set_defaults(func=cmd_switch)
    sub.add_parser("restore", help="restore the last (or given) snapshot").set_defaults(func=cmd_restore)
    sub.add_parser("cycle", help="snapshot, switch to CABLE Output, then restore in one run").set_defaults(func=cmd_cycle)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ImeCaptureSwitchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
