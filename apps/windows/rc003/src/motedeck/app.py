"""Entry point wiring: connects the pieces into a running MoteDeck client.

Windows-only end-to-end (BLE via winrt, HID via Raw Input, key injection via
SendInput). NOT exercised against real hardware in this candidate - no
device pairing/control happens anywhere in this repository or its tests, per
the project's hard boundary. See this package's top-level README.md "Known
gaps" section for what remains 待核验 (to be verified) on a real Windows
machine with a paired RC003.

Reconnect/cleanup contract (fixed after XRBM-014 review RETRY P1 #2 - see
XRBM-014's independent review): ``RC003App`` no longer connects once
and waits forever. ``connection_supervisor.ConnectionSupervisor`` drives a
connect/wait/cleanup/retry loop; a BLE disconnect notification or a protocol
error both call ``request_reconnect()``, which ends the current wait and
guarantees ``_cleanup_once()`` runs before the next connect attempt.
``_cleanup_once()`` releases the voice hotkey and closes the BLE/audio attempt.
Raw Input, the verified HID tap, and the marked voice-key
physicalizer instead belong to the bridge-worker lifetime: BLE discovery or
reconnect failure cannot turn ordinary button handling off. Final worker exit
stops those three input owners once, after BLE/voice cleanup has run.

Voice fail-closed ordering (P1 #3): the output endpoint is resolved and
opened BEFORE any hotkey/MIC_OPEN is sent, not lazily after the device has
already started streaming. If the endpoint is missing or fails to open,
neither the hotkey nor MIC_OPEN are sent at all - voice fails fully closed
while ordinary buttons keep working.

Further fail-closed ordering (XRBM-018, fixing XRBM-014 review round 2 P1
#6): the host hotkey is now sent BEFORE MIC_OPEN, and if it fails to fully
deliver, MIC_OPEN is never sent at all - a device streaming into Windows
without ever having actually tapped/held the configured hotkey is exactly
the "voice opened after host-trigger failure" defect the round-2 review
found. A playback write failure now also fails closed (closes and discards
the sink during reconnect cleanup) and requests a reconnect, instead of
logging indefinitely while the device keeps streaming into nothing. Blocking
writes run on a bounded FIFO worker, so ordinary BLE control handling does not
wait for every PortAudio write.

Cleanup ownership (XRBM-019 P1 #2, fixing XRBM-018 round 2 finding #2):
an owner reference is cleared only after that resource confirms it stopped.
BLE/audio cleanup failures end the reconnect supervisor rather than starting
a new session over a live owner. Final input shutdown follows the same rule
for Raw Input, HID tap, and the voice-key physicalizer.
"""

from __future__ import annotations

import array
import asyncio
import json
import logging
import math
import os
from pathlib import Path
import sys
import threading
import time
import uuid
from typing import List, Optional, Tuple

from . import __version__, voice_continuation_settings
from . import (
    atomic_files,
    audio_output,
    audio_playback,
    audio_playback_worker,
    voice_audio_session,
    voice_shortcut_session,
    action_executor,
    app_profiles,
    ble_transport_winrt,
    bridge_launcher,
    bridge_runtime_status,
    bridge_tray_windows,
    button_combo,
    button_gesture,
    config,
    connection_supervisor,
    diagnostic_trace,
    element_navigation_control_windows,
    element_navigation_runtime,
    frida_compat,
    hid_identity,
    hotkey,
    ime_capture_switch,
    injection_backend,
    input_method_watch_windows,
    key_detection_bridge,
    key_mapping,
    local_microphone_windows,
    logging_setup,
    preset_switch_windows,
    raw_input_windows,
    remote_selection,
    tsf_input_windows,
    voice_key_physicalizer_windows,
    voice_controller,
    voice_gesture,
    voice_gesture_diag,
    voice_interaction_diagnostics_windows,
    voice_mode_toast_windows,
    voice_network,
    voice_playback_session_windows,
    playback_unmute_guard,
    vokie_bridge,
    win32_input,
    win32_keys,
)
from .atvv_session import AudioStarted, AudioStopped, CapsReceived, MicButtonPressed, PcmStats
from .chromecast_voice import TAP_MAX_SECONDS


from .voice_shortcut_session import _VOICE_HOTKEY_BACKEND_MARKED


