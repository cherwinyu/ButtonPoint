"""Explicit physical-remote selection shared by BLE, Raw Input and the UI.

Windows ContainerId joins the interfaces belonging to one physical device.
Only its SHA-256 digest is saved in config.json; raw IDs/paths stay in memory.
The paired-device scan runs in a disposable process using the existing bounded
diagnostics runner, including in windowed builds. It never pairs or opens GATT.
"""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import uuid

KEY = "remote_selection"
SCAN_FLAG = "--list-remote-devices"
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_MAX_DEVICES = 128
RC003_PROFILE = "xiaomi-rc003"
RC001_PROFILE = "xiaomi-rc001"
CHROMECAST_PROFILE = "chromecast-remote"
XIAOMI_PROFILES = frozenset({RC003_PROFILE, RC001_PROFILE})
KNOWN_PROFILES = frozenset({RC003_PROFILE, RC001_PROFILE, CHROMECAST_PROFILE})
# 早期试装版为了让谷歌遥控器在没有真机时也能点按，写进过一个固定 digest 的
# “模拟”条目。正式版只认真机，读到这条旧记录时直接丢弃，免得它被当成真机
# 去配对/连 GATT。
_LEGACY_SIMULATED_KEY = hashlib.sha256(
    b"RemoteMic chromecast simulation v1"
).hexdigest()


class SelectionError(ValueError):
    """An absent/invalid selection must never fall back to another remote."""


class _RawIdentityError(SelectionError):
    """Fixed metadata only; Configuration Manager returns CONFIGRET, not WinError."""

    def __init__(self, message, stage, code, *, kind=None, size=None):
        super().__init__(message)
        self.diagnostic = {"stage": stage, "configret": int(code)}
        if kind is not None:
            self.diagnostic.update(property_type=int(kind), property_size=int(size))


def container_key(value: object) -> str:
    try:
        container = uuid.UUID(str(value).strip("{}"))
    except (ValueError, TypeError, AttributeError) as exc:
        raise SelectionError("无法确认设备身份，请重新检查设备。") from exc
    if container.int in (0, 1):
        raise SelectionError("无法确认独立设备身份。")
    return hashlib.sha256(b"RemoteMic physical remote v1\0" + container.bytes).hexdigest()


def valid_key(value: object) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def empty_selection() -> dict:
    return {"schema": 1, "devices": [], "active": ""}


def normalize(value: object) -> dict:
    if value is None:
        return empty_selection()
    if not isinstance(value, dict) or set(value) != {"schema", "devices", "active"}:
        raise SelectionError("已保存的设备列表格式不正确。")
    if type(value["schema"]) is not int or value["schema"] != 1:
        raise SelectionError("设备列表版本不受支持。")
    devices, active = value["devices"], value["active"]
    if not isinstance(devices, list) or len(devices) > _MAX_DEVICES:
        raise SelectionError("设备列表格式不正确。")
    keys = set()
    records = []
    for row in devices:
        if (not isinstance(row, dict) or set(row) != {"key", "profile"}
                or not valid_key(row.get("key")) or row["key"] in keys):
            raise SelectionError("设备记录不受支持或重复。")
        keys.add(row["key"])
        if row["key"] == _LEGACY_SIMULATED_KEY:
            continue
        if row["profile"] not in KNOWN_PROFILES:
            # A record for a device type this build no longer supports is
            # dropped instead of making the whole saved selection unusable.
            continue
        records.append(dict(row))
    if not isinstance(active, str) or (active and active not in keys):
        raise SelectionError("当前设备不在已添加列表中。")
    if active not in {row["key"] for row in records}:
        active = ""
    return {"schema": 1, "devices": records, "active": active}


def active_key(settings: dict) -> str:
    return normalize(settings.get(KEY))["active"]


def require_active(settings: dict) -> str:
    key = active_key(settings)
    if not key:
        raise SelectionError("请先在设备页点击“选择设备”，确认要使用的遥控器。")
    return key


def saved_active_key() -> str:
    from . import config
    path = config.config_path(config.config_root())
    if not path.is_file():
        return ""
    if path.stat().st_size > 1024 * 1024:
        raise SelectionError("设备设置文件过大。")
    stored = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(stored, dict):
        raise SelectionError("设备设置格式不正确。")
    return active_key(stored)


