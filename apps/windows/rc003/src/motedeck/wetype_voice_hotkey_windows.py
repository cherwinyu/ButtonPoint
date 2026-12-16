# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""Detect the local WeType / WeChat IME hold-to-talk shortcut.

Each computer can use a different host key. ButtonPoint reads the value
WeType already stores in ``WeTypeSharedData.pb`` (VoiceSettings._hold_shortcut)
and maps it to the same token format the voice page records. Nothing here
assumes Right Alt, writes WeType's files, or changes Windows startup.
A recorded manual shortcut remains an override.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from . import config
from . import hotkey

SHARED_DATA_FILENAME = "WeTypeSharedData.pb"
# WeTypeSharedData.voice_settings (field 8) as shipped in WeType 3.x.
VOICE_SETTINGS_FIELD = 8
# VoiceSettings._hold_shortcut (field 3). Field 4 is _hands_free_shortcut.
HOLD_SHORTCUT_FIELD = 3
HANDS_FREE_SHORTCUT_FIELD = 4

# Display labels WeType writes for a single hold key. Combos are rejected.
_LABEL_ALIASES = {
    "右ctrl": "rctrl",
    "右 ctrl": "rctrl",
    "rightctrl": "rctrl",
    "right ctrl": "rctrl",
    "rctrl": "rctrl",
    "r-ctrl": "rctrl",
    "左ctrl": "lctrl",
    "左 ctrl": "lctrl",
    "leftctrl": "lctrl",
    "left ctrl": "lctrl",
    "lctrl": "lctrl",
    "l-ctrl": "lctrl",
    "右alt": "ralt",
    "右 alt": "ralt",
    "rightalt": "ralt",
    "right alt": "ralt",
    "ralt": "ralt",
    "r-alt": "ralt",
    "左alt": "lalt",
    "左 alt": "lalt",
    "leftalt": "lalt",
    "left alt": "lalt",
    "lalt": "lalt",
    "l-alt": "lalt",
    "右shift": "rshift",
    "右 shift": "rshift",
    "rightshift": "rshift",
    "right shift": "rshift",
    "rshift": "rshift",
    "左shift": "lshift",
    "左 shift": "lshift",
    "leftshift": "lshift",
    "left shift": "lshift",
    "lshift": "lshift",
    "右win": "rwin",
    "右 win": "rwin",
    "rightwin": "rwin",
    "right win": "rwin",
    "rwin": "rwin",
    "左win": "lwin",
    "左 win": "lwin",
    "leftwin": "lwin",
    "left win": "lwin",
    "lwin": "lwin",
}


@dataclass(frozen=True)
class WeTypeHoldShortcut:
    """One detection attempt. ``hotkey`` is empty when nothing usable was found."""

    hotkey: str = ""
    label: str = ""
    source_path: str = ""
    error: str = ""

    @property
    def found(self) -> bool:
        return bool(self.hotkey)


def default_shared_data_path() -> Path:
    """The published WeType user-data file on this profile."""

    return Path.home() / "AppData" / "LocalLow" / "Tencent" / "WeType" / SHARED_DATA_FILENAME