from .app_constants import (
    CleanupIncompleteError,
    _BUTTON_ACTION_MOUSE_BUTTONS,
    _BUTTON_ACTION_NAVIGATION_VKS,
    _BUTTON_NAVIGATION_SINGLE_KEYS,
    _mouse_engine_is_active,
    _mouse_engine_wants_arrow_hold,
    _SENDINPUT_CLICK_REPEAT_KINDS,
    _RAW_FALLBACK_KEY_TOKENS,
    _KEY_DETECTION_MIC_RELEASE_GRACE_SECONDS,
    _KEY_DETECTION_MIC_MAX_SECONDS,
    _ORDINARY_MIC_RELEASE_GUARD_SECONDS,
    _ORDINARY_MIC_SOURCE_STALE_SECONDS,
    _ORDINARY_MIC_MAX_SECONDS,
    _KEY_DETECTION_SUPPRESSION_MAX_SECONDS,
    _RUNTIME_STATUS_HEARTBEAT_SECONDS,
    _PRESET_SWITCH_POLL_SECONDS,
    _VOICE_HOLD_SAFETY_SECONDS,
    _VOICE_TAP_MAX_SECONDS,
    _VOICE_SHORTCUT_PRESS_DELAY_SECONDS,
    _IME_VOICE_SAMPLE_RATE,
    _IME_VOICE_PREROLL_SECONDS,
    _IME_VOICE_ARM_SETTLE_SECONDS,
    _IME_VOICE_MIN_PREROLL_SECONDS,
    _IME_VOICE_LIVE_BACKLOG_SECONDS,
    _CHROMECAST_VOICE_TAP_MAX_SECONDS,
    _PLUGIN_VOICE_PREROLL_SECONDS,
    _PLUGIN_VOICE_HOLD_SECONDS,
    _IME_VOICE_RELEASE_TAIL_SECONDS,
    _IME_VOICE_RELEASE_DEBOUNCE_SECONDS,
    _VOICE_KEY_PHYSICALIZER_RETRY_SECONDS,
    _VOICE_KEY_PHYSICALIZER_DEGRADED_RETRY_WINDOW_SECONDS,
    _VOICE_KEY_PHYSICALIZER_FAILED_RETRY_SECONDS,
    _RAW_INPUT_RETRY_INITIAL_SECONDS,
    _RAW_INPUT_RETRY_MAX_SECONDS,
    _DIRECT_HID_RAW_REVERT_GRACE_SECONDS,
    _HID_TAP_REVERT_RESTART_DELAY_SECONDS,
    _HID_TAP_REVERT_RESTART_COOLDOWN_SECONDS,
    _HID_TAP_REVERT_RESTART_MAX_ATTEMPTS,
    _HID_TAP_REVERT_RESTART_WINDOW_SECONDS,
    _BUTTON_INPUT_RELEASE_RETRY_INITIAL_SECONDS,
    _BUTTON_INPUT_RELEASE_RETRY_MAX_SECONDS,
    _DIRECTION_BUTTON_IDS,
    _runtime_voice_hotkey_text,
    _query_foreground_app,
)

from .app_runtime_status import RuntimeStatusMixin, BridgeCleanupPending
from .app_chromecast_voice import ChromecastVoiceMixin
from .app_input_channels import InputChannelsMixin
from .app_voice_config import VoiceConfigMixin
from .app_voice_capture import VoiceCaptureMixin
from .app_button_routing import ButtonRoutingMixin
from .app_settings_presets import SettingsPresetsMixin


def open_configured_application(action: key_mapping.ButtonAction) -> bool:
    """Application-action seam kept at the app boundary for testability."""

    return action_executor.open_configured_application(action)


