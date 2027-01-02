"""VoiceConfigMixin implementation, split along upstream MoteDeck module boundaries.

Method bodies retain ButtonPoint private behavior; lifecycle ownership stays
with RC003App. This module does not start threads or devices on import.
"""
from __future__ import annotations

from . import voice_setup_verification, vokie_bridge
import threading
import time
from typing import List, Optional, Tuple
from . import bridge_runtime_status, button_gesture, config, hotkey, ime_capture_switch, injection_backend, key_detection_bridge, key_mapping, raw_input_windows, voice_gesture, win32_input, win32_keys
from .voice_shortcut_session import _VOICE_HOTKEY_BACKEND_MARKED
from .app_constants import (
    _KEY_DETECTION_MIC_RELEASE_GRACE_SECONDS,
    _KEY_DETECTION_MIC_MAX_SECONDS,
    _VOICE_HOLD_SAFETY_SECONDS,
    _VOICE_TAP_MAX_SECONDS,
)

_WETYPE_CAPTURE_RESTORE_QUIET_SECONDS = 2.0


def _trace_ime_capture_route(app, phase, status, results=(), *, error_type="", reason="") -> None:
    trace = getattr(app, "_diagnostic_trace", None)
    if getattr(trace, "enabled", False) is not True:
        return
    try:
        owner = getattr(app, "_ime_capture_trace_owner", None)
        # A newer press can already be active when the old snapshot is restored.
        attempt_id = owner if phase == "restore" else getattr(app, "_voice_attempt_id", None)
        route_expected = app._ime_capture_switch_enabled()
        snapshot_present = getattr(app, "_ime_capture_snapshot", None) is not None
        incident = {}
        if reason:
            incident["reason"] = reason
        if phase == "hotkey_delivered" and route_expected and attempt_id:
            if not snapshot_present:
                incident["failure_key"] = "voice_hotkey_without_capture_route_snapshot"
            elif owner and owner != attempt_id:
                incident["failure_key"] = "voice_hotkey_with_previous_capture_route_snapshot"
        trace.emit(
            "voice_ime_capture_route", phase=phase, status=status,
            attempt_id=attempt_id or "", snapshot_attempt_id=owner or "",
            snapshot_present=snapshot_present, route_expected=route_expected, error_type=error_type,
            processes=[dict(pid=row.pid, image=row.image, result=row.result,
                            reason=row.reason, roles=dict(row.roles)) for row in results],
            **incident,
        )
    except Exception:
        pass  # Diagnostics cannot change audio routing or cleanup.


