"""Configuration persistence with an enforced privacy contract.

The official compatibility root is ``%LOCALAPPDATA%\\RemoteMic\\RC003``,
from ``APP_ID="RemoteMic"`` (falls back to the user's home directory if
``LOCALAPPDATA`` is unset, e.g. when unit testing on non-Windows). The
ButtonPoint desktop entry point calls ``private_profile.activate()`` first, so
the running private build uses ``%LOCALAPPDATA%\\ClickPilot`` instead. Two
JSON files live in the active root: ``config.json`` (tuning/behavior) and
``key_bindings.json`` (per-button actions plus the voice hotkey).

Hard privacy rule: neither file may ever contain a real Bluetooth address,
HID device interface path/GUID, or device token. ``save_config`` and
``save_key_bindings`` actively refuse to write any of ``FORBIDDEN_KEYS`` -
this is enforced in code, not just by convention, and is covered by
tests/test_config.py and tests/test_privacy_contract.py.

The guard walks the ENTIRE structure recursively (nested dicts, and dicts
nested inside lists at any depth), not just the top-level keys - a field
like ``bindings.menu.metadata.address`` is refused exactly the same as a
top-level ``address`` key (see XRBM-014 review RETRY P1 #6).
"""

from __future__ import annotations

import copy
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .playback_unmute_apps import normalize_custom_playback_processes

APP_ID = "RemoteMic"
PRODUCT_ID = "RC003"

CONFIG_FILENAME = "config.json"
KEY_BINDINGS_FILENAME = "key_bindings.json"

SCHEMA_VERSION = 18

# New-install factory defaults for the private ButtonPoint build.
# Existing files keep explicit values, including an empty hotkey or interval map.
DEFAULT_VOICE_HOTKEY = "rctrl"
DEFAULT_BUTTON_DOUBLE_CLICK_INTERVAL_MS = 200
DEFAULT_BUTTON_DOUBLE_CLICK_INTERVAL_BUTTONS = ("up", "down", "left", "right", "ok")


VOICE_PROVIDER_WETYPE = "wetype"
WETYPE_VOICE_KEY_NAME = "微信输入法语音"
VOICE_HOTKEY_SOURCE_DEFAULT = "default"
VOICE_HOTKEY_SOURCE_AUTO = "auto"
VOICE_HOTKEY_SOURCE_MANUAL = "manual"
VALID_VOICE_HOTKEY_SOURCES = frozenset(
    {
        VOICE_HOTKEY_SOURCE_DEFAULT,
        VOICE_HOTKEY_SOURCE_AUTO,
        VOICE_HOTKEY_SOURCE_MANUAL,
    }
)

CLOSE_BEHAVIOR_HIDE_TO_TRAY = "hide_to_tray"
CLOSE_BEHAVIOR_QUIT = "quit"
VALID_CLOSE_BEHAVIORS = frozenset(
    {CLOSE_BEHAVIOR_HIDE_TO_TRAY, CLOSE_BEHAVIOR_QUIT}
)

# 语音输入源：模式1 用遥控器麦克风，模式2 用本机麦克风。
VOICE_INPUT_SOURCE_REMOTE = "remote"
VOICE_INPUT_SOURCE_LOCAL = "local"
VOICE_INPUT_SOURCES = (
    VOICE_INPUT_SOURCE_REMOTE,
    VOICE_INPUT_SOURCE_LOCAL,
)

# 每条语音键单独的录音增益：-3 ~ +3 档，每档 6dB，0 表示不调整。
VOICE_KEY_GAIN_MIN = -3
VOICE_KEY_GAIN_MAX = 3

# 模式切换气泡配色。深色（黑底白字）是默认值；off 表示切换时不弹气泡。
VOICE_CYCLE_TOAST_DARK = "dark"
VOICE_CYCLE_TOAST_LIGHT = "light"
VOICE_CYCLE_TOAST_OFF = "off"
VOICE_CYCLE_TOAST_THEMES = (
    VOICE_CYCLE_TOAST_DARK,
    VOICE_CYCLE_TOAST_LIGHT,
    VOICE_CYCLE_TOAST_OFF,
)

# 模式切换气泡相对默认位置的纵向偏移（像素，正值向上）。设置页可以让用户
# 把气泡从默认的贴底位置往上挪，避免被任务栏或输入法面板挡住。
VOICE_CYCLE_TOAST_OFFSET_MIN = 0
VOICE_CYCLE_TOAST_OFFSET_MAX = 400

# 一条语音键配置的自定义名称上限，避免配置文件被写爆。
MAX_VOICE_KEY_NAME_LENGTH = 32

RUNTIME_LEGACY_VOICE_MODE_KEY = "_legacy_voice_trigger_mode"
RUNTIME_REMOVED_VOICE_BINDINGS_KEY = "_removed_voice_bindings"
RUNTIME_REMOVED_WINDOWS_DICTATION_KEY = "_removed_windows_dictation"
RUNTIME_READ_ONLY_KEY = "_configuration_read_only"
_RUNTIME_ONLY_KEYS = frozenset(
    {
        RUNTIME_LEGACY_VOICE_MODE_KEY,
        RUNTIME_REMOVED_VOICE_BINDINGS_KEY,
        RUNTIME_REMOVED_WINDOWS_DICTATION_KEY,
        RUNTIME_READ_ONLY_KEY,
    }
)

# Any config key matching one of these names is refused at save time,
# regardless of which file it would land in.
FORBIDDEN_KEYS = frozenset(
    {
        "address",
        "bluetooth_address",
        "bt_address",
        "mac_address",
        "device_match",
        "device_id",
        "ble_device_id",
        "device_path",
        "hid_device_path",
        "raw_device_path",
        "device_token",
        "interface_id",
        "device_interface_id",
    }
)


class ConfigPrivacyError(Exception):
    """Raised when code attempts to persist a forbidden identity field."""


class ConfigFormatError(ValueError):
    """Raised when a persisted JSON document is not an object."""


class ConfigTransactionError(RuntimeError):
    """Raised when a paired settings save also fails to roll back."""


class ConfigReadOnlyError(ValueError):
    """A preview of unreadable settings must never replace the saved files."""


@dataclass(frozen=True)
class SettingsLoadIssue:
    filename: str
    error_type: str
    message: str


_SETTINGS_READ_ERRORS = (
    OSError, ValueError, TypeError, AttributeError, RecursionError, ConfigPrivacyError,
)


def _settings_load_issue(filename: str, error: Exception) -> SettingsLoadIssue:
    from . import remote_selection, remote_settings

    if isinstance(error, json.JSONDecodeError):
        message = "JSON 内容不完整或格式错误。"
    elif isinstance(error, UnicodeError):
        message = "文件编码无法读取。"
    elif isinstance(error, OSError):
        message = "文件无法读取。"
    elif isinstance(error, ConfigPrivacyError):
        message = "含有不支持保存的设备信息。"
    elif isinstance(error, (remote_selection.SelectionError, remote_settings.RemoteSettingsError)):
        message = str(error)  # These validators contain fixed messages only.
    elif isinstance(error, ConfigFormatError) and str(error) in {
        "录音方式不受支持。", "最长录音时间不受支持。",
    }:
        message = str(error)
    else:
        message = "配置内容格式不正确。"
    return SettingsLoadIssue(filename, type(error).__name__, message)


def config_root() -> Path:
    from . import dev_session, private_profile
    if dev_session.is_isolated():
        return dev_session.isolated_root()
    # An explicitly supplied LOCALAPPDATA is retained for isolated test and
    # migration callers. Native Linux installs use XDG and never touch Windows.
    import sys
    if sys.platform.startswith("linux") and not os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
        if not base.is_absolute():
            base = Path.home() / ".config"
        if private_profile.is_active():
            return private_profile.config_root_for_base(str(base))
        return base / APP_ID / PRODUCT_ID
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        base = str(Path.home())
    if private_profile.is_active():
        return private_profile.migrate_private_config(base)
    return Path(base) / APP_ID / PRODUCT_ID


def config_path(root: Path = None) -> Path:  # type: ignore[assignment]
    return (root or config_root()) / CONFIG_FILENAME


def key_bindings_path(root: Path = None) -> Path:  # type: ignore[assignment]
    return (root or config_root()) / KEY_BINDINGS_FILENAME


# 外部插件（Vokie）下发的语音键统一打这个标记：它们自带快捷键，只能排序、
# 开关，不能改快捷键，也不能在插件仍然连接时删除。
VOICE_KEY_PLUGIN_VOKIE = "vokie"
# Reserved marker from legacy voice slots. Their ids must not be reassigned.
VOICE_KEY_PLUGIN_OPENMEXIA = "openmexia"


def is_locked_plugin_id(value: object) -> bool:
    """Whether one plugin id means “this key is owned by an external plugin”."""

    return bool(_normalize_plugin_id(value))


def is_openmexia_plugin_id(value: object) -> bool:
    """Identify the retired slot without freeing its id for an old binding."""

    return _normalize_plugin_id(value) == VOICE_KEY_PLUGIN_OPENMEXIA