def _read_varint(data: bytes, index: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while index < len(data):
        byte = data[index]
        index += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, index
        shift += 7
        if shift > 70:
            break
    raise ValueError("truncated protobuf varint")


def _parse_fields(data: bytes) -> Dict[int, list[tuple[int, bytes | int]]]:
    fields: Dict[int, list[tuple[int, bytes | int]]] = {}
    index = 0
    length = len(data)
    while index < length:
        key, index = _read_varint(data, index)
        field = key >> 3
        wire = key & 7
        if wire == 0:
            value, index = _read_varint(data, index)
            fields.setdefault(field, []).append((wire, value))
        elif wire == 1:
            if index + 8 > length:
                raise ValueError("truncated protobuf fixed64")
            fields.setdefault(field, []).append((wire, data[index:index + 8]))
            index += 8
        elif wire == 2:
            size, index = _read_varint(data, index)
            if index + size > length:
                raise ValueError("truncated protobuf bytes")
            fields.setdefault(field, []).append((wire, data[index:index + size]))
            index += size
        elif wire == 5:
            if index + 4 > length:
                raise ValueError("truncated protobuf fixed32")
            fields.setdefault(field, []).append((wire, data[index:index + 4]))
            index += 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
    return fields


def _field_bytes(fields: Dict[int, list[tuple[int, bytes | int]]], number: int) -> Optional[bytes]:
    values = fields.get(number) or []
    for wire, value in values:
        if wire == 2 and isinstance(value, (bytes, bytearray)):
            return bytes(value)
    return None


def _field_text(fields: Dict[int, list[tuple[int, bytes | int]]], number: int) -> str:
    raw = _field_bytes(fields, number)
    if raw is None:
        return ""
    try:
        return raw.decode("utf-8").strip()
    except UnicodeError:
        return ""


def encode_length_delimited(field: int, payload: bytes) -> bytes:
    """Encode one length-delimited protobuf field. Used by tests."""

    key = (int(field) << 3) | 2
    chunks = [bytes([key]) if key < 0x80 else _encode_varint(key)]
    chunks.append(_encode_varint(len(payload)))
    chunks.append(payload)
    return b"".join(chunks)


def _encode_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError("varint must be non-negative")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def build_shared_data_bytes(*, hold_label: str, hands_free_label: str = "Ctrl + Win + Shift") -> bytes:
    """Build a minimal WeTypeSharedData payload for tests."""

    hold = hold_label.encode("utf-8")
    hands = hands_free_label.encode("utf-8")
    voice = encode_length_delimited(HOLD_SHORTCUT_FIELD, hold) + encode_length_delimited(
        HANDS_FREE_SHORTCUT_FIELD, hands
    )
    return encode_length_delimited(VOICE_SETTINGS_FIELD, voice)


def canonicalize_wetype_hold_label(label: str) -> str:
    """Map a WeType hold-key label to a ButtonPoint hotkey token.

    Lone left/right modifiers are accepted. Multi-key labels (the hands-free
    shortcut, or any ``+`` combo) are rejected so this path never copies
    WeType's hands-free chord onto the hold-to-talk slot.
    """

    text = " ".join(str(label or "").strip().split())
    if not text:
        return ""
    folded = text.casefold().replace("＋", "+")
    if "+" in folded:
        return ""
    compacted = folded.replace(" ", "")
    token = _LABEL_ALIASES.get(folded) or _LABEL_ALIASES.get(compacted)
    if not token:
        return ""
    try:
        return hotkey.HotkeySpec.from_user_text(token).serialize()
    except hotkey.HotkeyParseError:
        return ""


def parse_hold_shortcut(data: bytes, *, source_path: str = "") -> WeTypeHoldShortcut:
    try:
        fields = _parse_fields(data)
    except ValueError as exc:
        return WeTypeHoldShortcut(error=str(exc), source_path=source_path)
    voice_raw = _field_bytes(fields, VOICE_SETTINGS_FIELD)
    if voice_raw is None:
        return WeTypeHoldShortcut(error="missing-voice-settings", source_path=source_path)
    try:
        voice_fields = _parse_fields(voice_raw)
    except ValueError as exc:
        return WeTypeHoldShortcut(error=str(exc), source_path=source_path)
    label = _field_text(voice_fields, HOLD_SHORTCUT_FIELD)
    token = canonicalize_wetype_hold_label(label)
    if not token:
        return WeTypeHoldShortcut(
            label=label,
            source_path=source_path,
            error="unusable-hold-shortcut" if label else "empty-hold-shortcut",
        )
    return WeTypeHoldShortcut(hotkey=token, label=label, source_path=source_path)


def detect_wetype_hold_shortcut(path: Optional[Path] = None) -> WeTypeHoldShortcut:
    """Read the local WeType hold-to-talk shortcut, if the file is present."""

    target = Path(path) if path is not None else default_shared_data_path()
    try:
        data = target.read_bytes()
    except FileNotFoundError:
        return WeTypeHoldShortcut(source_path=str(target), error="missing-shared-data")
    except OSError as exc:
        return WeTypeHoldShortcut(source_path=str(target), error=f"unreadable-shared-data:{exc}")
    if not data:
        return WeTypeHoldShortcut(source_path=str(target), error="empty-shared-data")
    return parse_hold_shortcut(data, source_path=str(target))


def resolve_voice_hotkey_source(config_data: Dict[str, Any]) -> str:
    """Return auto, manual, or default without inventing a key.

    An explicit stored source is honored. An existing recorded shortcut with
    no source is treated as manual so another machine's key is not overwritten.
    An empty shortcut with no source is auto, so an unconfigured file can
    follow the local WeType setting. A factory-default recorded shortcut
    with no source is treated as manual.
    """

    raw = str(config_data.get("voice_hotkey_source", "") or "").strip().lower()
    if raw in config.VALID_VOICE_HOTKEY_SOURCES:
        return raw
    current = str(config_data.get("voice_hotkey", "") or "").strip()
    if not current:
        hold = config_data.get("voice_hotkeys")
        if isinstance(hold, dict):
            current = str(hold.get("hold", "") or "").strip()
    if current:
        return config.VOICE_HOTKEY_SOURCE_MANUAL
    return config.VOICE_HOTKEY_SOURCE_AUTO


def apply_hold_hotkey(
    config_data: Dict[str, Any],
    text: str,
    *,
    source: str,
) -> Dict[str, Any]:
    """Mirror a hold shortcut into the existing config fields."""

    updated = dict(config_data)
    token = str(text or "").strip()
    if token:
        token = hotkey.HotkeySpec.from_user_text(token).serialize()
    if source not in config.VALID_VOICE_HOTKEY_SOURCES:
        raise ValueError("invalid voice hotkey source")
    updated["voice_hotkey"] = token
    updated["voice_hotkeys"] = {"hold": token}
    updated["voice_hotkey_source"] = source
    slots = dict(updated.get("voice_slot_hotkeys") or {"1": "", "2": ""})
    slots["1"] = token
    if "2" not in slots:
        slots["2"] = ""
    updated["voice_slot_hotkeys"] = slots
    entries = updated.get("voice_key_configs")
    if isinstance(entries, list) and entries:
        first = dict(entries[0]) if isinstance(entries[0], dict) else None
        if first is not None and not first.get("plugin"):
            first["hotkey"] = token
            updated["voice_key_configs"] = [first, *entries[1:]]
    return updated


def maybe_apply_detected_hotkey(
    config_data: Dict[str, Any],
    detected: Optional[WeTypeHoldShortcut] = None,
    *,
    force: bool = False,
) -> tuple[Dict[str, Any], WeTypeHoldShortcut, bool]:
    """Apply a detected WeType key when the source is auto, or when forced.

    Manual configs are left untouched unless ``force`` is true (the user
    clicked detect). Returns the config, the detection result, and whether
    the hold shortcut or source changed.
    """

    source = resolve_voice_hotkey_source(config_data)
    result = detected if detected is not None else detect_wetype_hold_shortcut()
    if not result.found:
        return dict(config_data), result, False
    if source == config.VOICE_HOTKEY_SOURCE_MANUAL and not force:
        return dict(config_data), result, False
    updated = apply_hold_hotkey(
        config_data,
        result.hotkey,
        source=config.VOICE_HOTKEY_SOURCE_AUTO if force or source != config.VOICE_HOTKEY_SOURCE_MANUAL else source,
    )
    changed = (
        updated.get("voice_hotkey") != config_data.get("voice_hotkey")
        or updated.get("voice_hotkey_source") != config_data.get("voice_hotkey_source")
        or (updated.get("voice_hotkeys") or {}).get("hold")
        != ((config_data.get("voice_hotkeys") or {}).get("hold") if isinstance(config_data.get("voice_hotkeys"), dict) else None)
    )
    return updated, result, changed


def hold_hotkey_status_text(
    config_data: Dict[str, Any],
    detected: Optional[WeTypeHoldShortcut] = None,
) -> str:
    """Short Chinese status for the voice-page WeType detection row."""

    source = resolve_voice_hotkey_source(config_data)
    current = str(config_data.get("voice_hotkey") or "").strip()
    if source == config.VOICE_HOTKEY_SOURCE_AUTO:
        if detected is not None and detected.found:
            if current == detected.hotkey:
                return "已同步你在微信输入法里设置的按住说话键。也可手动录入。"
            return "已检测到微信输入法的按住说话键，尚未同步。"
        if detected is not None and detected.error:
            if current:
                return "未读到微信输入法设置，已保留当前快捷键。也可手动录入。"
            return "未读到本机微信输入法设置，请手动录入按住说话键。"
        return "自动读取你在微信输入法里设置的按住说话键。也可手动录入。"
    if current:
        return "当前使用手动录入的快捷键。开启自动检测可同步微信输入法设置。"
    return "可手动录入快捷键，也可点击检测读取微信输入法设置。"
