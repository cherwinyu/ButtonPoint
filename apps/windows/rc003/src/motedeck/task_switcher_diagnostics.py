"""Bounded diagnostics for TV-button and task-switcher attribution.

This reuses the existing DiagnosticTrace JSONL stream and the process's
already-installed low-level hook. It does not add a new global keyboard
listener, ETW session, or UI Automation watcher: public Windows AltTab ETW
is not a reliable modern source, and UIA/window-class observation would
risk capturing UI item names.

Events distinguish *attributed* app-switcher injections (this process called
``send_app_switcher`` / a TV mapping) from *observed* switcher-like chords
seen by the existing hook. A shared voice-physicalizer extra-info marker is
recorded as a marker class only; it is never treated as sufficient
attribution for an app-switcher action.

Only a closed set of keys is tracked (Ctrl/Alt/Win/Tab and the TV button
id). Text, window titles, documents, and voice content are never accepted.
Every public helper swallows its own failures so diagnostics cannot change
button or voice behavior.
"""

from __future__ import annotations

from collections import deque
import logging
import threading
import time
from typing import Any, Callable, Optional

SCHEMA_VERSION = 1
EVENT_NAME = "task_switcher_trace"
SESSION_EVENT_NAME = "task_switcher_session"
APP_LOG_PREFIX = "task_switcher_trace"

# Closed set. VK names only; no other keys are stored.
_VK_NAMES = {
    0x09: "tab",
    0x11: "ctrl",
    0x12: "alt",
    0xA2: "lctrl",
    0xA3: "rctrl",
    0xA4: "lalt",
    0xA5: "ralt",
    0x5B: "lwin",
    0x5C: "rwin",
}
WATCHED_VKS = frozenset(_VK_NAMES)
_ALT_VKS = frozenset({0x12, 0xA4, 0xA5})
_WIN_VKS = frozenset({0x5B, 0x5C})
_CTRL_VKS = frozenset({0x11, 0xA2, 0xA3})
_TAB_VK = 0x09

_MODIFIER_SNAPSHOT_KEYS = (
    ("lctrl", 0xA2),
    ("rctrl", 0xA3),
    ("lalt", 0xA4),
    ("ralt", 0xA5),
    ("lwin", 0x5B),
    ("rwin", 0x5C),
    ("tab", 0x09),
)

MARKER_SENDINPUT_APP = "sendinput_app"
MARKER_VOICE_PHYSICALIZER = "voice_physicalizer"
MARKER_UNKNOWN = "unknown"
MARKER_NONE = "none"

ATTR_ATTRIBUTED_MAPPING = "attributed_mapping"
ATTR_OBSERVED_APP_SENDINPUT = "observed_app_sendinput_marker"
ATTR_OBSERVED_VOICE_MARKER = "observed_voice_marker"
ATTR_OBSERVED_UNATTRIBUTED = "observed_unattributed"
ATTR_NOT_APPLICABLE = "not_applicable"

KIND_SOURCE_EDGE = "source_edge"
KIND_MAPPING_DECISION = "mapping_decision"
KIND_INJECTION_ATTEMPT = "injection_attempt"
KIND_INJECTION_RESULT = "injection_result"
KIND_IME_TAIL = "ime_tail"
KIND_OBSERVED_CHORD = "observed_chord"
KIND_RATE_LIMITED = "rate_limited"

DUPLICATE_UNKNOWN = "unknown"

_OBSERVED_CHORD_MAX_PER_SECOND = 8
_RELATED_WINDOW_SECONDS = 2.0
_INFLIGHT_INJECTION_SECONDS = 0.8

_PRIVACY_KEYS = frozenset(
    {"text", "title", "window_title", "audio", "payload", "path", "transcript", "clipboard"}
)

_lock = threading.Lock()
_trace: Any = None
_logger: Optional[logging.Logger] = None
_app_version = ""
_clock: Callable[[], float] = time.monotonic
_sendinput_marker: Optional[int] = None
_voice_marker_predicate: Optional[Callable[[int], bool]] = None
_modifier_reader: Optional[Callable[[], dict[str, str]]] = None
_down_vks: set[int] = set()
_observed_chord_times: deque[float] = deque()
_rate_limited_dropped = 0
_last_ime_tail_mono: Optional[float] = None
_last_ime_tail_phase = ""
_last_ime_tail_reason = ""
_last_tv_gesture_id = ""
_last_tv_mono: Optional[float] = None
_inflight_injections: deque[dict[str, Any]] = deque()
_bound = False


def is_watched_vk(vk: int) -> bool:
    return int(vk) in WATCHED_VKS


