# Copyright (C) 2026 MoteDeck contributors
# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""Supervise an existing Mousemaster executable. Do not reimplement the mouse engine.

The managed properties file and JSON live under the private config directory.
Nothing here writes ``%LOCALAPPDATA%\\RemoteMic`` or sends ``taskkill /IM``.
Mousemaster is not bundled: its repository states Qt/QtJambi component
licenses and does not state a license for the program itself.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional, Sequence

DEFAULT_INITIAL_VELOCITY = 400
DEFAULT_MAX_VELOCITY = 3000
DEFAULT_ACCELERATION = 1300
DEFAULT_AUTO_START_WITH_APP = True
MIN_VELOCITY = 1
MAX_VELOCITY_LIMIT = 20_000
MIN_ACCELERATION = 0
MAX_ACCELERATION = 100_000
MAX_UNEXPECTED_RESTARTS = 2
# The service polls about five times a second. UIAccess relaunch is synchronous
# inside Mousemaster, but the child can still be missing from one snapshot.
DEFAULT_HANDOFF_POLLS = 15
DEFAULT_STOP_POLLS = 20
_EXIT_CHORD = "+leftctrl +leftalt +leftshift +f12"
_DIRECTIONS = (
    ("up", "+uparrow", "-uparrow"),
    ("down", "+downarrow", "-downarrow"),
    ("left", "+leftarrow", "-leftarrow"),
    ("right", "+rightarrow", "-rightarrow"),
)
MAX_PROPERTIES_BYTES = 256 * 1024
EXECUTABLE_NAME = "mousemaster.exe"
UIACCESS_RESPAWN_FLAG = "--windows-ui-access-respawn=true"
# Documented in WindowsPlatform.acquireSingleInstanceMutex, without a Global\ prefix.
SINGLE_INSTANCE_MUTEX = "e133df8f8434f57e65f4276f6fc761ab356687b3"
SETTINGS_FILENAME = "mouse_control.json"
PROPERTIES_FILENAME = "mousemaster.properties"
DPAD_STASH_FILENAME = "dpad-primary-before-mouse.json"
# Legacy F13-F16 tokens, used only to detect and undo an old remap.
LEGACY_FN_DPAD_KEYS = (
    ("up", "f13"),
    ("down", "f14"),
    ("left", "f15"),
    ("right", "f16"),
)
ARROW_DPAD_ACTIONS = (
    ("up", "arrow_up"),
    ("down", "arrow_down"),
    ("left", "arrow_left"),
    ("right", "arrow_right"),
)
# Backward-compatible alias used by leftover-F13 detection/restore.
MOUSE_DPAD_KEYS = LEGACY_FN_DPAD_KEYS
_engine_active = False
_engine_ticket = None
_MOUSE_LOG = logging.getLogger(__name__)
MAX_HANDOFF_START_ATTEMPTS = 4
HANDOFF_RETRY_DELAYS = (0.25, 0.75, 1.5)
RECOVERABLE_MOUSE_STATES = frozenset({
    "input_owner_unavailable", "query_failed", "stop_failed", "external_running",
    "launch_failed", "permission_denied", "engine_exited", "desktop_wait",
})
DESKTOP_RECHECK_SECONDS = 1.0
EXIT_RETRY_DELAYS = (5.0, 15.0, 30.0)
STABLE_ENGINE_SECONDS = 30.0

def _lifecycle(event: str, **fields) -> None:
    try:
        _MOUSE_LOG.info("mouse_lifecycle %s", json.dumps(
            {"event": event, "app_pid": os.getpid(), **fields}, sort_keys=True))
    except Exception:
        pass  # Diagnostic sinks must not affect cleanup or activation.



def set_engine_active(active: bool, *, authority=None, owner=None, ticket=None) -> bool:
    from .mouse_input_owner import registry
    def change():
        global _engine_active, _engine_ticket
        _engine_active = bool(active)
        _engine_ticket = (ticket or registry.ticket()) if active else None
    return registry.mutate_if_authorized(change, authority=authority, owner=owner, ticket=ticket, require_active=bool(active))


def _deactivate_engine_locked() -> None:
    # Invoked only after registry authority/generation checks, under its lock.
    global _engine_active, _engine_ticket
    _engine_active = False
    _engine_ticket = None


def register_input_owner(owner, release_callback, activate_callback) -> None:
    from .mouse_input_owner import registry
    registry.register(owner, release_callback, activate_callback)


def release_registered_input_owner(owner, timeout: float = .2) -> bool:
    """The actual bridge may always clean up its own input, not another owner."""
    from .mouse_input_owner import registry
    return registry.request_owner_release(owner, timeout, before_release=_deactivate_engine_locked)


def unregister_input_owner(owner) -> bool:
    from .mouse_input_owner import registry
    return registry.unregister(owner)


def registered_input_owner_is(owner) -> bool:
    from .mouse_input_owner import registry
    return registry.owns(owner)


def release_input_owner(timeout: float = 0.2) -> bool:
    from .mouse_input_owner import registry
    return registry.request("release", timeout, before_release=_deactivate_engine_locked)


def is_engine_active() -> bool:
    from .mouse_input_owner import registry
    with registry.lock:
        if not _engine_active:
            return False
        if _engine_ticket is None:
            return not registry.available()
        return registry.ticket_is_active(_engine_ticket)


def mouse_auto_start_with_app_enabled(mouse_root: Path) -> bool:
    """True when mouse_control.json asks to start Mousemaster with ButtonPoint.

    This only reads the JSON under ``mouse_root``. It does not register a
    Windows logon Run key, a Startup-folder shortcut, or a boot scheduled
    task, and it does not write ``launch_bridge_on_app_start``.
    """

    path = Path(mouse_root) / SETTINGS_FILENAME
    if not path.is_file():
        return DEFAULT_AUTO_START_WITH_APP
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    value = payload.get("auto_start_with_app", DEFAULT_AUTO_START_WITH_APP)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


def should_start_runtime_on_application_start(
    *,
    start_requested: bool = False,
    launch_bridge_on_app_start: bool = False,
    mouse_root: Optional[Path] = None,
) -> bool:
    """Start the in-process remote runtime when the app or mouse option asks.

    The mouse-control "start with this program" option needs the runtime in
    the same process so pointer routing can see the engine. This helper does
    not persist ``launch_bridge_on_app_start`` and does not enable Windows
    boot autostart.
    """

    if start_requested or launch_bridge_on_app_start:
        return True
    if mouse_root is None:
        return False
    return mouse_auto_start_with_app_enabled(mouse_root)


# Virtual-key codes for the documented exit chord. Not logged.
EXIT_COMBO_VKS = (0xA2, 0xA4, 0xA0, 0x7B)  # left ctrl, left alt, left shift, F12

_DROP_PROPERTY = object()


class MouseControlError(Exception):
    """Base error for the mouse-control feature."""


class ConfigValidationError(MouseControlError):
    """A speed, path, or properties value cannot be saved."""


@dataclass(frozen=True)
class MouseSettings:
    executable_path: str = ""
    auto_start_with_app: bool = DEFAULT_AUTO_START_WITH_APP
    hide_console: bool = True
    initial_velocity: int = DEFAULT_INITIAL_VELOCITY
    max_velocity: int = DEFAULT_MAX_VELOCITY
    acceleration: int = DEFAULT_ACCELERATION

    def validated(self) -> "MouseSettings":
        initial = _require_int(self.initial_velocity, "初速度", MIN_VELOCITY, MAX_VELOCITY_LIMIT)
        maximum = _require_int(self.max_velocity, "最高速度", MIN_VELOCITY, MAX_VELOCITY_LIMIT)
        acceleration = _require_int(
            self.acceleration, "加速度", MIN_ACCELERATION, MAX_ACCELERATION
        )
        if initial > maximum:
            raise ConfigValidationError("初速度不能高于最高速度。")
        executable = self.executable_path
        if not isinstance(executable, str):
            raise ConfigValidationError("可执行文件路径无效。")
        if any(char in executable for char in ("\x00", "\n", "\r")):
            raise ConfigValidationError("可执行文件路径无效。")
        return MouseSettings(
            executable_path=executable.strip(),
            auto_start_with_app=_require_bool(self.auto_start_with_app, "随本程序启动"),
            hide_console=_require_bool(self.hide_console, "隐藏控制台"),
            initial_velocity=initial,
            max_velocity=maximum,
            acceleration=acceleration,
        )


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    image_name: str
    parent_pid: Optional[int] = None
    executable: str = ""