def profile_for_key(selection: dict, key: str) -> str:
    return next((row["profile"] for row in normalize(selection)["devices"] if row["key"] == key), "")


def active_profile(settings: dict) -> str:
    selection = normalize(settings.get(KEY))
    return profile_for_key(selection, selection["active"])


def runtime_ready(profile: str) -> bool:
    # Capability only, not a claim that live source/permission checks passed.
    return profile in KNOWN_PROFILES


# GATT Device Information 的 Model Number String 取值（区分小米遥控器2 与
# 2 Pro）。两款都可能广播同一个通用蓝牙名，扫描时直接读型号串来判定。
_MODEL_NUMBER_PROFILES = {
    "RC001": RC001_PROFILE,
    "RC003": RC003_PROFILE,
    "ARN9": RC003_PROFILE,
}
_MODEL_NUMBER_SERVICE_UUID = "0000180a-0000-1000-8000-00805f9b34fb"
_MODEL_NUMBER_UUID = "00002a24-0000-1000-8000-00805f9b34fb"
_MODEL_NUMBER_TIMEOUT_SECONDS = 3.0

# 早期版本把“连上后读到的型号”按设备写进配置来修正列表显示。现在扫描时就
# 直接读设备型号，这条旧记录不再使用；读到后直接丢弃，不再回写。
RETIRED_MODEL_HINTS_KEY = "remote_model_hints"


def profile_for_model_number(value: object) -> str:
    """Map a GATT 0x2A24 model number string to a profile id ('' when unknown)."""

    text = "".join(str(value or "").split()).upper()
    return _MODEL_NUMBER_PROFILES.get(text, "") if text else ""


def profiles_compatible(saved: str, scanned: str) -> bool:
    """Whether a freshly scanned model may replace a saved one.

    小米两代遥控器广播名相同，旧记录里的型号可能按蓝牙名猜错了；扫描读到的是
    设备真实型号，允许用它纠正。其它型号必须完全一致。
    """

    return saved == scanned or (saved in XIAOMI_PROFILES and scanned in XIAOMI_PROFILES)


async def _model_number_profile(winrt: object, device_id: str) -> str:
    """Read the cached Device Information model number; '' when unavailable."""

    if not device_id:
        return ""
    device = await winrt.bluetooth_le_device.from_id_async(device_id)
    if device is None:
        return ""
    try:
        services = await device.get_gatt_services_for_uuid_with_cache_mode_async(
            uuid.UUID(_MODEL_NUMBER_SERVICE_UUID), winrt.bluetooth_cache_mode.CACHED)
        if services.status != winrt.gatt_communication_status.SUCCESS or not services.services:
            return ""
        characteristics = await services.services[0].get_characteristics_with_cache_mode_async(
            winrt.bluetooth_cache_mode.CACHED)
        if characteristics.status != winrt.gatt_communication_status.SUCCESS:
            return ""
        characteristic = next(
            (item for item in characteristics.characteristics
             if str(item.uuid).casefold() == _MODEL_NUMBER_UUID), None)
        if characteristic is None:
            return ""
        value = await characteristic.read_value_with_cache_mode_async(
            winrt.bluetooth_cache_mode.CACHED)
        if value.status != winrt.gatt_communication_status.SUCCESS:
            return ""
        return profile_for_model_number(bytes(value.value).decode("utf-8", "replace"))
    finally:
        device.close()


def label(key: str, profile: str = RC003_PROFILE, peers=()) -> str:
    from . import device_catalog
    if not key:
        return "未选择设备"
    size = 6
    while size < 64 and any(other != key and other[:size] == key[:size] for other in peers):
        size += 2
    name = device_catalog.profile_for(profile).display_name
    return f"{name} · {key[:size].upper()}"


def _unsupported_label(name: object, key: str) -> str:
    value = name if isinstance(name, str) else ""
    value = " ".join("".join(c for c in value if c.isprintable() or c.isspace()).split())[:64]
    return f"{value or ('未命名蓝牙设备 · ' + key[:6].upper())}（暂不支持）"