class RC003App(
    RuntimeStatusMixin,
    ChromecastVoiceMixin,
    InputChannelsMixin,
    VoiceConfigMixin,
    VoiceCaptureMixin,
    ButtonRoutingMixin,
    SettingsPresetsMixin,
):
    def __init__(self) -> None:
        self._config_root = config.config_root()
        self._config_path = config.config_path(self._config_root)
        self._config = config.load_config(self._config_path)
        from . import remote_selection
        self._selected_remote_key = remote_selection.active_key(self._config)
        selected_profile = remote_selection.active_profile(self._config)
        self._remote_profile = selected_profile
        # 谷歌遥控器只走真实接收链路（chromecast_runtime）。
        self._chromecast_real = bool(
            selected_profile == remote_selection.CHROMECAST_PROFILE
            and self._selected_remote_key
        )
        self._chromecast_runtime = None
        if selected_profile and not remote_selection.runtime_ready(selected_profile):
            raise remote_selection.SelectionError("当前型号尚未提供接收，请在设备页重新选择。")
        self._config_mtime_ns = self._settings_file_mtime_ns(self._config_path)
        self._bindings_path = config.key_bindings_path(self._config_root)
        self._bindings = config.load_key_bindings(
            self._bindings_path
        )
        self._removed_voice_bindings = config.normalize_voice_product_boundary(
            self._config,
            self._bindings,
        )
        self._bindings_mtime_ns = self._settings_file_mtime_ns(self._bindings_path)
        # Saved application profiles own their own file. This process switches
        # the live mapping for two reasons only: a saved profile's switch hotkey
        # (persistent, mirroring the settings window) and foreground-process
        # scope (an overlay that is cleared on the next settings reload, when
        # input becomes idle, or when the process stops owning the foreground).
        # Process scope never rewrites key_bindings.json: the resolved overlay
        # only lives in memory, while the active profile is recorded in
        # app_profiles.json so the settings window can highlight it.
        self._preset_store = app_profiles.AppProfileStore(
            self._config_root, self._remote_profile)
        # 软件方案按型号分库，但列表共用：启动时先把另一台遥控器上的方案
        # 补过来，避免服务先跑起来时这台看不到那些应用。
        try:
            self._preset_store.adopt_apps_from_siblings()
        except Exception:  # noqa: BLE001 - 同步失败不影响启动
            pass
        self._presets_mtime_ns = self._settings_file_mtime_ns(self._preset_store.path)
        # Tracked separately from the hotkey table: editing one app's mapping
        # must re-resolve the overlay that is live right now.
        self._preset_content_mtime_ns = self._presets_mtime_ns
        self._preset_override_id: Optional[str] = None
        # The untouched mapping an active overlay was resolved from, so moving
        # straight from one application to another re-resolves from the global
        # layout instead of stacking two overlays on top of each other.
        self._preset_base_bindings: Optional[dict] = None
        # The marker last written for the settings window, compared in memory so
        # a steady-state poll never touches the disk.
        try:
            self._preset_applied_id: Optional[str] = self._preset_store.applied_id()
        except Exception:  # noqa: BLE001 - an unreadable library displays as empty
            self._preset_applied_id = None
        self._preset_manual_foreground: Optional[str] = None
        self._preset_switch_foreground = ""
        self._preset_switch_task: Optional[asyncio.Task] = None
        self._preset_hotkey_listener: Optional[
            preset_switch_windows.PresetSwitchListener
        ] = None
        # Read once: the machine's keyboard auto-repeat rate drives how fast a
        # held remote button is re-sent, since injected keys never repeat.
        self._keyboard_repeat_interval_seconds = (
            win32_input.keyboard_repeat_interval()
        )
        self._button_mapping_lock = threading.RLock()
        self._button_gestures = button_gesture.ButtonGestureDispatcher(
            is_action_configured=self._is_button_action_configured,
            on_trigger=self._on_button_trigger,
            repeat_interval_for=self._button_repeat_interval,
            on_idle=self._apply_pending_settings_if_idle,
            on_diagnostic=self._on_button_gesture_diagnostic,
            is_default_hold=self._is_default_hold_button,
            is_sustained=self._is_mouse_hold_button,
            on_hold_start=self._on_button_hold_start,
            on_hold_repeat=self._on_button_hold_repeat,
            on_hold_end=self._on_button_hold_end,
        )
        self._button_combos = button_combo.ButtonComboRecognizer()
        self._logger: logging.Logger = logging_setup.get_logger(self._config_root)
        self._logger.info(
            "settings root: %s (resolved: %s)",
            self._config_root,
            atomic_files.resolve_real_path(self._config_root),
        )
        self._last_raw_input_lookup_diagnostic = None
        self._diagnostic_trace = diagnostic_trace.DiagnosticTrace(
            self._config_root,
            enabled=bool(self._config.get("diagnostic_trace_enabled", False)),
        )
        win32_input.set_diagnostic_trace(self._diagnostic_trace)
        voice_key_physicalizer_windows.set_diagnostic_trace(self._diagnostic_trace)
        element_navigation_runtime.set_diagnostic_trace(self._diagnostic_trace)
        self._record_device_diagnostic_context()
        self._voice_attempt_id: Optional[str] = None
        self._runtime_identity = bridge_runtime_status.current_runtime_identity(
            __version__
        )
        self._runtime_status_lock = threading.Lock()
        self._runtime_connection_state = (
            bridge_runtime_status.BridgeConnectionState.WAITING_FOR_DEVICE
        )
        self._runtime_raw_input_state = "starting"
        self._runtime_hid_tap_state = "starting"
        self._runtime_voice_key_physicalizer_state = "starting"
        self._runtime_last_button_at: Optional[float] = None
        self._runtime_last_button_source = ""
        self._runtime_voice_active = False
        self._runtime_voice_active_slot = -1
        self._runtime_voice_state = bridge_runtime_status.VOICE_RUNTIME_NOT_TESTED
        self._runtime_voice_provider = ""
        self._runtime_voice_mic_blocked = ""
        self._runtime_voice_updated_at: Optional[float] = None
        self._runtime_battery_level: Optional[int] = None
        # 连上后读到的 GATT 型号串（0x2A24），只用于界面区分 2 / 2 Pro。
        self._runtime_remote_model = ""
        self._runtime_last_button_publish_monotonic = 0.0
        from . import remote_pointer as _remote_pointer
        self._remote_pointer = _remote_pointer.RemotePointerController(
            move=self._remote_pointer_move,
            arrow=self._remote_pointer_arrow,
            speeds=self._remote_pointer_speeds,
            enabled=self._remote_pointer_enabled,
            double_click_seconds=self._double_click_interval_seconds,
        )
        # Latch must exist before _apply_double_click_interval so a saved
        # mic classify delay (e.g. 400ms/500ms) is in effect from startup.
        self._voice_gesture = voice_gesture.VoiceGestureLatch(
            tap_max_seconds=self._voice_tap_max_seconds()
        )
        self._extra_voice_gestures: dict[int, voice_gesture.VoiceGestureLatch] = {}
        self._pointer_consumes_single: set[str] = set()
        self._pointer_owned_gesture_buttons: set[str] = set()
        self._apply_double_click_interval()
        self._logger.info(
            "startup: app identity: version=%s runtime=%s package=%s",
            self._runtime_identity.app_version,
            self._runtime_identity.runtime_kind,
            self._runtime_identity.package_name,
        )
        # RC003 never wakes an input method: its voice keys only replay the
        # shortcut the user recorded.
        if self._removed_voice_bindings:
            self._logger.warning(
                "legacy voice mappings disabled until user reselects actions: %s",
                sorted(self._removed_voice_bindings),
            )
        self._voice_gesture_diag = voice_gesture_diag.VoiceGestureDiag(
            self._diagnostic_trace,
            enabled=lambda: config.voice_gesture_diag_enabled(self._config),
        )
        self._voice_shortcut = voice_shortcut_session.VoiceShortcutSession(
            hotkey_text=_runtime_voice_hotkey_text(self._config, self._bindings),
            logger=self._logger, trace=self._diagnostic_trace,
            services=voice_shortcut_session.ShortcutServices(
                configured_backend=lambda: _VOICE_HOTKEY_BACKEND_MARKED,
                resume_tracking=self._on_voice_shortcut_released,
                set_result=lambda *args, **kw: self._set_runtime_voice_result(*args, **kw),
                current_state=self._current_voice_runtime_state,
                request_cleanup=lambda: self._supervisor.request_reconnect(),
                prepare_mute_guard=self._prepare_wetype_playback_mute_guard,
            ),
        )
        self._voice_shortcut.gesture_diag = self._voice_gesture_diag
        self._voice_cleanup_release_pending = False
        self._wetype_auto = None
        self._voice_cache_preferences, self._voice_cache_retention_minutes = voice_continuation_settings.for_service(
            self._config_root, "wetype", self._logger)
        continuation_override = os.environ.get("CLICKPILOT_WETYPE_AUTO_CONTINUATION")
        try:
            enabled = (continuation_override == "1" if continuation_override is not None
                       else voice_continuation_settings.enabled_locally(self._config_root))
            if enabled and self._voice_cache_preferences is not None:
                from .wetype_continuation.continuation import Continuation

                self._wetype_auto = Continuation(self)
                self._logger.info("wetype_continuation enabled implementation=builtin host=%s pid=%d source=%s",
                                  __version__, os.getpid(),
                                  "launcher" if continuation_override else
                                  "local" if (self._config_root / voice_continuation_settings.ENABLED_MARKER).is_file()
                                  else "default")
        except (ImportError, OSError, ValueError) as exc:
            self._logger.warning("WeType auto continuation unavailable: %s", exc)
        self._pending_voice_settings = None
        self._pending_config = None
        self._pending_bindings = None
        self._voice_audio_start_fallback_pending = False
        self._voice_focus_before: Optional[
            voice_interaction_diagnostics_windows.FocusSnapshot
        ] = None
        self._voice_focus_provider = ""
        self._voice_focus_submit_method = ""
        self._voice_text_observation = "unknown"
        self._button_action_lock = threading.RLock()
        self._button_key_release_pending: Optional[Tuple[str, ...]] = None
        self._button_mouse_release_pending: Optional[str] = None
        self._button_mouse_holds: Dict[str, set[object]] = {}
        # Key holds owned by a sustained gesture: owner -> (tokens, backend).
        self._button_key_holds: Dict[object, Tuple[Tuple[str, ...], object]] = {}
        # Sustained holds consumed by element navigation: owner -> action.
        # Element navigation taps itself, so repeats re-run the action instead
        # of injecting a sustained key-down.
        self._button_tap_hold_actions: Dict[object, key_mapping.ButtonAction] = {}
        self._button_hold_repeat_suppressed: set[object] = set()
        self._button_hold_release_pending: set[str] = set()
        self._button_input_release_retry_timer: Optional[object] = None
        self._button_input_release_retry_token: Optional[object] = None
        self._button_input_release_retry_delay = (
            _BUTTON_INPUT_RELEASE_RETRY_INITIAL_SECONDS
        )
        self._button_input_release_retry_stopping = False
        self._button_input_release_timer_factory = threading.Timer
        # Raw Input and the ATVV control channel arrive on different worker
        # threads. Serialize the voice state machine so one physical press
        # cannot race into two host shortcut deliveries.
        self._logger.info(
            "startup: voice settings active: hotkey=%s",
            self._voice_shortcut.hotkey.serialize()
            if self._voice_shortcut.hotkey is not None
            else "",
        )
        # One RC003 microphone press is reported independently by HID, the
        # ATVV mic opcode, and sometimes AUDIO_STARTED first. Keep all reports
        # in one gesture so one real press produces one host down and release.
        self._voice_mic_gesture_active = False
        self._voice_mic_gesture_audio_started = False
        self._voice_mic_gesture_audio_stopped = False
        self._voice_mic_gesture_physical_seen = False
        self._voice_mic_gesture_hid_released = False
        self._voice_mic_last_hid_release_monotonic = None
        self._voice_mic_last_hid_release_source = None
        self._voice_ignore_audio_start_until_physical_down = False
        self._voice_ignore_audio_start_deadline = 0.0
        self._voice_mic_gesture_direct_hid_seen = False
        self._voice_mic_gesture_sources_down: set[str] = set()
        self._voice_shortcut_physical_sources_down: set[str] = set()
        # The physical microphone follows its actual key-down/key-up edges.
        # Promoted voice buttons retain tap/hold behavior per voice slot.
        # Non-microphone buttons bound to a voice slot replay the slot's host
        # shortcut only; this tracks which slot currently owns that hold.
        self._extra_voice_slot_active: Optional[int] = None
        self._extra_voice_slot_close_pending: Optional[int] = None
        self._voice_hold_watchdog_timer: Optional[object] = None
        self._voice_hold_watchdog_token: Optional[object] = None
        self._voice_hold_watchdog_timer_factory = threading.Timer
        # 延迟发送：按下时只占住控制器（保证所有 controller.active 判断不变），
        # 一个键都不发；等满窗口才真的注入这一次 KEY_DOWN。窗口内松手就直接
        # 作废，宿主什么也收不到。
        self._voice_delayed_press_timer: Optional[object] = None
        self._voice_delayed_press_token: Optional[object] = None
        self._voice_delayed_press_action: Optional[object] = None
        self._voice_delayed_press_slot: Optional[int] = None
        self._voice_delayed_press_timer_factory = threading.Timer
        self._voice_event_clock = time.monotonic
        self._voice_event_observed_at = None
        self._voice_press_snapshot = None
        self._voice_edge_condition = threading.Condition(threading.Lock())
        self._voice_edge_current = None
        self._voice_edge_ticket = 0
        self._voice_edge_next = 0
        self._voice_event_edges = None
        self._voice_delayed_press_owner = None
        self._ime_voice_flush_owner = None
        # 模式2 的本机麦克风采集；只在语音会话开着的时候运行。
        self._local_voice_capture: Optional[object] = None
        # 短按切换模式：当前生效的语音键 id，None 表示还没按过、用第一条。
        self._voice_cycle_slot: Optional[int] = None
        self._voice_mode_toast = voice_mode_toast_windows.VoiceModeToast(
            logger=self._logger
        )
        self._voice_network_monitor = (
            voice_network.VoiceNetworkMonitor()
            if os.environ.get("RC003_DISABLE_LIVE_INPUT") != "1" else None
        )
        self._voice_network_wait = None
        self._voice_network_toast = voice_mode_toast_windows.VoiceModeToast(
            logger=self._logger, duration_ms=3000, foreground_monitor=True,
        )
        # 其他输入法没有回调，只能盯着顶层窗口：气泡显示后冒出新窗口就收掉。
        self._voice_mode_toast_watch = input_method_watch_windows.InputMethodWatch(
            logger=self._logger
        )
        # 已经挂过「输入框弹出」通知的插件桥；Vokie 接下会话时才收气泡。
        self._plugin_voice_toast_bridge: Optional[object] = None
        # 本次插件会话是不是闪记：Vokie 对外部设备的闪记会话不出任何屏幕
        # 提示（速记窗口不弹、胶囊也被它自己的规则禁止），所以使用
        # 长按的电平胶囊由这边补上。
        self._plugin_voice_mode_is_quick_note = False
        self._ordinary_mic_lock = threading.Lock()
        self._ordinary_mic_sources_down: set[str] = set()
        self._ordinary_mic_late_sources_down: set[str] = set()
        self._ordinary_mic_late_source_deadlines: dict[str, float] = {}
        self._ordinary_mic_sources_seen: set[str] = set()
        self._ordinary_mic_gesture_started_at = 0.0
        self._ordinary_mic_release_guard_until = 0.0
        self._ordinary_mic_gesture_active = False
        self._unsolicited_mic_close_pending = False
        self._voice_audio_stream_active = False
        self._voice_audio_stop_processed = False
        self._voice_pcm_forwarding_enabled = False
        # 模式1 点按/长按分流：按下先把 PCM 缓在这里，长按确认后才写入
        # CABLE；点按丢掉缓冲，热键一个都不发。
        self._ime_voice_capture_pending = False
        self._ime_voice_capture_slot: Optional[int] = None
        self._ime_voice_capture_frames: List[array.array] = []
        self._ime_voice_capture_samples = 0
        self._ime_voice_settle_timer: Optional[object] = None
        self._ime_voice_settle_token: Optional[object] = None
        self._ime_voice_settle_slot: Optional[int] = None
        self._ime_voice_settle_timer_factory = threading.Timer
        self._ime_voice_delivery_token: Optional[object] = None
        self._ime_voice_preroll_playing = False
        self._ime_voice_preroll_thread: Optional[threading.Thread] = None
        self._ime_voice_preroll_slot: Optional[int] = None
        self._ime_voice_preroll_submitted_frames = 0
        self._ime_voice_preroll_submitted_samples = 0
        self._ime_voice_key_up_after_preroll = False
        self._ime_voice_prefix_frozen = False
        self._ime_voice_prefix_frames: List[array.array] = []
        self._ime_voice_prefix_samples = 0
        self._ime_voice_live_backlog: List[array.array] = []
        self._ime_voice_live_backlog_samples = 0
        self._ime_voice_preroll_sleep = time.sleep
        self._ime_voice_preroll_clock = time.monotonic
        self._ime_voice_min_preroll_seconds = _IME_VOICE_MIN_PREROLL_SECONDS
        self._ime_voice_handoff_pending = False
        self._ime_voice_pending_confirm_action = None
        self._ime_voice_pending_confirm_slot: Optional[int] = None
        self._ime_voice_pending_confirm_release = False
        self._ime_voice_flush_thread: Optional[threading.Thread] = None
        self._ime_voice_flush_reason = ""
        self._ime_voice_output_generation: object = None
        self._ime_capture_snapshot = None
        self._ime_capture_restore_timer: Optional[threading.Timer] = None
        self._playback_unmute_guard = None
        self._playback_unmute_generation = 0
        self._playback_unmute_hotkey_generation = None
        self._physical_playback_authority = playback_unmute_guard.PhysicalPlaybackAuthority()
        self._ime_voice_release_tail_seconds = _IME_VOICE_RELEASE_TAIL_SECONDS
        self._ime_voice_release_debounce_seconds = _IME_VOICE_RELEASE_DEBOUNCE_SECONDS
        self._ime_voice_release_tail_timer_factory = threading.Timer
        self._ime_voice_release_tail_timer: Optional[object] = None
        self._ime_voice_release_tail_token: Optional[object] = None
        self._ime_voice_release_debounce_until = 0.0
        self._ime_voice_release_debounce_clock = time.monotonic
        self._ime_voice_tail_already_waited = False
        self._ime_voice_deferred_repress = None
        self._ime_voice_pending_short_tap_cycle = False
        self._ime_voice_pending_short_tap_action = None
        # 插件模式只按一下宿主的快捷键，不经过虚拟声卡，所以快捷键的按下
        # 状态必须由自己记账：万一松开事件丢了，也要能补一条抬起，绝不能让
        # 右 Alt 这类修饰键卡在系统里。
        self._plugin_voice_injected_tokens: Optional[Tuple[str, ...]] = None
        # 插件连接可用时，长按直接把遥控器的 PCM 通过回环桥送进 Vokie，
        # 不再靠模拟热键让 Vokie 去开电脑自带麦克风。
        self._plugin_voice_audio_active = False
        # 当前这条设备音频流是插件会话在用的，停止时要认出来别当成本机流程。
        self._plugin_voice_audio_stream = False
        # 插件模式下短按只切换语音模式，不惊动 Vokie；快捷键要等按住超过
        # 长按阈值才下发，所以按下先挂一个待定项。
        self._plugin_voice_press_slot: Optional[int] = None
        self._plugin_voice_press_timer: Optional[object] = None
        self._plugin_voice_press_token: Optional[object] = None
        # 按下插件键后先开遥控器话筒、把 PCM 缓起来；按住满阈值才真正通知
        # Vokie，所以短按切模式不会把 Vokie 叫起来。
        self._plugin_voice_capture_pending = False
        self._plugin_voice_capture_slot: Optional[int] = None
        self._plugin_voice_capture_frames: List[array.array] = []
        self._plugin_voice_capture_samples = 0
        # 本次按下是否真的开出过插件会话：开出过就不再把它当短按切模式。
        self._plugin_voice_started_this_press = False
        # 本次按下是否已经替插件发过 MIC_OPEN（收尾时据此决定要不要关）。
        self._plugin_voice_mic_opened = False
        # 谷歌遥控器当前插件会话对应的语音键（插件音频分支用）。
        self._chromecast_plugin_voice_slot: Optional[int] = None
        self._voice_auto_gain: dict = {}
        self._voice_meter_peaks: List[float] = []
        self._voice_meter_peak_sum = 0.0
        self._voice_meter_frame_count = 0
        self._voice_meter_sent_at = 0.0
        self._voice_raw_input_trigger_pending = False
        self._ble_session: Optional[ble_transport_winrt.RC003BleSession] = None
        self._hid_listener: Optional[raw_input_windows.RawInputButtonListener] = None
        self._raw_input_keyboard_fallback = False
        self._raw_input_lifecycle_lock = threading.RLock()
        self._raw_input_operation_lock = threading.RLock()
        self._raw_input_generation = 0
        self._raw_input_lost_generation = -1
        self._raw_input_stopping = False
        self._raw_input_retry_timer: Optional[object] = None
        self._raw_input_retry_token: Optional[object] = None
        self._raw_input_retry_delay = _RAW_INPUT_RETRY_INITIAL_SECONDS
        self._raw_input_timer_factory = threading.Timer
        self._raw_windows_key_down_query = (
            raw_input_windows.physical_key_is_down_before_injection
        )
        self._voice_key_physicalizer: Optional[
            voice_key_physicalizer_windows.VoiceKeyPhysicalizer
        ] = None
        self._voice_key_physicalizer_ready = False
        self._voice_key_physicalizer_lifecycle_lock = threading.RLock()
        self._voice_key_physicalizer_operation_lock = threading.Lock()
        self._voice_key_physicalizer_generation = 0
        self._voice_key_physicalizer_lost_generation = -1
        self._voice_key_physicalizer_stopping = False
        self._voice_key_physicalizer_retry_timer: Optional[object] = None
        self._voice_key_physicalizer_retry_token: Optional[object] = None
        self._voice_key_physicalizer_degraded_retry_deadline = 0.0
        self._voice_key_physicalizer_timer_factory = threading.Timer
        self._hid_report_tap: Optional[frida_compat.RC003HidReportTap] = None
        self._direct_hid_usages: set[int] = set()
        self._direct_hid_report_seq = 0
        self._direct_hid_lock = threading.Lock()
        self._input_arbitration_lock = threading.RLock()
        # True only after the injected endpoint confirms it copied and cleared
        # a real RC003 report before Windows could translate that report.
        self._direct_hid_interception_ready = False
        # The helper reports ATTACHED_WAITING_IO after the hook and lease are
        # armed but before the first intercepted report proves end-to-end I/O.
        # Suspend Raw Input mapping during that short handover so one physical
        # hold cannot be split between two owners.
        self._direct_hid_interception_armed = False
        self._direct_hid_handover_waiting_for_neutral = False
        # Monotonic time of the latest arming, so Raw Input can tell a fresh
        # handover from a tap that quietly stopped intercepting reports.
        self._direct_hid_interception_armed_monotonic: Optional[float] = None
        # Set when a Raw Input revert proved the tap stopped clearing reports.
        # While set, tap reports and late tap status events must not reclaim
        # ownership; only a fresh tap started by the revert restart may arm.
        self._direct_hid_interception_reverted_pending_restart = False
        # One pending revert-triggered tap restart. Debounced, cooled down,
        # and capped so a persistently failing Gadget cannot cycle attaches.
        self._hid_tap_restart_timer: Optional[threading.Timer] = None
        self._hid_tap_restart_timer_factory = threading.Timer
        self._hid_tap_restart_lock = threading.Lock()
        self._hid_tap_auto_restart_last_monotonic: Optional[float] = None
        self._hid_tap_auto_restart_attempts = 0
        self._hid_tap_auto_restart_window_start = 0.0
        self._hid_tap_auto_restart_exhausted_logged = False
        self._raw_fallback_buttons_down: set[str] = set()
        self._raw_fallback_physical_buttons_down: dict[
            str, tuple[str, Optional[str]]
        ] = {}
        self._raw_fallback_release_debts: dict[
            str, tuple[set[str], set[str]]
        ] = {}
        self._raw_fallback_tracking_active = False
        self._raw_fallback_hold_guards: dict[str, tuple[object, object]] = {}
        self._raw_fallback_timer_factory = threading.Timer
        self._input_rearm_blocked_buttons: set[str] = set()
        self._key_detection_suppressed_buttons: set[str] = set()
        self._key_detection_suppression_deadlines: dict[str, float] = {}
        self._key_detection_mic_lock = threading.Lock()
        self._key_detection_mic_gesture_active = False
        self._key_detection_mic_gesture_started_at = 0.0
        self._key_detection_mic_release_deadline: Optional[float] = None
        self._key_detection_mic_audio_started = False
        self._key_detection_mic_sources_down: set[str] = set()
        self._voice_audio = voice_audio_session.VoiceAudioSession(
            config=lambda: self._config,
            logger=self._logger,
            request_cleanup=lambda: self._supervisor.request_reconnect(),
            disable_forwarding=lambda: setattr(self, "_voice_pcm_forwarding_enabled", False),
            on_first_frame=self._on_voice_audio_first_frame,
        )
        self._event_loop = asyncio.get_event_loop()
        # Physical input belongs to the bridge-worker lifetime, not to one BLE
        # connection attempt. BLE callbacks have their own generation gate.
        self._accept_input_events = True
        self._accept_ble_events = False
        self._ble_callback_generation = 0

        self._supervisor = connection_supervisor.ConnectionSupervisor(
            connect=self._connect_once,
            cleanup=self._cleanup_once,
            retry_delay=float(self._config.get("retry_delay", 2.0)),
            max_retry_delay=float(self._config.get("max_retry_delay", 60.0)),
            logger=self._logger,
            loop=self._event_loop,
        )

    _VOICE_TSF_SWITCH_SETTLE_SECONDS = 0.06