class VoiceConfigMixin:

    def _configured_voice_buttons(self) -> List[str]:
        button_bindings = self._bindings.get("bindings", {})
        if not isinstance(button_bindings, dict):
            return []
        result = []
        for button_id in button_bindings:
            action = key_mapping.voice_action_for_button(self._bindings, button_id)
            if action is not None:
                result.append(button_id)
        return result

    def _is_voice_primary_button(
        self,
        button_id: str,
        action: Optional[key_mapping.ButtonAction] = None,
    ) -> bool:
        if action is not None and key_mapping.is_supported_voice_action(action):
            return True
        found = key_mapping.voice_action_for_button(self._bindings, button_id)
        return found is not None

    def voice_slot_for_button(
        self,
        button_id: str,
        action: Optional[key_mapping.ButtonAction] = None,
    ) -> Optional[int]:
        if action is not None and key_mapping.is_supported_voice_action(action):
            return key_mapping.voice_slot_for_action(action)
        found = key_mapping.voice_action_for_button(self._bindings, button_id)
        return key_mapping.voice_slot_for_action(found) if found else None

    def _voice_slot_inject_mode(self, slot: Optional[int]) -> Optional[str]:
        """Return the inject backend the button bound to ``slot`` selected.

        RC003 voice slots replay the shortcut recorded for them, but the button
        that triggers the slot still owns its own per-button injection backend,
        exactly like any other key.
        """

        if slot is None:
            return None
        fallback: Optional[str] = None
        for button_id in self._configured_voice_buttons():
            action = key_mapping.voice_action_for_button(self._bindings, button_id)
            if action is None:
                continue
            mode = injection_backend.normalize_inject_mode(action.inject_mode)
            if mode == injection_backend.INJECT_MODE_SENDINPUT:
                # 长按说话若没单独写注入方式，沿用该键主映射上的驱动级后端。
                primary = key_mapping.button_action_for(
                    self._bindings,
                    button_id,
                    key_mapping.ButtonTrigger.SINGLE_CLICK,
                )
                inherited = injection_backend.normalize_inject_mode(
                    primary.inject_mode
                )
                if inherited != injection_backend.INJECT_MODE_SENDINPUT:
                    mode = inherited
            action_slot = key_mapping.voice_slot_for_action(action)
            if action_slot == slot:
                return mode
            if action_slot == 1:
                fallback = mode
            elif fallback is None:
                fallback = mode
        # 一个话筒键轮换多个语音槽时（短按切换），只有语音一真正绑在话筒键
        # 上，语音二/三没有自己的按钮。此时必须沿用触发按钮的注入方式，
        # 否则会退回 SendInput，右 Alt 这类需要驱动级注入的宿主就收不到。
        return fallback

    def _voice_slot_uses_winuhid(self, slot: Optional[int]) -> bool:
        """Whether ``slot`` is delivered by an available WinUHid backend."""

        return (
            self._voice_slot_inject_mode(slot)
            == injection_backend.INJECT_MODE_WINUHID
            and injection_backend.winuhid_available()
        )

    def _voice_slot_uses_interception(self, slot: Optional[int]) -> bool:
        """Whether ``slot`` is delivered by an available Interception driver."""

        return (
            self._voice_slot_inject_mode(slot)
            == injection_backend.INJECT_MODE_INTERCEPTION
            and injection_backend.interception_available()
        )

    def _voice_slot_uses_driver_backend(self, slot: Optional[int]) -> bool:
        """Whether ``slot`` is injected by a usable driver-level backend.

        两个驱动后端都绕过低层钩子的注入标记，语音快捷键的物理化检查对它们
        同样不适用。
        """

        return self._voice_slot_uses_winuhid(slot) or (
            self._voice_slot_uses_interception(slot)
        )

    def _voice_hotkey_text_for_slot(self, slot: int) -> str:
        """Resolve one voice slot's hold shortcut from the saved config.

        RC003 ignores the voice-program selection entirely: the slot only ever
        replays the shortcut the user recorded for it, so an unset slot resolves
        to an empty string and the mapping is skipped instead of firing a
        leftover provider default (``ralt``).
        """

        return config.voice_slot_hotkey(self._config, slot)

    def _voice_cycle_enabled(self) -> bool:
        """Whether a short press cycles through the configured voice keys."""

        return config.voice_cycle_short_press(self._config)

    def _voice_cycle_follows_mic(self) -> bool:
        return self._voice_cycle_enabled()

    def _rc003_voice_cycle_follows_mic(self) -> bool:
        """Only an effective cycle tap (or separate switch key) owns the cursor."""
        policy = config.voice_tap_policy(self._config, self._bindings)
        return bool(
            (policy.enabled and policy.action is not None
             and policy.action.kind == key_mapping.ActionKind.VOICE_MODE_CYCLE)
        )

    def _active_rc003_voice_slot(self) -> int:
        """RC003 may opt out of its tap cursor without changing other remotes."""
        if not self._rc003_voice_cycle_follows_mic():
            action = key_mapping.voice_action_for_button(self._bindings, "mic")
            return (key_mapping.voice_slot_for_action(action) if action else None) or 1
        return self._active_voice_slot()

    def _voice_cycle_slots(self) -> List[int]:
        """Enabled voice keys that can actually start talk, in list order.

        Empty enabled placeholders (no shortcut, no plugin) are omitted so a
        short press cannot cycle the mic onto a dead key and clear a working
        hold-to-talk shortcut.
        """

        return config.voice_cycle_slot_ids(self._config)

    def _active_voice_slot(self) -> int:
        """The voice key a physical mic press currently drives.

        话筒键短按推进循环；起点是话筒键绑定的语音方案。
        """

        if not self._voice_cycle_follows_mic():
            action = key_mapping.voice_action_for_button(self._bindings, "mic")
            return (
                key_mapping.voice_slot_for_action(action) if action else None
            ) or 1
        slots = self._voice_cycle_slots()
        if not slots:
            return 1
        current = self._voice_cycle_slot
        if current is not None and current in slots:
            return current
        # 循环起点是按键页给麦克风指定的那条语音键，之后按配置列表的顺序
        # 往下走；列表重新排序后顺序自动跟着变。
        mapped = key_mapping.voice_slot_for_action(
            self._primary_button_action("mic")
        )
        start = mapped if mapped in slots else slots[0]
        self._voice_cycle_slot = start
        return start

    def _advance_voice_cycle_slot_locked(self) -> Optional[int]:
        # Start from the saved cursor in the full order, even if it is offline.
        slots = self._voice_cycle_slots()
        current = self._active_voice_slot()
        if not slots:
            return current
        bridge = vokie_bridge.active_bridge()
        connected = bridge is not None and bridge.connected()
        offset = slots.index(current) + 1 if current in slots else 0
        for slot in slots[offset:] + slots[:offset]:
            entry = config.voice_key_config(self._config, slot) or {}
            if not connected and entry.get("plugin") == config.VOICE_KEY_PLUGIN_VOKIE:
                continue
            if slot != current:
                self._end_latched_voice_session_for_cycle_locked()
                self._voice_cycle_slot = slot
            return slot
        return None

    def _voice_slot_uses_local_microphone(self, slot: Optional[int]) -> bool:
        """Whether one voice key takes its audio from this PC's microphone."""

        if slot is None:
            return False
        return (
            config.voice_input_source(self._config, slot)
            == config.VOICE_INPUT_SOURCE_LOCAL
        )

    def _voice_slot_tokens(self, slot: Optional[int]) -> Optional[Tuple[str, ...]]:
        """The key tokens a voice slot replays, or None when it is unset."""

        if slot is None:
            return None
        text = self._voice_hotkey_text_for_slot(int(slot))
        if not text:
            return None
        try:
            spec = hotkey.HotkeySpec.parse(text)
        except hotkey.HotkeyParseError:
            return None
        return (*spec.modifiers, spec.key)

    def _prepare_voice_mapping_locked(
        self,
        button_id: str,
        action: key_mapping.ButtonAction,
        *,
        allow_latched_stream_takeover: bool = False,
    ) -> bool:
        if not self._direct_hid_interception_ready:
            # ATTACHED_WAITING_IO means the hook is already armed. ATVV / audio
            # can start a few milliseconds before the first verified HID report
            # flips this flag to ready; failing closed there drops the press.
            if not self._direct_hid_interception_armed:
                self._logger.warning(
                    "voice mapping ignored: RC003 HID interception is not ready"
                )
                return False
            self._logger.info(
                "voice mapping proceeding: HID interception is armed, "
                "waiting for the first verified report"
            )
        if not self._is_voice_primary_button(button_id, action):
            self._logger.warning(
                "voice mapping ignored: button is not bound to a voice slot; "
                "button=%s configured=%s",
                button_id,
                self._configured_voice_buttons(),
            )
            return False
        if button_id == "mic" and self._rc003_voice_cycle_follows_mic():
            # 短按切换模式 / 其他按键切换模式下，话筒键跟着循环游标走，
            # 而不是它自己绑的那一条。
            slot = self._active_rc003_voice_slot()
        else:
            # Official binds voice_hold_* on the mic primary, so the press-time
            # action already has a slot. The private card keeps 点按 unbound and
            # 长按 = voice_hold_2; resolve the slot from any voice gesture,
            # not only the passed (often disabled) primary action.
            slot = self.voice_slot_for_button(button_id, action)
        if slot is None:
            self._logger.warning(
                "voice mapping ignored: button is not bound to a voice slot; "
                "button=%s configured=%s",
                button_id,
                self._configured_voice_buttons(),
            )
            return False
        if not config.voice_key_enabled(self._config, slot):
            self._logger.info(
                "voice mapping ignored: voice key %s is switched off", slot
            )
            return False
        from .realtime_rc003 import candidate_profile
        guard = getattr(self._voice_shortcut, "phone_voice_guard", None)
        if not candidate_profile(self, slot) and guard is not None and not guard.claim():
            return False
        hotkey_text = self._voice_hotkey_text_for_slot(slot)
        if not hotkey_text and button_id == "mic" and self._rc003_voice_cycle_follows_mic():
            # 循环到的这条语音键还没录快捷键：清空当前热键即可。注入空
            # token 是无害的空转，切换本身仍然照常工作。
            if self._voice_shortcut.hotkey is not None:
                if not self._voice_settings_idle_locked() and not (
                    allow_latched_stream_takeover
                    and self._latched_voice_stream_only_locked()
                ):
                    self._logger.info(
                        "voice mapping change deferred: active session owns hotkey=%s",
                        self._voice_shortcut.hotkey.serialize(),
                    )
                    return False
                self._clear_voice_hotkey_locked()
            return True
        try:
            voice_hotkey = hotkey.HotkeySpec.parse(hotkey_text)
            tokens = tuple(voice_hotkey.modifiers) + (voice_hotkey.key,)
            resolved_vk_codes = win32_keys.resolve_vk_codes(tokens)
        except (hotkey.HotkeyParseError, win32_keys.UnknownKeyTokenError) as exc:
            self._logger.warning(
                "voice mapping ignored: invalid voice shortcut: %s",
                exc,
            )
            return False
        if not win32_input.can_begin_tracked_hold(tokens):
            self._logger.warning(
                "voice mapping ignored: physical keyboard tracking is unavailable "
                "for shortcut=%s",
                voice_hotkey.serialize(),
            )
            notify = getattr(getattr(self, "_wetype_auto", None), "untracked_hold", None)
            if callable(notify):
                try:
                    notify(slot)
                except Exception as exc:
                    self._logger.warning("voice mapping rejection notice failed: %s", type(exc).__name__)
            return False
        if (
            win32_keys.VK_CODES["ralt"] in resolved_vk_codes
            and not self._voice_key_physicalizer_ready
            # Linux uinput has no LLKHF_INJECTED flag to strip. Physical
            # ownership was verified above through the active native backend.
            and win32_input._linux_native_owner is not self
            and not self._voice_slot_uses_driver_backend(slot)
        ):
            # The driver-level backends inject below the low-level hook, so the
            # stroke carries no LLKHF_INJECTED flag and never needs the
            # physicalizer marker; requiring one would block the slot outright.
            self._logger.warning(
                "voice mapping ignored: required voice key physicalizer is unavailable"
            )
            return False
        requested = voice_hotkey.serialize()
        current = (
            self._voice_shortcut.hotkey.serialize()
            if self._voice_shortcut.hotkey is not None
            else ""
        )
        if requested != current:
            if not self._voice_settings_idle_locked() and not (
                allow_latched_stream_takeover
                and self._latched_voice_stream_only_locked()
            ):
                self._logger.info(
                    "voice mapping change deferred: active session owns hotkey=%s",
                    current,
                )
                return False
            self._apply_voice_settings_locked(
                voice_hotkey, update_config=slot == 1
            )
        return True

    def _press_voice_shortcut_edge_locked(
        self,
        voice_slot: Optional[int],
        *,
        tokens_override: Optional[Tuple[str, ...]] = None,
        closing: bool = False,
    ) -> bool:
        # 还有一次延迟按下没落地：先把它丢掉，避免这次边沿之后多出一个
        # 没人松开的按键。
        self._drop_voice_delayed_press_locked()
        if (not closing and getattr(self, "_voice_network_monitor", None) is not None
                and not self._wetype_network_allows_delivery_locked(voice_slot, prepared=False)):
            return False
        action = self._voice_shortcut.controller.on_mic_button_pressed()
        # 先切输入法再取可见窗口基线，避免输入法面板的翻起被算成基线变化。
        self._switch_voice_tsf_locked(voice_slot)
        # 输入法常在"按下"这一瞬间就把面板翻成可见，而气泡要到松手才显示，
        # 所以可见窗口的基线必须在注入之前取，否则面板会被算进基线里。
        self._voice_mode_toast_watch.arm()
        delivered = self._voice_shortcut.apply(
            action,
            voice_slot=voice_slot,
            inject_mode=self._voice_slot_inject_mode(voice_slot),
            tokens_override=tokens_override,
        )
        if not delivered:
            self._voice_shortcut.controller.cancel_pending()
            return False
        if not self._arm_voice_hold_watchdog_locked():
            self._force_voice_hold_release_locked(
                "voice shortcut edge safety timer unavailable"
            )
            return False
        return True

    def _ime_capture_switch_enabled(self) -> bool:
        return config.ime_capture_switch(self._config)

    def _apply_ime_capture_switch_locked(self) -> bool:
        """Snapshot per-app IME capture and set it to CABLE Output.

        Called on voice-button down, before any IME hotkey. A snapshot already
        held from an unrestored previous hold is kept, so a overlapping press
        cannot forget the original devices.

        Returns True when switching is disabled, a previous snapshot is
        already held, or the switch completed. Returns False when the
        switch raises; the caller should cancel any uncommitted playback
        unmute generation and otherwise continue the press path.
        """

        draft = getattr(getattr(self, "_wetype_auto", None), "armed", None)
        if draft is not None and getattr(draft, "composition_pending_at_press", False) is True:
            draft.capture_switch_deferred = True
            return True
        if not self._ime_capture_switch_enabled():
            _trace_ime_capture_route(self, "prepare", "disabled")
            return True
        if self._ime_capture_snapshot is not None:
            if self._cancel_deferred_ime_capture_restore_locked():
                self._ime_capture_trace_owner = getattr(self, "_voice_attempt_id", None)
            _trace_ime_capture_route(self, "prepare", "snapshot_retained")
            return True
        try:
            outcome = ime_capture_switch.set_ime_capture_to_cable()
            snapshot, applied, skipped = outcome[0], outcome[1], outcome[2]
            results = outcome[3] if len(outcome) > 3 else []
        except Exception as exc:  # noqa: BLE001 - voice must still proceed
            retained = getattr(exc, "snapshot", None)
            if isinstance(retained, ime_capture_switch.CaptureSnapshot):
                self._ime_capture_snapshot = retained
                self._ime_capture_trace_owner = getattr(self, "_voice_attempt_id", None)
            reason_code = getattr(exc, "reason_code", "")
            if reason_code == ime_capture_switch.IME_CAPTURE_SESSION_INACTIVE_REASON:
                self._logger.info(
                    "ime capture switch skipped: error_type=%s reason=%s hint=%s",
                    type(exc).__name__,
                    reason_code,
                    ime_capture_switch.WETYPE_INACTIVE_ACTIONABLE_HINT,
                )
            else:
                self._logger.info(
                    "ime capture switch skipped: error_type=%s",
                    type(exc).__name__,
                )
            _trace_ime_capture_route(
                self, "prepare", "failed", error_type=type(exc).__name__, reason=reason_code
            )
            return False
        self._ime_capture_snapshot = snapshot
        self._ime_capture_trace_owner = getattr(self, "_voice_attempt_id", None)
        self._logger.info(
            "ime capture switch applied: applied=%s skipped_pids=%s",
            applied,
            skipped,
        )
        log_results = getattr(self, "_log_ime_capture_process_results_locked", None)
        if callable(log_results):
            log_results("switch", results)
        _trace_ime_capture_route(self, "prepare", "applied", results)
        return True

    def _cancel_deferred_ime_capture_restore_locked(self) -> bool:
        timer = getattr(self, "_ime_capture_restore_timer", None)
        if timer is None:
            return False
        self._ime_capture_restore_timer = None
        timer.cancel()
        return True

    def _defer_ime_capture_restore_locked(self) -> bool:
        snapshot = self._ime_capture_snapshot
        if (not isinstance(snapshot, ime_capture_switch.CaptureSnapshot)
                or not snapshot.cable_endpoint or not snapshot.restore_roles):
            return False

        def restore_after_quiet():
            with self._voice_shortcut.lock:
                if self._ime_capture_restore_timer is not timer:
                    return
                self._ime_capture_restore_timer = None
                if self._ime_capture_snapshot is not snapshot:
                    return
                if self._restore_ime_capture_switch_locked():
                    return
                self._fail_deferred_ime_capture_restore_locked()

        self._cancel_deferred_ime_capture_restore_locked()
        timer = threading.Timer(_WETYPE_CAPTURE_RESTORE_QUIET_SECONDS, restore_after_quiet)
        timer.daemon = True
        self._ime_capture_restore_timer = timer
        try:
            timer.start()
        except RuntimeError:
            self._ime_capture_restore_timer = None
            self._logger.warning("could not schedule WeType capture restore; restoring immediately")
            return False
        _trace_ime_capture_route(self, "restore", "deferred")
        return True

    def _fail_deferred_ime_capture_restore_locked(self) -> None:
        self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED)
        self._accept_ble_events = False
        self._ble_callback_generation += 1
        self._invalidate_ime_voice_release_intents_locked()
        self._logger.warning("deferred WeType capture restore incomplete; requesting reconnect")
        self._supervisor.request_reconnect()

    def _restore_ime_capture_switch_locked(self) -> bool:
        """Acknowledge restoration only after every saved process/role succeeds.

        A failed or incomplete restore keeps the original snapshot debt. There
        is no system-default fallback; the normal cleanup/reconnect may retry.
        """

        VoiceConfigMixin._cancel_deferred_ime_capture_restore_locked(self)
        snapshot = self._ime_capture_snapshot
        if snapshot is None:
            return True
        try:
            required = ime_capture_switch.required_restore_roles(snapshot)
            outcome = ime_capture_switch.restore_ime_capture(snapshot, preserve_newer_route=True)
            applied, skipped, results = outcome
            expected_pids = set(required)
            complete = not skipped and (
                set(applied) == expected_pids
                and len(results) == len(expected_pids)
                and {item.pid for item in results} == expected_pids
                and all(
                    item.applied
                    and len(item.roles) == len(required[item.pid])
                    and {role for role, _reason in item.roles} == required[item.pid]
                    and all(reason == "ok" for _role, reason in item.roles)
                    for item in results
                )
            )
        except Exception as exc:  # noqa: BLE001 - retain debt for normal cleanup
            self._logger.info(
                "ime capture restore skipped: error_type=%s",
                type(exc).__name__,
            )
            _trace_ime_capture_route(self, "restore", "failed", error_type=type(exc).__name__)
            return False
        self._logger.info(
            "ime capture restore receipt: complete=%s applied=%s skipped_pids=%s",
            complete,
            applied,
            skipped,
        )
        log_results = getattr(self, "_log_ime_capture_process_results_locked", None)
        if callable(log_results):
            log_results("restore", results)
        _trace_ime_capture_route(self, "restore", "restored" if complete else "partial", results)
        if not complete:
            return False
        self._ime_capture_snapshot = None
        self._ime_capture_trace_owner = None
        return True

    def _log_ime_capture_process_results_locked(self, action: str, results) -> None:
        for item in results or []:
            self._logger.info(
                "ime capture %s process: pid=%s image=%s result=%s reason=%s",
                action,
                getattr(item, "pid", "?"),
                getattr(item, "image", "unknown"),
                getattr(item, "result", "unknown"),
                getattr(item, "reason", "unknown"),
            )

    def _retry_ime_capture_switch_after_hotkey_locked(self) -> None:
        """After KEY_DOWN, retry processes that had no capturable session.

        WeType renderer/server/service often return 0x80070057 until the IME
        hotkey actually starts a capture session. Retry during the post-KEY_DOWN
        settle, before the write gate opens. Do not start a new unmute
        generation when a snapshot is already held, and do not change the
        system default device.
        """

        if not self._ime_capture_switch_enabled():
            return
        snapshot = self._ime_capture_snapshot
        if snapshot is None:
            # The pre-hotkey baseline was cancelled after the first switch
            # failed. Capture routing may retry, but a post-hotkey baseline
            # cannot reconstruct pre-mute state or belong to the committed
            # hotkey. Keep playback unmute fail-closed for this utterance.
            _trace_ime_capture_route(self, "retry", "no_snapshot")
            self._apply_ime_capture_switch_locked()
            return
        try:
            outcome = ime_capture_switch.retry_ime_capture_to_cable(snapshot)
            _snapshot, applied, skipped, results = outcome
        except Exception as exc:  # noqa: BLE001 - keep the original snapshot
            self._logger.info(
                "ime capture retry after hotkey skipped: error_type=%s",
                type(exc).__name__,
            )
            _trace_ime_capture_route(self, "retry", "failed", error_type=type(exc).__name__)
            return
        self._ime_capture_snapshot = _snapshot
        self._logger.info(
            "ime capture retry after hotkey: applied=%s skipped_pids=%s",
            applied,
            skipped,
        )
        self._log_ime_capture_process_results_locked("retry", results)
        _trace_ime_capture_route(self, "retry", "applied" if applied else "none_applied", results)

    def _log_voice_hotkey_injection_target_locked(self, inject_mode=None) -> None:
        """Record that the IME hotkey is a system-input injection, not a PID send."""

        try:
            from . import injection_backend
            mode = injection_backend.normalize_inject_mode(inject_mode)
        except Exception:
            mode = str(inject_mode or "unknown")
        focus = getattr(self, "_voice_focus_before", None)
        foreground_pid = getattr(focus, "foreground_pid", None) if focus is not None else None
        foreground_exe = (
            getattr(focus, "foreground_executable", None) if focus is not None else None
        )
        self._logger.info(
            "voice hotkey injection target: mode=%s stream=system-input "
            "(not targeted at a WeType pid; capture-applied pids are not the hotkey target); "
            "foreground_pid=%s foreground_exe=%s",
            mode,
            foreground_pid or "unknown",
            foreground_exe or "unknown",
        )
        _trace_ime_capture_route(self, "hotkey_delivered", "delivered")

    def _voice_shortcut_press_delay_enabled(self, voice_slot: Optional[int]) -> bool:
        """Only an enabled, valid tap needs classification; PTT itself never does."""
        return (not self._voice_slot_is_plugin(voice_slot)
                and self._voice_current_tap_policy().enabled)

    def _ime_voice_classify_seconds(self) -> float:
        """Visible T only, distinct from capture init, 50ms settle and 300ms tail."""
        return self._voice_current_tap_policy().threshold_seconds

    def _voice_current_tap_policy(self):
        press = getattr(self, "_voice_press_snapshot", None)
        if press is not None and self._voice_mic_gesture_active:
            return press.policy
        return voice_gesture.VoiceTapPolicy(False, 0.0)

    def _voice_clock_now(self) -> float:
        return float(getattr(self, "_voice_event_clock", time.monotonic)())

    def _voice_record_press_decision(self, press) -> None:
        """Bounded gesture metadata only; never text, labels, chords or audio."""
        if press.decision_logged or press.up_at is None:
            return
        press.decision_logged = True
        is_tap = press.is_tap(self._voice_clock_now())
        if is_tap:
            voice_setup_verification.mark_press(self, press, voice_setup_verification.SHORT_PRESS)
        try:
            self._diagnostic_trace.emit(
                "voice_gesture_classified", **self._diagnostic_trace.current_context(),
                owner_id=id(press.owner),
                held_ms=round(press.duration(self._voice_clock_now()) * 1000),
                threshold_ms=round(press.policy.threshold_seconds * 1000),
                tap_enabled=press.policy.enabled,
                classification="tap" if is_tap else "hold",
                clock_source="physical" if press.physical_seen else "audio_fallback",
            )
        except Exception:
            pass

    def _arm_voice_shortcut_press_delay_locked(
        self, action: object, voice_slot: Optional[int]
    ) -> bool:
        """Arm only a real classifier; resource initialization never restarts T."""
        self._cancel_voice_shortcut_press_delay_locked()
        press = getattr(self, "_voice_press_snapshot", None)
        if press is None or not press.policy.enabled:
            return False  # programming error; PTT callers use the dedicated immediate path
        token = object()
        self._voice_delayed_press_action = action
        self._voice_delayed_press_slot = voice_slot
        self._voice_delayed_press_token = token
        self._voice_delayed_press_owner = press.owner
        delay_seconds = press.remaining(self._voice_clock_now())
        if delay_seconds <= 0.0:
            self._voice_shortcut_press_delay_elapsed_locked(token)
            return True
        try:
            timer = self._voice_delayed_press_timer_factory(
                delay_seconds,
                lambda token=token: self._voice_shortcut_press_delay_elapsed(token),
            )
            if isinstance(timer, threading.Thread):
                timer.daemon = True
            self._voice_delayed_press_timer = timer
            timer.start()
        except BaseException as exc:  # noqa: BLE001 - a real timer failure is fail-closed
            self._cancel_voice_shortcut_press_delay_locked()
            self._logger.warning(
                "voice shortcut press delay timer failed: error_type=%s", type(exc).__name__
            )
            return False
        return True

    def _cancel_voice_shortcut_press_delay_locked(self) -> None:
        timer = self._voice_delayed_press_timer
        self._voice_delayed_press_timer = None
        self._voice_delayed_press_token = None
        self._voice_delayed_press_action = None
        self._voice_delayed_press_slot = None
        self._voice_delayed_press_owner = None
        if timer is not None:
            cancel = getattr(timer, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except BaseException:  # noqa: BLE001 - token is already invalid
                    pass

    def _drop_voice_delayed_press_locked(self) -> None:
        """丢掉还没落地的那一次延迟按下：一个键都不发。

        短按（窗口内松手）、重新按下、清理和强制释放都走这里；已经落地的
        那一次由正常的松开路径收尾，不在这里处理。
        """

        if getattr(self, "_voice_network_wait", None) is not None:
            self._cancel_wetype_network_wait_locked()
        self._cancel_uncommitted_playback_unmute_locked()
        had_pending_press = self._voice_delayed_press_token is not None
        if self._ime_voice_session_needs_handoff_locked():
            # 上一轮已确认的投递必须送完。这里只丢掉还没落地的新按下分类。
            if had_pending_press:
                self._cancel_voice_shortcut_press_delay_locked()
                self._ime_voice_pending_confirm_action = None
                self._ime_voice_pending_confirm_slot = None
                self._ime_voice_pending_confirm_release = False
                self._ime_voice_capture_frames = []
                self._ime_voice_capture_samples = 0
                self._ime_voice_capture_pending = False
                self._ime_voice_capture_slot = None
            return
        had_capture = (
            self._ime_voice_capture_pending
            or self._ime_delivery_still_running_locked()
        )
        if not had_pending_press and not had_capture:
            return
        self._cancel_voice_shortcut_press_delay_locked()
        self._cancel_ime_voice_capture_locked("delayed press dropped")
        if had_pending_press:
            self._voice_shortcut.controller.cancel_pending()

    def _voice_shortcut_press_delay_elapsed(self, token: object) -> None:
        """窗口走完用户还按着：这才下发这一次按键。"""

        with self._voice_shortcut.lock:
            self._voice_shortcut_press_delay_elapsed_locked(token)

    def _voice_shortcut_press_delay_elapsed_locked(self, token: object) -> None:
        """Consume classifier expiry while the caller owns the shortcut lock."""
        if token is not self._voice_delayed_press_token:
            return
        press = getattr(self, "_voice_press_snapshot", None)
        if press is None or press.owner is not self._voice_delayed_press_owner:
            return
        if press.up_at is not None and press.is_tap(self._voice_clock_now()):
            # Physical up wins even when processing/timer execution was delayed.
            return
        if press.remaining(self._voice_clock_now()) > 0.0:
            # A spuriously early callback is not evidence that T elapsed.
            self._arm_voice_shortcut_press_delay_locked(
                self._voice_delayed_press_action, self._voice_delayed_press_slot
            )
            return
        action = self._voice_delayed_press_action
        voice_slot = self._voice_delayed_press_slot
        self._voice_delayed_press_token = None
        self._voice_delayed_press_timer = None
        self._voice_delayed_press_action = None
        self._voice_delayed_press_slot = None
        self._voice_delayed_press_owner = None
        if action is None:
            return
        if callable(action):
            action()
            return
        plugin = getattr(self, "_wetype_auto", None)
        if plugin:
            plugin.classified()
        if self._ime_voice_session_needs_handoff_locked():
            self._ime_voice_pending_confirm_action = action
            self._ime_voice_pending_confirm_slot = voice_slot
            self._ime_voice_pending_confirm_release = False
            self._logger.info(
                "ime voice new hold confirmed; waiting for previous output+KEY_UP: slot=%s",
                voice_slot,
            )
            return
        if (not (plugin and plugin.armed)
                and getattr(self, "_voice_network_monitor", None) is not None
                and not self._wetype_network_allows_delivery_locked(voice_slot, prepared=True)):
            return
        if self._ime_voice_handoff_pending:
            # The old tail completed during classification. This press skipped
            # preparation at button-down, so restore the normal pre-key order.
            self._begin_playback_unmute_locked()
            if self._apply_ime_capture_switch_locked() is False:
                self._cancel_uncommitted_playback_unmute_locked()
        if plugin and plugin.confirm(voice_slot):
            press.hold_sent = True  # Classification is complete, PCM delivery is deferred.
            return
        self._switch_voice_tsf_locked(voice_slot)
        if not self._deliver_playback_unmute_hotkey_locked(
            lambda: self._voice_shortcut.apply(
                action,
                voice_slot=voice_slot,
                inject_mode=self._voice_slot_inject_mode(voice_slot),
            )
        ):
            if plugin:
                plugin.original_failed()
            self._voice_focus_before = None
            self._voice_focus_provider = ""
            self._voice_focus_submit_method = ""
            voice_setup_verification.mark_press(self, press, voice_setup_verification.HOTKEY_FAILED)
            self._voice_shortcut.controller.cancel_pending()
            self._cancel_ime_voice_capture_locked(
                "delayed voice shortcut press delivery failed"
            )
            # 设备话筒在按下时已经开了：这条路径必须把它一起收干净。
            self._force_voice_hold_release_locked(
                "delayed voice shortcut press delivery failed",
                reconnect=False,
            )
            return
        press.hold_sent = True
        log_target = getattr(self, "_log_voice_hotkey_injection_target_locked", None)
        if callable(log_target):
            log_target(self._voice_slot_inject_mode(voice_slot))
        self._diagnostic_trace.emit(
            "hotkey_sent",
            **self._diagnostic_trace.current_context(),
            backend=_VOICE_HOTKEY_BACKEND_MARKED,
        )
        if not self._arm_voice_hold_watchdog_locked():
            self._cancel_ime_voice_capture_locked(
                "voice hold safety timer unavailable after classify"
            )
            self._force_voice_hold_release_locked(
                "voice shortcut edge safety timer unavailable"
            )
            return
        started = self._begin_ime_voice_delivery_locked(voice_slot)
        self._logger.info(
            "voice shortcut press delivered after classify: slot=%s delivery=%s",
            voice_slot,
            started,
        )


    def _apply_cycled_voice_slot_hotkey_locked(self, slot: int) -> None:
        """Arm the selected slot without replacing a live shortcut owner."""

        if (
            not self._voice_settings_idle_locked()
            or self._voice_delayed_press_token is not None
            or self._ime_capture_snapshot is not None
            or self._ime_voice_should_classify_during_release_locked()
        ):
            # The cursor already records the new selection. The next mic
            # gesture resolves and arms that slot through mapping preparation.
            # Keep the old controller and hotkey for its matching KEY_UP.
            return
        text = self._voice_hotkey_text_for_slot(slot)
        if not text:
            if self._voice_shortcut.hotkey is not None:
                self._clear_voice_hotkey_locked()
            return
        try:
            voice_hotkey = hotkey.HotkeySpec.parse(text)
        except hotkey.HotkeyParseError:
            self._logger.warning(
                "voice cycle ignored invalid shortcut for slot=%s: %s",
                slot,
                text,
            )
            return
        if voice_hotkey != self._voice_shortcut.hotkey:
            self._apply_voice_settings_locked(voice_hotkey, update_config=False)

    def _handle_voice_short_tap_locked(self, reason: str) -> None:
        """One physical mic short press: switch the active voice mode.

        短按（延迟窗口内松手）一个键都不发，所以这里只推进循环游标并提示
        气泡。
        """

        if not self._voice_cycle_enabled():
            return
        self._run_voice_short_tap_cycle_locked(reason)

    def _run_voice_short_tap_cycle_locked(self, reason: str) -> None:
        current = self._active_voice_slot()
        slot = self._advance_voice_cycle_slot_locked()
        if slot is None:
            return
        if slot == current:
            self._logger.info(
                "voice short press left the working key unchanged: "
                "no other usable voice key to switch to; showing current mode; reason=%s slot=%s",
                reason,
                slot,
            )
            self._show_voice_mode_toast(slot, fallback_name=f"语音键 {slot}")
            return
        applier = getattr(self, "_apply_cycled_voice_slot_hotkey_locked", None)
        if callable(applier):
            applier(slot)
        self._show_voice_mode_toast(slot)
        setter = getattr(self, "_set_runtime_voice_active_slot", None)
        if callable(setter):
            setter(slot)
        self._logger.info(
            "voice mode switched by short press: slot=%s reason=%s",
            slot,
            reason,
        )

    def _end_latched_voice_session_for_cycle_locked(self) -> None:
        """Close a latched mic session because the user switched voice mode.

        唯一那一次按键在按下时就排好延迟下发、松手时收尾，所以这里不再发
        边沿，只把 PCM 转发、本机采集和设备话筒收干净，再落掉锁存。
        """

        if not self._voice_gesture.latched:
            return
        self._voice_pcm_forwarding_enabled = False
        self._set_runtime_voice_active(False)
        self._stop_local_voice_capture_locked()
        try:
            if self._ble_session is not None:
                self._ble_session.send_mic_close_threadsafe()
        except BaseException as exc:  # noqa: BLE001 - never trap input
            self._logger.warning(
                "voice mode switch MIC_CLOSE failed: error_type=%s",
                type(exc).__name__,
            )
        self._voice_mic_gesture_sources_down.clear()
        self._finish_voice_mic_gesture()
        self._logger.info("voice mic tap latch released by mode switch")

    def _handle_extra_voice_key_edge(
        self,
        button_id: str,
        action: key_mapping.ButtonAction,
        is_pressed: bool,
    ) -> None:
        """Run the full voice pipeline for a voice slot on a non-microphone key.

        Extra voice slots (语音二/语音三) bound to a remote button have to open
        the RC003 device microphone themselves: unlike the physical mic button
        the device does not start streaming on its own for these keys, so the
        host requests MIC_OPEN and enables PCM forwarding in addition to
        replaying the slot's configured host shortcut. The press/release
        behaviour therefore matches the physical mic button, which is what lets
        a single remote drive several external voice programs.
        """

        slot = key_mapping.voice_slot_for_action(action)
        if slot is None:
            return
        if not self._voice_slot_uses_local_microphone(slot):
            # 模式1 只认遥控器话筒键：其它按键上的语音槽不生效，界面也会
            # 提示用户改用模式2。
            self._logger.info(
                "extra voice key ignored in remote-microphone mode: "
                "button=%s slot=%s",
                button_id,
                slot,
            )
            return
        gesture = self._extra_voice_gestures.get(slot)
        if gesture is None:
            gesture = voice_gesture.VoiceGestureLatch(
                tap_max_seconds=_VOICE_TAP_MAX_SECONDS
            )
            self._extra_voice_gestures[slot] = gesture
        with self._voice_shortcut.lock:
            if is_pressed:
                self._voice_shortcut_physical_sources_down.add(button_id)
            else:
                self._voice_shortcut_physical_sources_down.discard(button_id)
            if self._extra_voice_slot_close_pending == slot:
                if not is_pressed:
                    self._voice_shortcut_physical_sources_down.discard(button_id)
                    self._extra_voice_slot_close_pending = None
                    self._release_voice_shortcut_edge_locked(
                        "extra voice key second tap release"
                    )
                return
            if gesture.latched:
                if is_pressed:
                    if gesture.on_press() == voice_gesture.VoiceGestureDecision.CLOSE:
                        self._extra_voice_slot_close_pending = slot
                        self._press_voice_shortcut_edge_locked(slot, closing=True)
                        self._voice_pcm_forwarding_enabled = False
                        self._set_runtime_voice_active(False)
                        self._stop_local_voice_capture_locked()
                        if (
                            self._ble_session is not None
                            and not self._voice_slot_uses_local_microphone(slot)
                        ):
                            self._ble_session.send_mic_close_threadsafe()
                        self._logger.info(
                            "extra voice key tap latch released: button=%s slot=%s",
                            button_id,
                            slot,
                        )
                elif self._extra_voice_slot_active == slot:
                    self._extra_voice_slot_active = None
                    self._release_voice_shortcut_edge_locked(
                        "extra voice key second tap release"
                    )
                return
            if is_pressed:
                if self._extra_voice_slot_active == slot:
                    return
                if self._extra_voice_slot_active is not None:
                    self._logger.info(
                        "extra voice key ignored: another extra slot is active; "
                        "button=%s slot=%s active_slot=%s",
                        button_id,
                        slot,
                        self._extra_voice_slot_active,
                    )
                    return
                if self._voice_shortcut.controller.active:
                    if self._plugin_voice_injected_tokens is not None:
                        # 同话筒键：上次插件按键的抬起丢了，先补抬起再重来。
                        self._logger.info(
                            "plugin voice session stale; force releasing before "
                            "extra voice press"
                        )
                        self._force_release_plugin_voice_tokens_locked(
                            "stale plugin session on extra voice press"
                        )
                        self._voice_shortcut.controller.reset()
                        gesture.reset()
                    else:
                        self._logger.info(
                            "extra voice key ignored: hold session already active; "
                            "button=%s slot=%s",
                            button_id,
                            slot,
                        )
                        return
                if not self._prepare_voice_mapping_locked(
                    button_id,
                    action,
                    # A latched mic tap keeps the device stream open without
                    # holding any host shortcut, so this deliberate extra-key
                    # press may still take the mapping over.
                    allow_latched_stream_takeover=True,
                ):
                    return
                self._voice_ignore_audio_start_until_physical_down = False
                if not self._handle_mic_button_pressed(
                    # A latched mic tap already keeps the device stream open;
                    # asking for another MIC_OPEN would restart it under the
                    # latched session.
                    send_device_open=not self._voice_gesture.latched,
                    voice_slot=slot,
                    extra_button=button_id,
                ):
                    self._voice_shortcut_physical_sources_down.discard(button_id)
                    self._logger.info(
                        "extra voice key ignored: voice pipeline failed to open "
                        "the microphone; button=%s slot=%s",
                        button_id,
                        slot,
                    )
                    return
                self._extra_voice_slot_active = slot
                gesture.on_press()
                self._logger.info(
                    "extra voice key pressed: button=%s slot=%s", button_id, slot
                )
                return
            if self._extra_voice_slot_active != slot:
                return
            decision = gesture.on_release()
            if decision == voice_gesture.VoiceGestureDecision.LATCH:
                # 点按不锁存：丢掉缓冲并只切槽，与话筒键的统一语义一致。
                decision = voice_gesture.VoiceGestureDecision.CLOSE
                gesture.reset()
            released = self._release_voice_shortcut_edge_locked(
                "extra voice key release"
            )
            if decision == voice_gesture.VoiceGestureDecision.LATCH:
                self._extra_voice_slot_active = None
                # A tap keeps the microphone open until the same key is tapped
                # again. The host shortcut already got one complete
                # press/release pair, so the input method saw a real short
                # press; the device stream has to stay - or come back - open
                # underneath it. Without this the tap latch looked latched but
                # forwarded nothing, because the device had already dropped its
                # short stream while the key was still down.
                self._voice_pcm_forwarding_enabled = True
                self._set_runtime_voice_active(True)
                self._set_runtime_voice_result(
                    bridge_runtime_status.VOICE_RUNTIME_ACTIVE
                )
                if (
                    not self._voice_audio_stream_active
                    and not self._voice_slot_uses_local_microphone(slot)
                ):
                    try:
                        if self._ble_session is not None:
                            self._ble_session.send_mic_open_threadsafe()
                    except BaseException as exc:  # noqa: BLE001 - never trap input
                        self._logger.warning(
                            "extra voice tap latch MIC_OPEN failed: "
                            "error_type=%s",
                            type(exc).__name__,
                        )
                self._logger.info(
                    "extra voice key tap latched: button=%s slot=%s",
                    button_id,
                    slot,
                )
                return
            self._extra_voice_slot_active = None
            if self._voice_gesture.latched:
                # A latched mic tap still owns the open microphone, so this
                # extra shortcut must not close the stream under it.
                self._voice_pcm_forwarding_enabled = True
                self._set_runtime_voice_active(True)
                self._logger.info(
                    "extra voice key released with mic latch open: button=%s slot=%s",
                    button_id,
                    slot,
                )
                return
            self._voice_pcm_forwarding_enabled = False
            self._set_runtime_voice_active(False)
            self._stop_local_voice_capture_locked()
            if (
                released
                and self._ble_session is not None
                and not self._voice_slot_uses_local_microphone(slot)
            ):
                self._ble_session.send_mic_close_threadsafe()
            self._logger.info(
                "extra voice key released: button=%s slot=%s", button_id, slot
            )

    def _begin_voice_mic_gesture(
        self, source: str, *, physical_down: bool = False
    ) -> bool:
        """Claim one physical mic press for its first arriving event source.

        The caller holds ``_voice_trigger_lock``. Later sources are recorded
        for release tracking but must not toggle the host voice state again.
        """

        if self._voice_mic_gesture_active and physical_down:
            # A matched physical up ends ownership even when paced preroll
            # defers finishing the old gesture. A later physical down needs a
            # fresh snapshot: attaching it to the released owner makes its up
            # fail the admission owner check and leaves the host chord held.
            # Only detach the latch; committed PCM and the old KEY_UP debt
            # still belong to the existing serialized IME handoff.
            with self._voice_edge_condition:
                prior = getattr(self, "_voice_press_snapshot", None)
                edges = getattr(self, "_voice_event_edges", None)
                new_physical_press = (
                    prior is not None and prior.physical_seen
                    and prior.up_at is not None and edges is not None
                    and edges.owner is not prior.owner
                    and edges.down_at >= prior.up_at
                )
            if new_physical_press:
                self._release_voice_mic_gesture_latch_locked()
                self._logger.info(
                    "voice released owner detached for new physical press: source=%s", source
                )

        if self._voice_mic_gesture_active:
            if physical_down:
                press = getattr(self, "_voice_press_snapshot", None)
                if press is not None and not press.physical_seen:
                    # ATVV audio may arrive first. Its timestamp is only a
                    # fallback, never the authoritative physical hold origin.
                    previous_owner = press.owner
                    observed = getattr(self, "_voice_event_observed_at", None)
                    with self._voice_edge_condition:
                        edges = self._voice_event_edges
                        press.down_at = edges.down_at if edges is not None else (
                            self._voice_clock_now() if observed is None else float(observed))
                        if edges is not None:
                            edges.attached = True
                            press.owner = edges.owner
                            press.up_at = edges.up_at
                        press.physical_seen = True
                    candidate = getattr(self, "_realtime_rc003", None)
                    if (candidate is not None and not candidate.closed
                            and candidate.press_owner is previous_owner):
                        # Audio/ATVV first and HID later are the same source
                        # owner; the physical release must still reach its job.
                        candidate.press_owner = press.owner
                    drop_baseline = getattr(self, "_realtime_rc003_drop_baseline", None)
                    if drop_baseline is not None and drop_baseline[0] is previous_owner:
                        self._realtime_rc003_drop_baseline = (
                            press.owner, drop_baseline[1], drop_baseline[2],
                        )
                    playback = getattr(self, "_physical_playback_authority", None)
                    if playback is not None and press.owner is not previous_owner:
                        generation = self._playback_unmute_generation
                        if playback.permits(previous_owner, generation):
                            # Keep the baseline taken before the hotkey when the
                            # same gesture adopts its physical edge identity.
                            released = press.up_at is not None
                            if not released and playback.arm(press.owner, generation):
                                self._logger.info("playback unmute physical_owner_adopted")
                            else:
                                self._revoke_physical_playback_locked(previous_owner)
                                if released:
                                    self._revoke_physical_playback_locked(press.owner)
                    if (self._voice_delayed_press_token is not None
                            and not press.hold_sent):
                        self._arm_voice_shortcut_press_delay_locked(
                            self._voice_delayed_press_action, self._voice_delayed_press_slot
                        )
                voice_setup_verification.observe_press(self, press)
                self._voice_mic_gesture_physical_seen = True
                self._voice_mic_gesture_sources_down.add(source)
                if source == "hid_tap":
                    self._voice_mic_gesture_direct_hid_seen = True
            return False
        policy = config.voice_tap_policy(self._config, self._bindings)
        observed = getattr(self, "_voice_event_observed_at", None) if physical_down else None
        with self._voice_edge_condition:
            edges = self._voice_event_edges if physical_down else None
            self._voice_press_snapshot = voice_gesture.VoicePressSnapshot(
                policy, edges.down_at if edges is not None else (
                    self._voice_clock_now() if observed is None else float(observed)),
                physical_seen=physical_down,
            )
            if edges is not None:
                edges.attached = True
                self._voice_press_snapshot.owner = edges.owner
                self._voice_press_snapshot.up_at = edges.up_at
        try:
            if policy.conflict:
                self._logger.warning(
                    "voice tap configuration conflict: enabled tap with T=0; immediate PTT, tap suppressed"
                )
            self._logger.info(
                "voice gesture policy: tap_enabled=%s threshold_ms=%s owner=%s clock_source=%s",
                policy.enabled, round(policy.threshold_seconds * 1000),
                id(self._voice_press_snapshot.owner), "physical" if physical_down else "audio_fallback",
            )
            self._diagnostic_trace.emit(
                "voice_gesture_policy", **self._diagnostic_trace.current_context(),
                tap_enabled=policy.enabled,
                threshold_ms=round(policy.threshold_seconds * 1000),
                owner_id=id(self._voice_press_snapshot.owner),
                clock_source="physical" if physical_down else "audio_fallback",
            )
        except Exception:  # Diagnostic metadata must never block the gesture.
            pass
        self._voice_mic_gesture_active = True
        self._voice_mic_gesture_audio_started = source == "audio_started"
        self._voice_mic_gesture_audio_stopped = False
        self._voice_mic_gesture_physical_seen = physical_down
        self._voice_mic_gesture_hid_released = False
        self._voice_mic_gesture_direct_hid_seen = (
            physical_down and source == "hid_tap"
        )
        self._voice_mic_gesture_sources_down = {source} if physical_down else set()
        if physical_down or source in {"atvv", "audio_started"}:
            voice_setup_verification.observe_press(
                self, self._voice_press_snapshot, source="physical" if physical_down else source
            )
        return True

    def _release_voice_mic_gesture_latch_locked(self, *, reset_gesture: bool = True) -> None:
        """Clear the physical latch without cancelling IME delivery or KEY_UP debt."""

        self._cancel_voice_hold_watchdog_locked()
        if reset_gesture:
            self._voice_gesture.reset()
        self._voice_mic_gesture_active = False
        self._voice_mic_gesture_audio_started = False
        self._voice_mic_gesture_audio_stopped = False
        self._voice_mic_gesture_physical_seen = False
        # Keep hid_released so leftover usage cannot look like "still down".
        self._voice_mic_gesture_hid_released = True
        self._voice_mic_gesture_direct_hid_seen = False
        self._voice_mic_gesture_sources_down.clear()

    def _finish_voice_mic_gesture(
        self, *, reset_gesture: bool = True, force: bool = False
    ) -> None:
        """Release the current cross-source mic gesture latch.

        ``reset_gesture=False`` keeps a just-latched tap alive across the
        physical release so the next tap can close the session.
        ``force=True`` clears a leftover latch after the release tail so a
        later press cannot stay ignored forever.
        """

        if not force and self._should_defer_ime_key_up_locked():
            # 松手时预卷还在按实时节奏写入：不要丢掉缓冲，也不要先抬
            # 看门狗；KEY_UP 会在预卷结束后补上。
            self._logger.info("ime voice preroll still running; defer gesture finish")
            return
        if not force and self._ime_voice_key_up_after_preroll:
            # Preroll is done; only KEY_UP is still owed through the tail.
            # Clear the gesture latch so a new press can be classified, but
            # keep the host-key debt and do not discard committed audio.
            self._logger.info(
                "ime voice key-up still owed after preroll; finishing gesture latch"
            )
            self._release_voice_mic_gesture_latch_locked(reset_gesture=reset_gesture)
            return
        self._cancel_voice_hold_watchdog_locked()
        self._cancel_ime_voice_capture_locked("mic gesture finished")
        if reset_gesture:
            self._voice_gesture.reset()
        self._voice_mic_gesture_active = False
        self._voice_mic_gesture_audio_started = False
        self._voice_mic_gesture_audio_stopped = False
        self._voice_mic_gesture_physical_seen = False
        self._voice_mic_gesture_hid_released = False
        self._voice_mic_gesture_direct_hid_seen = False
        self._voice_mic_gesture_sources_down.clear()

    def _cancel_voice_hold_watchdog_locked(self) -> None:
        timer = self._voice_hold_watchdog_timer
        self._voice_hold_watchdog_timer = None
        self._voice_hold_watchdog_token = None
        if timer is not None:
            cancel = getattr(timer, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except BaseException as exc:  # noqa: BLE001 - token is already invalid
                    self._logger.warning(
                        "voice hold safety timer cancel failed: error_type=%s",
                        type(exc).__name__,
                    )

    def _arm_voice_hold_watchdog_locked(self) -> bool:
        self._cancel_voice_hold_watchdog_locked()
        token = object()
        try:
            timer = self._voice_hold_watchdog_timer_factory(
                _VOICE_HOLD_SAFETY_SECONDS,
                lambda token=token: self._voice_hold_watchdog_expired(token),
            )
            if isinstance(timer, threading.Thread):
                timer.daemon = True
            self._voice_hold_watchdog_token = token
            self._voice_hold_watchdog_timer = timer
            timer.start()
        except BaseException as exc:  # noqa: BLE001 - never leave the host key held
            if self._voice_hold_watchdog_token is token:
                self._cancel_voice_hold_watchdog_locked()
            self._logger.error(
                "voice hold safety timer failed to start: error_type=%s",
                type(exc).__name__,
            )
            return False
        return True

    def _force_voice_hold_release_locked(
        self,
        reason: str,
        *,
        reconnect: bool = True,
    ) -> bool:
        candidate = getattr(self, "_realtime_rc003", None)
        if candidate is not None and not candidate.closed:
            candidate.cancel("voice_forced_stop")
            self._voice_shortcut.controller.cancel_pending()
        if reconnect:
            # The watchdog owns the end of the current BLE attempt. Invalidate
            # every callback already queued by that session before releasing
            # the host key; reconnect publishes a fresh generation.
            self._accept_ble_events = False
            self._ble_callback_generation += 1
        self._voice_pcm_forwarding_enabled = False
        self._voice_audio_stream_active = False
        self._voice_audio_stop_processed = True
        self._voice_raw_input_trigger_pending = False
        self._voice_audio_start_fallback_pending = False
        self._stop_local_voice_capture_locked()
        self._voice_mic_gesture_sources_down.clear()
        self._voice_shortcut_physical_sources_down.clear()
        self._voice_mic_gesture_hid_released = True
        self._cancel_ime_voice_release_tail_locked()

        self._drop_voice_delayed_press_locked()
        press = getattr(self, "_voice_press_snapshot", None)
        self._revoke_physical_playback_locked(
            getattr(press, "owner", None) if press is not None else None
        )
        self._stop_committed_playback_unmute_locked()
        action = self._voice_shortcut.controller.reset()
        released = True
        if action is not None:
            released = self._voice_shortcut.apply(action)
            if not released:
                self._voice_shortcut.controller.restore_pending(action)
        elif self._voice_shortcut.pending_tokens is not None:
            released = self._voice_shortcut.release_pending()
        # 插件快捷键不经过音频事件，兜底补一条抬起。
        self._force_release_plugin_voice_tokens_locked(reason)

        self._finish_voice_mic_gesture()
        self._extra_voice_slot_active = None
        self._extra_voice_slot_close_pending = None
        for gesture in self._extra_voice_gestures.values():
            gesture.reset()
        if released:
            self._restore_ime_capture_switch_locked()
            self._set_runtime_voice_active(False)
            self._log_voice_submission_observation()
            self._finish_voice_diagnostic_attempt(
                "unknown",
                reason="forced_host_release",
            )
            self._apply_pending_voice_settings_if_idle_locked()
        else:
            self._logger.error(
                "%s; %s will retry the host release",
                reason,
                "reconnect cleanup" if reconnect else "the safety timer",
            )
        try:
            if self._ble_session is not None:
                self._ble_session.send_mic_close_threadsafe()
        except BaseException as exc:  # noqa: BLE001 - reconnect must still run
            self._logger.warning(
                "voice hold safety MIC_CLOSE failed: error_type=%s",
                type(exc).__name__,
            )
        finally:
            if reconnect:
                self._supervisor.request_reconnect()
        return released

    def _voice_hold_watchdog_expired(self, token: object) -> None:
        with self._voice_shortcut.lock:
            if self._voice_hold_watchdog_token is not token:
                return
            self._voice_hold_watchdog_timer = None
            self._voice_hold_watchdog_token = None
            if not self._voice_shortcut.controller.active and self._voice_shortcut.pending_tokens is None:
                return

            self._force_voice_hold_release_locked("voice hold safety release failed")
            self._logger.warning(
                "voice hold exceeded %.0fs; forced host release and reconnect",
                _VOICE_HOLD_SAFETY_SECONDS,
            )

    def _rollover_completed_voice_mic_gesture_locked(self, next_source: str) -> bool:
        """Detach stale sources once a matched HID release proves a new press."""

        if not (
            self._voice_mic_gesture_active
            and not self._voice_shortcut.controller.active
            and self._voice_mic_gesture_hid_released
        ):
            return False
        stale_sources = sorted(self._voice_mic_gesture_sources_down)
        self._finish_voice_mic_gesture()
        self._logger.info(
            "voice completed gesture rolled over for new source=%s; "
            "detached late duplicate sources=%s",
            next_source,
            stale_sources,
        )
        return True

    def _release_voice_shortcut_edge_locked(
        self,
        reason: str,
        *,
        inject_mode: Optional[str] = None,
    ) -> bool:
        press = getattr(self, "_voice_press_snapshot", None)
        if (press is not None and self._voice_mic_gesture_active and press.up_at is None):
            if self._physical_voice_button_is_down_locked():
                # Audio-stop/old fallback is not a physical release of this owner.
                return True
            press.release(self._voice_clock_now())
            self._revoke_physical_playback_locked(getattr(press, "owner", None))
        elif (
            press is not None
            and getattr(press, "up_at", None) is not None
            and not self._physical_voice_button_is_down_locked()
        ):
            self._revoke_physical_playback_locked(getattr(press, "owner", None))
        candidate = getattr(self, "_realtime_rc003", None)
        if (candidate is not None and not candidate.closed
                and candidate.press_owner is getattr(press, "owner", None)):
            candidate.release()
            self._voice_shortcut.controller.cancel_pending()
            return True
        if self._voice_delayed_press_token is not None:
            press = getattr(self, "_voice_press_snapshot", None)
            now = self._voice_clock_now()
            if press is not None and not press.is_tap(now):
                # >=T remains hold when the timer thread/initialization ran late.
                self._voice_shortcut_press_delay_elapsed_locked(self._voice_delayed_press_token)
            else:
                self._drop_voice_delayed_press_locked()
                self._cancel_voice_hold_watchdog_locked()
                self._logger.info("voice shortcut press dropped inside the tap window: %s", reason)
                self._restore_ime_capture_switch_locked()
                return True
        plugin = getattr(self, "_wetype_auto", None)
        if plugin:
            draft = self._wetype_continuation_press_locked()
            if (draft is not None and draft.press.up_at is not None
                    or not self._physical_voice_button_is_down_locked()):
                plugin.physical_released()
        if self._ime_voice_pending_confirm_action is not None:
            self._ime_voice_pending_confirm_release = True
        plugin_session_active = (
            self._plugin_voice_audio_active
            or self._plugin_voice_capture_pending
            or self._plugin_voice_press_token is not None
            or self._plugin_voice_injected_tokens is not None
        )
        if not plugin_session_active:
            if self._defer_ime_key_up_if_needed_locked(reason):
                # 缓存前缀还没按实时节奏送完：先不抬键，否则输入法会在听到
                # 开头之前就结束按住说话。重复的松开（音频停再 HID，或相反）
                # 也必须继续延期，不能因为标志已是 True 就立刻 KEY_UP。
                return True
            if (
                self._ime_voice_should_flush_before_key_up_locked()
                or self._ime_voice_should_release_tail_locked()
            ):
                self._schedule_ime_output_flush_then_key_up_locked(reason)
                return True
        action = self._voice_shortcut.controller.on_mic_button_released()
        if action is None:
            self._cancel_voice_hold_watchdog_locked()
            # 插件模式没有音频停止事件兜底，这里补一条抬起，防止键卡住。
            self._force_release_plugin_voice_tokens_locked(reason)
            if getattr(self, "_ime_capture_restore_timer", None) is None:
                self._restore_ime_capture_switch_locked()
            self._mark_ime_voice_release_debounce_locked()
            return True
        if self._voice_shortcut.apply(action, inject_mode=inject_mode):
            self._plugin_voice_injected_tokens = None
            self._cancel_voice_hold_watchdog_locked()
            self._logger.info("voice shortcut edge released on %s", reason)
            self._restore_ime_capture_switch_locked()
            self._mark_ime_voice_release_debounce_locked()
            return True
        self._voice_shortcut.controller.restore_pending(action)
        self._set_runtime_voice_result(
            bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED
        )
        self._logger.info(
            "voice shortcut edge release failed on %s; state retained, requesting reconnect",
            reason,
        )
        self._supervisor.request_reconnect()
        return False

    def _close_latched_voice_session_locked(self, reason: str) -> None:
        """End a latched tap session from a second physical mic tap.

        The caller holds ``_voice_trigger_lock``. The second tap still replays
        its own host edge so the input method sees a fresh press, then PCM
        forwarding stops, the device microphone is closed and the latch is
        dropped so the following tap starts a clean session.
        """

        voice_slot = self._active_rc003_voice_slot()
        self._press_voice_shortcut_edge_locked(voice_slot, closing=True)
        self._voice_pcm_forwarding_enabled = False
        self._set_runtime_voice_active(False)
        self._stop_local_voice_capture_locked()
        try:
            if self._ble_session is not None:
                self._ble_session.send_mic_close_threadsafe()
        except BaseException as exc:  # noqa: BLE001 - never trap input
            self._logger.warning(
                "voice tap latch MIC_CLOSE failed: error_type=%s",
                type(exc).__name__,
            )
        self._voice_mic_gesture_sources_down.clear()
        self._finish_voice_mic_gesture()
        if self._voice_shortcut.controller.active:
            self._arm_voice_hold_watchdog_locked()
        self._logger.info("voice mic tap latch released by %s", reason)

    def _release_hold_voice_on_physical_release_locked(
        self,
        reason: str,
    ) -> bool:
        """Release HOLD shortcuts without depending solely on AUDIO_STOP."""

        if not self._physical_voice_button_is_down_locked():
            press = getattr(self, "_voice_press_snapshot", None)
            self._revoke_physical_playback_locked(
                getattr(press, "owner", None) if press is not None else None
            )
        if self._voice_delayed_press_token is not None:
            # 取消/清理路径也一样：还没落地的按键整记作废，不发任何键。
            self._drop_voice_delayed_press_locked()
            self._cancel_voice_hold_watchdog_locked()
            self._restore_ime_capture_switch_locked()
            return True
        if self._ime_voice_pending_confirm_action is not None:
            self._ime_voice_pending_confirm_release = True
        if self._defer_ime_key_up_if_needed_locked(reason):
            return True
        if (
            self._ime_voice_should_flush_before_key_up_locked()
            or self._ime_voice_should_release_tail_locked()
        ):
            self._schedule_ime_output_flush_then_key_up_locked(reason)
            return True
        action = self._voice_shortcut.controller.on_mic_button_released()
        if action is None:
            self._cancel_voice_hold_watchdog_locked()
            if getattr(self, "_ime_capture_restore_timer", None) is None:
                self._restore_ime_capture_switch_locked()
            self._mark_ime_voice_release_debounce_locked()
            return True
        self._voice_raw_input_trigger_pending = False
        self._voice_audio_start_fallback_pending = False
        self._voice_pcm_forwarding_enabled = False
        if self._voice_shortcut.apply(action):
            self._cancel_voice_hold_watchdog_locked()
            self._logger.info("voice hold hotkey released on %s", reason)
            self._restore_ime_capture_switch_locked()
            self._mark_ime_voice_release_debounce_locked()
            if not self._voice_audio_stream_active:
                self._set_runtime_voice_active(False)
                self._set_runtime_voice_result(
                    bridge_runtime_status.VOICE_RUNTIME_AUDIO_EMPTY
                )
                self._log_voice_submission_observation()
                self._finish_voice_diagnostic_attempt(
                    "unknown",
                    reason="physical_release_without_audio_stop",
                    audio_signal=False,
                )
            return True

        self._voice_shortcut.controller.restore_pending(action)
        self._set_runtime_voice_result(
            bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED
        )
        self._logger.info(
            "voice hold hotkey release failed on %s; state retained, "
            "requesting reconnect",
            reason,
        )
        self._supervisor.request_reconnect()
        return False

    def _reset_key_detection_mic_gesture_locked(self) -> None:
        self._key_detection_mic_gesture_active = False
        self._key_detection_mic_gesture_started_at = 0.0
        self._key_detection_mic_release_deadline = None
        self._key_detection_mic_audio_started = False
        self._key_detection_mic_sources_down.clear()

    def _expire_key_detection_mic_gesture_locked(self, now: float) -> None:
        if not self._key_detection_mic_gesture_active:
            return
        release_deadline = self._key_detection_mic_release_deadline
        hard_deadline = (
            self._key_detection_mic_gesture_started_at
            + _KEY_DETECTION_MIC_MAX_SECONDS
        )
        if (release_deadline is not None and now >= release_deadline) or (
            now >= hard_deadline
        ):
            self._reset_key_detection_mic_gesture_locked()

    def _handle_key_detection_mic_event(
        self,
        event_kind: str,
        source: str,
    ) -> Tuple[bool, bool]:
        """Capture or suppress one source from a detected physical mic press.

        A single RC003 mic gesture is reported by multiple independent paths.
        The key-detection request disappears as soon as the first path claims
        it, so a short in-process latch must keep later paths from entering the
        normal voice state machine. Returns ``(handled, newly_captured)``.
        """

        now = time.monotonic()
        starts_gesture = event_kind in {
            "physical_down",
            "atvv_press",
            "audio_started",
        }
        with self._voice_shortcut.lock:
            # A detection request may appear while a real voice press is still
            # active. Its late HID/F5/audio edges belong to that owned press and
            # must remain available to close the host shortcut. Leave the
            # request pending for the next independent press instead.
            if self._voice_mic_gesture_active:
                return False, False
            with self._key_detection_mic_lock:
                self._expire_key_detection_mic_gesture_locked(now)
                newly_captured = False
                if not self._key_detection_mic_gesture_active:
                    if not starts_gesture:
                        return False, False
                    try:
                        newly_captured = key_detection_bridge.publish_next_button(
                            self._config_root,
                            "mic",
                        )
                    except OSError as exc:
                        self._logger.warning("key detection IPC unavailable: %s", exc)
                        return False, False
                    if not newly_captured:
                        return False, False
                    self._key_detection_mic_gesture_active = True
                    self._key_detection_mic_gesture_started_at = now

                if event_kind == "physical_down":
                    self._key_detection_mic_sources_down.add(source)
                    self._key_detection_mic_release_deadline = None
                elif event_kind == "physical_up":
                    self._key_detection_mic_sources_down.discard(source)
                    if (
                        not self._key_detection_mic_sources_down
                        and not self._key_detection_mic_audio_started
                    ):
                        self._key_detection_mic_release_deadline = (
                            now + _KEY_DETECTION_MIC_RELEASE_GRACE_SECONDS
                        )
                elif event_kind == "audio_started":
                    self._key_detection_mic_audio_started = True
                    self._key_detection_mic_release_deadline = None
                elif event_kind == "audio_stopped":
                    self._key_detection_mic_audio_started = False
                    if not self._key_detection_mic_sources_down:
                        self._key_detection_mic_release_deadline = (
                            now + _KEY_DETECTION_MIC_RELEASE_GRACE_SECONDS
                        )
                elif not self._key_detection_mic_sources_down:
                    # MicButtonPressed has no matching release opcode. Give the
                    # physical/audio paths time to join, then let a future press
                    # through even if neither companion event ever arrives.
                    self._key_detection_mic_release_deadline = (
                        now + _KEY_DETECTION_MIC_RELEASE_GRACE_SECONDS
                    )
                return True, newly_captured

    def _on_raw_button_event(
        self,
        button_id: str,
        is_pressed: bool,
        source: str = "unknown",
        windows_button_id: Optional[str] = None,
        *,
        _listener: Optional[raw_input_windows.RawInputButtonListener] = None,
        _generation: Optional[int] = None,
    ) -> None:
        event_source = {
            "keyboard": "raw_keyboard",
            "hid": "raw_hid",
        }.get(source, "raw_unknown")
        with self._input_arbitration_lock:
            if not self._raw_input_callback_is_current(_listener, _generation):
                return
            self._on_button_event_serialized(
                button_id,
                is_pressed,
                event_source=event_source,
                raw_windows_button_id=windows_button_id,
            )

    def _voice_tap_max_seconds(self, config_data=None) -> float:
        """Legacy latch/plugin compatibility window, not native PTT classification.

        Native PTT uses the frozen explicit VoiceTapPolicy S (or no timer),
        and its release decision uses physical edge times instead of this latch.
        A card interval of 100–179ms can classify shorter than 180ms; this
        helper still takes max(0.18, card) for legacy latch/plugin windows.
        """

        data = config_data if config_data is not None else self._config
        card_seconds = config.button_double_click_interval_seconds(
            data, "mic", self._bindings
        )
        if config.voice_cycle_short_press(data):
            return max(_VOICE_TAP_MAX_SECONDS, card_seconds)
        return card_seconds