def add_device(selection: dict, row: dict) -> dict:
    result = normalize(selection)
    if row.get("profile") not in KNOWN_PROFILES or not valid_key(row.get("key")):
        raise SelectionError("这台设备暂未适配，不能添加。")
    if any(record["key"] == row["key"] for record in result["devices"]):
        return result
    if len(result["devices"]) >= _MAX_DEVICES:
        raise SelectionError("已添加设备过多，请先移除不再使用的设备。")
    result["devices"].append({"key": row["key"], "profile": row["profile"]})
    return result


def remove_device(selection: dict, key: str) -> dict:
    result = normalize(selection)
    result["devices"] = [row for row in result["devices"] if row["key"] != key]
    if result["active"] == key:
        result["active"] = ""
    return result


def select_device(selection: dict, key: str) -> dict:
    result = normalize(selection)
    if not any(row["key"] == key for row in result["devices"]):
        raise SelectionError("请先添加这台设备。")
    result["active"] = key
    return result


def select_paired_device(selection: dict, key: str, paired: list[dict],
                         *, override_profile: str = "") -> tuple[dict, bool]:
    """Prepare registration + selection without writing or activating anything.

    The legacy-owner decision uses all known Xiaomi identities, not just the
    single row being registered by this confirmation. Never infer ownership
    from an incomplete/failed scan (the caller must require a successful scan).

    override_profile：蓝牙名与型号串都分不清时（扫描兜底）由用户在弹窗里
    指定的型号；只允许用在小米两款的行上，用户指定即视为已确证。
    """
    result = normalize(selection)
    row = next((item for item in paired if item["key"] == key), None)
    if row is None or row.get("profile") not in KNOWN_PROFILES:
        raise SelectionError("未找到这台已配对且支持的设备，请刷新后重新选择。")
    if override_profile:
        if (override_profile not in XIAOMI_PROFILES
                or row["profile"] not in XIAOMI_PROFILES):
            raise SelectionError("这台设备不能手动指定型号。")
        row = dict(row, profile=override_profile, model_confirmed=True)
    saved_profile = profile_for_key(result, key)
    if saved_profile and saved_profile != row["profile"]:
        if not profiles_compatible(saved_profile, row["profile"]):
            raise SelectionError("设备型号信息与已保存记录不一致，请重新检查。")
        # 旧记录里的型号可能是按通用蓝牙名猜错的，扫描读到真实型号后以扫描为准；
        # 型号串没读到时（通用名兜底）保留已保存记录，避免把确认过的型号改错。
        if row.get("model_confirmed", True):
            result["devices"] = [
                dict(item, profile=row["profile"]) if item["key"] == key else item
                for item in result["devices"]]
    known_xiaomi = {item["key"] for item in result["devices"] + paired
                    if item.get("profile") in XIAOMI_PROFILES}
    result = select_device(add_device(result, row), key)
    return result, row["profile"] in XIAOMI_PROFILES and known_xiaomi == {key}


def candidate_key(info: object) -> str:
    from winrt.system import unbox_guid
    properties = getattr(info, "properties", {})
    value = properties.get("System.Devices.Aep.ContainerId")
    if value is None:
        raise SelectionError("无法读取所选蓝牙设备的身份。")
    return container_key(value if isinstance(value, (str, uuid.UUID)) else unbox_guid(value))


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", ctypes.c_ubyte * 16), ("pid", wintypes.DWORD)]


def _property_key(guid: str, pid: int) -> _PropertyKey:
    return _PropertyKey((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le), pid)