@dataclass
class StatusSnapshot:
    state: str = "stopped"
    message: str = "鼠标引擎未启动。"
    executable_path: str = ""
    auto_start_with_app: bool = DEFAULT_AUTO_START_WITH_APP
    hide_console: bool = True
    initial_velocity: int = DEFAULT_INITIAL_VELOCITY
    max_velocity: int = DEFAULT_MAX_VELOCITY
    acceleration: int = DEFAULT_ACCELERATION
    owned_pids: tuple[int, ...] = ()
    release_attempts: int = 0
    terminated_pids: tuple[int, ...] = ()
    retry_at: Optional[float] = None
    unexpected_exit: bool = False


@dataclass
class _Runtime:
    state: str = "stopped"
    message: str = "鼠标引擎未启动。"
    owned_pids: list[int] = field(default_factory=list)
    original_pid: Optional[int] = None
    pre_start_pids: set[int] = field(default_factory=set)
    handoff_done: bool = False
    handoff_polls: int = 0
    restarts_used: int = 0
    process_seen_at: dict[int, float] = field(default_factory=dict)
    retry_at: Optional[float] = None
    unexpected_exit: bool = False
    release_attempts: int = 0
    terminated_pids: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _require_bool(value: object, label: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ConfigValidationError(f"{label}必须是布尔值。")


def _require_int(value: object, label: str, low: int, high: int) -> int:
    if isinstance(value, bool):
        raise ConfigValidationError(f"{label}必须是整数。")
    if isinstance(value, str):
        text = value.strip()
        if not text or text[0] == "+" or not _is_integer_text(text):
            raise ConfigValidationError(f"{label}必须是整数。")
        value = int(text)
    if not isinstance(value, int):
        raise ConfigValidationError(f"{label}必须是整数。")
    if value < low or value > high:
        raise ConfigValidationError(f"{label}必须在 {low} 到 {high} 之间。")
    return value


def _is_integer_text(text: str) -> bool:
    if text.startswith("-"):
        text = text[1:]
    return bool(text) and text.isdigit()


def mouse_dpad_action(token: str) -> dict[str, object]:
    """Legacy helper kept for imports. Prefer arrow_dpad_action."""

    return {"kind": "key_combo", "keys": [token]}


def arrow_dpad_action(kind: str) -> dict[str, object]:
    return {"kind": kind, "keys": []}


def _is_mouse_dpad_action(raw: object, token: str) -> bool:
    if not isinstance(raw, dict):
        return False
    keys = raw.get("keys")
    if raw.get("kind") != "key_combo" or not isinstance(keys, list):
        return False
    return [str(item).strip().lower() for item in keys] == [token]


def _is_arrow_dpad_action(raw: object, kind: str) -> bool:
    if not isinstance(raw, dict):
        return False
    keys = raw.get("keys")
    if raw.get("kind") != kind:
        return False
    return keys in ([], None) or (isinstance(keys, list) and not keys)


def apply_mouse_dpad_bindings(bindings: dict) -> dict:
    """Keep ordinary arrow_* actions. Never write F13-F16."""

    updated = copy.deepcopy(bindings)
    primary = updated.get("bindings")
    if not isinstance(primary, dict):
        primary = {}
        updated["bindings"] = primary
    for button, kind in ARROW_DPAD_ACTIONS:
        primary[button] = arrow_dpad_action(kind)
    return updated


def _assert_private_bindings_dir(path: Path) -> None:
    parts = {part.casefold() for part in Path(path).parts}
    folded = str(path).casefold().replace("/", "\\")
    if (
        "remotemic" in parts
        or "motedeck" in parts
        or "\\remotemic\\" in folded
        or folded.endswith("\\remotemic")
        or "\\motedeck\\" in folded
        or folded.endswith("\\motedeck")
    ):
        raise ConfigValidationError("十字键绑定只能写在私有配置目录。")


def _bindings_config_root(mouse_root: Path) -> Optional[Path]:
    """Return the RC003 config directory next to ``mouse-control``, or None.

    Tests that point the supervisor at a throwaway folder are left alone.
    """

    root = Path(mouse_root)
    if root.name != "mouse-control":
        return None
    parent = root.parent
    if not (parent / "config.json").is_file() and not (parent / "key_bindings.json").is_file():
        return None
    _assert_private_bindings_dir(parent)
    return parent


def enable_mouse_dpad_bindings(mouse_root: Path) -> bool:
    """Leave ordinary arrow D-pad actions in place. Never write F13-F16.

    If a leftover F13-F16 remap is still present, restore the stashed arrows
    when present, otherwise write the default arrow actions. Voice stays.
    """

    config_root = _bindings_config_root(mouse_root)
    if config_root is None:
        return False
    from . import config

    path = config.key_bindings_path(config_root)
    bindings = config.load_key_bindings(path)
    primary = bindings.get("bindings")
    if not isinstance(primary, dict):
        primary = {}
        bindings["bindings"] = primary
    if not any(
        _is_mouse_dpad_action(primary.get(button), token)
        for button, token in LEGACY_FN_DPAD_KEYS
    ):
        return False
    stash_path = Path(mouse_root) / DPAD_STASH_FILENAME
    if stash_path.is_file():
        return restore_mouse_dpad_bindings(mouse_root)
    changed = False
    tokens = dict(LEGACY_FN_DPAD_KEYS)
    for button, kind in ARROW_DPAD_ACTIONS:
        if not _is_mouse_dpad_action(primary.get(button), tokens[button]):
            continue
        primary[button] = arrow_dpad_action(kind)
        changed = True
    if changed:
        config.save_key_bindings(path, bindings)
    return changed


def restore_mouse_dpad_bindings(mouse_root: Path) -> bool:
    """Put back the D-pad actions saved before mouse control started."""

    stash_path = Path(mouse_root) / DPAD_STASH_FILENAME
    config_root = _bindings_config_root(mouse_root)
    if config_root is None or not stash_path.is_file():
        return False
    from . import config

    stored = json.loads(stash_path.read_text(encoding="utf-8"))
    if not isinstance(stored, dict):
        return False
    path = config.key_bindings_path(config_root)
    bindings = config.load_key_bindings(path)
    primary = bindings.get("bindings")
    if not isinstance(primary, dict):
        return False
    changed = False
    for button, token in MOUSE_DPAD_KEYS:
        if button not in stored:
            continue
        if not _is_mouse_dpad_action(primary.get(button), token):
            continue
        value = stored[button]
        if value is None:
            primary.pop(button, None)
        else:
            primary[button] = value
        changed = True
    if changed:
        config.save_key_bindings(path, bindings)
    stash_path.unlink(missing_ok=True)
    return changed


def mouse_control_dir(base: Optional[str] = None) -> Path:
    """Private directory. This never returns the official RemoteMic path."""

    from . import private_profile

    if private_profile.is_active():
        from . import config

        return config.config_root() / "mouse-control"
    root = base or os.environ.get("LOCALAPPDATA") or str(Path.home())
    return private_profile.config_root_for_base(root) / "mouse-control"


def discover_executables(environ: Optional[dict[str, str]] = None) -> list[str]:
    """Return existing mousemaster.exe paths in a few well-known folders."""

    env = os.environ if environ is None else environ
    candidates: list[Path] = []
    local = env.get("LOCALAPPDATA", "").strip()
    program_files = env.get("ProgramFiles", "").strip()
    home = env.get("USERPROFILE", "").strip() or str(Path.home())
    if local:
        root = Path(local)
        candidates.extend(
            (
                root / "mousemaster" / EXECUTABLE_NAME,
                root / "Programs" / "mousemaster" / EXECUTABLE_NAME,
            )
        )
    if program_files:
        candidates.append(Path(program_files) / "mousemaster" / EXECUTABLE_NAME)
    candidates.append(Path(home) / "mousemaster" / EXECUTABLE_NAME)
    found: list[str] = []
    for candidate in candidates:
        if candidate.is_file() and candidate.name.casefold() == EXECUTABLE_NAME:
            found.append(str(candidate))
    return found


def build_command(executable: Path, properties_path: Path) -> list[str]:
    return [
        str(executable),
        f"--configuration-file={properties_path}",
        "--ignore-injected-events=false",
        "--pause-on-error=false",
        "--multiple-instances-allowed=false",
    ]


def exit_combo_actions() -> list[tuple[str, int]]:
    down = [("down", vk) for vk in EXIT_COMBO_VKS]
    up = [("up", vk) for vk in reversed(EXIT_COMBO_VKS)]
    return down + up


def _speed_and_privacy(settings: MouseSettings) -> dict[str, str]:
    return {
        "logging.level": "INFO",
        "logging.key-redaction": "anonymize",
        "log-last-key-events-on-exit": "false",
        "hide-console": "true" if settings.hide_console else "false",
        "idle-mode.mouse.initial-velocity": str(settings.initial_velocity),
        "idle-mode.mouse.max-velocity": str(settings.max_velocity),
        "idle-mode.mouse.acceleration": str(settings.acceleration),
        "idle-mode.indicator.enabled": "false",
    }


def _base_properties(settings: MouseSettings) -> dict[str, str]:
    """Keys every generated file must contain.

    Pointer motion is performed by the private app with the official speed
    profile, not by hooking keyboard arrow keys (or F13-F16) in Mousemaster.
    The generated file therefore has no start-move or stop-move key bindings.
    """

    lines = _speed_and_privacy(settings)
    lines["idle-mode.exit"] = _EXIT_CHORD
    return lines


def _forced_value(key: str, settings: MouseSettings) -> object:
    """Return a forced value, ``_DROP_PROPERTY``, or None to keep the user's value."""

    if key == "logging.redact-keys":
        # Deprecated alias. Keeping it beside logging.key-redaction makes
        # Mousemaster reject the file, and ``false`` turns redaction off.
        return _DROP_PROPERTY
    if key == "idle-mode.to.normal-mode":
        return _DROP_PROPERTY
    if key == "normal-mode.exit":
        return _DROP_PROPERTY
    if key.startswith("normal-mode.mouse."):
        return _DROP_PROPERTY
    # Keyboard-driven pointer bindings are rejected in every mode, including
    # reachable custom-mode start-move/stop-move and mode-switch bindings.
    if ".start-move." in key or ".stop-move." in key:
        return _DROP_PROPERTY
    if key.endswith(".to.custom-mode"):
        return _DROP_PROPERTY
    managed = _speed_and_privacy(settings)
    if key in managed:
        return managed[key]
    if key.endswith(".exit"):
        return _EXIT_CHORD
    return None


def render_properties(settings: MouseSettings) -> str:
    settings = settings.validated()
    lines = [
        "# 由 ButtonPoint 生成的 Mousemaster 私有配置。",
        "# 不记录按键内容。",
    ]
    order = (
        "logging.level",
        "logging.key-redaction",
        "log-last-key-events-on-exit",
        "hide-console",
        "idle-mode.mouse.initial-velocity",
        "idle-mode.mouse.max-velocity",
        "idle-mode.mouse.acceleration",
        "idle-mode.indicator.enabled",
        "idle-mode.exit",
    )
    managed = _base_properties(settings)
    lines.extend(f"{key}={managed[key]}" for key in order)
    lines.append("")
    return "\n".join(lines)


def _property_nodes(text: str) -> list[tuple]:
    """Parse like Mousemaster: comments ignored, trailing backslash continues."""

    nodes: list[tuple] = []
    pending = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if pending:
            piece = stripped
        else:
            if not stripped:
                nodes.append(("blank",))
                continue
            if stripped.startswith("#") or stripped.startswith("!"):
                nodes.append(("comment", stripped))
                continue
            piece = stripped
        if piece.endswith("\\") and not piece.endswith("\\\\"):
            pending += piece[:-1]
            continue
        full = (pending + piece).replace("\\\\", "\\")
        pending = ""
        key, separator, value = full.partition("=")
        key = key.strip()
        value = value.strip()
        if not separator or not key or not value:
            raise ConfigValidationError("配置里有无法识别的行。")
        nodes.append(("prop", key, value))
    if pending:
        raise ConfigValidationError("配置在续行处结束，无法读取。")
    return nodes


def update_properties_text(text: str, settings: MouseSettings) -> str:
    """Keep imported lines, force privacy, speeds, arrow keys, and the exit chord.

    Keys are matched after trimming. A spaced ``logging.key-redaction = none``
    would otherwise survive and, together with the canonical line, make
    Mousemaster refuse the file because the key is defined twice. The last
    copy of any other key is kept so the file has no duplicates.
    """

    settings = settings.validated()
    if not text.strip():
        return render_properties(settings)
    nodes = _property_nodes(text)
    last_index: dict[str, int] = {}
    for index, node in enumerate(nodes):
        if node[0] == "prop":
            last_index[node[1]] = index
    output: list[str] = []
    seen: set[str] = set()
    for index, node in enumerate(nodes):
        if node[0] == "blank":
            output.append("")
            continue
        if node[0] == "comment":
            output.append(node[1])
            continue
        key = node[1]
        if last_index.get(key) != index:
            continue
        forced = _forced_value(key, settings)
        if forced is _DROP_PROPERTY:
            continue
        if forced is None:
            output.append(f"{key}={node[2]}")
        else:
            output.append(f"{key}={forced}")
        seen.add(key)
    for key, value in _base_properties(settings).items():
        if key not in seen:
            output.append(f"{key}={value}")
    rendered = "\n".join(output).rstrip() + "\n"
    _reject_keystroke_logging(rendered)
    return rendered


def _reject_keystroke_logging(text: str) -> None:
    for node in _property_nodes(text):
        if node[0] != "prop":
            continue
        key, value = node[1], node[2]
        if key == "logging.key-redaction" and value != "anonymize":
            raise ConfigValidationError("鼠标配置必须匿名化按键日志。")
        if key == "logging.redact-keys":
            raise ConfigValidationError("鼠标配置不能使用旧的按键日志开关。")
        if key == "log-last-key-events-on-exit" and value == "true":
            raise ConfigValidationError("鼠标配置不能在退出时记录按键序列。")
        if key == "logging.level" and value.upper() in {"TRACE", "DEBUG"}:
            raise ConfigValidationError("鼠标配置不能使用会记录按键细节的日志级别。")


def atomic_write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = path.read_bytes() if path.exists() else None
    if previous is not None:
        _atomic_bytes(Path(str(path) + ".bak"), previous)
    temporary = Path(str(path) + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        if previous is not None and (not path.exists() or path.read_bytes() != previous):
            _atomic_bytes(path, previous)
        raise


def restore_backup(path: Path) -> None:
    path = Path(path)
    backup = Path(str(path) + ".bak")
    if not backup.is_file():
        raise ConfigValidationError("没有可恢复的备份。")
    _atomic_bytes(path, backup.read_bytes())


def _atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(str(path) + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


class Supervisor:
    """Own at most the process tree this UI started. Never kill other instances."""

    def __init__(
        self,
        root: Path,
        port: object,
        *,
        handoff_polls: int = DEFAULT_HANDOFF_POLLS,
        stop_polls: int = DEFAULT_STOP_POLLS,
        pause: Optional[Callable[[], None]] = None,
        discover_on_start: bool = False,
    ) -> None:
        self.root = Path(root)
        self.port = port
        self._handoff_limit = handoff_polls
        self._stop_polls = stop_polls
        self._pause = pause or (lambda: None)
        self._discover_on_start = discover_on_start
        self._lock = threading.RLock()
        self._settings = MouseSettings()
        self._runtime = _Runtime()
        self._snapshot = StatusSnapshot()
        self.load()

    def snapshot(self) -> StatusSnapshot:
        with self._lock:
            return self._snapshot

    def load(self) -> MouseSettings:
        path = self.root / SETTINGS_FILENAME
        if not path.is_file():
            with self._lock:
                self._settings = MouseSettings()
                self._publish_locked()
            return self._settings
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ConfigValidationError("鼠标配置格式不正确。")
            raw_path = payload.get("executable_path", "")
            if not isinstance(raw_path, str):
                raise ConfigValidationError("可执行文件路径无效。")
            settings = MouseSettings(
                executable_path=raw_path,
                auto_start_with_app=payload.get("auto_start_with_app", DEFAULT_AUTO_START_WITH_APP),
                hide_console=payload.get("hide_console", True),
                initial_velocity=payload.get("initial_velocity", DEFAULT_INITIAL_VELOCITY),
                max_velocity=payload.get("max_velocity", DEFAULT_MAX_VELOCITY),
                acceleration=payload.get("acceleration", DEFAULT_ACCELERATION),
            ).validated()
        except (OSError, UnicodeError, json.JSONDecodeError, ConfigValidationError, TypeError) as exc:
            with self._lock:
                self._runtime.state = "invalid_config"
                self._runtime.message = (
                    str(exc)
                    if isinstance(exc, ConfigValidationError)
                    else "鼠标配置无法读取，未启动引擎。"
                )
                # A bad file must not inherit the factory auto-start default.
                self._settings = MouseSettings(
                    executable_path=self._settings.executable_path,
                    auto_start_with_app=False,
                    hide_console=self._settings.hide_console,
                    initial_velocity=self._settings.initial_velocity,
                    max_velocity=self._settings.max_velocity,
                    acceleration=self._settings.acceleration,
                )
                self._publish_locked()
            # A bad file must not prevent the settings window from opening.
            return self._settings
        with self._lock:
            self._settings = settings
            if self._runtime.state == "invalid_config":
                self._runtime.state = "stopped"
                self._runtime.message = "鼠标配置已更正，引擎仍未启动。"
            self._publish_locked()
        return settings

    def save_settings(self, settings: MouseSettings) -> None:
        validated = settings.validated()
        properties = self.root / PROPERTIES_FILENAME
        if properties.is_file():
            rendered = update_properties_text(
                properties.read_text(encoding="utf-8"), validated
            )
        else:
            rendered = render_properties(validated)
        self._commit_settings(validated, rendered)

    def _commit_settings(self, settings: MouseSettings, properties_text: str) -> None:
        """Write properties and JSON once each, so one action keeps one backup."""

        self.root.mkdir(parents=True, exist_ok=True)
        properties = self.root / PROPERTIES_FILENAME
        previous_properties = properties.read_bytes() if properties.exists() else None
        atomic_write_text(properties, properties_text)
        payload = {
            "schema": 1,
            "executable_path": settings.executable_path,
            "auto_start_with_app": settings.auto_start_with_app,
            "hide_console": settings.hide_console,
            "initial_velocity": settings.initial_velocity,
            "max_velocity": settings.max_velocity,
            "acceleration": settings.acceleration,
        }
        try:
            atomic_write_text(
                self.root / SETTINGS_FILENAME,
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            )
        except Exception:
            if previous_properties is None:
                properties.unlink(missing_ok=True)
            else:
                _atomic_bytes(properties, previous_properties)
            raise
        with self._lock:
            self._settings = settings
            if self._runtime.state == "invalid_config":
                self._runtime.state = "stopped"
                self._runtime.message = "鼠标配置已更正，引擎仍未启动。"
            self._publish_locked()

    def restore_speed_defaults(self) -> None:
        with self._lock:
            current = self._settings
        replacement = MouseSettings(
            executable_path=current.executable_path,
            auto_start_with_app=current.auto_start_with_app,
            hide_console=current.hide_console,
        ).validated()
        self._commit_settings(replacement, render_properties(replacement))

    def restore_last_backup(self) -> None:
        properties = self.root / PROPERTIES_FILENAME
        settings_path = self.root / SETTINGS_FILENAME
        properties_backup = Path(str(properties) + ".bak")
        settings_backup = Path(str(settings_path) + ".bak")
        if not properties_backup.is_file() and not settings_backup.is_file():
            raise ConfigValidationError("没有可恢复的备份。")
        if settings_backup.is_file():
            restore_backup(settings_path)
        self.load()
        if properties_backup.is_file():
            restore_backup(properties)
            text = properties.read_text(encoding="utf-8")
            with self._lock:
                settings = self._settings
            sanitized = update_properties_text(text, settings)
            if sanitized != text:
                atomic_write_text(properties, sanitized)

    def import_properties(self, source: Path) -> None:
        source = Path(source)
        destination = (self.root / PROPERTIES_FILENAME).resolve()
        try:
            source_resolved = source.resolve()
        except OSError as exc:
            raise ConfigValidationError("无法读取所选配置。") from exc
        if source_resolved == destination:
            raise ConfigValidationError(
                "请另外选择一份配置。不能把正在使用的私有文件再导入一次。"
            )
        try:
            data = source.read_bytes()
        except OSError as exc:
            raise ConfigValidationError("无法读取所选配置。") from exc
        if len(data) > MAX_PROPERTIES_BYTES or b"\0" in data:
            raise ConfigValidationError("这份配置无法导入。")
        try:
            text = data.decode("utf-8")
        except UnicodeError as exc:
            raise ConfigValidationError("配置编码无法读取。") from exc
        if source.read_bytes() != data:
            raise ConfigValidationError("原文件在读取时发生了变化，已中止，没有写入私有配置。")
        with self._lock:
            settings = self._settings
        rewritten = update_properties_text(text, settings)
        atomic_write_text(destination, rewritten)

    def _enable_mouse_directions(self) -> None:
        from .mouse_input_owner import registry
        ticket = getattr(self, "_input_ticket", None)
        def enable():
            try:
                enable_mouse_dpad_bindings(self.root)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                raise ConfigValidationError("无法更新十字键绑定。") from exc
            set_engine_active(True, ticket=ticket)
        if not registry.mutate_if_authorized(enable, ticket=ticket, require_active=True):
            raise ConfigValidationError("输入由另一控制者持有，不能改变其状态。")

    def _restore_mouse_directions(self) -> bool:
        from .mouse_input_owner import registry
        ticket = getattr(self, "_input_ticket", None)
        if ticket is None and getattr(self.port, "requires_input_owner", False):
            return True
        if ticket is not None and registry.release_was_retired(ticket):
            # A retired successfully. Never mutate B's routing or bindings.
            self._input_was_activated = False
            return True
        if ticket is not None and not registry.ticket_is_current(ticket):
            return False
        complete = True
        if getattr(self, "_input_was_activated", False):
            complete = registry.request_for_ticket("release", ticket, before_release=_deactivate_engine_locked)
            if complete:
                self._input_was_activated = False
        elif not set_engine_active(False, ticket=ticket):
            return False
        def restore():
            try:
                restore_mouse_dpad_bindings(self.root)
            except (OSError, ValueError, json.JSONDecodeError, ConfigValidationError):
                pass
        # ACK waiting may have allowed A to retire and B to register. Bindings
        # are a state mutation too, and must be guarded by the same ticket.
        registry.mutate_if_authorized(restore, ticket=ticket)
        return complete

    def _activate_owned_input(self, *, existing_ticket=None, existing_job=False) -> bool:
        if not getattr(self.port, "requires_input_owner", False):
            return True
        from .mouse_input_owner import registry
        if not registry.available():
            return False
        # Includes activation pending/unknown: stop must release even when
        # activation times out or fails after partially resuming the pointer.
        ticket = existing_ticket if existing_job else registry.ticket()
        if ticket is None or not registry.ticket_is_current(ticket):
            return False
        if not existing_job:
            self._input_ticket = ticket
        self._input_was_activated = True
        return registry.request_for_ticket("activate", ticket, .2)

    def _input_owner_failure(self) -> str:
        ticket = getattr(self, "_input_ticket", None)
        if ticket is not None:
            set_engine_active(False, ticket=ticket)
        with self._lock:
            return self._fail_locked("input_owner_unavailable", "应用内输入桥尚未就绪；启动意图保留。旧版独立桥需通过应用既有迁移流程升级，未操作现有外部进程。")

    def start(self, *, automatic: bool = False) -> str:
        with self._lock:
            self._runtime.unexpected_exit = False
        if getattr(self.port, "requires_input_owner", False):
            from .mouse_input_owner import registry
            previous = getattr(self, "_input_ticket", None)
            if previous is not None and not registry.ticket_is_current(previous):
                # Do not silently rebind an A-owned Job to B's input receipt.
                if self.stop() != "stopped":
                    return self.snapshot().state
        # A pending managed stop is not a running engine that can be resumed.
        # Confirm cleanup of our own Job before any replacement/activation.
        with self._lock:
            pending_stop = self._runtime.state in {"stopping", "stop_failed"}
        if pending_stop and self.stop() != "stopped":
            return self.snapshot().state
        with self._lock:
            existing_ticket = getattr(self, "_input_ticket", None)
            if not automatic:
                self._runtime.restarts_used = 0
            if self._owned_alive_locked():
                self._runtime.state = "running"
                self._runtime.message = "鼠标引擎已在运行。"
                self._publish_locked()
                already_running = True
            else:
                already_running = False
        if already_running:
            if not self._activate_owned_input(existing_ticket=existing_ticket, existing_job=True):
                return self._input_owner_failure()
            try:
                self._enable_mouse_directions()
            except ConfigValidationError as exc:
                complete = self._restore_mouse_directions()
                with self._lock:
                    return self._fail_locked("invalid_config" if complete else "stop_failed", str(exc))
            return "running"
        with self._lock:
            try:
                _assert_private_bindings_dir(self.root)
            except ConfigValidationError as exc:
                return self._fail_locked("invalid_config", str(exc))
            try:
                settings = self._settings.validated()
            except ConfigValidationError as exc:
                return self._fail_locked("invalid_config", str(exc))
            executable = self._executable_locked(settings)
            if executable is None:
                return self._runtime.state
            blocked = self._other_instance_locked()
            if blocked == "permission_denied":
                return self._fail_locked(
                    "permission_denied",
                    "无法确认是否已有 Mousemaster 在运行，已拒绝启动。",
                )
            if blocked:
                return blocked
            cursor_available = getattr(self.port, "cursor_available", None)
            if cursor_available is not None and not cursor_available():
                self._runtime.state = "desktop_wait"
                self._runtime.message = "等待 Windows 桌面就绪后启动鼠标引擎。"
                self._publish_locked()
                return self._runtime.state
            properties_path = self.root / PROPERTIES_FILENAME
            command = build_command(executable, properties_path.resolve())
            try:
                if properties_path.is_file():
                    rendered = update_properties_text(
                        properties_path.read_text(encoding="utf-8"), settings
                    )
                else:
                    rendered = render_properties(settings)
                atomic_write_text(properties_path, rendered)
            except (OSError, UnicodeError, ConfigValidationError) as exc:
                message = str(exc) if isinstance(exc, ConfigValidationError) else "无法写入鼠标配置。"
                return self._fail_locked("invalid_config", message)
            try:
                pre_start = {
                    item.pid
                    for item in self.port.snapshot()
                    if item.image_name.casefold() == EXECUTABLE_NAME
                }
            except OSError:
                return self._fail_locked(
                    "permission_denied",
                    "无法查看现有鼠标进程，已拒绝启动。",
                )
        if not self._activate_owned_input():
            return self._input_owner_failure()
        try:
            self._enable_mouse_directions()
        except ConfigValidationError as exc:
            complete = self._restore_mouse_directions()
            with self._lock:
                if not complete:
                    return self._fail_locked("stop_failed", "启动配置失败且输入撤回尚未确认；保留所有权。")
                return self._fail_locked("invalid_config", str(exc))
        try:
            pid = self.port.spawn(
                command, str(self.root), hide_console=settings.hide_console
            )
        except PermissionError:
            complete = self._restore_mouse_directions()
            with self._lock:
                if not complete:
                    return self._fail_locked("stop_failed", "系统拒绝启动，且输入撤回尚未确认；保留所有权。")
                return self._fail_locked(
                    "permission_denied",
                    "系统拒绝启动 Mousemaster。本程序不会申请额外权限。",
                )
        except OSError:
            complete = self._restore_mouse_directions()
            with self._lock:
                if not complete:
                    return self._fail_locked("stop_failed", "启动失败且输入撤回尚未确认；保留所有权。")
                return self._fail_locked("launch_failed", "Mousemaster 未能启动。")
        with self._lock:
            self._runtime.pre_start_pids = pre_start
            self._runtime.original_pid = int(pid)
            self._runtime.owned_pids = [int(pid)]
            self._runtime.process_seen_at = {int(pid): time.monotonic()}
            self._runtime.handoff_done = False
            self._runtime.handoff_polls = 0
            self._runtime.state = "starting"
            self._runtime.message = "正在启动鼠标引擎。"
            self._note_locked("start")
            self._publish_locked()
            state = self._runtime.state
        if getattr(self.port, "requires_input_owner", False):
            from .mouse_input_owner import registry
            if not registry.ticket_is_active(getattr(self, "_input_ticket", None)):
                # Creation was outside the registry lock. Owner retirement
                # during native creation is resolved against the same ticket.
                result = self.stop()
                return self._input_owner_failure() if result == "stopped" else result
        return state

    def poll(self) -> str:
        try:
            return self._poll_impl()
        except OSError:
            with self._lock:
                return self._fail_locked("query_failed", "无法确认自有鼠标进程状态；保留所有权以便停止或重试。")

    def _poll_impl(self) -> str:
        with self._lock:
            if getattr(self.port, "requires_input_owner", False) and self._runtime.state in {"starting", "running", "uiaccess_handoff"}:
                from .mouse_input_owner import registry
                if not registry.ticket_is_active(getattr(self, "_input_ticket", None)):
                    return self._fail_locked("query_failed", "输入桥控制链路已失联；已停用指针路由，保留进程与输入所有权。")
            if self._runtime.state not in {"starting", "running", "uiaccess_handoff"}:
                return self._runtime.state
            original = self._runtime.original_pid
            if original is None:
                return self._runtime.state
            if not self._runtime.handoff_done and self._observe_exit_locked(original, "launcher") is None:
                self._runtime.state = "running"
                self._runtime.message = "鼠标引擎正在运行。"
                self._publish_locked()
                return self._runtime.state
            successor = None if self._runtime.handoff_done else self._successor_locked()
            if successor is not None:
                self._adopt(successor)
                self._runtime.owned_pids = [successor]
                self._runtime.process_seen_at[successor] = time.monotonic()
                self._runtime.handoff_done = True
                self._runtime.state = "running"
                self._runtime.message = "鼠标引擎已完成界面权限切换并继续运行。"
                self._note_locked("uiaccess-adopt")
                self._publish_locked()
                return self._runtime.state
            if self._runtime.handoff_done and self._observe_exit_locked(
                self._runtime.owned_pids[0], "uiaccess_successor"
            ) is None:
                self._runtime.state = "running"
                self._runtime.message = "鼠标引擎正在运行。"
                self._publish_locked()
                return self._runtime.state
            if (
                not self._runtime.handoff_done
                and self._runtime.handoff_polls < self._handoff_limit
            ):
                self._runtime.handoff_polls += 1
                self._runtime.state = "uiaccess_handoff"
                self._runtime.message = "正在等待 Mousemaster 完成界面权限切换。"
                self._publish_locked()
                return self._runtime.state
        return self._on_unexpected_exit()

    def stop(self, *, panic: bool = False) -> str:
        managed_stop = getattr(self.port, "stop_owned", None)
        if managed_stop is not None:
            with self._lock:
                self._runtime.state = "stopping"
                self._publish_locked()
            if not self._restore_mouse_directions():
                with self._lock:
                    return self._fail_locked("stop_failed", "输入释放尚未确认；保留鼠标进程所有权以便重试。")
            try:
                managed_stop()
            except OSError:
                with self._lock:
                    return self._fail_locked("stop_failed", "无法确认自有鼠标进程已结束；保留所有权以便重试。")
            with self._lock:
                self._runtime.owned_pids = []
                self._runtime.original_pid = None
                self._runtime.handoff_done = False
                self._runtime.state = "stopped"
                self._runtime.message = "自有鼠标进程已停止。"
                self._publish_locked()
            self._restore_mouse_directions()
            with self._lock:
                # This Job is confirmed gone. Do not repeatedly stop a retired
                # receipt while re-probing a transient foreign mutex conflict.
                self._input_ticket = None
                self._publish_locked()
            return "stopped"
        with self._lock:
            pids = self._live_owned_locked()
            successor = self._successor_locked()
            if successor is not None and successor not in pids:
                pids.append(successor)
            if not pids:
                self._runtime.owned_pids = []
                self._runtime.original_pid = None
                self._runtime.state = "stopped"
                self._runtime.message = "鼠标引擎已停止。"
                self._publish_locked()
                stopped_cleanly = True
            else:
                stopped_cleanly = False
        if stopped_cleanly:
            self._restore_mouse_directions()
            return "stopped"
        with self._lock:
            self._runtime.state = "stopping"
            self._runtime.message = "正在停止鼠标引擎。"
            self._publish_locked()
        released = False
        try:
            self.port.send_exit_combo()
            released = True
        except OSError:
            released = False
        with self._lock:
            if released:
                self._runtime.release_attempts += 1
        for _ in range(self._stop_polls):
            with self._lock:
                extra = self._successor_locked()
            if extra is not None and extra not in pids:
                self._adopt(extra)
                pids.append(extra)
            if pids and all(self._pid_exit(pid) is not None for pid in pids):
                break
            self._pause()
        failed: list[int] = []
        for pid in pids:
            if self._pid_exit(pid) is None:
                try:
                    self.port.terminate(pid)
                except OSError:
                    failed.append(pid)
                else:
                    with self._lock:
                        self._runtime.terminated_pids.append(pid)
        with self._lock:
            for pid in failed:
                self._note_locked("terminate-failed")
            self._runtime.owned_pids = []
            self._runtime.original_pid = None
            self._runtime.handoff_done = False
            self._runtime.state = "stopped"
            if failed:
                self._runtime.message = "已尝试停止，但有本界面启动的进程无法结束。没有结束其它 Mousemaster。"
            elif not released:
                self._runtime.message = "已结束本界面启动的进程。退出组合键未能送达，方向可能要等引擎自己松开。"
            elif panic:
                self._runtime.message = "已紧急停止，并先要求引擎松开方向。"
            else:
                self._runtime.message = "已停止鼠标引擎，并先要求引擎松开方向。"
            self._note_locked("panic" if panic else "stop")
            self._publish_locked()
            restore = not failed
            state = self._runtime.state
        if restore:
            self._restore_mouse_directions()
        return state

    def note_session(self, event: str) -> str:
        if event in {"lock", "unlock", "disconnect"}:
            with self._lock:
                self._note_locked(f"session:{event}")
                self._publish_locked()
                return self._runtime.state
        if event in {"suspend", "shutdown"}:
            with self._lock:
                self._note_locked(f"session:{event}")
            return self.stop()
        with self._lock:
            return self._fail_locked("invalid_config", "无法识别的会话事件。")

    def notes(self) -> list[str]:
        with self._lock:
            return list(self._runtime.notes)

    def report(self, message: str, *, state: str | None = None, force: bool = False) -> None:
        with self._lock:
            active = self._runtime.state in {
                "starting",
                "running",
                "uiaccess_handoff",
                "stopping",
            }
            if state is not None and (force or not active):
                self._runtime.state = state
            self._runtime.message = message
            self._publish_locked()

    def set_exit_retry_at(self, retry_at: Optional[float]) -> None:
        with self._lock:
            self._runtime.retry_at = retry_at
            self._publish_locked()

    def _on_unexpected_exit(self) -> str:
        with self._lock:
            self._runtime.unexpected_exit = True
        managed_stop = getattr(self.port, "stop_owned", None)
        if managed_stop is not None:
            try:
                count = getattr(self.port, "owned_active_count", None)
                if count is not None and count():
                    with self._lock:
                        return self._fail_locked("query_failed", "自有进程树仍有活动成员，无法确认后继状态；停止自动重启。")
                if not self._restore_mouse_directions():
                    with self._lock:
                        return self._fail_locked("stop_failed", "输入释放尚未确认，停止自动重启。")
                managed_stop()
            except OSError:
                with self._lock:
                    return self._fail_locked("stop_failed", "无法确认旧鼠标进程树已结束，已停止自动重启。")
        with self._lock:
            self._runtime.owned_pids = []
            self._runtime.original_pid = None
            self._runtime.handoff_done = False
            if getattr(self.port, "requires_input_owner", False):
                return self._fail_locked("engine_exited", "鼠标引擎意外退出。")
            blocked = self._other_instance_locked()
            if blocked == "permission_denied":
                self._restore_mouse_directions()
                return self._fail_locked(
                    "launch_failed",
                    "无法确认鼠标引擎状态，已停止自动重试。",
                )
            if blocked:
                self._restore_mouse_directions()
                return blocked
            if self._runtime.restarts_used >= MAX_UNEXPECTED_RESTARTS:
                self._restore_mouse_directions()
                return self._fail_locked(
                    "retry_exhausted",
                    "鼠标引擎退出后已达到重试上限，不再自动启动。",
                )
            self._runtime.restarts_used += 1
            self._note_locked("retry")
        return self.start(automatic=True)

    def _other_instance_locked(self) -> Optional[str]:
        try:
            snapshot = list(self.port.snapshot())
        except OSError:
            return "permission_denied"
        owned = set(self._runtime.owned_pids)
        others = [
            item
            for item in snapshot
            if item.image_name.casefold() == EXECUTABLE_NAME and item.pid not in owned
        ]
        if others:
            self._runtime.state = "external_running"
            self._runtime.message = (
                "已有不是本界面启动的 Mousemaster。不会再启动一个，也不会结束它。"
            )
            self._publish_locked()
            return self._runtime.state
        try:
            mutex = self.port.mutex_exists(SINGLE_INSTANCE_MUTEX)
        except OSError:
            mutex = None
        if mutex is None:
            return "permission_denied"
        if mutex and not self._owned_alive_locked():
            self._runtime.state = "external_running"
            self._runtime.message = (
                "Mousemaster 的单实例标记仍被占用。不会再启动一个，也不会结束它。"
            )
            self._publish_locked()
            return self._runtime.state
        return None

    def _executable_locked(self, settings: MouseSettings) -> Optional[Path]:
        path_text = settings.executable_path
        if not path_text:
            found = discover_executables() if self._discover_on_start else []
            if len(found) != 1:
                message = (
                    "找到多个 Mousemaster，请选择要使用的版本。"
                    if found else "未找到 Mousemaster，请选择已安装的 mousemaster.exe。"
                )
                self._fail_locked("no_executable", message)
                return None
            path_text = found[0]
            self._settings = replace(settings, executable_path=path_text)
        path = Path(path_text)
        if not path.is_file():
            self._fail_locked("no_executable", "找不到所选的 mousemaster.exe。")
            return None
        if path.name.casefold() != EXECUTABLE_NAME:
            self._fail_locked(
                "invalid_executable",
                "请选择文件名为 mousemaster.exe 的程序。",
            )
            return None
        return path

    def _successor_locked(self) -> Optional[int]:
        """Child mousemaster.exe of the process we started.

        Mousemaster's UIAccess path is CreateProcessAsUser of itself with
        ``--windows-ui-access-respawn=true``, then the parent exits. The
        recorded parent PID remains after that exit. This process does not
        call undocumented process-information classes to read another
        process's command line. When the port already knows the command line,
        a child that carries the flag is preferred. A child without the flag
        is still returned so stop() can reach it; abandoning it would leave
        a process this page started and would then treat it as someone else's.
        """

        original = self._runtime.original_pid
        if original is None:
            return None
        try:
            snapshot = list(self.port.snapshot())
        except OSError:
            if hasattr(self.port, "stop_owned"):
                raise
            return None
        found = [
            item.pid
            for item in snapshot
            if item.image_name.casefold() == EXECUTABLE_NAME
            and (item.parent_pid == original or getattr(self.port, "is_owned", lambda pid: False)(item.pid))
            and item.pid not in self._runtime.pre_start_pids
            and item.pid != original
        ]
        owned = getattr(self.port, "is_owned", None)
        if owned is not None:
            found = [pid for pid in found if owned(pid)]
        if not found:
            return None
        flagged = [
            pid
            for pid in found
            if (line := self._command_line(pid)) is not None and UIACCESS_RESPAWN_FLAG in line
        ]
        if flagged:
            return max(flagged)
        known = [self._command_line(pid) for pid in found]
        if known and all(line is not None and UIACCESS_RESPAWN_FLAG not in line for line in known):
            if "successor-without-flag" not in self._runtime.notes:
                self._note_locked("successor-without-flag")
        return max(found)

    def _command_line(self, pid: int) -> Optional[str]:
        reader = getattr(self.port, "command_line", None)
        if reader is None:
            return None
        try:
            value = reader(pid)
        except OSError:
            return None
        if value is None:
            return None
        return str(value)

    def _adopt(self, pid: int) -> None:
        adopt = getattr(self.port, "adopt", None)
        if adopt is None:
            return
        try:
            adopt(int(pid))
        except OSError:
            self._note_locked("adopt-failed")
            if hasattr(self.port, "stop_owned"):
                raise

    def _owned_alive_locked(self) -> bool:
        return any(self._pid_alive(pid) for pid in self._runtime.owned_pids)

    def _observe_exit_locked(self, pid: int, role: str) -> Optional[int]:
        code = self._pid_exit(pid)
        if code is None:
            return None
        observed_at = self._runtime.process_seen_at.pop(pid, None)
        if observed_at is not None:
            observed_ms = round((time.monotonic() - observed_at) * 1000)
            last_wake = getattr(self.port, "last_wake_at", None)
            _lifecycle(
                "process_exit", pid=pid, process_role=role, exit_code=code,
                observed_ms=observed_ms, last_windows_wake_at=last_wake() if last_wake else None,
                ticket_generation=getattr(getattr(self, "_input_ticket", None), "generation", None),
            )
        return code

    def _live_owned_locked(self) -> list[int]:
        return [pid for pid in self._runtime.owned_pids if self._pid_alive(pid)]

    def _pid_alive(self, pid: int) -> bool:
        return self._pid_exit(pid) is None

    def _pid_exit(self, pid: int) -> Optional[int]:
        try:
            return self.port.poll(pid)
        except OSError:
            # Unknown is not "still running": that stuck stop() and the worker.
            if hasattr(self.port, "stop_owned"):
                self._note_locked("owned-process-query-failed")
                raise
            return 1

    def _fail_locked(self, state: str, message: str) -> str:
        if state in {"query_failed", "stop_failed"}:
            self._restore_mouse_directions()
        self._runtime.state = state
        self._runtime.message = message
        self._note_locked(state)
        self._publish_locked()
        return state

    def _note_locked(self, text: str) -> None:
        if any(token in text.casefold() for token in ("keystroke", "vk_", "f13")):
            return
        self._runtime.notes.append(text)
        _lifecycle(text, state=self._runtime.state,
                   owned_pids=list(self._runtime.owned_pids),
                   ticket_generation=getattr(getattr(self, "_input_ticket", None), "generation", None))

    def _publish_locked(self) -> None:
        settings = self._settings
        runtime = self._runtime
        if runtime.state not in RECOVERABLE_MOUSE_STATES:
            runtime.retry_at = None
        self._snapshot = StatusSnapshot(
            state=runtime.state,
            message=runtime.message,
            executable_path=settings.executable_path,
            # Invalid settings are never eligible for automatic launch.  Do
            # not present the previous/default preference as active while
            # the startup guard is refusing this file.
            auto_start_with_app=(
                settings.auto_start_with_app if runtime.state != "invalid_config" else False
            ),
            hide_console=settings.hide_console,
            initial_velocity=settings.initial_velocity,
            max_velocity=settings.max_velocity,
            acceleration=settings.acceleration,
            owned_pids=tuple(runtime.owned_pids),
            release_attempts=runtime.release_attempts,
            terminated_pids=tuple(runtime.terminated_pids),
            retry_at=runtime.retry_at,
            unexpected_exit=runtime.unexpected_exit,
        )


        # Persist transitions, not key contents or 5Hz polling noise. A connected
        # bridge alone is not proof the mouse engine owns the new generation.
        from .mouse_input_owner import registry
        ticket = getattr(self, "_input_ticket", None)
        payload = {
            "schema": 1, "app_pid": os.getpid(), "state": runtime.state,
            "message": runtime.message, "owned_pids": list(runtime.owned_pids),
            "original_pid": runtime.original_pid,
            "owner_generation": registry.generation,
            "ticket_generation": getattr(ticket, "generation", None),
            "engine_active": is_engine_active(),
            "ticket_active": registry.ticket_is_active(ticket),
        }
        if payload != getattr(self, "_last_lifecycle_snapshot", None):
            self._last_lifecycle_snapshot = payload
            _lifecycle("status", **{k: v for k, v in payload.items() if k not in {"schema", "app_pid"}})
            # Legacy/fake ports do not publish a production-looking receipt.
            if getattr(self.port, "requires_input_owner", False):
                try:
                    self.root.mkdir(parents=True, exist_ok=True)
                    atomic_write_text(self.root / "runtime-status.json", json.dumps(
                        {**payload, "updated_at": time.time()}, sort_keys=True) + "\n")
                except OSError:
                    _MOUSE_LOG.exception("mouse_lifecycle status_persist_failed")


class MouseControlService:
    """Serialize start/stop on a worker thread so the UI never waits on a process."""

    def __init__(self, supervisor: Supervisor, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.supervisor = supervisor
        self._clock = clock
        self._queue: list[object] = []
        self._cond = threading.Condition()
        self._closed = False
        self._closing = False
        self._shutdown_pending = False
        self._wanted_start = False
        self._start_is_automatic = False
        self._recovery_attempts = 0
        self._next_retry_at: Optional[float] = None
        self._recovering_exit = False
        self._running_since: Optional[float] = None
        from .mouse_input_owner import registry
        ticket = registry.ticket()
        self._recovery_generation = getattr(ticket, "generation", None)
        self._input_registry = registry
        registry.subscribe(self._owner_ready)
        self._thread = threading.Thread(
            target=self._loop,
            name="motedeck-mouse-control",
            daemon=True,
        )
        self._thread.start()

    def _owner_ready(self) -> None:
        ticket = self._input_registry.ticket()
        generation = getattr(ticket, "generation", None)
        with self._cond:
            # Duplicate ready notifications cannot replenish an exhausted budget.
            if generation == self._recovery_generation:
                return
            self._recovery_generation = generation
            self._reset_recovery_locked()
            if self._wanted_start and not self._closing and not self._closed:
                if "start" not in self._queue:
                    self._queue.append("start")
                    self._cond.notify()
                _lifecycle("owner_ready", generation=generation)

    def request_start(self, *, automatic: bool = False, wait_for_owner: bool = False) -> None:
        with self._cond:
            if self._closing or self._closed:
                return
            if automatic and self._wanted_start and self._recovering_exit:
                return
            self._start_is_automatic = bool(automatic) and (
                not self._wanted_start or self._start_is_automatic
            )
            self._wanted_start = True
            self._reset_recovery_locked()
            if (
                wait_for_owner
                and getattr(self.supervisor.port, "requires_input_owner", False)
                and not self._input_registry.available()
            ):
                # Registration wakes this worker through _owner_ready.
                return
            if "start" not in self._queue:
                self._queue.append("start")
                self._cond.notify()

    def _reset_recovery_locked(self) -> None:
        self._recovery_attempts = 0
        self._next_retry_at = None
        self._recovering_exit = False
        self._running_since = None

    def _try_start(self, *, expected_retry_at: Optional[float] = None) -> None:
        with self._cond:
            if not self._wanted_start or self._closing or self._closed:
                return
            if self._recovery_attempts >= MAX_HANDOFF_START_ATTEMPTS:
                return
            if expected_retry_at is not None and self._next_retry_at != expected_retry_at:
                return
            self._recovery_attempts += 1
            attempt = self._recovery_attempts
            automatic = self._start_is_automatic or attempt > 1
            self._next_retry_at = None
            self._running_since = None
        if self.supervisor.snapshot().retry_at is not None:
            self.supervisor.set_exit_retry_at(None)
        _lifecycle("start_attempt", attempt=attempt, generation=self._recovery_generation)
        if self.supervisor.start(automatic=automatic) == "desktop_wait":
            with self._cond:
                # Waiting for the Windows input desktop is not a launch.
                if self._wanted_start and self._recovery_attempts == attempt:
                    self._recovery_attempts -= 1
                    self._next_retry_at = self._clock() + DESKTOP_RECHECK_SECONDS

    def _retry_if_needed(self) -> None:
        # The same worker owns start, stop, bounded retries and Job cleanup.
        # A mutex conflict is only re-observed; never kill/adopt foreign engines.
        if not getattr(self.supervisor.port, "requires_input_owner", False):
            return
        view = self.supervisor.snapshot()
        state = view.state
        now = self._clock()
        owner_available = self._input_registry.available()
        delay = None
        with self._cond:
            if not self._wanted_start or self._closing or self._closed:
                return
            if state == "running":
                if self._running_since is None:
                    self._running_since = now
                if now - self._running_since >= STABLE_ENGINE_SECONDS:
                    # A stable engine gives a later, separate failure its own budget.
                    self._recovery_attempts = 1
                    self._recovering_exit = False
                return
            self._running_since = None
            if state not in RECOVERABLE_MOUSE_STATES:
                return
            if view.unexpected_exit and not self._recovering_exit:
                # Earlier bridge/launch failures do not consume the budget
                # for a process that actually started and then exited.
                self._recovering_exit = True
                self._recovery_attempts = 1
                self._next_retry_at = None
            attempt = self._recovery_attempts
            recovering_exit = self._recovering_exit
            exhausted = attempt >= MAX_HANDOFF_START_ATTEMPTS
            if not owner_available or exhausted:
                self._next_retry_at = None
            elif self._next_retry_at is None:
                delays = EXIT_RETRY_DELAYS if recovering_exit else HANDOFF_RETRY_DELAYS
                delay = delays[max(0, attempt - 1)]
                self._next_retry_at = now + delay
            retry_at = self._next_retry_at

        if not owner_available:
            if view.retry_at is not None:
                self.supervisor.set_exit_retry_at(None)
            return  # The next owner-ready notification will start a new series.
        if exhausted:
            self.supervisor.report(
                "鼠标自动恢复达到上限；请在设备页重试。",
                state="recovery_failed", force=True,
            )
            _lifecycle("recovery_exhausted", previous_state=state, attempts=attempt,
                       generation=self._recovery_generation)
            return
        if delay is not None:
            _lifecycle("retry_scheduled", state=state, attempt=attempt,
                       generation=self._recovery_generation, delay=delay)
            if recovering_exit:
                self.supervisor.set_exit_retry_at(retry_at)
        if retry_at is not None and now >= retry_at:
            self._try_start(expected_retry_at=retry_at)

    def cancel_automatic_start(self) -> None:
        with self._cond:
            if self._start_is_automatic:
                self._wanted_start = False
                self._reset_recovery_locked()
                self._queue[:] = [item for item in self._queue if item != "start"]
                self._put("cancel_automatic_retry")

    def request_stop(self) -> None:
        with self._cond:
            self._wanted_start = False
            self._reset_recovery_locked()
            self._put("stop")

    def request_panic(self) -> None:
        with self._cond:
            self._wanted_start = False
            self._reset_recovery_locked()
            self._put("panic")

    def request_session(self, event: str) -> None:
        self._put(("session", event))

    def request_apply(self, settings: MouseSettings) -> None:
        self._put(("apply", settings))

    def begin_close(self) -> None:
        """Reject new work and cancel queued work; an in-flight start is owned."""
        with self._cond:
            self._closing = True
            self._wanted_start = False
            self._reset_recovery_locked()
            self._queue[:] = [item for item in self._queue if item == "shutdown"]
            if not self._closed and not self._shutdown_pending:
                self._shutdown_pending = True
                self._queue.append("shutdown")
            self._cond.notify_all()

    def shutdown(self, timeout: float = 5.0) -> bool:
        # Repeated calls retry a failed shutdown, but never enqueue duplicates
        # while one is in progress. Timeout does not discard the owner/worker.
        self.begin_close()
        if threading.current_thread() is self._thread:
            return False
        self._thread.join(timeout=max(0.0, float(timeout)))
        return self._closed and not self._thread.is_alive()

    def _put(self, item: object) -> None:
        with self._cond:
            if self._closed or self._closing:
                return
            self._queue.append(item)
            self._cond.notify()

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._closed:
                    self._cond.wait(timeout=0.2)
                    if not self._queue and not self._closing:
                        item = "poll"
                        break
                else:
                    item = self._queue.pop(0)
            try:
                if item == "shutdown":
                    try:
                        result = self.supervisor.note_session("shutdown")
                    finally:
                        with self._cond:
                            self._shutdown_pending = False
                    if result == "stopped":
                        with self._cond:
                            self._closed = True
                        self._input_registry.unsubscribe(self._owner_ready)
                        return
                    # Retain the worker and owned Job for an explicit retry.
                    continue
                if item == "poll":
                    self.supervisor.poll()
                    self._retry_if_needed()
                    continue
                if item == "start":
                    self._try_start()
                elif item == "stop":
                    self.supervisor.stop()
                elif item == "panic":
                    self.supervisor.stop(panic=True)
                elif item == "cancel_automatic_retry":
                    if self.supervisor.snapshot().state in {"engine_exited", "desktop_wait"}:
                        self.supervisor.stop()
                    else:
                        self.supervisor.set_exit_retry_at(None)
                elif isinstance(item, tuple) and item[0] == "session":
                    self.supervisor.note_session(str(item[1]))
                elif isinstance(item, tuple) and item[0] == "apply":
                    try:
                        self.supervisor.save_settings(item[1])
                    except ConfigValidationError:
                        pass
                self.supervisor.poll()
                self._retry_if_needed()
            except Exception:
                _MOUSE_LOG.exception("mouse_lifecycle worker_operation_failed")
                self.supervisor.report(
                    "鼠标引擎操作没有完成。可以再按停止。",
                    state="launch_failed",
                    force=True,
                )