def classify_marker(extra_info: int) -> str:
    try:
        value = int(extra_info)
    except (TypeError, ValueError):
        return MARKER_NONE
    if value == 0:
        return MARKER_NONE
    predicate = _voice_marker_predicate
    if predicate is not None:
        try:
            if predicate(value):
                return MARKER_VOICE_PHYSICALIZER
        except Exception:
            pass
    marker = _sendinput_marker
    if marker is not None and value == int(marker):
        return MARKER_SENDINPUT_APP
    return MARKER_UNKNOWN


def is_switcher_chord(vk: int, key_up: bool, down_vks: set[int]) -> bool:
    """True when this edge completes Alt/Win/Ctrl+Alt + Tab."""

    if key_up or int(vk) != _TAB_VK:
        return False
    held = set(down_vks)
    # The Tab down is already in held when we update state first.
    return bool(held & _ALT_VKS) or bool(held & _WIN_VKS)


def chord_label(down_vks: set[int]) -> str:
    parts: list[str] = []
    if down_vks & _CTRL_VKS:
        parts.append("ctrl")
    if down_vks & _ALT_VKS:
        parts.append("alt")
    if down_vks & _WIN_VKS:
        parts.append("win")
    if _TAB_VK in down_vks:
        parts.append("tab")
    return "+".join(parts)


def snapshot_modifiers(reader: Optional[Callable[[], dict[str, str]]] = None) -> dict[str, str]:
    active = reader or _modifier_reader
    if active is not None:
        try:
            snapshot = dict(active())
            return {
                name: str(snapshot.get(name, "unknown"))
                for name, _vk in _MODIFIER_SNAPSHOT_KEYS
            }
        except Exception:
            return {name: "unknown" for name, _vk in _MODIFIER_SNAPSHOT_KEYS}
    return {name: "unknown" for name, _vk in _MODIFIER_SNAPSHOT_KEYS}


def register_sendinput_marker(value: int) -> None:
    global _sendinput_marker
    try:
        _sendinput_marker = int(value)
    except (TypeError, ValueError):
        _sendinput_marker = None


def register_voice_marker_predicate(predicate: Optional[Callable[[int], bool]]) -> None:
    global _voice_marker_predicate
    _voice_marker_predicate = predicate


def set_modifier_reader(reader: Optional[Callable[[], dict[str, str]]]) -> None:
    global _modifier_reader
    _modifier_reader = reader


def bind(trace: Any, logger: Optional[logging.Logger] = None, app_version: str = "") -> None:
    global _bound, _trace, _logger, _app_version
    with _lock:
        _trace = trace
        _logger = logger
        if app_version:
            _app_version = str(app_version)
        elif not _app_version:
            _app_version = _read_app_version()
        _bound = True



def is_active() -> bool:
    return _bound


def unbind() -> None:
    global _bound, _trace, _down_vks, _rate_limited_dropped
    with _lock:
        _bound = False
        _trace = None
        _down_vks = set()
        _observed_chord_times.clear()
        _inflight_injections.clear()
        _rate_limited_dropped = 0


def _read_app_version() -> str:
    try:
        from . import __version__
        return str(__version__ or "")
    except Exception:
        return ""


def _safe_fields(fields: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if key not in _PRIVACY_KEYS}


def _related_context(now: float) -> dict[str, Any]:
    related: dict[str, Any] = {}
    if _last_ime_tail_mono is not None and now - _last_ime_tail_mono <= _RELATED_WINDOW_SECONDS:
        related["related_ime_tail_age_ms"] = int((now - _last_ime_tail_mono) * 1000)
        related["related_ime_tail_phase"] = _last_ime_tail_phase
        related["related_ime_tail_reason"] = _last_ime_tail_reason
    if _last_tv_mono is not None and now - _last_tv_mono <= _RELATED_WINDOW_SECONDS:
        related["related_tv_gesture_id"] = _last_tv_gesture_id
        related["related_tv_age_ms"] = int((now - _last_tv_mono) * 1000)
    return related


def _prune_inflight(now: float) -> None:
    while _inflight_injections and now - float(_inflight_injections[0]["t"]) > _INFLIGHT_INJECTION_SECONDS:
        _inflight_injections.popleft()


def _matching_inflight(now: float, marker_class: str) -> Optional[dict[str, Any]]:
    _prune_inflight(now)
    for item in reversed(_inflight_injections):
        if now - float(item["t"]) > _INFLIGHT_INJECTION_SECONDS:
            continue
        if marker_class == MARKER_SENDINPUT_APP or item.get("marker_class") == marker_class:
            return item
    return None


def _allow_observed_chord(now: float) -> bool:
    global _rate_limited_dropped
    window_start = now - 1.0
    while _observed_chord_times and _observed_chord_times[0] < window_start:
        _observed_chord_times.popleft()
    if len(_observed_chord_times) >= _OBSERVED_CHORD_MAX_PER_SECOND:
        _rate_limited_dropped += 1
        return False
    _observed_chord_times.append(now)
    return True