def raw_path_key(path: str) -> str:
    """Read interface -> devnode -> ContainerId using synchronous PnP APIs."""
    cfg = ctypes.WinDLL("cfgmgr32", use_last_error=True)
    interface_key = _property_key("78c34fc8-104a-4aca-9ea4-524d52996e57", 256)
    container_property = _property_key("8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c", 2)
    property_args = (ctypes.POINTER(_PropertyKey), ctypes.POINTER(wintypes.ULONG),
                     ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG)
    cfg.CM_Get_Device_Interface_PropertyW.argtypes = (wintypes.LPCWSTR,) + property_args
    cfg.CM_Get_Device_Interface_PropertyW.restype = wintypes.ULONG
    cfg.CM_Locate_DevNodeW.argtypes = (ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.ULONG)
    cfg.CM_Locate_DevNodeW.restype = wintypes.ULONG
    cfg.CM_Get_DevNode_PropertyW.argtypes = (wintypes.DWORD,) + property_args
    cfg.CM_Get_DevNode_PropertyW.restype = wintypes.ULONG
    name = ctypes.create_unicode_buffer(4096)
    kind, size = wintypes.ULONG(), wintypes.ULONG(ctypes.sizeof(name))
    code = cfg.CM_Get_Device_Interface_PropertyW(
        path, ctypes.byref(interface_key), ctypes.byref(kind), name, ctypes.byref(size), 0)
    if code or kind.value != 0x12 or size.value > ctypes.sizeof(name):
        raise _RawIdentityError("无法核实所选设备的按键接口。", "interface_property", code,
                                kind=kind.value, size=size.value)
    node = wintypes.DWORD()
    code = cfg.CM_Locate_DevNodeW(ctypes.byref(node), name, 0)
    if code:
        raise _RawIdentityError("所选设备的按键接口未连接。", "locate_devnode", code)
    buffer = (ctypes.c_ubyte * 16)()
    size = wintypes.ULONG(16)
    code = cfg.CM_Get_DevNode_PropertyW(
        node, ctypes.byref(container_property), ctypes.byref(kind), buffer, ctypes.byref(size), 0)
    if code or kind.value != 0x0D or size.value != 16:
        raise _RawIdentityError("无法核实所选设备的按键身份。", "container_property", code,
                                kind=kind.value, size=size.value)
    return container_key(uuid.UUID(bytes_le=bytes(buffer)))


def selected_raw_path(paths: list[str], key: str, *, resolve=None, diagnostic: dict | None = None) -> str:
    from . import hid_identity
    details = {"matching_paths": 0, "selected_paths": 0, "identity_mismatches": 0,
               "identity_failures": 0, "error_samples": [], "errors_omitted": 0}
    if diagnostic is not None:
        diagnostic.update(details, reason="no_selected_device")
    if not valid_key(key):
        raise hid_identity.NoDevicePathFoundError("no selected remote")
    resolve = resolve or raw_path_key
    matches = []
    for path in paths:
        if not hid_identity.device_path_matches_rc003(path):
            continue
        details["matching_paths"] += 1
        try:
            if resolve(path) == key:
                matches.append(path)
            else:
                details["identity_mismatches"] += 1
        except (SelectionError, OSError) as exc:
            details["identity_failures"] += 1
            if len(details["error_samples"]) < 3:
                error = {"stage": "container_identity", "error_type": "SelectionError"}
                if isinstance(exc, _RawIdentityError):
                    error.update(exc.diagnostic)
                elif isinstance(exc, OSError):
                    error.update(error_type="OSError", winerror=getattr(exc, "winerror", None),
                                 errno=exc.errno)
                details["error_samples"].append(error)
            else:
                details["errors_omitted"] += 1
            continue
    details["selected_paths"] = len(matches)
    if diagnostic is not None:
        reason = ("ambiguous_selected_interface" if len(matches) > 1 else
                  "selected_interface_found" if matches else
                  "identity_read_failed" if details["identity_failures"] else
                  "selected_identity_mismatch" if details["identity_mismatches"] else
                  "no_matching_interface")
        diagnostic.update(details, reason=reason)
    return hid_identity.select_single_device_path(matches)