def _normalize_plugin_id(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip().lower()[:64]


def _default_voice_key_config(
    *,
    slot: int = 1,
    name: str = "",
    hotkey: str = "",
    source: str = VOICE_INPUT_SOURCE_REMOTE,
    device: str = "",
    enabled: bool = True,
    plugin: str = "",
    plugin_mode: str = "",
    provider: str = "",
    short_press_resend: bool = False,
    gain_steps: int = 0,
    gain_auto: bool = False,
    tsf_switch: bool = False,
    tsf_profile: str = "",
    badge_text: str = "",
    badge_glyph: str = "",
    badge_color: str = "",
    badge_bg: str = "",
) -> Dict[str, Any]:
    plugin_id = _normalize_plugin_id(plugin)
    retired = is_openmexia_plugin_id(plugin_id)
    # 插件键的快捷键由插件接管，TSF 切换同理，插件项永远不保存这两个字段。
    tsf_enabled = bool(tsf_switch) and not is_locked_plugin_id(plugin_id)
    return {
        "id": int(slot),
        "name": name,
        "hotkey": "" if retired else hotkey,
        "source": source,
        "device": device,
        # 关闭的语音键仍然保留在列表里，只是运行时会被跳过。排序和开关都
        # 直接作用在列表顺序上，所以 id 不能再按大小重排。
        "enabled": bool(enabled) and not retired,
        # 非空表示这条语音键由外部插件提供（当前只有 Vokie）。
        "plugin": plugin_id,
        # 插件下发的模式 id（如 vokie-quick-note）：用户改名字也不影响
        # 认回这条语音键和运行时认模式。
        "plugin_mode": _normalize_plugin_id(plugin_mode),
        **({"provider": VOICE_PROVIDER_WETYPE}
           if provider == VOICE_PROVIDER_WETYPE and not plugin_id else {}),
        # 短按延迟发送：只对这一条非插件语音键生效。按下后把这唯一一次
        # 快捷键推迟一小段时间再注入（松手不再补发第二次），避开同时支持
        # 短按/长按的输入法；插件键的快捷键由插件自己接管，这里保持 False。
        "short_press_resend": bool(short_press_resend),
        # 这条语音键单独的录音增益，-3~+3 档，每档 6dB，0 表示不调整。
        "gain_steps": _clamp_gain_steps(gain_steps),
        # 自动增益：按峰值把整段录音归一化到 70%，与手动档二选一。
        "gain_auto": bool(gain_auto),
        # TSF 切换：按下这条语音键时先把系统输入法切到 tsf_profile 指定的
        # 那一项，再注入快捷键。部分输入法只有成为当前 TSF 才响应语音。
        # 插件键不参与，见上面的 tsf_enabled。
        "tsf_switch": tsf_enabled,
        "tsf_profile": (
            _normalize_tsf_profile(tsf_profile) if tsf_enabled else ""
        ),
        # 语音键徽章：方框里的单字/图标与文字颜色，用于托盘指示当前语音
        # 模式和切换气泡的着色。三项都为空时按自动规则显示（命名取首字，
        # 未命名取列表位置数字），颜色跟随主题默认字色。badge_bg 强制方框
        # 底色（dark/light），空串跟随系统深浅模式。
        "badge_text": _normalize_voice_badge_text(badge_text),
        "badge_glyph": _normalize_voice_badge_glyph(badge_glyph),
        "badge_color": _normalize_voice_badge_color(badge_color),
        "badge_bg": _normalize_voice_badge_bg(badge_bg),
    }


def _normalize_voice_badge_text(value: object) -> str:
    """徽章单字：只保留一个字符（用户输入的名称首字/自定义单字）。"""

    if not isinstance(value, str):
        return ""
    return value.strip()[:1]


def _normalize_voice_badge_glyph(value: object) -> str:
    """徽章图标：存 Segoe Fluent/MDL2 码点（如 E720），渲染时转字符。"""

    if not isinstance(value, str):
        return ""
    text = value.strip().upper().removeprefix("U+")
    if not text:
        return ""
    try:
        code = int(text, 16)
    except ValueError:
        return ""
    if not 0xE000 <= code <= 0xF8FF:
        return ""
    return f"{code:04X}"


def _normalize_voice_badge_color(value: object) -> str:
    """徽章颜色：只接受 #RRGGBB，空串表示跟随主题默认字色。"""

    if not isinstance(value, str):
        return ""
    text = value.strip().upper()
    if not text:
        return ""
    if not text.startswith("#"):
        text = "#" + text
    body = text[1:]
    if len(body) != 6 or any(c not in "0123456789ABCDEF" for c in body):
        return ""
    return "#" + body


def _normalize_voice_badge_bg(value: object) -> str:
    """徽章方框底色：dark/light 强制深浅，空串跟随系统深浅模式。"""

    if not isinstance(value, str):
        return ""
    text = value.strip().casefold()
    return text if text in ("dark", "light") else ""


def voice_key_badge(config_data: Dict[str, Any], slot: int) -> Dict[str, str]:
    """Return one voice key's badge (glyph/text/color + auto display)."""

    empty = {"glyph": "", "text": "", "color": "", "bg": "", "display": "", "auto": True}
    try:
        slot_number = int(slot)
    except (TypeError, ValueError):
        return empty
    for position, entry in enumerate(voice_key_configs(config_data), start=1):
        if entry["id"] != slot_number:
            continue
        glyph = entry.get("badge_glyph", "")
        text = entry.get("badge_text", "")
        color = entry.get("badge_color", "")
        auto = not glyph and not text
        if glyph:
            display = chr(int(glyph, 16))
        elif text:
            display = text
        else:
            # 自动规则：命名了取首字，未命名按列表位置显示 1、2、3...
            name = _normalize_voice_key_name(entry.get("name"))
            display = name[:1] if name else str(position)
        return {
            "glyph": glyph,
            "text": text,
            "color": color,
            "bg": str(entry.get("badge_bg", "") or ""),
            "display": display,
            "auto": auto,
        }
    return empty


def _normalize_tsf_profile(value: object) -> str:
    """Return a stored ``langid:clsid:guid`` TSF profile id, or ""."""

    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > 120:
        return ""
    parts = text.split(":")
    if len(parts) != 3 or not all(part for part in parts):
        return ""
    return text


def _clamp_gain_steps(value: object) -> int:
    try:
        steps = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return max(VOICE_KEY_GAIN_MIN, min(VOICE_KEY_GAIN_MAX, steps))


DOUBLE_CLICK_INTERVAL_MS_DEFAULT = 250
DOUBLE_CLICK_INTERVAL_MS_MIN = 100
DOUBLE_CLICK_INTERVAL_MS_MAX = 500
# Per-button overrides may be 0 (no single/double wait). Missing key inherits
# the global default above.
BUTTON_DOUBLE_CLICK_INTERVAL_MS_MIN = 0
BUTTON_DOUBLE_CLICK_INTERVAL_MS_MAX = DOUBLE_CLICK_INTERVAL_MS_MAX
# 语音键卡片间隔是短按阈值 S（按住多久算说话），不是双击窗口 W。
# 0 是「未单独保存」的占位：PTT 且没有点按动作时 S=0，按下即说。
# 开了点按切模式且没有单独的麦克风卡片间隔时，S 用 180ms 默认值，
# 不再取与全局双击间隔（250ms）的较长值。已保存的卡片间隔按原值当作 S，
# 所以设成 100–179ms 时，本机分类可以比 180ms 更短；仅旧版门锁/插件
# 兼容窗口仍写 max(0.18, card)，那是既有裂缝，不要再把它当成运行时 S。
# 不要改全局 250ms，也不要改十字键/确定键的 200ms。
VOICE_TAP_INTERVAL_MS_DEFAULT = 0
VOICE_SHORT_PRESS_THRESHOLD_MS_DEFAULT = 180


def default_config() -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        # Existing installations predate multi-device selection and must
        # continue to open as RC003 rather than silently switching behavior.
        "selected_device_profile": "xiaomi-rc003",
        # RC003's upstream decoder applies a 10 dB speech gain before the
        # 16 kHz PCM is sent to the virtual microphone.
        "gain_db": 10.0,
        "remote_recording_limit_seconds": 120,
        "retry_delay": 2.0,
        "max_retry_delay": 60.0,
        "voice_hotkey": DEFAULT_VOICE_HOTKEY,
        "voice_hotkeys": {"hold": DEFAULT_VOICE_HOTKEY},
        # auto: follow this computer's WeType hold-to-talk key.
        # manual: keep the shortcut the user recorded.
        # default/empty is resolved at runtime, not rewritten here.
        # A factory rctrl value with an empty source resolves as manual.
        "voice_hotkey_source": VOICE_HOTKEY_SOURCE_AUTO,
        # 语音键配置列表：每条是一套独立的按住说话配置（名称、麦克风快捷键、
        # 麦克风来源与设备）。id 一旦分配就不再变化，动作编码为 voice_hold_<id>，
        # 因此删除中间一条不会改变其它按键已经绑定的语音键。
        "voice_key_configs": [_default_voice_key_config(hotkey=DEFAULT_VOICE_HOTKEY)],
        # Per hold-to-talk slot host shortcut. Slot 1 follows the factory
        # default until the user records a different key or clears it.
        # Kept as a derived compatibility mirror of the first two entries.
        "voice_slot_hotkeys": {"1": DEFAULT_VOICE_HOTKEY, "2": ""},
        # 语音输入源。模式1（remote）用遥控器自带麦克风：只有话筒键能触发、
        # 只有语音1 生效、只支持按住说话（短按不惊动输入法）。模式2（local）
        # 改用本机麦克风，语音1/2 可以绑任意按键，短按锁存和长按都支持。
        # 现在以 voice_key_configs 为准，这两个字段保留为该列表首项的镜像。
        "voice_input_source": VOICE_INPUT_SOURCE_REMOTE,
        # 模式2 使用本机哪个录音设备；空值表示尚未选择，模式2 保持静默。
        "voice_local_input_device": "",
        # 短按切换模式（默认打开）。打开后话筒键的短按在已配置的语音键
        # 之间循环切换；每条语音键还可以单独打开“短按延迟发送”，把这一次
        # 快捷键推迟下发，避开输入法的短按/长按竞争。
        "voice_cycle_short_press": True,
        # Momentary per-app IME capture switch: on voice-button down, route
        # WeType processes to CABLE Output; restore the remembered devices
        # after the IME hotkey is released. Default on if the key is absent.
        "ime_capture_switch": True,
        # Shared across devices. New and missing values are on. An explicit
        # false stays off and the voice runtime must not create the
        # playback-restore thread. This flag does not select an endpoint,
        # change a volume, or delay the hotkey, and it is not a health light.
        "playback_unmute_on_voice": True,
        "playback_unmute_custom_processes": [],
        # 切换模式时在鼠标所在屏幕底部弹出的小气泡配色：dark / light / off。
        "voice_cycle_toast_theme": VOICE_CYCLE_TOAST_DARK,
        # 气泡相对默认底部位置的额外上移像素，0 表示贴默认位置。
        "voice_cycle_toast_offset": 0,
        # Empty until the user explicitly picks one in settings; voice fails
        # closed while this is empty (see audio_output.resolve_selected_endpoint).
        # Both fields together disambiguate endpoints that share a display
        # name across host APIs (e.g. the same device exposed via both
        # Windows WASAPI and MME) - name alone is not always unique.
        "output_endpoint_name": "",
        "output_endpoint_host_api": "",
        # Desktop-shell behavior. Windows login startup itself is owned by
        # the user's HKCU Run value and is deliberately not mirrored here.
        "launch_bridge_on_app_start": False,
        # 记住用户离开时 Vokie 插件连接是开还是关：开着的话下次启动直接恢复
        # 监听，不用再点一次「开启插件连接」；关着的话启动后也保持关闭。
        "voice_plugin_auto_connect": False,
        "diagnostic_trace_enabled": False,
        # Voice-gesture samples in the existing diagnostic trace. Missing or
        # any value other than false stays on; false turns only this sampling off.
        "voice_gesture_diag_enabled": True,
        "close_behavior": CLOSE_BEHAVIOR_HIDE_TO_TRAY,
        "taskbar_icon_hidden": False,
        # Shared double-press window used as the fallback when a button has
        # no per-key override, in milliseconds.
        "double_click_interval_ms": DOUBLE_CLICK_INTERVAL_MS_DEFAULT,
        # Optional per-button overrides (button id -> milliseconds).
        # New installs set 200ms for the D-pad and OK; an explicit stored
        # map, including {}, is kept as-is on upgrade.
        "button_double_click_interval_ms": {
            button: DEFAULT_BUTTON_DOUBLE_CLICK_INTERVAL_MS
            for button in DEFAULT_BUTTON_DOUBLE_CLICK_INTERVAL_BUTTONS
        },
        # Legacy compatibility field; all ButtonPoint icon consumers ignore it.
        "brand_icon_mode": 0,
        # A portable build offers each exact helper binary once. The explicit
        # device-page action remains available after the automatic prompt.
        "hid_helper_setup_prompted_offer_id": "",
    }