def _emit(fields: dict[str, Any]) -> None:
    payload = _safe_fields(dict(fields))
    event_name = str(payload.pop("event_name", EVENT_NAME))
    if "app_version" not in payload:
        payload["app_version"] = _app_version
    payload.setdefault("schema_aux", SCHEMA_VERSION)
    payload.setdefault("attribution_boundary", "observed_vs_attributed")
    payload.setdefault(
        "physical_finger",
        "not_recorded",
    )
    payload.setdefault(
        "os_ui_source",
        "not_guaranteed",
    )
    trace = _trace
    if trace is not None:
        try:
            emit = getattr(trace, "emit", None)
            if emit is not None:
                emit(event_name, **payload)
        except Exception:
            pass
    logger = _logger
    if logger is None:
        try:
            logger = logging.getLogger("motedeck")
        except Exception:
            logger = None
    if logger is not None:
        try:
            parts = [
                f"kind={payload.get('kind', '')}",
                f"attribution={payload.get('attribution', '')}",
            ]
            for key in (
                "button_id",
                "trigger",
                "action",
                "edge",
                "duplicate",
                "source",
                "source_call",
                "keys",
                "marker_class",
                "success",
                "phase",
                "reason",
                "gesture_id",
                "hid_report_id",
            ):
                if key in payload and payload[key] not in (None, "", []):
                    parts.append(f"{key}={payload[key]}")
            logger.info("%s: %s", APP_LOG_PREFIX, " ".join(parts))
        except Exception:
            pass


def _source_edge_duplicate(duplicate: Any) -> Any:
    """Record a boolean only when the caller supplied a determined value.

    Production routing does not recompute the HID `button_edge` flag after
    `begin_gesture` mutates source sets, so it leaves this as unknown and
    correlates via `gesture_id` / `hid_report_id`.
    """

    if duplicate is None:
        return DUPLICATE_UNKNOWN
    if isinstance(duplicate, str) and duplicate.strip().lower() == DUPLICATE_UNKNOWN:
        return DUPLICATE_UNKNOWN
    if isinstance(duplicate, bool):
        return duplicate
    return DUPLICATE_UNKNOWN


def notify_source_edge(
    *,
    button_id: str,
    edge: str,
    source: str,
    duplicate: Any = None,
    usage: Optional[int] = None,
    origin: str = "",
    gesture_id: str = "",
    hid_report_id: str = "",
) -> None:
    try:
        if not _bound:
            return
        now = _clock()
        with _lock:
            if str(button_id) == "tv":
                global _last_tv_gesture_id, _last_tv_mono
                _last_tv_gesture_id = str(gesture_id or "")
                _last_tv_mono = now
        if str(button_id) != "tv":
            return
        _emit(
            {
                "kind": KIND_SOURCE_EDGE,
                "attribution": ATTR_NOT_APPLICABLE,
                "button_id": "tv",
                "edge": str(edge),
                "source": str(source),
                "duplicate": _source_edge_duplicate(duplicate),
                "usage": int(usage) if usage is not None else -1,
                "origin": str(origin or ""),
                "gesture_id": str(gesture_id or ""),
                "hid_report_id": str(hid_report_id or ""),
                "source_call": "app_button_routing.button_edge",
            }
        )
    except Exception:
        return


def notify_mapping_decision(
    *,
    button_id: str,
    trigger: str,
    action: str,
    gesture_id: str = "",
    attempt_id: str = "",
    suppressed: bool = False,
    suppress_reason: str = "",
) -> None:
    try:
        if not _bound:
            return
        if str(button_id) != "tv" and str(action) != "app_switcher":
            return
        attribution = (
            ATTR_ATTRIBUTED_MAPPING
            if str(action) == "app_switcher" and not suppressed
            else ATTR_NOT_APPLICABLE
        )
        _emit(
            {
                "kind": KIND_MAPPING_DECISION,
                "attribution": attribution,
                "button_id": str(button_id),
                "trigger": str(trigger),
                "action": str(action),
                "gesture_id": str(gesture_id or ""),
                "attempt_id": str(attempt_id or ""),
                "suppressed": bool(suppressed),
                "suppress_reason": str(suppress_reason or ""),
                "source_call": "app_button_routing.mapping_trigger",
            }
        )
    except Exception:
        return