async def _scan_paired() -> list[dict]:
    if sys.platform.startswith("linux"):
        from .ble_transport_bluez import scan_paired
        return await scan_paired()
    from . import ble_transport_winrt, identity
    winrt = ble_transport_winrt._import_winrt()
    selector = winrt.bluetooth_le_device.get_device_selector_from_pairing_state(True)
    devices = await winrt.device_information.find_all_async_aqs_filter_and_additional_properties(
        selector, ["System.Devices.Aep.ContainerId"])
    rows = {}
    for info in devices:
        try:
            key = candidate_key(info)
        except (SelectionError, OSError, TypeError, ValueError):
            continue
        name = getattr(info, "name", "") or ""
        matches_pro = identity.matches_rc003_name(name)
        matches_std = identity.matches_rc001_name(name)
        confirmed = True
        if matches_pro and matches_std:
            # “MI RC”是两款共用的广播名，名字本身分不清型号；未读到型号串前
            # 按遥控器2兜底，不得冒认 2 Pro。
            profile = RC001_PROFILE
            confirmed = False
        elif matches_pro:
            profile = RC003_PROFILE
        elif matches_std:
            profile = RC001_PROFILE
        elif identity.matches_chromecast_name(name):
            profile = CHROMECAST_PROFILE
        else:
            profile = ""
        if profile in XIAOMI_PROFILES:
            # 两款小米遥控器广播名相同，只有读设备信息里的型号串才分得清。
            # 读不到就沿用蓝牙名的判断，不影响列表可用。
            try:
                exact = await asyncio.wait_for(
                    _model_number_profile(winrt, str(getattr(info, "id", "") or "")),
                    timeout=_MODEL_NUMBER_TIMEOUT_SECONDS)
            except Exception:  # noqa: BLE001 - 型号读失败只退回名字判断
                exact = ""
            if exact in XIAOMI_PROFILES:
                profile = exact
                confirmed = True
            # 读不到型号串时沿用名字判断：广播名无歧义的（写明 2 Pro/遥控器2）
            # 保持确证，只有共用的 "MI RC" 才算未确证（上面已置 False）。
        # Unsupported names are display-only; saved selection still contains only digests/profiles.
        row = {"key": key, "profile": profile,
               "model_confirmed": bool(profile) and confirmed,
               "label": label(key, profile) if profile else _unsupported_label(name, key)}
        if key in rows and rows[key]["profile"] != row["profile"]:
            raise SelectionError("同一设备的类型信息存在冲突，请重新检查。")
        rows[key] = row
    if len(rows) > _MAX_DEVICES:
        raise SelectionError("配对设备过多，无法完整列出。")
    return sorted(rows.values(), key=lambda row: (not bool(row["profile"]), row["key"]))


def scan_main(args: list[str]) -> int:
    if len(args) != 1 or not args[0]:
        return 2
    try:
        rows = asyncio.run(_scan_paired())
        Path(args[0]).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    except Exception:  # no platform identity/exception escapes the disposable scan
        return 1
    return 0


def scan_paired(*, cancel_event: threading.Event | None = None) -> list[dict]:
    from . import windows_diagnostics
    with tempfile.TemporaryDirectory(prefix="remote-mic-devices-") as directory:
        result = Path(directory) / "result.json"
        command = [sys.executable]
        if not getattr(sys, "frozen", False):
            command += ["-m", "motedeck"]
        command += [SCAN_FLAG, str(result)]
        return windows_diagnostics._run_ble_diagnostics_subprocess(
            command, result_path=str(result), cancel_event=cancel_event or threading.Event(),
            timeout=windows_diagnostics.BLE_DISCOVERY_TIMEOUT_SECONDS,
            result_reader=_read_scan_result)


def _read_scan_result(result_path: str, returncode: int) -> list[dict]:
    result = Path(result_path)
    if returncode != 0 or not result.is_file() or result.stat().st_size > 65536:
        raise SelectionError("设备列表读取失败，请重试。")
    rows = json.loads(result.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or len(rows) > _MAX_DEVICES:
        raise SelectionError("设备列表读取失败，请重试。")
    keys = set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"key", "profile", "label", "model_confirmed"}
                or not valid_key(row.get("key")) or row["key"] in keys
                or not isinstance(row.get("model_confirmed"), bool)
                or row.get("profile") not in KNOWN_PROFILES | {""}):
            raise SelectionError("设备列表读取失败，请重试。")
        keys.add(row["key"])
    for row in rows:
        if row["profile"]:
            row["label"] = label(row["key"], row["profile"], keys)
        else:
            name = row.get("label")
            if isinstance(name, str):
                name = name.removesuffix("（暂不支持）")
            row["label"] = _unsupported_label(name, row["key"])
    return rows