def _find_forbidden_key_paths(
    node: Union[Dict[str, Any], List[Any], Any], path: str = ""
) -> List[str]:
    """Recursively collect dotted-path locations of any forbidden key,
    found at any nesting depth inside dicts and lists-of-dicts.
    """

    found: List[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            child_path = f"{path}.{key}" if path else str(key)
            if isinstance(key, str) and key.casefold() in FORBIDDEN_KEYS:
                found.append(child_path)
            found.extend(_find_forbidden_key_paths(value, child_path))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            found.extend(_find_forbidden_key_paths(item, f"{path}[{index}]"))
    return found


def _assert_no_forbidden_keys(data: Dict[str, Any]) -> None:
    found = _find_forbidden_key_paths(data)
    if found:
        raise ConfigPrivacyError(
            "refusing to persist forbidden identity field(s) at: "
            + ", ".join(sorted(found))
        )


def load_config(path: Path) -> Dict[str, Any]:
    stored = _read_settings_document(path)
    from . import voice_tray_badge
    voice_tray_badge.backup_retired_voice_tray_badge(path, stored)
    return _normalize_loaded_config(stored)


def _normalize_loaded_config(stored: dict) -> Dict[str, Any]:
    from . import remote_selection, remote_settings
    config = default_config()
    if stored:
        stored = remote_settings.project(stored, remote_settings.CONFIG_FIELDS,
                                         remote_selection.active_key(stored))
        # Normalize the persisted voice fields before merging defaults. A
        # shallow merge would otherwise make a newly introduced default look
        # like an explicitly saved top-level/nested shortcut and could hide
        # the old value that is actually present in the file.
        _normalize_voice_hotkey(stored)
        _normalize_voice_input_source(stored)
        stored.pop(remote_selection.RETIRED_MODEL_HINTS_KEY, None)
        if "voice_key_configs" not in stored:
            # 旧文件还没有语音键列表：用旧的两个槽位和全局麦克风设置迁移，
            # 迁移后旧字段只作为镜像保留。
            stored["voice_key_configs"] = _legacy_voice_key_configs(stored)
        _normalize_voice_key_configs(stored)
        _normalize_desktop_behavior(stored)
        # Fields retired by schema 18 stay readable in an old record so the file
        # opens and its live settings survive, but they must not leak into the
        # runtime view (or ride back to disk at the top level on the next save).
        for field in remote_settings.CONFIG_RETIRED_FIELDS:
            stored.pop(field, None)
        config.update(stored)
    _normalize_voice_hotkey(config)
    _normalize_voice_input_source(config)
    _normalize_voice_key_configs(config)
    _normalize_desktop_behavior(config)
    if remote_selection.KEY in config:
        config[remote_selection.KEY] = remote_selection.normalize(config[remote_selection.KEY])
    profile = remote_selection.active_profile(config)
    if profile:
        config["selected_device_profile"] = profile
    _normalize_remote_recording_limit(config)
    from . import voice_tray_badge
    voice_tray_badge.retire_voice_tray_badge_fields(config)
    return config


def _preview_config(path: Path) -> Dict[str, Any]:
    """Best-effort display only. Never repair or write the original document."""
    from . import remote_selection, remote_settings

    try:
        stored = _read_settings_document(path)
        try:
            active = remote_selection.active_key(stored)
        except remote_selection.SelectionError:
            stored.pop(remote_selection.KEY, None)
            # An unknown owner cannot borrow any device's private settings.
            if remote_settings.STORE in stored:
                for field in remote_settings.CONFIG_FIELDS:
                    stored.pop(field, None)
            stored.pop(remote_settings.STORE, None)
            active = ""
        try:
            stored = remote_settings.project(stored, remote_settings.CONFIG_FIELDS, active)
        except remote_settings.RemoteSettingsError:
            store = stored.get(remote_settings.STORE)
            try:
                # An unrelated broken record must not hide a valid selected
                # record in this read-only preview. The original stays intact.
                if (not isinstance(store, dict) or type(store.get("schema")) is not int
                        or store["schema"] != 1 or not isinstance(store.get("records"), dict)):
                    raise remote_settings.RemoteSettingsError("invalid preview store")
                preview = dict(stored)
                preview[remote_settings.STORE] = {
                    "schema": 1,
                    "records": {active: store["records"][active]} if active in store["records"] else {},
                    "unassigned": {} if active else store.get("unassigned", {}),
                }
                stored = remote_settings.project(preview, remote_settings.CONFIG_FIELDS, active)
            except remote_settings.RemoteSettingsError:
                for field in remote_settings.CONFIG_FIELDS:
                    stored.pop(field, None)
        stored.pop(remote_settings.STORE, None)
        stored.pop(remote_settings.OWNER, None)
        from .voice_preferences import LIMITS, DEFAULT_LIMIT
        stored.pop("remote_recording_mode", None)
        limit = stored.get("remote_recording_limit_seconds", DEFAULT_LIMIT)
        if type(limit) is not int or limit not in LIMITS:
            stored["remote_recording_limit_seconds"] = DEFAULT_LIMIT
        return _normalize_loaded_config(stored)
    except _SETTINGS_READ_ERRORS:
        return default_config()


def load_window_settings(root: Path) -> tuple[dict, dict, tuple[SettingsLoadIssue, ...]]:
    """Open the settings shell even when the strict runtime loaders reject data.

    Preview values remain process-local and are write-protected as a pair.
    The bridge and all other consumers retain the strict loaders above/below.
    """
    from . import remote_selection

    issues = []
    try:
        settings = load_config(config_path(root))
    except _SETTINGS_READ_ERRORS as error:
        issues.append(_settings_load_issue(CONFIG_FILENAME, error))
        settings = _preview_config(config_path(root))
    try:
        bindings = (_load_key_bindings_for_selection(key_bindings_path(root), settings)
                    if issues else load_key_bindings(key_bindings_path(root)))
    except _SETTINGS_READ_ERRORS as error:
        issues.append(_settings_load_issue(KEY_BINDINGS_FILENAME, error))
        bindings = default_key_bindings(remote_selection.active_profile(settings))
        bindings["bindings"] = {}  # Do not present fallback actions as saved mappings.
    if issues:
        settings[RUNTIME_READ_ONLY_KEY] = True
        bindings[RUNTIME_READ_ONLY_KEY] = True
    return settings, bindings, tuple(issues)


def save_config(path: Path, config: Dict[str, Any]) -> None:
    from . import remote_selection, remote_settings, voice_tray_badge
    persisted = _without_runtime_only_keys(config)
    voice_tray_badge.retire_voice_tray_badge_fields(persisted)
    persisted.pop("voice_other_key_switch", None)
    persisted.pop("openmexia_auto_connect", None)
    if isinstance(persisted.get("voice_key_configs"), list):
        persisted["voice_key_configs"] = [
            {**entry, "enabled": False, "hotkey": ""}
            if isinstance(entry, dict) and is_openmexia_plugin_id(entry.get("plugin"))
            else entry
            for entry in persisted["voice_key_configs"]
        ]
    if remote_selection.KEY in persisted:
        persisted[remote_selection.KEY] = remote_selection.normalize(persisted[remote_selection.KEY])
    _assert_no_forbidden_keys(persisted)
    _normalize_voice_hotkey(persisted)
    _normalize_voice_input_source(persisted)
    _normalize_desktop_behavior(persisted)
    profile = remote_selection.active_profile(persisted)
    _normalize_remote_recording_limit(persisted)
    persisted = _without_runtime_only_keys(persisted)
    latest = _read_settings_document(path)
    if remote_settings.STORE in latest and remote_selection.active_key(latest) != persisted.get(remote_settings.OWNER):
        raise remote_settings.RemoteSettingsError("当前设备已切换，请重新载入设置。")
    persisted = remote_settings.pack(persisted, remote_settings.CONFIG_FIELDS,
                                    remote_selection.active_key(persisted), latest)
    if profile:
        persisted.pop("selected_device_profile", None)  # Derived, never a second selection.
    _save_json_atomic(path, persisted)


def _normalize_remote_recording_limit(document):
    from .voice_preferences import LIMITS, DEFAULT_LIMIT
    # The per-device recording gesture (hold/toggle) is gone in schema 18;
    # drop any legacy value so it can never be reinterpreted.
    document.pop("remote_recording_mode", None)
    limit = document.get("remote_recording_limit_seconds", DEFAULT_LIMIT)
    if type(limit) is not int or limit not in LIMITS:
        raise ConfigFormatError("最长录音时间不受支持。")
    document["remote_recording_limit_seconds"] = limit


def _read_settings_document(path):
    from . import atomic_files
    try:
        text = atomic_files.read_text_with_retry(path, encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ConfigFormatError("设置文件不是对象。")
    _assert_no_forbidden_keys(value)
    return value


def save_config_and_load(path: Path, config_data: Dict[str, Any]) -> Dict[str, Any]:
    """Atomically save one config and restore the previous file if verification fails."""

    previous = _read_file_snapshot(path)
    saved = False
    try:
        save_config(path, config_data)
        saved = True
        return load_config(path)
    except BaseException as save_exc:
        if saved:
            try:
                _restore_file_snapshot(path, previous)
                _verify_file_snapshot(path, previous)
            except Exception as rollback_exc:
                raise ConfigTransactionError(
                    "config save verification failed and rollback was incomplete"
                ) from save_exc
        raise


def _normalize_voice_hotkey(config: Dict[str, Any]) -> None:
    """Normalize the voice shortcut settings.

    The shortcut is no longer tied to any input method: it is the single hold
    shortcut the user recorded, mirrored into the legacy scalar and the
    per-slot table. A legacy ``voice_hotkeys["hold"]`` value backfills slot 1
    when that slot is still empty, so an old installation keeps the key it was
    actually using. The provider tables of older schemas are dropped.
    """

    current = str(config.get("voice_hotkey", "")).strip().lower()
    from . import key_mapping

    raw_mode = str(config.get("voice_trigger_mode", "hold")).strip().lower()
    raw_mode_hotkeys = config.get("voice_hotkeys")
    if not isinstance(raw_mode_hotkeys, dict):
        raw_mode_hotkeys = {}
    saved_hold_hotkey = str(raw_mode_hotkeys.get("hold", "")).strip().lower()

    if raw_mode == "toggle":
        config[RUNTIME_LEGACY_VOICE_MODE_KEY] = raw_mode
        # Never reinterpret a toggle shortcut as hold-to-talk. Use the
        # separately stored hold shortcut when available. Otherwise retain
        # the right-Alt fallback shipped with those old files; the new-install
        # default must not silently rewrite a historical configuration.
        current = saved_hold_hotkey or key_mapping.LEGACY_HOLD_VOICE_HOTKEY
    elif saved_hold_hotkey and not current:
        current = saved_hold_hotkey

    # These repairs only apply to the old global field, which used to name the
    # shortcut that woke an input method; the per-slot recordings are already
    # validated and must never be rewritten behind the user's back.
    if current in {"lctrl+win", "lctrl+lwin"}:
        current = key_mapping.LEGACY_HOLD_VOICE_HOTKEY
    if current == "lalt":
        current = key_mapping.LEGACY_HOLD_VOICE_HOTKEY

    config["schema_version"] = SCHEMA_VERSION
    # The per-provider trigger-mode selector is gone in schema 18; drop the
    # legacy key instead of pinning it to a value.
    config.pop("voice_trigger_mode", None)
    config["voice_hotkey"] = current
    config["voice_hotkeys"] = {"hold": current}
    source = str(config.get("voice_hotkey_source", "")).strip().lower()
    if source in VALID_VOICE_HOTKEY_SOURCES:
        config["voice_hotkey_source"] = source
    else:
        # Keep an empty field so load/default stay aligned. resolve_voice_hotkey_source
        # still treats a blank source as auto on a fresh config, or manual when a
        # recorded key already exists.
        config["voice_hotkey_source"] = ""
    config["voice_slot_hotkeys"] = _normalize_voice_slot_hotkeys(config, current)
    config.pop("voice_release_finish_tap_enabled", None)
    # 全局“短按自动双击”已改成每条语音键自己的“短按延迟发送”，旧字段丢弃。
    config.pop("voice_short_press_dismiss", None)
    # The input-method (provider) layer is gone in schema 18: quietly drop the
    # legacy provider tables so an old installation never resurrects them.
    config.pop("voice_program", None)
    config.pop("voice_hotkeys_by_provider", None)
    config.pop("chatterfly_voice_functions", None)


def _normalize_voice_slot_hotkeys(
    config: Dict[str, Any], fallback: str = ""
) -> Dict[str, str]:
    """Normalize the compatibility mirror of the first two voice-key shortcuts.

    Every slot keeps exactly the shortcut the user recorded; an empty entry
    stays empty, except that slot 1 backfills from the legacy scalar when it is
    still empty. Only slots 1 and 2 are mirrored here, a legacy slot 3 is
    dropped."""

    raw = config.get("voice_slot_hotkeys")
    result: Dict[str, str] = {"1": "", "2": ""}
    if isinstance(raw, dict):
        for slot in (1, 2):
            result[str(slot)] = _normalize_hotkey_text(raw.get(str(slot), ""))
    if not result["1"]:
        result["1"] = _normalize_hotkey_text(fallback)
    return result


def _normalize_hotkey_text(candidate: object) -> str:
    """Return ``candidate`` as a validated host shortcut, or "" when invalid."""

    from . import hotkey as hotkey_module, win32_keys

    text = str(candidate).strip().lower()
    if not text:
        return ""
    try:
        parsed = hotkey_module.HotkeySpec.parse(text)
        win32_keys.resolve_vk_codes(tuple(parsed.modifiers) + (parsed.key,))
    except (hotkey_module.HotkeyParseError, win32_keys.UnknownKeyTokenError):
        return ""
    return text


def _normalize_voice_key_name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:MAX_VOICE_KEY_NAME_LENGTH]


def _normalize_voice_source(value: object) -> str:
    if isinstance(value, str) and value.strip().casefold() in VOICE_INPUT_SOURCES:
        return value.strip().casefold()
    return VOICE_INPUT_SOURCE_REMOTE


def _legacy_voice_key_configs(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build the initial voice-key list from a pre-voice_key_configs file."""

    source = _normalize_voice_source(config.get("voice_input_source"))
    device = config.get("voice_local_input_device", "")
    device = device.strip() if isinstance(device, str) else ""
    mirrored = config.get("voice_slot_hotkeys")
    hotkeys: Dict[str, str] = {}
    if isinstance(mirrored, dict):
        for slot in (1, 2):
            hotkeys[str(slot)] = _normalize_hotkey_text(mirrored.get(str(slot), ""))
    entries = [
        _default_voice_key_config(
            slot=1, hotkey=hotkeys.get("1", ""), source=source, device=device
        )
    ]
    if hotkeys.get("2"):
        entries.append(
            _default_voice_key_config(
                slot=2, hotkey=hotkeys["2"], source=source, device=device
            )
        )
    return entries


def _clamp_voice_cycle_toast_offset(value: object) -> int:
    """Return the bubble offset in pixels, clamped to the supported range."""

    try:
        offset = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return VOICE_CYCLE_TOAST_OFFSET_MIN
    return max(
        VOICE_CYCLE_TOAST_OFFSET_MIN,
        min(VOICE_CYCLE_TOAST_OFFSET_MAX, offset),
    )


def _normalize_voice_key_configs(config: Dict[str, Any]) -> None:
    """Normalize the voice-key list and refresh its compatibility mirrors.

    ``voice_key_configs`` is authoritative. Files written before this list
    existed are migrated from ``voice_slot_hotkeys`` plus the global source and
    device, so an upgrade keeps the exact behaviour the user already had.
    """

    from . import key_mapping

    raw_entries = config.get("voice_key_configs")
    if not isinstance(raw_entries, list):
        raw_entries = _legacy_voice_key_configs(config)

    normalized: List[Dict[str, Any]] = []
    used_ids = set()
    next_free = 1
    for raw_entry in raw_entries:
        if len(normalized) >= key_mapping.MAX_VOICE_SLOTS:
            break
        if not isinstance(raw_entry, dict):
            continue
        try:
            slot = int(raw_entry.get("id", 0))
        except (TypeError, ValueError):
            slot = 0
        if slot < 1 or slot > key_mapping.MAX_VOICE_SLOTS or slot in used_ids:
            while next_free in used_ids:
                next_free += 1
            slot = next_free
        used_ids.add(slot)
        source = _normalize_voice_source(raw_entry.get("source"))
        device = raw_entry.get("device", "")
        device = device.strip() if isinstance(device, str) else ""
        if source == VOICE_INPUT_SOURCE_REMOTE:
            device = ""
        entry = _default_voice_key_config(
            slot=slot,
            name=_normalize_voice_key_name(raw_entry.get("name", "")),
            hotkey=_normalize_hotkey_text(raw_entry.get("hotkey", "")),
            source=source,
            device=device,
            enabled=raw_entry.get("enabled", True) is not False,
            plugin=raw_entry.get("plugin", ""),
            plugin_mode=raw_entry.get("plugin_mode", ""),
            provider=raw_entry.get("provider", ""),
            short_press_resend=raw_entry.get("short_press_resend", False)
            is not False,
            gain_steps=raw_entry.get("gain_steps", 0),
            gain_auto=raw_entry.get("gain_auto", False) is not False,
            tsf_switch=raw_entry.get("tsf_switch", False) is not False,
            tsf_profile=raw_entry.get("tsf_profile", ""),
            badge_text=raw_entry.get("badge_text", ""),
            badge_glyph=raw_entry.get("badge_glyph", ""),
            badge_color=raw_entry.get("badge_color", ""),
            badge_bg=raw_entry.get("badge_bg", ""),
        )
        normalized.append(entry)
    if not normalized:
        normalized = [_default_voice_key_config()]
    # 列表本身就是顺序：语音键配置界面支持上下移动，插件项也要能和自定义项
    # 混排，所以这里绝不能按 id 重排。
    config["voice_key_configs"] = normalized

    by_id = {entry["id"]: entry for entry in normalized}
    first = next(
        (entry for entry in normalized if not is_openmexia_plugin_id(entry["plugin"])),
        _default_voice_key_config(),
    )
    mirror = {"1": "", "2": ""}
    for slot in (1, 2):
        mirror[str(slot)] = by_id.get(slot, {}).get("hotkey", "")
    config["voice_slot_hotkeys"] = mirror
    config["voice_input_source"] = first["source"]
    config["voice_local_input_device"] = first["device"]

    # 两个短按开关彼此独立，可以同时打开：短按切换模式负责换槽位，每条语音
    # 键的“短按延迟发送”把那一次按键推迟下发。运行时按具体槽位判断。
    cycle = bool(config.get("voice_cycle_short_press", True))
    config["voice_cycle_short_press"] = cycle
    config.pop("voice_other_key_switch", None)
    config.pop("openmexia_auto_connect", None)
    theme = str(config.get("voice_cycle_toast_theme", VOICE_CYCLE_TOAST_DARK)).strip().lower()
    if theme not in VOICE_CYCLE_TOAST_THEMES:
        theme = VOICE_CYCLE_TOAST_DARK
    config["voice_cycle_toast_theme"] = theme
    config["voice_cycle_toast_offset"] = _clamp_voice_cycle_toast_offset(
        config.get("voice_cycle_toast_offset", 0)
    )


def voice_key_configs(config_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return every configured voice key, in the order the user arranged them."""

    raw_entries = config_data.get("voice_key_configs")
    if not isinstance(raw_entries, list) or not raw_entries:
        raw_entries = _legacy_voice_key_configs(config_data)
    entries: List[Dict[str, Any]] = []
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            continue
        try:
            slot = int(raw_entry.get("id", 0))
        except (TypeError, ValueError):
            continue
        if slot < 1:
            continue
        source = _normalize_voice_source(raw_entry.get("source"))
        device = raw_entry.get("device", "")
        device = device.strip() if isinstance(device, str) else ""
        entry = _default_voice_key_config(
            slot=slot,
            name=_normalize_voice_key_name(raw_entry.get("name", "")),
            hotkey=str(raw_entry.get("hotkey", "") or "").strip().lower(),
            source=source,
            device="" if source == VOICE_INPUT_SOURCE_REMOTE else device,
            enabled=raw_entry.get("enabled", True) is not False,
            plugin=raw_entry.get("plugin", ""),
            plugin_mode=raw_entry.get("plugin_mode", ""),
            provider=raw_entry.get("provider", ""),
            short_press_resend=raw_entry.get("short_press_resend", False)
            is not False,
            gain_steps=raw_entry.get("gain_steps", 0),
            gain_auto=raw_entry.get("gain_auto", False) is not False,
            tsf_switch=raw_entry.get("tsf_switch", False) is not False,
            tsf_profile=raw_entry.get("tsf_profile", ""),
            badge_text=raw_entry.get("badge_text", ""),
            badge_glyph=raw_entry.get("badge_glyph", ""),
            badge_color=raw_entry.get("badge_color", ""),
            badge_bg=raw_entry.get("badge_bg", ""),
        )
        entries.append(entry)
    if not entries:
        entries = [_default_voice_key_config()]
    return entries


def enabled_voice_key_configs(config_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the voice keys the runtime may still fire, in list order."""

    return [
        entry for entry in voice_key_configs(config_data) if entry.get("enabled", True)
    ]


def voice_key_enabled(config_data: Dict[str, Any], slot: int) -> bool:
    """Whether one voice key is switched on in the configuration list."""

    entry = voice_key_config(config_data, slot)
    return bool(entry and entry.get("enabled", True))


def voice_key_config(
    config_data: Dict[str, Any], slot: int
) -> Optional[Dict[str, Any]]:
    """Return one voice key by its id, or ``None`` when it does not exist."""

    try:
        slot_number = int(slot)
    except (TypeError, ValueError):
        return None
    for entry in voice_key_configs(config_data):
        if entry["id"] == slot_number:
            return entry
    return None


def voice_key_name(config_data: Dict[str, Any], slot: int) -> str:
    """Return the user-visible name of one voice key.

    An unnamed key falls back to 语音1 / 语音2 / ... so the bubble and the button
    page always have something meaningful to show.
    """

    try:
        slot_number = int(slot)
    except (TypeError, ValueError):
        return ""
    for position, entry in enumerate(voice_key_configs(config_data), start=1):
        if entry["id"] != slot_number:
            continue
        name = _normalize_voice_key_name(entry.get("name"))
        # 没起名的按键按它在列表里的位置叫语音1..n：上下移动之后名字跟着位置
        # 重排，用户自己输入的名字则保持不变。
        return name or f"语音{position}"
    return f"语音{slot_number}"


def voice_key_labels(config_data: Dict[str, Any]) -> Dict[int, str]:
    """Return the unique display name of every voice key.

    Two keys may share the same user name; the button page still needs one
    unambiguous label per action, so a duplicate gets its id appended.
    """

    labels: Dict[int, str] = {}
    used = set()
    for position, entry in enumerate(voice_key_configs(config_data), start=1):
        slot = entry["id"]
        # 默认名跟着列表位置走（语音1..n），自定义名字保持原样。
        base = _normalize_voice_key_name(entry.get("name")) or f"语音{position}"
        label = base
        suffix = 2
        while label in used:
            label = f"{base}（{slot}）" if suffix == 2 else f"{base}（{slot}-{suffix}）"
            suffix += 1
        used.add(label)
        labels[slot] = label
    return labels


def voice_slot_hotkey(config_data: Dict[str, Any], slot: int) -> str:
    """Return one hold-to-talk slot's host shortcut.

    The slot resolves from what the user recorded on the voice page. Slot 1 is
    the historical single voice key, so an empty recording there keeps using the
    legacy shared hold shortcut - exactly what the settings page shows - instead
    of claiming a key it never injects. Other slots stay empty when unrecorded.
    """

    try:
        slot_number = int(slot)
    except (TypeError, ValueError):
        return ""
    entry = voice_key_config(config_data, slot_number)
    if entry is not None:
        recorded = str(entry.get("hotkey", "")).strip().lower()
        if recorded or slot_number != 1 or entry.get("plugin"):
            return recorded
        shared = config_data.get("voice_hotkeys")
        if isinstance(shared, dict):
            legacy = str(shared.get("hold", "")).strip().lower()
            if legacy:
                return legacy
        return str(config_data.get("voice_hotkey", "")).strip().lower()
    entries = config_data.get("voice_slot_hotkeys")
    if isinstance(entries, dict):
        candidate = str(entries.get(str(slot_number), "")).strip().lower()
        if candidate:
            return candidate
    return ""


def voice_key_can_start_talk(config_data: Dict[str, Any], slot: int) -> bool:
    """Whether one enabled voice key can actually start talk.

    A key starts talk when it has a recorded host shortcut or a plugin
    backend. An enabled but empty placeholder is not usable.
    """

    entry = voice_key_config(config_data, slot)
    if not entry or entry.get("enabled", True) is False:
        return False
    if str(voice_slot_hotkey(config_data, slot) or "").strip():
        return True
    return bool(_normalize_plugin_id(entry.get("plugin")))


def voice_cycle_slot_ids(config_data: Dict[str, Any]) -> List[int]:
    """Enabled voice keys that can start talk, in the user's list order.

    Empty enabled placeholders are omitted so a short press cannot cycle the
    microphone onto a dead key and clear a working hold-to-talk shortcut.
    """

    return [
        int(entry["id"])
        for entry in enabled_voice_key_configs(config_data)
        if voice_key_can_start_talk(config_data, int(entry["id"]))
    ]


def voice_input_source(config_data: Dict[str, Any], slot: int = 1) -> str:
    """Return one voice key's microphone source (``remote`` or ``local``).

    Slot 1 is the historical single voice key, so omitting ``slot`` keeps every
    existing caller working unchanged.
    """

    entry = voice_key_config(config_data, slot)
    if entry is not None:
        return entry["source"]
    value = config_data.get("voice_input_source", VOICE_INPUT_SOURCE_REMOTE)
    if isinstance(value, str) and value.strip().casefold() in VOICE_INPUT_SOURCES:
        return value.strip().casefold()
    return VOICE_INPUT_SOURCE_REMOTE


def voice_local_input_device(config_data: Dict[str, Any], slot: int = 1) -> str:
    """Return one voice key's 模式2 recording device name, or ""."""

    entry = voice_key_config(config_data, slot)
    if entry is not None:
        return entry["device"]
    value = config_data.get("voice_local_input_device", "")
    return value.strip() if isinstance(value, str) else ""


def voice_key_short_press_resend(config_data: Dict[str, Any], slot: int) -> bool:
    """Return whether one voice key delays its only press on a short press.

    Only the key the user turned it on for is affected; plugin-provided keys
    always report False because the plugin owns their shortcut.
    """

    entry = voice_key_config(config_data, slot)
    if entry is None or _normalize_plugin_id(entry.get("plugin")):
        return False
    return bool(entry.get("short_press_resend", False))


def voice_key_tsf_switch(config_data: Dict[str, Any], slot: int) -> bool:
    """Return whether one voice key switches the TSF input method on press."""

    return bool(voice_key_tsf_profile(config_data, slot))


def voice_key_tsf_profile(config_data: Dict[str, Any], slot: int) -> str:
    """Return the ``langid:clsid:guid`` profile one voice key switches to.

    Empty means the switch is off. Plugin-provided keys always return "".
    """

    entry = voice_key_config(config_data, slot)
    if entry is None or _normalize_plugin_id(entry.get("plugin")):
        return ""
    if not entry.get("tsf_switch", False):
        return ""
    return _normalize_tsf_profile(entry.get("tsf_profile", ""))


def voice_cycle_short_press(config_data: Dict[str, Any]) -> bool:
    """Return whether a short press cycles through the configured voice keys."""

    return bool(config_data.get("voice_cycle_short_press", True))


def ime_capture_switch(config_data: Dict[str, Any]) -> bool:
    """Return whether voice holds momentarily route IME capture to CABLE Output."""

    return bool(config_data.get("ime_capture_switch", True))


def _coerce_playback_unmute_on_voice(value: Any) -> bool:
    """Normalize the shared playback-restore flag. Unknown values stay off."""

    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        # Only the documented token 1 opens the feature. Other integers stay off.
        return value == 1
    if isinstance(value, str):
        token = value.strip().casefold()
        if token in {"1", "true", "yes", "on"}:
            return True
        if token in {"", "0", "false", "no", "off"}:
            return False
    return False


def playback_unmute_on_voice(config_data: Dict[str, Any]) -> bool:
    """Return whether a WeType hold may restore eligible playback once.

    A missing key uses the factory default, which is on. An explicit false
    stays off. Unrecognized values stay off. The setting is a top-level
    preference only; it does not start a thread and it does not mean the
    native component loaded or that a hold restored playback.
    """

    return _coerce_playback_unmute_on_voice(
        config_data.get("playback_unmute_on_voice", True)
    )


def playback_unmute_custom_processes(config_data: Dict[str, Any]) -> list[str]:
    return normalize_custom_playback_processes(
        config_data.get("playback_unmute_custom_processes")
    )



def voice_cycle_toast_theme(config_data: Dict[str, Any]) -> str:
    """Return the mode-switch bubble palette: ``dark``, ``light`` or ``off``."""

    theme = config_data.get("voice_cycle_toast_theme", VOICE_CYCLE_TOAST_DARK)
    if isinstance(theme, str) and theme.strip().lower() in VOICE_CYCLE_TOAST_THEMES:
        return theme.strip().lower()
    return VOICE_CYCLE_TOAST_DARK


def voice_cycle_toast_offset(config_data: Dict[str, Any]) -> int:
    """Return how many pixels the mode-switch bubble sits above its default spot."""

    return _clamp_voice_cycle_toast_offset(
        config_data.get("voice_cycle_toast_offset", VOICE_CYCLE_TOAST_OFFSET_MIN)
    )


_VOICE_KEY_FIELD_UNSET = object()


def _with_voice_key_configs(
    config_data: Dict[str, Any], entries: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """Return a copy whose ``voice_key_configs`` is ``entries``, normalized."""

    updated = dict(config_data)
    updated["voice_key_configs"] = [dict(entry) for entry in entries]
    _normalize_voice_key_configs(updated)
    return updated


def update_voice_key_config(
    config_data: Dict[str, Any],
    slot: int,
    *,
    name: object = _VOICE_KEY_FIELD_UNSET,
    hotkey: object = _VOICE_KEY_FIELD_UNSET,
    provider: object = _VOICE_KEY_FIELD_UNSET,
    source: object = _VOICE_KEY_FIELD_UNSET,
    device: object = _VOICE_KEY_FIELD_UNSET,
    enabled: object = _VOICE_KEY_FIELD_UNSET,
    short_press_resend: object = _VOICE_KEY_FIELD_UNSET,
    gain_steps: object = _VOICE_KEY_FIELD_UNSET,
    gain_auto: object = _VOICE_KEY_FIELD_UNSET,
    tsf_switch: object = _VOICE_KEY_FIELD_UNSET,
    tsf_profile: object = _VOICE_KEY_FIELD_UNSET,
    badge_text: object = _VOICE_KEY_FIELD_UNSET,
    badge_glyph: object = _VOICE_KEY_FIELD_UNSET,
    badge_color: object = _VOICE_KEY_FIELD_UNSET,
    badge_bg: object = _VOICE_KEY_FIELD_UNSET,
    force: bool = False,
) -> Dict[str, Any]:
    """Return a copy with one voice key's fields replaced.

    Only the fields passed by the caller change, so a caller that renames a key
    can never rewrite its recorded shortcut. Unknown ids return an unchanged
    copy instead of inventing an entry. A plugin-provided key keeps its own
    shortcut: the plugin ships it, so writing one here would desynchronise the
    two ends.
    """

    entries = voice_key_configs(config_data)
    target = None
    for entry in entries:
        if entry["id"] == int(slot):
            target = entry
            break
    if target is None:
        return dict(config_data)
    if name is not _VOICE_KEY_FIELD_UNSET:
        target["name"] = _normalize_voice_key_name(name)
    if hotkey is not _VOICE_KEY_FIELD_UNSET and (force or not is_locked_plugin_id(target.get("plugin"))):
        target["hotkey"] = _normalize_hotkey_text(hotkey)
        if int(slot) == 1:
            # Slot 1 can fall back to the legacy hold shortcut.  Keep those
            # mirrors in sync even when the user explicitly clears the slot,
            # or the previous shortcut would silently become active again.
            config_data = dict(config_data)
            config_data["voice_hotkey"] = target["hotkey"]
            config_data["voice_hotkeys"] = {"hold": target["hotkey"]}
    if provider is not _VOICE_KEY_FIELD_UNSET and not target["plugin"]:
        if provider == VOICE_PROVIDER_WETYPE:
            target["provider"] = VOICE_PROVIDER_WETYPE
        else:
            target.pop("provider", None)
    if enabled is not _VOICE_KEY_FIELD_UNSET:
        target["enabled"] = bool(enabled)
    # 插件键的快捷键由插件接管，短按延迟发送对它没有意义，所以不写入。
    if short_press_resend is not _VOICE_KEY_FIELD_UNSET and not is_locked_plugin_id(
        target.get("plugin")
    ):
        target["short_press_resend"] = bool(short_press_resend)
    # 录音增益对每一条语音键都有效，插件键也能单独调。
    if gain_steps is not _VOICE_KEY_FIELD_UNSET:
        target["gain_steps"] = _clamp_gain_steps(gain_steps)
    if gain_auto is not _VOICE_KEY_FIELD_UNSET:
        target["gain_auto"] = bool(gain_auto)
    # TSF 切换和延迟发送一样只对非插件语音键有意义：插件项一律不写入。
    if tsf_switch is not _VOICE_KEY_FIELD_UNSET and not is_locked_plugin_id(
        target.get("plugin")
    ):
        target["tsf_switch"] = bool(tsf_switch)
    if tsf_profile is not _VOICE_KEY_FIELD_UNSET and not is_locked_plugin_id(
        target.get("plugin")
    ):
        target["tsf_profile"] = _normalize_tsf_profile(tsf_profile)
    # 徽章（单字/图标/颜色/底色）对每条语音键都开放，插件键也能改。
    if badge_text is not _VOICE_KEY_FIELD_UNSET:
        target["badge_text"] = _normalize_voice_badge_text(badge_text)
    if badge_glyph is not _VOICE_KEY_FIELD_UNSET:
        target["badge_glyph"] = _normalize_voice_badge_glyph(badge_glyph)
    if badge_color is not _VOICE_KEY_FIELD_UNSET:
        target["badge_color"] = _normalize_voice_badge_color(badge_color)
    if badge_bg is not _VOICE_KEY_FIELD_UNSET:
        target["badge_bg"] = _normalize_voice_badge_bg(badge_bg)
    if source is not _VOICE_KEY_FIELD_UNSET:
        target["source"] = _normalize_voice_source(source)
        if target["source"] == VOICE_INPUT_SOURCE_REMOTE:
            target["device"] = ""
    if device is not _VOICE_KEY_FIELD_UNSET:
        text = device.strip() if isinstance(device, str) else ""
        target["device"] = (
            "" if target["source"] == VOICE_INPUT_SOURCE_REMOTE else text
        )
    return _with_voice_key_configs(config_data, entries)


def add_voice_key_config(config_data: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy with one more empty voice key appended."""

    from . import key_mapping

    entries = voice_key_configs(config_data)
    if len(entries) >= key_mapping.MAX_VOICE_SLOTS:
        return dict(config_data)
    used = {entry["id"] for entry in entries}
    # 新键一律接在现有最大 id 之后，不复用空位：id 1 是历史单语音键，它没录
    # 快捷键时会回退到旧版全局快捷键，新键不该莫名其妙继承那个值。
    slot = max(used, default=1) + 1
    entries.append(_default_voice_key_config(slot=slot))
    return _with_voice_key_configs(config_data, entries)




def remove_voice_key_config(
    config_data: Dict[str, Any], slot: int, *, force: bool = False
) -> Dict[str, Any]:
    """Return a copy without one voice key; the last remaining key is kept.

    A plugin-provided key stays until the plugin itself is disconnected, so it
    is skipped here and the caller decides how to report that. ``force`` lets
    the settings window delete it once the plugin is no longer connected.
    """

    entries = voice_key_configs(config_data)
    remaining = [
        entry
        for entry in entries
        if entry["id"] != int(slot)
        or (is_locked_plugin_id(entry.get("plugin")) and not force)
    ]
    if not remaining or len(remaining) == len(entries):
        return dict(config_data)
    return _with_voice_key_configs(config_data, remaining)


def move_voice_key_config(
    config_data: Dict[str, Any], slot: int, delta: int
) -> Dict[str, Any]:
    """Return a copy with one voice key moved ``delta`` places in the list."""

    entries = voice_key_configs(config_data)
    ids = [entry["id"] for entry in entries]
    try:
        index = ids.index(int(slot))
    except ValueError:
        return dict(config_data)
    try:
        offset = int(delta)
    except (TypeError, ValueError):
        return dict(config_data)
    target = index + offset
    if offset == 0 or target < 0 or target >= len(entries):
        return dict(config_data)
    entries[index], entries[target] = entries[target], entries[index]
    return _with_voice_key_configs(config_data, entries)


def move_voice_key_config_to(
    config_data: Dict[str, Any], slot: int, target_index: int
) -> Dict[str, Any]:
    """Return a copy with one voice key moved to an absolute list position.

    Used by the drag handle in the settings list: the dragged row lands where
    the user dropped it, and every other row keeps its relative order.
    """

    entries = voice_key_configs(config_data)
    ids = [entry["id"] for entry in entries]
    try:
        index = ids.index(int(slot))
        target = int(target_index)
    except (TypeError, ValueError):
        return dict(config_data)
    target = max(0, min(len(entries) - 1, target))
    if target == index:
        return dict(config_data)
    entry = entries.pop(index)
    entries.insert(target, entry)
    return _with_voice_key_configs(config_data, entries)


def set_voice_key_config_enabled(
    config_data: Dict[str, Any], slot: int, enabled: bool
) -> Dict[str, Any]:
    """Return a copy with one voice key switched on or off."""

    return update_voice_key_config(config_data, int(slot), enabled=bool(enabled))


def set_voice_key_config_badge(
    config_data: Dict[str, Any],
    slot: int,
    *,
    text: str = "",
    glyph: str = "",
    color: str = "",
    bg: str = "",
) -> Dict[str, Any]:
    """Return a copy with one voice key's badge (text/glyph/color/bg) updated."""

    return update_voice_key_config(
        config_data,
        int(slot),
        badge_text=text,
        badge_glyph=glyph,
        badge_color=color,
        badge_bg=bg,
    )


def set_voice_key_config_short_press_resend(
    config_data: Dict[str, Any], slot: int, enabled: bool
) -> Dict[str, Any]:
    """Return a copy with one voice key's short-press resend toggled."""

    return update_voice_key_config(
        config_data, int(slot), short_press_resend=bool(enabled)
    )


def set_voice_key_config_tsf(
    config_data: Dict[str, Any], slot: int, profile: str
) -> Dict[str, Any]:
    """Return a copy with one voice key's TSF switch/profile replaced.

    An empty profile turns the switch off. Plugin-provided keys ignore both
    fields, exactly like the short-press delay.
    """

    text = _normalize_tsf_profile(profile)
    return update_voice_key_config(
        config_data, int(slot), tsf_switch=bool(text), tsf_profile=text
    )


def set_voice_key_config_gain_steps(
    config_data: Dict[str, Any], slot: int, steps: int
) -> Dict[str, Any]:
    """Return a copy with one voice key's recording gain (-3..+3) replaced."""

    return update_voice_key_config(config_data, int(slot), gain_steps=steps)


def set_voice_key_config_gain(
    config_data: Dict[str, Any], slot: int, steps: int, auto: bool
) -> Dict[str, Any]:
    """Return a copy with one voice key's manual/automatic gain replaced."""

    return update_voice_key_config(
        config_data, int(slot), gain_steps=steps, gain_auto=bool(auto)
    )


def voice_key_gain_auto(config_data: Dict[str, Any], slot: int) -> bool:
    """Whether one voice key uses the automatic peak normalization."""

    entry = voice_key_config(config_data, slot)
    return bool(entry.get("gain_auto", False)) if entry else False


def voice_key_gain_steps(config_data: Dict[str, Any], slot: int) -> int:
    """Return one voice key's recording gain in steps; 0 means untouched."""

    entry = voice_key_config(config_data, slot)
    if entry is None:
        return 0
    return _clamp_gain_steps(entry.get("gain_steps", 0))


def voice_key_gain_scale(config_data: Dict[str, Any], slot: int) -> float:
    """Return the linear multiplier for one voice key (6dB per step)."""

    steps = voice_key_gain_steps(config_data, slot)
    if not steps:
        return 1.0
    return 10 ** (steps * 6.0 / 20.0)


def apply_plugin_voice_keys(
    config_data: Dict[str, Any],
    plugin_id: str,
    entries: List[Dict[str, Any]],
    *,
    preserve_order: bool = False,
) -> Dict[str, Any]:
    """Merge the modes a connected plugin offers into the voice-key list.

    The user's own keys are never touched: the plugin's modes are appended
    after them. Surviving modes keep their slot id and on/off state.
    With preserve_order, they also keep their relative list position.
    """

    from . import key_mapping

    plugin = _normalize_plugin_id(plugin_id)
    if not plugin:
        return dict(config_data)
    existing = voice_key_configs(config_data)
    merged: List[Dict[str, Any]] = [
        entry
        for entry in existing
        if _normalize_plugin_id(entry.get("plugin")) != plugin
    ]
    # 优先使用稳定模式 ID；旧配置没有 ID 时按快捷键、名字兼容匹配。
    # 快捷键由插件自带、用户改
    # 不了，所以它稳定；而名字用户可能改过，若按插件默认名去匹配就会认不回来，
    # 每次插件重连都会把自定义名字刷回默认名。
    reusable_by_mode: Dict[str, Dict[str, Any]] = {}
    reusable_by_hotkey: Dict[str, Dict[str, Any]] = {}
    reusable_by_name: Dict[str, Dict[str, Any]] = {}
    for entry in existing:
        if _normalize_plugin_id(entry.get("plugin")) != plugin:
            continue
        mode = _normalize_plugin_id(entry.get("plugin_mode", ""))
        if mode and mode not in reusable_by_mode:
            reusable_by_mode[mode] = entry
        hotkey = _normalize_hotkey_text(entry.get("hotkey", ""))
        if hotkey and hotkey not in reusable_by_hotkey:
            reusable_by_hotkey[hotkey] = entry
        name = _normalize_voice_key_name(entry.get("name"))
        if name and name not in reusable_by_name:
            reusable_by_name[name] = entry
    def previous_for(raw_entry):
        mode = _normalize_plugin_id(raw_entry.get("id", ""))
        if mode and mode in reusable_by_mode:
            return reusable_by_mode[mode]
        hotkey = _normalize_hotkey_text(raw_entry.get("hotkey", ""))
        name = _normalize_voice_key_name(raw_entry.get("name", ""))
        previous = reusable_by_hotkey.get(hotkey) if hotkey else None
        if previous is None and name:
            previous = reusable_by_name.get(name)
        # Names/hotkeys only migrate legacy rows without a stable ID. Never
        # relabel another known mode just because a new mode reuses its key.
        if mode and previous and previous.get("plugin_mode"):
            return None
        return previous

    valid_entries = [raw for raw in entries if isinstance(raw, dict)
                     and (_normalize_voice_key_name(raw.get("name", ""))
                          or _normalize_hotkey_text(raw.get("hotkey", "")))]
    # Reserve surviving modes before allocating new modes. Vokie 0.2.1 inserts
    # listen before translation; allocating eagerly would steal translation's
    # physical binding and cascade every subsequent mode onto a different slot.
    reserved_ids = {previous["id"] for raw in valid_entries
                    if (previous := previous_for(raw)) is not None}
    if preserve_order:
        # Retire old slots before making them available to new modes. The
        # controller clears the prior physical mapping when a row disappears.
        reserved_ids.update(entry["id"] for entry in existing)
    used_ids = {entry["id"] for entry in merged}
    retained_ids = set(used_ids)
    for raw_entry in valid_entries:
        if len(merged) >= key_mapping.MAX_VOICE_SLOTS:
            break
        name = _normalize_voice_key_name(raw_entry.get("name", ""))
        hotkey = _normalize_hotkey_text(raw_entry.get("hotkey", ""))
        previous = previous_for(raw_entry)
        if previous is not None and previous["id"] in used_ids:
            previous = None
        slot = 0
        if previous is not None and previous["id"] not in used_ids:
            slot = previous["id"]
            retained_ids.add(slot)
        if slot <= 0:
            for candidate in range(1, key_mapping.MAX_VOICE_SLOTS + 1):
                if candidate not in used_ids and candidate not in reserved_ids:
                    slot = candidate
                    break
        if slot <= 0:
            continue
        used_ids.add(slot)
        entry = _default_voice_key_config(
            slot=slot,
            # 认回同一条时保留用户改过的名字；全新行才用插件给的名字。
            name=previous["name"] if previous else name,
            hotkey=hotkey,
            enabled=bool(previous.get("enabled", True)) if previous else True,
            plugin=plugin,
            # 插件模式 id（如 vokie-quick-note）：用户改名字也能认出是哪个模式。
            plugin_mode=raw_entry.get("id") or "",
            # 插件重连时保留用户给这条键调过的录音增益。
            gain_steps=previous.get("gain_steps", 0) if previous else 0,
            gain_auto=previous.get("gain_auto", False) if previous else False,
        )
        merged.append(entry)
    # New modes may reuse removed slots, but do not inherit their positions.
    if preserve_order:
        positions = {entry["id"]: index for index, entry in enumerate(existing)
                     if entry["id"] in retained_ids}
        merged.sort(key=lambda entry: positions.get(entry["id"], len(existing)))
    return _with_voice_key_configs(config_data, merged)


def release_plugin_voice_keys(
    config_data: Dict[str, Any], plugin_id: str
) -> Dict[str, Any]:
    """Return a copy without the keys one plugin contributed."""

    plugin = _normalize_plugin_id(plugin_id)
    if not plugin:
        return dict(config_data)
    entries = voice_key_configs(config_data)
    remaining = [
        entry for entry in entries if _normalize_plugin_id(entry.get("plugin")) != plugin
    ]
    if len(remaining) == len(entries):
        return dict(config_data)
    if not remaining:
        remaining = [_default_voice_key_config()]
    return _with_voice_key_configs(config_data, remaining)


def set_voice_mode(
    config_data: Dict[str, Any], source: object, device: object = ""
) -> Dict[str, Any]:
    """Apply a profile-level voice mode to the first voice key.

    Saved profiles only carry one voice mode, so it targets the key the voice
    page lists first while the compatibility mirror stays aligned.
    """

    entries = voice_key_configs(config_data)
    return update_voice_key_config(
        config_data, entries[0]["id"], source=source, device=device
    )


def _normalize_voice_input_source(config: Dict[str, Any]) -> None:
    """Coerce the voice input source to a supported value.

    An unknown or missing value falls back to 模式1 (the remote microphone):
    that is the behaviour every existing installation already has, so an old
    or hand-edited file must never silently switch the audio source.
    """

    source = config.get("voice_input_source", VOICE_INPUT_SOURCE_REMOTE)
    if not isinstance(source, str) or source.strip().casefold() not in VOICE_INPUT_SOURCES:
        source = VOICE_INPUT_SOURCE_REMOTE
    else:
        source = source.strip().casefold()
    config["voice_input_source"] = source
    device = config.get("voice_local_input_device", "")
    if not isinstance(device, str):
        device = ""
    config["voice_local_input_device"] = device.strip()



def clamp_double_click_interval_ms(value: object) -> int:
    """Keep the shared double-press window in a usable 100-500 ms range."""

    try:
        if isinstance(value, bool) or isinstance(value, float) and value != int(value):
            raise ValueError
        parsed = int(value)
    except (TypeError, ValueError):
        return DOUBLE_CLICK_INTERVAL_MS_DEFAULT
    return max(
        DOUBLE_CLICK_INTERVAL_MS_MIN,
        min(DOUBLE_CLICK_INTERVAL_MS_MAX, parsed),
    )


def clamp_button_double_click_interval_ms(value: object) -> Optional[int]:
    """Return a per-button window in 0-500 ms, or None if the value is unusable."""

    try:
        if isinstance(value, bool) or isinstance(value, float) and value != int(value):
            raise ValueError
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return max(
        BUTTON_DOUBLE_CLICK_INTERVAL_MS_MIN,
        min(BUTTON_DOUBLE_CLICK_INTERVAL_MS_MAX, parsed),
    )


def _known_interval_button_ids() -> set[str]:
    from . import device_profile, settings_ui

    ids = set(device_profile.ALL_BUTTON_IDS)
    ids.update(getattr(settings_ui, "_USER_FACING_BUTTON_IDS", ()))
    return ids


def button_double_click_interval_overrides(
    config_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, int]:
    raw = (config_data or {}).get("button_double_click_interval_ms")
    if not isinstance(raw, dict):
        return {}
    known = _known_interval_button_ids()
    cleaned: Dict[str, int] = {}
    for key, value in raw.items():
        button_id = str(key or "").strip()
        if button_id not in known:
            continue
        parsed = clamp_button_double_click_interval_ms(value)
        if parsed is not None:
            cleaned[button_id] = parsed
    return cleaned


def has_button_double_click_interval_override(
    config_data: Optional[Dict[str, Any]], button_id: str
) -> bool:
    return str(button_id or "") in button_double_click_interval_overrides(config_data)


def _is_voice_primary(
    bindings: Optional[Dict[str, Any]], button_id: str
) -> bool:
    """True when this key has hold-to-talk / a voice slot on any gesture."""

    from . import key_mapping

    key = str(button_id or "").strip()
    if not key:
        return False
    if not bindings:
        return key == "mic"
    try:
        action = key_mapping.voice_action_for_button(bindings, key)
    except Exception:
        return key == "mic"
    return action is not None


def button_click_wait_applies(
    bindings: Optional[Dict[str, Any]], button_id: str
) -> bool:
    """True when the per-key delay editor should be shown.

    For ordinary keys this is the single/double-click wait. For the 语音
    card it is kept so the user can still expose a 0ms hold-to-talk start;
    0ms is the default and is valid. Delayed-send, if later enabled, also
    uses this value.
    """

    key = str(button_id or "").strip()
    return bool(key)


def button_uses_gesture_interval_by_default(
    bindings: Optional[Dict[str, Any]], button_id: str
) -> bool:
    """True when the key distinguishes single vs double or has a long-press.

    Remote D-pad keys mapped to their matching arrows also count: with the
    mouse engine on they use the same window for pointer vs keyboard arrow.
    Voice hold-to-talk never counts.
    """

    from . import key_mapping

    key = str(button_id or "").strip()
    if not key or not bindings or not button_click_wait_applies(bindings, key):
        return False
    dpad_kinds = {
        "up": key_mapping.ActionKind.ARROW_UP,
        "down": key_mapping.ActionKind.ARROW_DOWN,
        "left": key_mapping.ActionKind.ARROW_LEFT,
        "right": key_mapping.ActionKind.ARROW_RIGHT,
    }
    try:
        primary = key_mapping.button_action_for(
            bindings, key, key_mapping.ButtonTrigger.SINGLE_CLICK
        )
    except Exception:
        primary = None
    if primary is not None and dpad_kinds.get(key) == primary.kind:
        return True
    for trigger in (
        key_mapping.ButtonTrigger.DOUBLE_CLICK,
        key_mapping.ButtonTrigger.LONG_PRESS,
    ):
        try:
            action = key_mapping.button_action_for(bindings, key, trigger)
        except Exception:
            continue
        if action.kind != key_mapping.ActionKind.DISABLED:
            return True
    return False


def inherited_button_double_click_interval_ms(
    config_data: Optional[Dict[str, Any]],
    button_id: str,
    bindings: Optional[Dict[str, Any]] = None,
) -> int:
    """Default used when the user has not saved a per-button override.

    Buttons with a double-click and/or long-press (or D-pad mouse-sim)
    inherit the global 双击间隔 (250ms). Every other key, including the
    mic hold-to-talk path, inherits 0ms (no click/double-click wait).
    """

    if _is_voice_primary(bindings, button_id):
        # A configured, enabled mic tap uses an explicit, visible interval.
        # A PTT-only card has no classifier, even if an old override remains.
        from . import key_mapping
        if (str(button_id) == "mic" and voice_cycle_short_press(config_data or {})
                and key_mapping.voice_tap_action_for(bindings or {}) is not None):
            return VOICE_SHORT_PRESS_THRESHOLD_MS_DEFAULT
        return VOICE_TAP_INTERVAL_MS_DEFAULT
    if button_uses_gesture_interval_by_default(bindings, button_id):
        return double_click_interval_ms(config_data)
    return 0


def button_double_click_interval_ms(
    config_data: Optional[Dict[str, Any]],
    button_id: str,
    bindings: Optional[Dict[str, Any]] = None,
) -> int:
    overrides = button_double_click_interval_overrides(config_data)
    key = str(button_id or "")
    if key in overrides:
        return overrides[key]
    return inherited_button_double_click_interval_ms(config_data, button_id, bindings)


def button_double_click_interval_seconds(
    config_data: Optional[Dict[str, Any]],
    button_id: str,
    bindings: Optional[Dict[str, Any]] = None,
) -> float:
    return button_double_click_interval_ms(config_data, button_id, bindings) / 1000.0


def double_click_interval_ms(config_data: Optional[Dict[str, Any]] = None) -> int:
    if not config_data:
        return DOUBLE_CLICK_INTERVAL_MS_DEFAULT
    return clamp_double_click_interval_ms(
        config_data.get("double_click_interval_ms", DOUBLE_CLICK_INTERVAL_MS_DEFAULT)
    )


def double_click_interval_seconds(config_data: Optional[Dict[str, Any]] = None) -> float:
    return double_click_interval_ms(config_data) / 1000.0


def voice_gesture_diag_enabled(config_data: Optional[Dict[str, Any]] = None) -> bool:
    """Return whether voice-gesture diagnostic samples may be recorded.

    The samples still go through the existing diagnostic trace, so a disabled
    trace writes nothing. Only an explicit false turns the samples off.
    """

    if not isinstance(config_data, dict):
        return True
    return config_data.get("voice_gesture_diag_enabled", True) is not False


def _normalize_desktop_behavior(config: Dict[str, Any]) -> None:
    config["taskbar_icon_hidden"] = config.get("taskbar_icon_hidden", False) is True
    config["launch_bridge_on_app_start"] = bool(
        config.get("launch_bridge_on_app_start", False)
    )
    config["playback_unmute_on_voice"] = _coerce_playback_unmute_on_voice(
        config.get("playback_unmute_on_voice", True)
    )
    config["playback_unmute_custom_processes"] = playback_unmute_custom_processes(config)
    config["diagnostic_trace_enabled"] = bool(
        config.get("diagnostic_trace_enabled", False)
    )
    config["voice_gesture_diag_enabled"] = (
        config.get("voice_gesture_diag_enabled", True) is not False
    )
    prompted_offer_id = config.get("hid_helper_setup_prompted_offer_id", "")
    if not isinstance(prompted_offer_id, str) or len(prompted_offer_id) > 128:
        prompted_offer_id = ""
    prompted_offer_id = prompted_offer_id.strip()
    legacy_generation = config.pop("hid_helper_setup_prompted_generation", None)
    legacy_prompted = config.pop("hid_helper_setup_prompted", False)
    if not prompted_offer_id:
        if (
            isinstance(legacy_generation, int)
            and not isinstance(legacy_generation, bool)
            and legacy_generation > 0
        ):
            prompted_offer_id = f"legacy-generation:{legacy_generation}"
        elif legacy_prompted is True:
            prompted_offer_id = "legacy-generation:1"
    config["hid_helper_setup_prompted_offer_id"] = prompted_offer_id
    close_behavior = str(
        config.get("close_behavior", CLOSE_BEHAVIOR_HIDE_TO_TRAY)
    ).strip()
    if close_behavior not in VALID_CLOSE_BEHAVIORS:
        close_behavior = CLOSE_BEHAVIOR_HIDE_TO_TRAY
    config["close_behavior"] = close_behavior
    config["double_click_interval_ms"] = clamp_double_click_interval_ms(
        config.get("double_click_interval_ms", DOUBLE_CLICK_INTERVAL_MS_DEFAULT)
    )
    config["button_double_click_interval_ms"] = button_double_click_interval_overrides(
        config
    )
    config["schema_version"] = SCHEMA_VERSION


def default_key_bindings(profile: str = "xiaomi-rc003") -> Dict[str, Any]:
    # Imported lazily to avoid a hard import-order dependency between the two
    # modules at package-load time.
    from . import key_mapping, remote_layout

    return {
        "schema_version": SCHEMA_VERSION,
        "bindings": {
            button_id: action.to_dict()
            for button_id, action in remote_layout.default_actions(profile).items()
        },
        # Secondary gestures follow the reference project's separate map.
        # Keeping the primary action flat preserves compatibility with all
        # existing Windows config files. Fresh configs and restore-defaults
        # include the product OK/mic secondaries; load of an existing file
        # does not inject them over a user's empty or custom map. Menu/TV
        # copy and paste double-clicks are filled later, and only when that
        # slot is absent.
        "secondary_bindings": {
            button_id: {
                trigger: action.to_dict()
                for trigger, action in trigger_map.items()
            }
            for button_id, trigger_map in key_mapping.default_secondary_actions().items()
        },
        # One optional remote-button combination layer.  The modifier is
        # inert until at least one second-key action is configured.
        "combo_bindings": {
            "modifier": key_mapping.COMBO_MODIFIER_BUTTON_IDS[0],
            "bindings": {},
            "display_notes": {},
        },
        # Optional user-facing labels for each gesture. They never participate
        # in action parsing or execution and are safe to omit in older files.
        "display_notes": {},
        # Physical signatures are learned from Raw Input captures. They are
        # deliberately independent of semantic actions and contain no device
        # path or Bluetooth identity.
        "physical_bindings": {},
    }


def load_key_bindings(path: Path) -> Dict[str, Any]:
    selected = _read_settings_document(Path(path).with_name(CONFIG_FILENAME))
    return _load_key_bindings_for_selection(path, selected)


def _load_key_bindings_for_selection(path: Path, selected: dict) -> Dict[str, Any]:
    from . import remote_settings, remote_selection
    profile = remote_selection.active_profile(selected) or remote_selection.RC003_PROFILE
    bindings = default_key_bindings(profile)
    if path.is_file():
        # Do not inherit default secondaries into an existing file: a stored
        # empty map means the user has no double/long actions, not "apply
        # built-in OK/mic secondaries".
        bindings["secondary_bindings"] = {}
        with path.open("r", encoding="utf-8-sig") as handle:
            stored = json.load(handle)
        if not isinstance(stored, dict):
            raise ConfigFormatError("key_bindings.json root must be a JSON object")
        _assert_no_forbidden_keys(stored)
        if remote_settings.STORE in stored:
            stored = remote_settings.project(stored, remote_settings.BINDING_FIELDS,
                                             remote_selection.active_key(selected))
        for key, value in stored.items():
            if key in {
                "bindings",
                "secondary_bindings",
                "combo_bindings",
                "physical_bindings",
                "display_notes",
            }:
                if isinstance(value, dict):
                    current = bindings.get(key)
                    if not isinstance(current, dict):
                        current = {}
                        bindings[key] = current
                    current.update(value)
                else:
                    bindings[key] = value
            else:
                bindings[key] = value
    if not isinstance(bindings.get("bindings"), dict):
        bindings["bindings"] = {}
    if not isinstance(bindings.get("secondary_bindings"), dict):
        bindings["secondary_bindings"] = {}
    _normalize_physical_bindings(bindings)
    _normalize_semantic_actions(bindings)
    _normalize_secondary_bindings(bindings)
    migrate_default_mic_voice_card(bindings)
    migrate_default_home_double_click(bindings)
    migrate_clipboard_double_click_defaults(bindings)
    _normalize_combo_bindings(bindings)
    _normalize_display_notes(bindings)
    bindings["schema_version"] = SCHEMA_VERSION
    return bindings



def migrate_default_home_double_click(bindings: Dict[str, Any]) -> bool:
    """Give an untouched default Home card its double-click minimize action.

    The old default is single-click show desktop and no double-click entry.
    That card gains ``minimize_foreground`` without changing the single click
    or any long-press. A different primary action, or a double-click that is
    already stored (including an explicit disable), is left alone.
    """

    from . import key_mapping

    # An existing Home combination owns the key; adding a default double-click
    # would make combo normalization discard the user's configured actions.
    if _combo_modifier_owning_actions(bindings) == "home":
        return False
    primary = bindings.get("bindings")
    if not isinstance(primary, dict):
        return False
    raw_home = primary.get("home")
    if not isinstance(raw_home, dict):
        return False
    try:
        action = key_mapping.ButtonAction.from_dict(raw_home)
    except (KeyError, TypeError, ValueError):
        return False
    if action.kind != key_mapping.ActionKind.SHOW_DESKTOP:
        return False
    secondary = bindings.get("secondary_bindings")
    if not isinstance(secondary, dict):
        secondary = {}
        bindings["secondary_bindings"] = secondary
    home_secondary = secondary.get("home")
    if home_secondary is None:
        home_secondary = {}
        secondary["home"] = home_secondary
    if not isinstance(home_secondary, dict) or "double_click" in home_secondary:
        return False
    home_secondary["double_click"] = key_mapping.ButtonAction(
        key_mapping.ActionKind.MINIMIZE_FOREGROUND
    ).to_dict()
    return True


def migrate_default_mic_voice_card(bindings: Dict[str, Any]) -> bool:
    """Move an old mic primary PTT to hold, preserving its exact raw payload.

    Any explicit long-press entry, including disabled or malformed, wins.
    Fresh/default cycle+hold cards and customized tap actions are untouched.
    Loading normalizes in memory; the existing settings-pair save persists it.
    """
    from . import key_mapping
    primary = bindings.get("bindings")
    secondary = bindings.get("secondary_bindings", {})
    if not isinstance(primary, dict) or not isinstance(secondary, dict):
        return False
    raw = primary.get("mic")
    if not isinstance(raw, dict):
        return False
    try:
        action = key_mapping.ButtonAction.from_dict(raw)
    except (KeyError, TypeError, ValueError):
        return False
    if not key_mapping.is_supported_voice_action(action):
        return False
    mic = secondary.get("mic", {})
    trigger = key_mapping.ButtonTrigger.LONG_PRESS.value
    if not isinstance(mic, dict) or trigger in mic:
        return False
    mic = dict(mic)
    mic[trigger] = copy.deepcopy(raw)
    bindings["secondary_bindings"] = secondary
    secondary["mic"] = mic
    primary["mic"] = key_mapping.ButtonAction(key_mapping.ActionKind.DISABLED).to_dict()
    return True


def migrate_clipboard_double_click_defaults(bindings: Dict[str, Any]) -> bool:
    """Fill menu/TV double-click once for a config that predates those defaults.

    The marker records that this file has already been offered the defaults.
    A later load does not treat a missing slot as an old file again, so the
    user can turn the action off. A stored double-click, including
    ``disabled``, is never replaced. Single-click, long-press, and every
    other button stay untouched. If that button already owns combo actions,
    the new slot is not added, and a still-default copy/paste slot is removed
    so those combo actions survive.
    """

    from . import key_mapping

    secondary = bindings.get("secondary_bindings")
    if not isinstance(secondary, dict):
        secondary = {}
        bindings["secondary_bindings"] = secondary
    marker = key_mapping.CLIPBOARD_DOUBLE_CLICK_DEFAULTS_KEY
    applied = (
        isinstance(secondary.get(marker), dict)
        and secondary[marker].get("applied") is True
    )
    blocked = _combo_modifier_owning_actions(bindings)
    trigger = key_mapping.ButtonTrigger.DOUBLE_CLICK.value
    defaults = (
        ("menu", key_mapping.ActionKind.COPY),
        ("tv", key_mapping.ActionKind.PASTE),
    )
    changed = False
    for button_id, kind in defaults:
        entry = secondary.get(button_id)
        if button_id == blocked:
            if isinstance(entry, dict) and _is_exact_clipboard_default(
                entry.get(trigger), kind
            ):
                updated = dict(entry)
                updated.pop(trigger, None)
                if updated:
                    secondary[button_id] = updated
                else:
                    secondary.pop(button_id, None)
                changed = True
            continue
        if applied or (entry is not None and not isinstance(entry, dict)):
            continue
        if entry is None:
            entry = {}
        if trigger in entry:
            continue
        updated = dict(entry)
        updated[trigger] = key_mapping.ButtonAction(kind).to_dict()
        secondary[button_id] = updated
        changed = True
    if not applied:
        secondary[marker] = {"applied": True}
        changed = True
    return changed


def _is_exact_clipboard_default(raw: object, kind: object) -> bool:
    from . import key_mapping

    if not isinstance(raw, dict):
        return False
    try:
        action = key_mapping.ButtonAction.from_dict(raw)
    except (KeyError, TypeError, ValueError):
        return False
    return action == key_mapping.ButtonAction(kind)


def _combo_modifier_owning_actions(bindings: Dict[str, Any]) -> str:
    """Modifier that already owns combo actions, else an empty string.

    Invalid modifiers resolve the same way as combo normalization, so a
    repaired modifier is not given a new double-click that would clear the
    actions on the next pass.
    """

    from . import key_mapping

    raw_combo = bindings.get("combo_bindings")
    if not isinstance(raw_combo, dict):
        return ""
    modifier = raw_combo.get("modifier")
    if modifier not in key_mapping.COMBO_MODIFIER_BUTTON_IDS:
        modifier = key_mapping.COMBO_MODIFIER_BUTTON_IDS[0]
    raw_actions = raw_combo.get("bindings")
    if not isinstance(raw_actions, dict):
        return ""
    for button_id in key_mapping.COMBO_ACTION_BUTTON_IDS:
        raw_action = raw_actions.get(button_id)
        if not isinstance(raw_action, dict):
            continue
        try:
            action = key_mapping.ButtonAction.from_dict(raw_action)
        except (KeyError, TypeError, ValueError):
            continue
        if (
            action.kind != key_mapping.ActionKind.DISABLED
            and not key_mapping.is_voice_action(action)
        ):
            return str(modifier)
    return ""


def normalize_voice_product_boundary(
    config_data: Dict[str, Any], bindings: Dict[str, Any]
) -> Dict[str, str]:
    """Fail closed for voice mappings the RC003 cannot actually support.

    The returned map is runtime-only and names every button that requires an
    explicit user choice. The caller may display it, log it, or suppress the
    whole button gesture. The original file is not overwritten until save.
    """

    from . import key_mapping

    primary = bindings.get("bindings")
    if not isinstance(primary, dict):
        bindings[RUNTIME_REMOVED_VOICE_BINDINGS_KEY] = {}
        return {}
    legacy_mode = str(
        config_data.get(RUNTIME_LEGACY_VOICE_MODE_KEY, "hold")
    ).strip().lower()
    removed: Dict[str, str] = {}
    for button_id, raw_action in list(primary.items()):
        try:
            action = key_mapping.ButtonAction.from_dict(raw_action)
        except (KeyError, TypeError, ValueError):
            continue
        if action.kind == key_mapping.ActionKind.VOICE:
            if button_id == "mic" and legacy_mode == "hold":
                primary[button_id] = key_mapping.ButtonAction(
                    key_mapping.ActionKind.VOICE_HOLD
                ).to_dict()
            else:
                removed[button_id] = action.kind.value
        elif action.kind == key_mapping.ActionKind.VOICE_TOGGLE:
            removed[button_id] = action.kind.value

    secondary = bindings.get("secondary_bindings")
    if isinstance(secondary, dict):
        for button_id, trigger_map in secondary.items():
            if button_id == key_mapping.CLIPBOARD_DOUBLE_CLICK_DEFAULTS_KEY:
                continue
            if not isinstance(trigger_map, dict):
                continue
            for raw_action in trigger_map.values():
                try:
                    action = key_mapping.ButtonAction.from_dict(raw_action)
                except (KeyError, TypeError, ValueError):
                    continue
                if key_mapping.is_voice_action(action):
                    # The mic may bind hold-to-talk on 长按 (or 双击) instead
                    # of 点按. Other keys still cannot carry a voice secondary.
                    if (
                        button_id == "mic"
                        and key_mapping.is_supported_voice_action(action)
                    ):
                        continue
                    removed.setdefault(button_id, action.kind.value)
    bindings[RUNTIME_REMOVED_VOICE_BINDINGS_KEY] = removed
    return dict(removed)


def _normalize_semantic_actions(bindings: Dict[str, Any]) -> None:
    """Migrate old reference-looking key chords to real action kinds.

    Builds before the semantic action layer wrote values such as
    ``{"kind":"key_combo","keys":["up"]}``.  Keeping those values in
    memory would make the UI look correct while the runtime still takes the
    generic shortcut path.  Convert only the exact built-in chords; arbitrary
    user-recorded combinations remain custom ``key_combo`` actions.
    """

    from . import key_mapping

    def normalize(raw: Any, button_id: str, trigger: str) -> Any:
        raw = key_mapping.normalize_gesture_action(raw, button_id, trigger)
        if not isinstance(raw, dict):
            return raw
        try:
            action = key_mapping.ButtonAction.from_dict(raw)
        except (KeyError, TypeError, ValueError):
            return raw
        migrated = key_mapping.semantic_action_for_keys(action.keys)
        return migrated.to_dict() if migrated is not None else raw

    primary = bindings.get("bindings")
    if isinstance(primary, dict):
        for button_id, raw in list(primary.items()):
            primary[button_id] = normalize(raw, button_id, "single_click")

    secondary = bindings.get("secondary_bindings")
    if isinstance(secondary, dict):
        for button_id, trigger_map in list(secondary.items()):
            if button_id == key_mapping.CLIPBOARD_DOUBLE_CLICK_DEFAULTS_KEY:
                continue
            if not isinstance(trigger_map, dict):
                continue
            for trigger_name, raw in list(trigger_map.items()):
                trigger_map[trigger_name] = normalize(raw, button_id, trigger_name)

    combo = bindings.get("combo_bindings")
    if isinstance(combo, dict):
        combo_actions = combo.get("bindings")
        if isinstance(combo_actions, dict):
            for button_id, raw in list(combo_actions.items()):
                combo_actions[button_id] = normalize(raw, button_id, "combo")


def _normalize_secondary_bindings(bindings: Dict[str, Any]) -> None:
    """Keep optional double/long mappings structurally safe on load.

    A malformed secondary entry is ignored by the runtime action lookup, but
    the container itself must still be a mapping so a damaged config cannot
    make the settings page or save path crash. Every physical button,
    including the microphone button, may use ordinary secondary gestures.
    """

    from . import key_mapping

    secondary = bindings.get("secondary_bindings")
    if not isinstance(secondary, dict):
        bindings["secondary_bindings"] = {}
        return
    marker = key_mapping.CLIPBOARD_DOUBLE_CLICK_DEFAULTS_KEY
    for button_id in list(secondary):
        entry = secondary[button_id]
        if button_id == marker:
            if not isinstance(entry, dict) or entry.get("applied") is not True:
                secondary.pop(button_id, None)
            continue
        if not isinstance(entry, dict):
            secondary.pop(button_id, None)
            continue
        for trigger in list(entry):
            if trigger not in {"double_click", "long_press"} or not isinstance(
                entry[trigger], dict
            ):
                entry.pop(trigger, None)
        if not entry:
            secondary.pop(button_id, None)


def _normalize_combo_bindings(bindings: Dict[str, Any]) -> None:
    """Keep the optional one-modifier combination layer fail-closed."""

    from . import key_mapping

    raw_combo = bindings.get("combo_bindings")
    if not isinstance(raw_combo, dict):
        raw_combo = {}
    modifier = raw_combo.get("modifier")
    if modifier not in key_mapping.COMBO_MODIFIER_BUTTON_IDS:
        modifier = key_mapping.COMBO_MODIFIER_BUTTON_IDS[0]

    normalized_actions: Dict[str, dict] = {}
    raw_actions = raw_combo.get("bindings")
    if isinstance(raw_actions, dict):
        for button_id in key_mapping.COMBO_ACTION_BUTTON_IDS:
            raw_action = raw_actions.get(button_id)
            if not isinstance(raw_action, dict):
                continue
            try:
                action = key_mapping.ButtonAction.from_dict(raw_action)
            except (KeyError, TypeError, ValueError):
                continue
            if (
                action.kind != key_mapping.ActionKind.DISABLED
                and not key_mapping.is_voice_action(action)
            ):
                normalized_actions[button_id] = action.to_dict()

    # A hand-edited file must not let the same physical modifier own both
    # the Fn-style combination layer and delayed double/long gestures. Keep
    # the older single-button gestures and fail the newer combination layer
    # closed until the conflict is resolved in Settings.
    if normalized_actions and key_mapping.has_secondary_action(
        bindings, str(modifier)
    ):
        normalized_actions = {}

    normalized_notes: Dict[str, str] = {}
    raw_notes = raw_combo.get("display_notes")
    if isinstance(raw_notes, dict):
        for button_id in normalized_actions:
            note = raw_notes.get(button_id)
            if isinstance(note, str) and note.strip() and note.strip() != "未命名":
                normalized_notes[button_id] = note.strip()

    bindings["combo_bindings"] = {
        "modifier": str(modifier),
        "bindings": normalized_actions,
        "display_notes": normalized_notes,
    }


def _normalize_physical_bindings(bindings: Dict[str, Any]) -> None:
    """Keep learned physical overrides portable and action-safe."""

    from . import device_profile

    physical = bindings.get("physical_bindings")
    if not isinstance(physical, dict):
        bindings["physical_bindings"] = {}
        return
    bindings["physical_bindings"] = {
        str(signature): str(button_id)
        for signature, button_id in physical.items()
        if isinstance(signature, str)
        and signature.strip()
        and isinstance(button_id, str)
        and button_id in device_profile.ALL_BUTTON_IDS
    }


def _normalize_display_notes(bindings: Dict[str, Any]) -> None:
    """Keep optional display-only labels separate from executable actions."""

    from . import device_profile, key_mapping

    valid_buttons = set(device_profile.ALL_BUTTON_IDS)

    raw_notes = bindings.get("display_notes")
    if not isinstance(raw_notes, dict):
        bindings["display_notes"] = {}
        return
    valid_triggers = {
        key_mapping.ButtonTrigger.SINGLE_CLICK.value,
        key_mapping.ButtonTrigger.DOUBLE_CLICK.value,
        key_mapping.ButtonTrigger.LONG_PRESS.value,
    }
    normalized: Dict[str, Dict[str, str]] = {}
    for button_id, trigger_map in raw_notes.items():
        if button_id not in valid_buttons or not isinstance(
            trigger_map, dict
        ):
            continue
        clean_trigger_map = {
            str(trigger): str(note).strip()
            for trigger, note in trigger_map.items()
            if trigger in valid_triggers
            and isinstance(note, str)
            and note.strip()
            and note.strip() != "未命名"
        }
        if clean_trigger_map:
            normalized[str(button_id)] = clean_trigger_map
    bindings["display_notes"] = normalized


def save_key_bindings(path: Path, bindings: Dict[str, Any]) -> None:
    from . import remote_settings, remote_selection
    persisted = _without_runtime_only_keys(bindings)
    persisted["schema_version"] = SCHEMA_VERSION
    _assert_no_forbidden_keys(persisted)
    latest = _read_settings_document(path)
    selected = _read_settings_document(Path(path).with_name(CONFIG_FILENAME))
    persisted = remote_settings.pack(persisted, remote_settings.BINDING_FIELDS,
                                    remote_selection.active_key(selected), latest)
    _save_json_atomic(path, persisted)


def switch_remote_settings(config_file: Path, bindings_file: Path, selection: dict,
                           *, allow_legacy_binding: bool = True):
    """Switch canonical records only after the caller has stopped old execution.

    Migration is explicit and reversible, not a side effect of load. Unbound
    legacy fields stay unassigned, never inherited by an arbitrary new device.
    """
    from . import remote_settings, remote_selection
    if (Path(bindings_file).with_name(CONFIG_FILENAME).absolute() != Path(config_file).absolute()
            or Path(config_file).absolute() == Path(bindings_file).absolute()):
        raise ValueError("remote settings must use the same configuration directory")
    old_config = load_config(config_file)
    old_bindings = load_key_bindings(bindings_file)
    settings, bindings = remote_settings.switch_views(
        old_config, old_bindings, selection, allow_legacy_binding=allow_legacy_binding)
    # Supply fresh defaults for a genuinely new entity, never the old view.
    merged = default_config()
    merged.update(settings)
    settings = merged
    merged = default_key_bindings(remote_selection.active_profile(settings))
    merged.update(bindings)
    bindings = merged
    _normalize_voice_hotkey(settings)
    _normalize_voice_input_source(settings)
    _normalize_remote_recording_limit(settings)
    active = remote_selection.active_key(settings)
    settings = remote_settings.pack(_without_runtime_only_keys(settings), remote_settings.CONFIG_FIELDS, active)
    bindings = remote_settings.pack(_without_runtime_only_keys(bindings), remote_settings.BINDING_FIELDS, active)
    settings.pop("selected_device_profile", None)
    _assert_no_forbidden_keys(settings)
    _assert_no_forbidden_keys(bindings)
    snapshots = [(config_file, _read_file_snapshot(config_file)),
                 (bindings_file, _read_file_snapshot(bindings_file))]
    try:
        # Both old and new mapping records are present. Publish them before the
        # single active-selection pointer, so an interrupted switch cannot
        # interpret a legacy flat mapping as belonging to the new entity.
        _save_json_atomic(bindings_file, bindings)
        _save_json_atomic(config_file, settings)
        return load_config(config_file), load_key_bindings(bindings_file)
    except BaseException as error:
        failures = []
        for filename, snapshot in snapshots:
            try:
                _restore_file_snapshot(filename, snapshot)
                _verify_file_snapshot(filename, snapshot)
            except Exception as restore_error:
                failures.append(restore_error)
        if failures:
            raise ConfigTransactionError("设备切换失败且设置未能完全恢复。") from error
        raise


def save_settings_pair(
    config_file: Path,
    config_data: Dict[str, Any],
    bindings_file: Path,
    bindings_data: Dict[str, Any],
) -> None:
    """Save the two user-facing settings documents as one recoverable action.

    NTFS does not provide a multi-file atomic replace. Validate both
    documents before touching disk, then restore the first file byte-for-byte
    if the second atomic write fails. This prevents ordinary disk-lock,
    permission, serialization, and replace failures from leaving a mixed
    configuration behind.
    """

    if Path(config_file).absolute() == Path(bindings_file).absolute():
        raise ValueError("paired settings paths must be distinct")
    _assert_settings_writable(config_data)
    _assert_settings_writable(bindings_data)
    _assert_no_forbidden_keys(config_data)
    _assert_no_forbidden_keys(bindings_data)

    previous_config = _read_file_snapshot(config_file)
    config_saved = False
    try:
        save_config(config_file, config_data)
        config_saved = True
        save_key_bindings(bindings_file, bindings_data)
    except BaseException as save_exc:
        if config_saved:
            try:
                _restore_file_snapshot(config_file, previous_config)
            except Exception as rollback_exc:
                raise ConfigTransactionError(
                    "paired settings save failed and config rollback was incomplete"
                ) from save_exc
        raise


def _save_json_atomic(path: Path, data: Dict[str, Any]) -> None:
    """Write one settings file without exposing a half-written JSON file."""

    content = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _save_bytes_atomic(path, content)


def _without_runtime_only_keys(data: Dict[str, Any]) -> Dict[str, Any]:
    _assert_settings_writable(data)
    return {
        key: value
        for key, value in data.items()
        if key not in _RUNTIME_ONLY_KEYS
    }


def _assert_settings_writable(data: dict) -> None:
    if data.get(RUNTIME_READ_ONLY_KEY):
        raise ConfigReadOnlyError("配置读取异常，原文件已保留；修复后请重新打开 ButtonPoint。")


def _save_bytes_atomic(path: Path, content: bytes) -> None:
    from . import atomic_files

    atomic_files.write_bytes_atomic(path, content)


def _restore_file_snapshot(path: Path, content: bytes | None) -> None:
    if content is None:
        path.unlink(missing_ok=True)
        return
    _save_bytes_atomic(path, content)


def _read_file_snapshot(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _verify_file_snapshot(path: Path, content: bytes | None) -> None:
    if content is None:
        try:
            path.stat()
        except FileNotFoundError:
            return
        raise OSError("restored file should not exist")
    if not path.is_file() or path.read_bytes() != content:
        raise OSError("restored file does not match its previous contents")


def voice_tap_policy(config_data: Dict[str, Any], bindings: Dict[str, Any]):
    """One shared runtime/UI policy; no schema change and no file write."""
    from . import key_mapping, voice_gesture
    action = key_mapping.voice_tap_action_for(bindings)
    requested = (voice_cycle_short_press(config_data) and action is not None
                 and _is_voice_primary(bindings, "mic"))
    # S comes from the mic card interval, or 180ms when none is saved.
    # It is not raised to the global double-click interval.
    seconds = button_double_click_interval_seconds(config_data, "mic", bindings)
    return voice_gesture.VoiceTapPolicy(
        enabled=requested and seconds > 0.0,
        threshold_seconds=seconds if requested and seconds > 0.0 else 0.0,
        action=action if requested and seconds > 0.0 else None,
        conflict=requested and seconds <= 0.0,
    )


def voice_mic_double_click_window_seconds(
    config_data: Dict[str, Any], bindings: Dict[str, Any]
) -> float:
    """Double-click window W for the mic, or 0 when none is bound.

    The mic card interval is S, not W. W exists only after a real mic
    double-click action is bound. Unbound remotes must not wait 200ms.
    This hook is reserved for a future in-pipeline double-click; it is
    not a generic button-gesture dispatcher delay.
    """
    from . import key_mapping
    try:
        action = key_mapping.button_action_for(
            bindings,
            "mic",
            key_mapping.ButtonTrigger.DOUBLE_CLICK,
        )
    except Exception:
        action = None
    if action is None or action.kind == key_mapping.ActionKind.DISABLED:
        return 0.0
    # Bound: a later task may persist W separately. Until then, do not
    # invent a wait by copying the global 250ms or a 200ms default.
    return 0.0


def voice_tap_validation_message(config_data: Dict[str, Any], bindings: Dict[str, Any]) -> str:
    if voice_tap_policy(config_data, bindings).conflict:
        return "已启用话筒点按动作：点按/按住分界时间必须大于0毫秒；请先关闭点按或清空点按动作。"
    return ""