def notify_injection(
    *,
    phase: str,
    action: str = "app_switcher",
    source_call: str = "win32_input.send_app_switcher",
    keys: str = "ctrl+alt+tab",
    modifiers_before: Optional[dict[str, str]] = None,
    modifiers_after: Optional[dict[str, str]] = None,
    success: Optional[bool] = None,
    error_type: str = "",
    last_error: Optional[int] = None,
    requested: Optional[int] = None,
    returned: Optional[int] = None,
    gesture_id: str = "",
    attempt_id: str = "",
    marker_class: str = MARKER_SENDINPUT_APP,
) -> None:
    try:
        if not _bound:
            return
        now = _clock()
        kind = KIND_INJECTION_ATTEMPT if phase == "attempt" else KIND_INJECTION_RESULT
        if phase == "attempt":
            with _lock:
                _inflight_injections.append(
                    {
                        "t": now,
                        "gesture_id": str(gesture_id or ""),
                        "attempt_id": str(attempt_id or ""),
                        "marker_class": str(marker_class),
                        "action": str(action),
                    }
                )
                _prune_inflight(now)
        payload: dict[str, Any] = {
            "kind": kind,
            "attribution": ATTR_ATTRIBUTED_MAPPING,
            "action": str(action),
            "source_call": str(source_call),
            "keys": str(keys),
            "marker_class": str(marker_class),
            "gesture_id": str(gesture_id or ""),
            "attempt_id": str(attempt_id or ""),
            "phase": str(phase),
        }
        if modifiers_before is not None:
            payload["modifiers_before"] = dict(modifiers_before)
        if modifiers_after is not None:
            payload["modifiers_after"] = dict(modifiers_after)
        if success is not None:
            payload["success"] = bool(success)
        if error_type:
            payload["error_type"] = str(error_type)
        if last_error is not None:
            payload["last_error"] = int(last_error)
        if requested is not None:
            payload["requested"] = int(requested)
        if returned is not None:
            payload["returned"] = int(returned)
        with _lock:
            payload.update(_related_context(now))
        _emit(payload)
    except Exception:
        return


def notify_ime_tail(*, phase: str, reason: str) -> None:
    try:
        if not _bound:
            return
        now = _clock()
        with _lock:
            global _last_ime_tail_mono, _last_ime_tail_phase, _last_ime_tail_reason
            _last_ime_tail_mono = now
            _last_ime_tail_phase = str(phase)
            _last_ime_tail_reason = str(reason)
        _emit(
            {
                "kind": KIND_IME_TAIL,
                "attribution": ATTR_NOT_APPLICABLE,
                "phase": str(phase),
                "reason": str(reason),
                "source_call": "app_voice_capture.ime_release_tail",
            }
        )
    except Exception:
        return


def observe_hook(
    *,
    vk: int,
    key_up: bool,
    flags: int = 0,
    extra_info: int = 0,
    injected: Optional[bool] = None,
    decision: str = "",
    reason: str = "",
    scan_code: Optional[int] = None,
    message: Optional[int] = None,
) -> None:
    try:
        if not _bound:
            return
        vk_code = int(vk)
        if vk_code not in WATCHED_VKS:
            return
        now = _clock()
        with _lock:
            if key_up:
                _down_vks.discard(vk_code)
            else:
                _down_vks.add(vk_code)
            down = set(_down_vks)
            chord = is_switcher_chord(vk_code, bool(key_up), down)
            if not chord:
                return
            marker_class = classify_marker(extra_info)
            inflight = _matching_inflight(now, marker_class)
            if inflight is not None and marker_class == MARKER_SENDINPUT_APP:
                attribution = ATTR_ATTRIBUTED_MAPPING
            elif marker_class == MARKER_SENDINPUT_APP:
                attribution = ATTR_OBSERVED_APP_SENDINPUT
            elif marker_class == MARKER_VOICE_PHYSICALIZER:
                attribution = ATTR_OBSERVED_VOICE_MARKER
            else:
                attribution = ATTR_OBSERVED_UNATTRIBUTED
            allowed = _allow_observed_chord(now)
            dropped = _rate_limited_dropped
            related = _related_context(now)
            keys = chord_label(down)
            gesture_id = str((inflight or {}).get("gesture_id") or "")
        if not allowed:
            if dropped == 1 or dropped % _OBSERVED_CHORD_MAX_PER_SECOND == 0:
                _emit(
                    {
                        "kind": KIND_RATE_LIMITED,
                        "attribution": ATTR_NOT_APPLICABLE,
                        "dropped": int(dropped),
                        "source_call": "voice_key_physicalizer.hook",
                    }
                )
            return
        payload: dict[str, Any] = {
            "kind": KIND_OBSERVED_CHORD,
            "attribution": attribution,
            "keys": keys,
            "vk": vk_code,
            "vk_name": _VK_NAMES.get(vk_code, ""),
            "edge": "up" if key_up else "down",
            "marker_class": marker_class,
            "injected": bool(injected) if injected is not None else bool(int(flags) & 0x10),
            "decision": str(decision or ""),
            "reason": str(reason or ""),
            "source_call": "voice_key_physicalizer.hook",
            "gesture_id": gesture_id,
            "flags": int(flags),
        }
        if scan_code is not None:
            payload["scan_code"] = int(scan_code)
        if message is not None:
            payload["message"] = int(message)
        payload.update(related)
        _emit(payload)
    except Exception:
        return