async def _run(
    *,
    app_factory=None,
    tray_factory=None,
    settings_launcher=None,
    show_notification_icon: bool = True,
    on_runtime_ready=None,
    on_reconnect_ready=None,
    on_settings_reload_ready=None,
) -> None:
    tray_factory = tray_factory or bridge_tray_windows.BridgeTray
    settings_launcher = settings_launcher or bridge_launcher.launch_settings
    if app_factory is None and sys.platform.startswith("linux"):
        from .linux_app import LinuxRC003App
        app_factory = LinuxRC003App
    app = RC003App() if app_factory is None else app_factory()
    if sys.platform == "win32" and isinstance(app, RC003App):
        from .mobile_controller.windows.ime_session import PhysicalVoiceGuard
        app._voice_shortcut.phone_voice_guard = PhysicalVoiceGuard(app)
        if app_factory is None and os.environ.get("RC003_DISABLE_LIVE_INPUT") != "1":
            app._voice_mode_toast.start_skin_sync(app._config_root)
    loop = asyncio.get_running_loop()
    tray_exit_requested = threading.Event()
    run_task = asyncio.create_task(app.run_forever())

    def open_settings() -> None:
        result = settings_launcher()
        if result.started:
            app._logger.info("notification area: settings opened; pid=%s", result.pid)
        else:
            app._logger.warning(
                "notification area: settings launch failed: %s",
                result.error or "unknown_error",
            )

    def request_exit() -> None:
        try:
            app._logger.info("bridge cancellation requested: source=app_callback")
        except Exception:
            pass
        tray_exit_requested.set()
        try:
            loop.call_soon_threadsafe(run_task.cancel)
        except RuntimeError:
            # A stop callback may have been reserved just before the bridge
            # handed its pending workers to the mutex-owning shutdown phase.
            if not loop.is_closed():
                raise

    def request_tray_exit() -> None:
        try:
            app._logger.info("bridge exit intent: reason=tray_or_legacy_control")
        except Exception:
            pass
        request_exit()

    tray = None
    try:
        if on_runtime_ready is not None:
            on_runtime_ready(request_exit)
        if on_reconnect_ready is not None:
            on_reconnect_ready(app.request_connection_retry_now)
        if on_settings_reload_ready is not None:
            on_settings_reload_ready(app.request_settings_reload_now)
        if show_notification_icon:
            try:
                tray = tray_factory(
                    on_open_settings=open_settings,
                    on_exit_requested=request_tray_exit,
                    status_handler=lambda message: app._logger.info(
                        "notification area: %s", message
                    ),
                )
                if tray.start():
                    app._logger.info("notification area: bridge control icon started")
                else:
                    app._logger.warning(
                        "notification area unavailable: %s",
                        tray.startup_error or "unknown_error",
                    )
            except Exception:
                app._logger.exception("notification area failed to initialize")

        try:
            await run_task
        except asyncio.CancelledError:
            if not tray_exit_requested.is_set():
                raise
            app._logger.info("notification area: graceful bridge exit requested")
    finally:
        # Readiness callback failures must not orphan the already-created task.
        if not run_task.done():
            run_task.cancel()
            await asyncio.gather(run_task, return_exceptions=True)
        try:
            if tray is not None and not tray.stop():
                app._logger.warning("notification area thread did not stop cleanly")
        except Exception as exc:
            app._logger.warning(
                "notification area stop failed: error_type=%s",
                type(exc).__name__,
            )
        finally:
            try:
                stopped = await app.stop()
                if stopped is False:
                    raise BridgeCleanupPending(app)
            finally:
                plugin = getattr(app, "_wetype_auto", None)
                if plugin:
                    await asyncio.to_thread(plugin.shutdown)
                if (getattr(app, "_mouse_input_cleanup_pending", False)
                        or getattr(app, "_voice_ui_cleanup_pending", ())):
                    raise BridgeCleanupPending(app)
                clear_runtime_status = getattr(app, "clear_runtime_status", None)
                if callable(clear_runtime_status):
                    clear_runtime_status()


def main(
    *,
    show_notification_icon: bool = True,
    on_runtime_ready=None,
    on_reconnect_ready=None,
    on_settings_reload_ready=None,
) -> None:
    asyncio.run(
        _run(
            show_notification_icon=show_notification_icon,
            on_runtime_ready=on_runtime_ready,
            on_reconnect_ready=on_reconnect_ready,
            on_settings_reload_ready=on_settings_reload_ready,
        )
    )


if __name__ == "__main__":
    main()
