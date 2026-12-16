"""VoiceCaptureMixin implementation, split along upstream MoteDeck module boundaries.

Method bodies retain ButtonPoint private behavior; lifecycle ownership stays
with RC003App. This module does not start threads or devices on import.
"""
from __future__ import annotations

from . import voice_setup_verification
import array
import math
import os
from pathlib import Path
import threading
from functools import partial
import time
from typing import List, Optional, Tuple
from . import bridge_runtime_status, config, diagnostic_trace, key_mapping, local_microphone_windows, tsf_input_windows, voice_interaction_diagnostics_windows, playback_unmute_guard, vokie_bridge, win32_input, win32_keys
from . import ui_translation, voice_network
from .app_voice_config import _trace_ime_capture_route
from .voice_shortcut_session import _VOICE_HOTKEY_BACKEND_MARKED
from .app_constants import (
    _IME_VOICE_SAMPLE_RATE,
    _IME_VOICE_PREROLL_SECONDS,
    _IME_VOICE_ARM_SETTLE_SECONDS,
    _IME_VOICE_LIVE_BACKLOG_SECONDS,
    _IME_VOICE_RELEASE_TAIL_SECONDS,
    _IME_VOICE_INTER_UTTERANCE_FLUSH_MARGIN_SECONDS,
    _PLUGIN_VOICE_PREROLL_SECONDS,
    _PLUGIN_VOICE_HOLD_SECONDS,
    _VOICE_METER_BARS,
)


class VoiceCaptureMixin:

    def _try_begin_realtime_rc003_locked(self, slot, *, send_device_open, classified):
        """Use the actual remote producer with the shared QA core, when selected."""
        from .realtime_rc003 import RC003RealtimeAdapter, candidate_profile
        from .realtime_dictation import RealtimeDictationCore
        from .mobile_controller.windows.voice import VoiceError

        previous = getattr(self, "_realtime_rc003", None)
        press = getattr(self, "_voice_press_snapshot", None)
        owner = getattr(press, "owner", None)
        if previous is not None and not previous.closed:
            if owner is not None and previous.press_owner is owner and not previous.released:
                return True
            self._notify_rejected_voice_press()
            return False
        if not candidate_profile(self, slot):
            self._realtime_rc003 = None
            return None
        if owner is None:
            # HID, ATVV and audio-start fallback create a press snapshot before
            # entering this path. An unowned callback cannot start a job.
            return False
        if owner is getattr(self, "_realtime_rc003_restore_rejected_owner", None):
            return False
        if (getattr(self, "_ime_capture_restore_timer", None) is not None
                or getattr(self, "_ime_capture_snapshot", None) is not None):
            # The snapshot remains outstanding if restore failed or was
            # cancelled. A callback for this press cannot retry after restore.
            self._realtime_rc003_restore_rejected_owner = owner
            self._notify_rejected_voice_press("上一段仍在收尾，请稍候重按。")
            return False
        if not self._accept_input_events or not self._accept_ble_events or self._ble_session is None:
            return False
        producer = self._ble_session
        generation = self._ble_callback_generation
        if not classified:
            self._realtime_rc003_drop_baseline = (
                owner, producer, getattr(producer, "dropped_event_count", None),
            )
        if not classified and self._voice_shortcut_press_delay_enabled(slot):
            # Keep the configured tap/hold classifier. Its PCM ring contains
            # only undecided source audio; it never owns a native hold or sink.
            self._realtime_rc003 = None
            self._arm_ime_voice_capture_locked(slot)
            return self._arm_voice_shortcut_press_delay_locked(
                partial(self._handle_mic_button_pressed, send_device_open=send_device_open,
                        voice_slot=slot, network_classified=True), slot,
            )
        drop_baseline = getattr(self, "_realtime_rc003_drop_baseline", None)
        drops = (drop_baseline[2] if drop_baseline is not None
                 and drop_baseline[:2] == (owner, producer)
                 else getattr(producer, "dropped_event_count", None))
        core = getattr(self, "_realtime_rc003_core", None)
        if core is None:
            core = RealtimeDictationCore(self._config_root)
            self._realtime_rc003_core = core
        adapter = RC003RealtimeAdapter(
            core,
            admitted=lambda: bool(self._accept_input_events and self._accept_ble_events
                                  and self._ble_callback_generation == generation
                                  and self._ble_session is producer),
            mic_open=lambda: producer.send_mic_open_threadsafe()
                if self._ble_session is producer and self._ble_callback_generation == generation
                else None,
            mic_close=lambda: producer.send_mic_close_threadsafe()
                if self._ble_session is producer else None,
            status=lambda kind, payload: self._realtime_rc003_status_locked(adapter, kind, payload),
            source_drops=lambda: getattr(producer, "dropped_event_count", None),
            source_drop_baseline=drops,
            lock=self._voice_shortcut.lock,
        )
        self._realtime_rc003 = adapter
        buffered = self._take_ime_voice_capture_frames_locked()
        self._voice_pcm_forwarding_enabled = False
        try:
            adapter.begin(press_owner=owner, ble_generation=generation,
                          request_mic_open=send_device_open, preroll=buffered,
                          already_started=self._voice_audio_stream_active,
                          profile=f"rc003:{slot}")
        except (VoiceError, OSError, RuntimeError) as exc:
            self._logger.warning("RC003 realtime QA admission failed: %s", type(exc).__name__)
            self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED)
            return False
        self._realtime_rc003_restore_rejected_owner = None
        # The controller is only the existing physical-gesture latch. The
        # action it returns is deliberately not injected: the core owns keys.
        self._voice_shortcut.controller.on_mic_button_pressed()
        if press is not None:
            press.hold_sent = True
        self._set_runtime_voice_active(True)
        if press is not None and press.up_at is not None:
            adapter.release()
        return True

    def _realtime_rc003_status_locked(self, adapter, kind, payload):
        if getattr(self, "_realtime_rc003", None) is not adapter:
            return
        self._logger.info("RC003 realtime QA: state=%s detail=%s", kind, payload)
        if kind == "voice_ready":
            self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_ACTIVE)
        elif kind in {"source_finishing", "draining"}:
            self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_FINISHING)
        elif kind == "voice_error":
            self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED)
        elif kind == "voice_done":
            # Audio drain/cleanup is not an editor receipt or zero-wrong-target
            # proof. The isolated candidate must not publish product success.
            self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_HOST_UNCONFIRMED)
        elif kind == "closed":
            self._voice_shortcut.controller.cancel_pending()
            self._voice_pcm_forwarding_enabled = False
            self._set_runtime_voice_active(False)

    def _cancel_realtime_rc003_locked(self, reason):
        adapter = getattr(self, "_realtime_rc003", None)
        if adapter is not None and not adapter.closed:
            adapter.cancel(reason)
            self._voice_shortcut.controller.cancel_pending()

    def _playback_unmute_enabled(self) -> bool:
        # Memory only. This runs on the voice thread under the shortcut lock.
        return config.playback_unmute_on_voice(self._config)

    def _playback_unmute_switch_on_disk(self) -> bool:
        return playback_unmute_guard.read_playback_unmute_switch(self._config_path)

    def _playback_unmute_allowlist_on_disk(self) -> Optional[frozenset[str]]:
        return playback_unmute_guard.read_playback_unmute_allowlist(self._config_path)

    def _ensure_playback_unmute_guard(self):
        guard = self._playback_unmute_guard
        if guard is None:
            guard = playback_unmute_guard.PlaybackUnmuteGuard(
                switch_enabled=self._playback_unmute_enabled,
                allowlist_at_write=self._playback_unmute_allowlist_on_disk,
                logger=self._logger,
            )
            self._playback_unmute_guard = guard
        return guard

    def _playback_authority(self):
        authority = getattr(self, "_physical_playback_authority", None)
        if authority is None:
            authority = playback_unmute_guard.PhysicalPlaybackAuthority()
            self._physical_playback_authority = authority
        return authority

    def _playback_owner_locked(self):
        press = getattr(self, "_voice_press_snapshot", None)
        if press is None:
            return None
        return getattr(press, "owner", None)

    def _revoke_physical_playback_locked(self, owner) -> None:
        """Close playback writes for this physical owner without touching IME audio."""

        generation = self._playback_authority().release(owner)
        if not generation:
            return
        guard = getattr(self, "_playback_unmute_guard", None)
        if guard is None:
            return
        if generation == getattr(self, "_playback_unmute_hotkey_generation", None):
            self._playback_unmute_hotkey_generation = None
            guard.stop(generation)
            return
        guard.cancel(generation)

    def _begin_playback_unmute_locked(self) -> None:
        """Start baseline and subscription without waiting and without changing classify timing."""

        if not self._playback_unmute_enabled():
            return
        owner = self._playback_owner_locked()
        generation = int(self._playback_unmute_generation) + 1
        if not self._playback_authority().arm(owner, generation):
            self._logger.info(
                "playback unmute not armed: physical owner already released"
            )
            return
        guard = self._ensure_playback_unmute_guard()
        self._playback_unmute_generation = generation
        guard.start(generation)

    def _cancel_uncommitted_playback_unmute_locked(self) -> None:
        guard = self._playback_unmute_guard
        generation = self._playback_unmute_generation
        if guard is None or not generation:
            return
        if generation == self._playback_unmute_hotkey_generation:
            return
        guard.cancel(generation)

    def _stop_committed_playback_unmute_locked(self) -> None:
        guard = self._playback_unmute_guard
        generation = self._playback_unmute_hotkey_generation
        self._playback_unmute_hotkey_generation = None
        if guard is None or not generation:
            return
        guard.stop(generation)

    def _deliver_playback_unmute_hotkey_locked(self, deliver) -> bool:
        generation = self._playback_unmute_generation
        owner = self._playback_owner_locked()
        if not self._playback_authority().permits(owner, generation):
            delivered = bool(deliver())
            self._revoke_physical_playback_locked(owner)
            return delivered
        delivered, opened = playback_unmute_guard.deliver_hotkey_then_arm(
            self._playback_unmute_guard,
            generation,
            deliver,
        )
        if opened:
            self._playback_unmute_hotkey_generation = generation
        return delivered

    def _force_release_plugin_voice_tokens_locked(self, reason: str) -> None:
        """Send the missing key-up for a plugin voice shortcut.

        The plugin path never opens the virtual audio device, so there is no
        audio-stop event that could complete the press. A right Ctrl hold
        must keep its original release guard even during forced cleanup.
        """

        tokens = self._plugin_voice_injected_tokens
        self._cancel_plugin_voice_hold_pending_locked()
        self._end_plugin_voice_audio_locked(reason)
        self._cancel_plugin_voice_capture_locked(reason)
        if not tokens:
            return
        self._plugin_voice_injected_tokens = None
        if tokens == ("rctrl",):
            # A prior release or its timer may already have settled the
            # shortcut. Never bypass ownership by sending a second raw UP.
            if self._voice_shortcut.pending_tokens == tokens:
                self._voice_shortcut.release_pending()
            return
        try:
            win32_input.send_voice_key_combo_up(tokens)
            self._logger.info("plugin voice key force released on %s", reason)
        except BaseException as exc:  # noqa: BLE001 - never trap input
            self._logger.warning(
                "plugin voice key force release failed on %s: error_type=%s",
                reason,
                type(exc).__name__,
            )

    def _cancel_plugin_voice_hold_pending_locked(self) -> None:
        """Drop a plugin press that has not reached the long-press threshold."""

        timer = self._plugin_voice_press_timer
        self._plugin_voice_press_timer = None
        self._plugin_voice_press_token = None
        self._plugin_voice_press_slot = None
        if timer is not None:
            try:
                timer.stop()
            except BaseException:  # noqa: BLE001 - timer teardown is cosmetic
                pass

    def _schedule_plugin_voice_hold_locked(self, voice_slot: int) -> bool:
        """按满长按阈值就开插件会话；短按只切模式。

        按下先开话筒、把 PCM 缓起来（见
        ``_arm_plugin_voice_capture_locked``），到点才通知 Vokie，并把缓冲
        一起补发，所以开口第一个字不会丢。没到点就松手走短按，Vokie 完全
        不被惊动。
        """

        self._cancel_plugin_voice_hold_pending_locked()
        token = object()
        self._plugin_voice_press_token = token
        self._plugin_voice_press_slot = voice_slot
        delay_seconds = _PLUGIN_VOICE_HOLD_SECONDS
        try:
            timer = threading.Timer(
                delay_seconds,
                lambda pending=token: self._plugin_voice_hold_elapsed(pending),
            )
            timer.daemon = True
            self._plugin_voice_press_timer = timer
            timer.start()
        except BaseException as exc:  # noqa: BLE001
            self._cancel_plugin_voice_hold_pending_locked()
            self._logger.warning(
                "plugin voice hold timer unavailable: error_type=%s",
                type(exc).__name__,
            )
            return False
        self._logger.info(
            "plugin voice press armed: slot=%s hold_s=%s",
            voice_slot,
            delay_seconds,
        )
        return True

    def _arm_plugin_voice_capture_locked(self, slot: int) -> bool:
        """按下插件键就开遥控器话筒，把 PCM 先缓起来。"""

        self._reset_plugin_voice_capture_locked()
        self._plugin_voice_mic_opened = False
        bridge = vokie_bridge.active_bridge()
        if bridge is None or not bridge.connected():
            return False
        session = self._ble_session
        if session is None:
            return False
        self._plugin_voice_capture_pending = True
        self._plugin_voice_capture_slot = int(slot)
        try:
            session.send_mic_open_threadsafe()
        except BaseException as exc:  # noqa: BLE001 - never trap input
            self._reset_plugin_voice_capture_locked()
            self._logger.warning(
                "plugin voice capture MIC_OPEN failed: error_type=%s",
                type(exc).__name__,
            )
            return False
        self._plugin_voice_mic_opened = True
        self._logger.info("plugin voice capture armed: slot=%s", slot)
        return True

    def _voice_key_gain_locked(self, slot: Optional[int]) -> float:
        """这条语音键的录音增益倍数（1.0 表示不调整）。"""

        if slot is None:
            return 1.0
        try:
            return config.voice_key_gain_scale(self._config, int(slot))
        except BaseException:  # noqa: BLE001 - 增益只是可选调整
            return 1.0

    def _voice_key_gain_auto_locked(self, slot: Optional[int]) -> bool:
        """这条语音键是不是选了「自动」增益。"""

        if slot is None:
            return False
        try:
            return config.voice_key_gain_auto(self._config, int(slot))
        except BaseException:  # noqa: BLE001 - 增益只是可选调整
            return False

    def _auto_gain_scale_locked(self, slot: Optional[int], frame) -> float:
        """自动增益：按这一帧的峰值把音量往 70% 拉，平滑避免忽大忽小。"""

        source = array.array("h", frame)
        peak = 0
        for value in source:
            magnitude = value if value >= 0 else -value
            if magnitude > peak:
                peak = magnitude
        if peak <= 0:
            return 1.0
        target = min(6.0, max(0.5, 0.7 * 32768.0 / peak))
        key = int(slot) if slot is not None else 0
        current = self._voice_auto_gain.get(key, target)
        value = current * 0.7 + target * 0.3
        self._voice_auto_gain[key] = value
        return value

    def _frame_gain_locked(self, slot: Optional[int], frame) -> float:
        """这一帧该乘的增益：自动档按峰值算，否则用手动档位。"""

        if self._voice_key_gain_auto_locked(slot):
            return self._auto_gain_scale_locked(slot, frame)
        return self._voice_key_gain_locked(slot)

    @staticmethod
    def _apply_voice_gain(samples, scale: float):
        """把一帧 PCM 整体放大/缩小，结果夹在 16bit 范围内。"""

        if scale == 1.0:
            return samples
        source = array.array("h", samples)
        if not source:
            return source
        return array.array(
            "h",
            [max(-32768, min(32767, int(value * scale))) for value in source],
        )

    def _reset_voice_meter_locked(self) -> None:
        self._voice_meter_peaks = []
        self._voice_meter_peak_sum = 0.0
        self._voice_meter_frame_count = 0

    def _update_voice_meter_locked(self, frame: "array.array") -> None:
        """按时间顺序滚动播报波形：每段取一个峰值，跟着录音往左走。"""

        if not frame:
            return
        peak = 0
        for value in frame:
            magnitude = value if value >= 0 else -value
            if magnitude > peak:
                peak = magnitude
        # 这一小段里取平均峰值（而不是最大值），个别爆音不会直接顶满。
        self._voice_meter_peak_sum += peak
        self._voice_meter_frame_count += 1
        now = time.monotonic()
        if now - self._voice_meter_sent_at < 0.05:
            return
        self._voice_meter_sent_at = now
        average = self._voice_meter_peak_sum / max(1, self._voice_meter_frame_count)
        self._voice_meter_peak_sum = 0.0
        self._voice_meter_frame_count = 0
        count = _VOICE_METER_BARS
        self._voice_meter_peaks.append(average / 32768.0)
        if len(self._voice_meter_peaks) > count:
            del self._voice_meter_peaks[: len(self._voice_meter_peaks) - count]
        levels = [0.0] * (count - len(self._voice_meter_peaks))
        for value in self._voice_meter_peaks:
            # 放宽到 55dB、最高只到 0.9：声音起伏依旧能看出来，但不会整天满格。
            if value <= 0.0005:
                levels.append(0.0)
                continue
            dbfs = 20.0 * math.log10(value)
            levels.append(min(0.9, max(0.0, (dbfs + 60.0) / 55.0)))
        try:
            self._voice_mode_toast.update_level(levels)
        except BaseException as exc:  # noqa: BLE001 - the capsule is best effort
            self._logger.warning(
                "voice level capsule update failed: error_type=%s",
                type(exc).__name__,
            )

    def _reset_plugin_voice_capture_locked(self) -> None:
        """清空预录缓冲与待定状态，不碰话筒与插件会话。"""

        self._plugin_voice_capture_pending = False
        self._plugin_voice_capture_slot = None
        self._plugin_voice_capture_frames = []
        self._plugin_voice_capture_samples = 0

    def _cancel_plugin_voice_capture_locked(
        self, reason: str, *, close_mic: bool = True
    ) -> None:
        """放弃这次预录：短按没到长按阈值时，Vokie 完全不该被惊动。"""

        if not self._plugin_voice_capture_pending:
            return
        self._reset_plugin_voice_capture_locked()
        # 松手了就把长按定时器一起撤掉，否则它到点还会把 Vokie 叫起来——
        # 连按切模式时每次都会在松手后冒出一个会话，就是这个原因。
        self._cancel_plugin_voice_hold_pending_locked()
        if self._plugin_voice_audio_active:
            return
        self._voice_pcm_forwarding_enabled = False
        opened = self._plugin_voice_mic_opened
        self._plugin_voice_mic_opened = False
        self._logger.info("plugin voice capture cancelled on %s", reason)
        if not close_mic or not opened:
            return
        session = self._ble_session
        if session is None:
            return
        try:
            session.send_mic_close_threadsafe()
        except BaseException as exc:  # noqa: BLE001 - never trap input
            self._logger.warning(
                "plugin voice capture MIC_CLOSE failed: error_type=%s",
                type(exc).__name__,
            )

    def _take_plugin_voice_capture_frames_locked(self) -> List[array.array]:
        """取走预录 PCM 并清空缓冲；调用方负责补发。"""

        frames = self._plugin_voice_capture_frames
        self._reset_plugin_voice_capture_locked()
        return frames

    def _handle_plugin_voice_capture_frame_locked(
        self, samples, generation: Optional[int]
    ) -> None:
        """缓存一帧 PCM，按满长按阈值后随会话一起补发。"""

        if not self._accepts_ble_callback(generation):
            return
        frame = array.array("h", samples)
        if not frame:
            return
        self._plugin_voice_capture_frames.append(frame)
        self._plugin_voice_capture_samples += len(frame)
        limit = int(16000 * _PLUGIN_VOICE_PREROLL_SECONDS)
        while (
            self._plugin_voice_capture_samples > limit
            and self._plugin_voice_capture_frames
        ):
            dropped = self._plugin_voice_capture_frames.pop(0)
            self._plugin_voice_capture_samples -= len(dropped)

    def _start_plugin_voice_session_locked(self, slot: Optional[int]) -> bool:
        """真正开始插件会话；说话起始与兜底定时器共用这条路径。"""

        if self._plugin_voice_audio_active:
            return True
        if slot is None or not self._voice_slot_is_plugin(slot):
            return False
        self._cancel_plugin_voice_hold_pending_locked()
        self._extra_voice_slot_active = None
        self._ensure_voice_diagnostic_attempt()
        if self._begin_plugin_voice_audio_locked(slot):
            # 插件已连上：遥控器 PCM 直接经回环桥送进 Vokie，不用模拟热键。
            self._set_runtime_voice_active(True)
            self._set_runtime_voice_result(
                bridge_runtime_status.VOICE_RUNTIME_ACTIVE
            )
            self._logger.info("plugin voice audio hold started: slot=%s", slot)
            return True
        self._cancel_plugin_voice_capture_locked(
            "plugin audio unavailable", close_mic=True
        )
        # 回退注入必须用这条语音键自己的快捷键：会话里的 hotkey 可能是上一次
        # 按压留下的别的槽位（比如语音输入），直接重放就会变成那个模式。
        tokens = self._voice_slot_tokens(slot)
        if not self._press_voice_shortcut_edge_locked(
            slot, tokens_override=tokens
        ):
            self._logger.warning("plugin voice hold replay failed: slot=%s", slot)
            self._finish_voice_diagnostic_attempt(
                "failed_before_send", reason="hotkey_delivery_failed"
            )
            self._set_runtime_voice_result(
                bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED
            )
            self._set_runtime_voice_active(False)
            return False
        self._plugin_voice_injected_tokens = (
            self._voice_shortcut.pending_tokens or tokens
        )
        self._set_runtime_voice_active(True)
        self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_ACTIVE)
        self._hide_voice_mode_toast()
        self._logger.info("plugin voice hold started: slot=%s", slot)
        return True

    def _plugin_voice_hold_elapsed(self, token: object) -> None:
        """按满长按阈值就开插件会话；短按的定时器早已被撤掉。"""

        with self._voice_shortcut.lock:
            if self._plugin_voice_press_token is not token:
                return
            slot = self._plugin_voice_press_slot
            self._cancel_plugin_voice_hold_pending_locked()
            if slot is None or not self._voice_slot_is_plugin(slot):
                return
            self._start_plugin_voice_session_locked(slot)

    def _begin_plugin_voice_audio_locked(self, slot: int) -> bool:
        """Hand the remote microphone to the connected plugin.

        The plugin owns the transcription session, so MoteDeck only has to
        name the mode, open the remote microphone and then let
        ``_on_pcm_frame`` push samples across the loopback bridge. Returns
        False when no plugin is connected, which keeps the old hotkey replay
        as the fallback.
        """

        if not self._voice_slot_is_plugin(slot):
            return False
        bridge = vokie_bridge.active_bridge()
        if bridge is None or not bridge.connected():
            return False
        self._watch_plugin_voice_input_box(bridge)
        entry = config.voice_key_config(self._config, int(slot))
        mode_name = config.voice_key_name(self._config, int(slot))
        # 插件模式 id 是稳定标识，用户改名字也不变；旧配置还没回填 id 的
        # 时候退回按名字认。
        mode_id = str(entry.get("plugin_mode") or "") if entry else ""
        # 闪记会话在 Vokie 侧不会自己退场，残留时会占住插件、导致其他模式
        # 都起不来。每次开新会话前先补一条 stop，把它收干净。
        bridge.send_audio_stop()
        if not bridge.send_audio_start(mode_name, mode_id):
            return False
        # 闪记在 Vokie 侧没有任何屏幕提示，使用录音电平胶囊：
        # 会话一开始就显示，波形由 _on_pcm_frame 逐帧喂进来。
        self._plugin_voice_mode_is_quick_note = (
            mode_id == "vokie-quick-note" or "闪记" in mode_name
        )
        if self._plugin_voice_mode_is_quick_note:
            self._reset_voice_meter_locked()
            # 短按切模式可能挂过「冒新窗口就收气泡」的观察器，先撤掉，
            # 别把电平胶囊误收掉。
            try:
                self._voice_mode_toast_watch.cancel()
            except BaseException as exc:  # noqa: BLE001 - the capsule is best effort
                self._logger.warning(
                    "voice mode toast watch stop failed: error_type=%s",
                    type(exc).__name__,
                )
            self._show_voice_level_capsule()
        # 预录的 PCM 一并补发：插件在 session_accepted 之前会自己攒着，
        # 所以说话的第一个字不会被丢掉。
        buffered = self._take_plugin_voice_capture_frames_locked()
        self._plugin_voice_audio_active = True
        self._plugin_voice_started_this_press = True
        self._voice_pcm_forwarding_enabled = True
        for frame in buffered:
            frame = self._apply_voice_gain(
                frame, self._frame_gain_locked(slot, frame)
            )
            if not bridge.send_audio(frame.tobytes()):
                self._voice_pcm_forwarding_enabled = False
                break
        session = self._ble_session
        if session is not None and not self._plugin_voice_mic_opened:
            try:
                session.send_mic_open_threadsafe()
            except BaseException as exc:  # noqa: BLE001 - never trap input
                self._logger.warning(
                    "plugin voice MIC_OPEN failed: error_type=%s",
                    type(exc).__name__,
                )
        self._plugin_voice_mic_opened = True
        return True

    def _end_plugin_voice_audio_locked(self, reason: str) -> None:
        """Close a plugin voice session that this app started."""

        if not self._plugin_voice_audio_active:
            return
        self._plugin_voice_audio_active = False
        self._plugin_voice_audio_stream = False
        self._voice_pcm_forwarding_enabled = False
        # 遥控器松手自己会停流，不用再补 MIC_CLOSE。
        self._plugin_voice_mic_opened = False
        bridge = vokie_bridge.active_bridge()
        if bridge is not None:
            bridge.send_audio_stop()
        if self._plugin_voice_mode_is_quick_note:
            self._plugin_voice_mode_is_quick_note = False
            self._hide_voice_level_capsule()
        self._logger.info("plugin voice audio stopped on %s", reason)

    def _watch_plugin_voice_input_box(self, bridge) -> None:
        """等 Vokie 真正接下会话（输入框弹出）时再收掉模式气泡。"""

        if self._plugin_voice_toast_bridge is bridge:
            return
        try:
            bridge.sessionAccepted.connect(self._on_plugin_voice_session_accepted)
            # 链路断掉的话没人来收常驻胶囊，这边自己收。
            bridge.pluginDisconnected.connect(self._on_plugin_voice_link_lost)
        except BaseException as exc:  # noqa: BLE001 - the bubble is best effort
            self._logger.warning(
                "voice mode toast watch failed: error_type=%s",
                type(exc).__name__,
            )
            return
        self._plugin_voice_toast_bridge = bridge

    def _hide_voice_mode_toast(self) -> None:
        """收起模式气泡，别压在插件自己的输入框上。"""

        try:
            self._voice_mode_toast_watch.cancel()
        except BaseException as exc:  # noqa: BLE001 - the bubble is best effort
            self._logger.warning(
                "voice mode toast watch stop failed: error_type=%s",
                type(exc).__name__,
            )
        try:
            self._voice_mode_toast.hide()
        except BaseException as exc:  # noqa: BLE001 - the bubble is best effort
            self._logger.warning(
                "voice mode toast hide failed: error_type=%s",
                type(exc).__name__,
            )

    def _voice_slot_is_plugin(self, slot: Optional[int]) -> bool:
        """Whether this voice key belongs to an external plugin (Vokie).

        Plugin rows carry their own host shortcut and capture audio themselves,
        so the only thing MoteDeck has to do for them is replay that shortcut.
        """

        if slot is None:
            return False
        entry = config.voice_key_config(self._config, slot)
        return bool(entry and entry["enabled"]
                    and entry["plugin"] == config.VOICE_KEY_PLUGIN_VOKIE)

    def _switch_voice_tsf_locked(self, voice_slot: Optional[int]) -> None:
        """切到这条语音键配置的输入法。

        部分输入法只有成为当前 TSF 才会响应语音快捷键，所以注入之前先把
        系统输入法切过去。没有配置时（含插件语音键）什么也不做；切换失败
        只记日志，不影响语音按键本身。
        """

        profile = config.voice_key_tsf_profile(self._config, voice_slot)
        if not profile:
            return
        try:
            switched = tsf_input_windows.activate(profile)
        except BaseException as exc:  # noqa: BLE001 - never break the hotkey
            self._logger.warning(
                "tsf switch failed: slot=%s error_type=%s",
                voice_slot,
                type(exc).__name__,
            )
            return
        if switched:
            time.sleep(self._VOICE_TSF_SWITCH_SETTLE_SECONDS)

    def _plugin_voice_session_active(self) -> bool:
        """True while a press belongs to a plugin-owned voice key."""

        return self._voice_slot_is_plugin(
            self._extra_voice_slot_active
        ) or self._voice_slot_is_plugin(self._active_rc003_voice_slot())

    def _voice_input_source(self) -> str:
        return config.voice_input_source(self._config, self._active_rc003_voice_slot())

    def _uses_local_voice_microphone(self) -> bool:
        """模式2: the audio comes from a microphone plugged into this PC."""

        return self._voice_input_source() == config.VOICE_INPUT_SOURCE_LOCAL

    def _show_voice_mode_toast(self, slot: int, fallback_name: str = "") -> None:
        """Pop the mode bubble under the monitor the cursor is on."""

        theme = config.voice_cycle_toast_theme(self._config)
        if theme == config.VOICE_CYCLE_TOAST_OFF:
            return
        name = config.voice_key_name(self._config, slot) or fallback_name
        if not name:
            return
        # 切换气泡的字色跟随这条语音键的徽章颜色；未设颜色时用主题默认。
        badge = config.voice_key_badge(self._config, slot)
        try:
            self._voice_mode_toast.show(
                name,
                theme,
                config.voice_cycle_toast_offset(self._config),
                text_color=str(badge.get("color") or ""),
            )
        except BaseException as exc:  # noqa: BLE001 - the bubble is best effort
            self._logger.warning(
                "voice mode toast failed: error_type=%s",
                type(exc).__name__,
            )
            return
        # 第三方输入法弹出面板时会冒出新窗口，看到了就提前收掉气泡。
        try:
            self._voice_mode_toast_watch.watch(self._hide_voice_mode_toast)
        except BaseException as exc:  # noqa: BLE001 - the bubble is best effort
            self._logger.warning(
                "voice mode toast watch failed: error_type=%s",
                type(exc).__name__,
            )

    def _show_voice_level_capsule(self) -> None:
        """在和模式气泡同一位置弹出录音电平胶囊。"""

        theme = config.voice_cycle_toast_theme(self._config)
        if theme == config.VOICE_CYCLE_TOAST_OFF:
            theme = config.VOICE_CYCLE_TOAST_DARK
        try:
            self._voice_mode_toast.show_level(
                theme, config.voice_cycle_toast_offset(self._config)
            )
        except BaseException as exc:  # noqa: BLE001 - the capsule is best effort
            self._logger.warning(
                "voice level capsule failed: error_type=%s",
                type(exc).__name__,
            )

    def _hide_voice_level_capsule(self) -> None:
        try:
            self._voice_mode_toast.hide_level()
        except BaseException as exc:  # noqa: BLE001 - the capsule is best effort
            self._logger.warning(
                "voice level capsule hide failed: error_type=%s",
                type(exc).__name__,
            )

    def _start_local_voice_capture_locked(self) -> bool:
        """模式2：会话开始时打开本机麦克风。

        本机麦克风是常开的，所以短按锁存期间音频不会断——这正是模式1
        拿不到的东西。
        """

        if not self._uses_local_voice_microphone():
            return False
        existing = self._local_voice_capture
        if existing is not None and getattr(existing, "running", False):
            return True
        device = config.voice_local_input_device(
            self._config, self._active_rc003_voice_slot()
        )
        if not device:
            self._logger.warning(
                "local voice microphone not started: no recording device selected"
            )
            self._set_runtime_voice_result(
                bridge_runtime_status.VOICE_RUNTIME_OUTPUT_OPEN_FAILED
            )
            return False
        capture = local_microphone_windows.LocalMicrophoneCapture(
            device_name=device,
            on_frame=self._on_pcm_frame,
            logger=self._logger,
        )
        if not capture.start():
            self._local_voice_capture = None
            self._set_runtime_voice_result(
                bridge_runtime_status.VOICE_RUNTIME_OUTPUT_OPEN_FAILED
            )
            return False
        self._local_voice_capture = capture
        return True

    def _stop_local_voice_capture_locked(self) -> None:
        capture = self._local_voice_capture
        self._local_voice_capture = None
        if capture is None:
            return
        try:
            capture.stop()
        except BaseException as exc:  # noqa: BLE001 - 关闭失败不再重试
            self._logger.warning(
                "local voice microphone stop failed: error_type=%s",
                type(exc).__name__,
            )

    def _reset_ime_voice_capture_locked(self) -> None:
        """清空预录缓冲与待定状态，不碰话筒、热键和投递会话 token。"""

        self._ime_voice_capture_pending = False
        self._ime_voice_capture_slot = None
        self._ime_voice_capture_frames = []
        self._ime_voice_capture_samples = 0

    def _reset_ime_voice_prefix_and_backlog_locked(self) -> None:
        self._ime_voice_prefix_frames = []
        self._ime_voice_prefix_samples = 0
        self._ime_voice_prefix_frozen = False
        self._ime_voice_live_backlog = []
        self._ime_voice_live_backlog_samples = 0

    def _wetype_continuation_press_locked(self):
        """Return the opt-in recorder for this exact host press, including HID adoption."""
        plugin = getattr(self, "_wetype_auto", None)
        press = getattr(self, "_voice_press_snapshot", None)
        if plugin and press is not None:
            draft = getattr(plugin, "armed", None) or getattr(plugin, "pending", None)
            if getattr(draft, "press", None) is press and not draft.sealed and not draft.superseded:
                return draft
        return None

    def _arm_ime_voice_capture_locked(self, slot: Optional[int]) -> None:
        """按下就开始缓存 PCM，尚未把声音送进 CABLE，也未给输入法热键。"""

        if self._ime_voice_session_needs_handoff_locked():
            self._begin_ime_voice_handoff_locked(
                "new press while previous delivery runs",
                keep_gesture=self._wetype_continuation_press_locked() is not None,
            )
            self._ime_voice_capture_frames = []
            self._ime_voice_capture_samples = 0
            self._ime_voice_capture_pending = True
            self._ime_voice_capture_slot = slot
            self._log_ime_voice_capture_decision_locked(
                "armed", "new press producer attached during previous release"
            )
            return
        self._stop_ime_voice_delivery_locked()
        self._reset_ime_voice_capture_locked()
        self._reset_ime_voice_prefix_and_backlog_locked()
        self._ime_voice_handoff_pending = False
        self._ime_voice_pending_confirm_action = None
        self._ime_voice_pending_confirm_slot = None
        self._ime_voice_pending_confirm_release = False
        self._ime_voice_capture_pending = True
        self._ime_voice_capture_slot = slot
        self._voice_pcm_forwarding_enabled = False

    def _cancel_ime_voice_settle_locked(self) -> None:
        timer = self._ime_voice_settle_timer
        self._ime_voice_settle_timer = None
        self._ime_voice_settle_token = None
        self._ime_voice_settle_slot = None
        if timer is not None:
            cancel = getattr(timer, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except BaseException:  # noqa: BLE001 - token is already invalid
                    pass

    def _stop_ime_voice_delivery_locked(self) -> None:
        """作废当前投递会话。不在锁内 join 预卷线程，以免和持锁睡眠形成死锁。

        旧线程醒来后必须核对 delivery token：token 已作废就不能再取帧、
        写入或替新会话抬键。
        """

        self._cancel_ime_voice_settle_locked()
        self._ime_voice_delivery_token = None
        self._ime_voice_preroll_playing = False
        self._ime_voice_preroll_slot = None
        self._ime_voice_preroll_submitted_frames = 0
        self._ime_voice_preroll_submitted_samples = 0
        self._ime_voice_key_up_after_preroll = False

    def _invalidate_ime_voice_release_intents_locked(self) -> None:
        """Revoke this session's callbacks, not its still-live resource owners.

        A flush may already be outside the lock. Keep its thread reference
        until it exits, but prevent it from releasing a new session's key or
        replaying an old tap/handoff after cleanup. Actual owned-key release
        remains the caller's responsibility.
        """

        cancel_realtime = getattr(self, "_cancel_realtime_rc003_locked", None)
        if callable(cancel_realtime):
            cancel_realtime("voice_owner_invalidated")
        plugin = getattr(self, "_wetype_auto", None)
        if plugin:
            plugin.invalidate()
        self._cancel_deferred_ime_capture_restore_locked()
        self._ime_voice_flush_owner = None
        self._ime_voice_deferred_repress = None
        self._ime_voice_pending_short_tap_cycle = False
        self._ime_voice_pending_short_tap_action = None
        self._voice_mic_last_hid_release_monotonic = None
        self._voice_mic_last_hid_release_source = None
        self._ime_voice_release_debounce_until = 0.0
        self._ime_voice_tail_already_waited = False
        self._cancel_ime_voice_release_tail_locked()
        self._stop_ime_voice_delivery_locked()
        self._cancel_voice_shortcut_press_delay_locked()
        if getattr(self, "_voice_network_wait", None) is not None:
            self._cancel_wetype_network_wait_locked()
        self._voice_network_denied_press = None
        self._ime_voice_handoff_pending = False
        self._ime_voice_pending_confirm_action = None
        self._ime_voice_pending_confirm_slot = None
        self._ime_voice_pending_confirm_release = False
        self._reset_ime_voice_capture_locked()
        self._reset_ime_voice_prefix_and_backlog_locked()
        self._voice_pcm_forwarding_enabled = False

    def _ime_delivery_owns_token_locked(self, token: object) -> bool:
        return token is not None and token is self._ime_voice_delivery_token

    def _ime_prefix_delivery_incomplete_locked(self) -> bool:
        """前缀还没按实时节奏送完（含 settle / 最短前缀等待 / 预卷）。"""

        if self._ime_voice_delivery_token is None:
            return False
        if self._ime_voice_settle_token is not None:
            return True
        if self._ime_voice_preroll_playing:
            return True
        if self._ime_voice_prefix_frames:
            return True
        if self._ime_voice_capture_pending and not self._ime_voice_prefix_frozen:
            return True
        return False

    def _ime_delivery_still_running_locked(self) -> bool:
        return self._ime_prefix_delivery_incomplete_locked()

    def _should_defer_ime_key_up_locked(self) -> bool:
        # 幂等：即使 KEY_UP 已经记了延期，只要前缀还没送完就继续延期，
        # 不能因为标志已是 True 就改走立刻抬键。
        return self._ime_prefix_delivery_incomplete_locked()

    def _defer_ime_key_up_if_needed_locked(self, reason: str) -> bool:
        if not self._should_defer_ime_key_up_locked():
            return False
        already = self._ime_voice_key_up_after_preroll
        self._ime_voice_key_up_after_preroll = True
        self._voice_pcm_forwarding_enabled = False
        self._logger.info(
            "voice shortcut KEY_UP %s until paced prefix finishes: %s",
            "already deferred" if already else "deferred",
            reason,
        )
        return True

    def _cancel_ime_voice_capture_locked(self, reason: str) -> None:
        """丢掉预录并作废尚未开始或正在进行的 CABLE 投递。"""

        had_pending = self._ime_voice_capture_pending
        frames = (
            len(self._ime_voice_capture_frames)
            + len(self._ime_voice_prefix_frames)
            + len(self._ime_voice_live_backlog)
        )
        samples = (
            self._ime_voice_capture_samples
            + self._ime_voice_prefix_samples
            + self._ime_voice_live_backlog_samples
        )
        running = self._ime_delivery_still_running_locked()
        self._stop_ime_voice_delivery_locked()
        if not had_pending and not running and frames == 0:
            self._reset_ime_voice_prefix_and_backlog_locked()
            return
        self._reset_ime_voice_capture_locked()
        self._reset_ime_voice_prefix_and_backlog_locked()
        self._logger.info(
            "ime voice capture discarded on %s: frames=%s samples=%s",
            reason,
            frames,
            samples,
        )

    def _take_ime_voice_capture_frames_locked(self) -> List[array.array]:
        """取走尚未冻结的预录 PCM 并清空缓冲；调用方负责补进 CABLE。"""

        frames = self._ime_voice_capture_frames
        self._reset_ime_voice_capture_locked()
        return frames

    def _ime_voice_inter_utterance_ring_samples_locked(self) -> int:
        """Samples kept for a new utterance that is still waiting on KEY_UP.

        B is not W and is not a shared min/max of T and W. When the new
        session must wait for the previous KEY_UP, keep only frames after
        the new press, sized as T plus a flush margin, and reuse the
        existing preroll cap. Otherwise the ordinary preroll/classify ring
        is enough (a 1-2 frame reordering margin).
        """

        classify = 0.0
        try:
            classify = float(self._ime_voice_classify_seconds())
        except Exception:
            classify = 0.0
        waiting_for_previous_key_up = bool(
            self._ime_voice_handoff_pending or self._ime_voice_key_up_after_preroll
        )
        tail = max(0.0, float(getattr(
            self, "_ime_voice_release_tail_seconds", _IME_VOICE_RELEASE_TAIL_SECONDS
        )))
        needed = _IME_VOICE_PREROLL_SECONDS
        if waiting_for_previous_key_up:
            needed = max(
                needed,
                tail + _IME_VOICE_INTER_UTTERANCE_FLUSH_MARGIN_SECONDS,
            )
        needed = max(needed, classify)
        return int(_IME_VOICE_SAMPLE_RATE * needed)

    def _log_ime_voice_capture_decision_locked(self, decision: str, reason: str) -> None:
        frames = len(self._ime_voice_capture_frames)
        samples = self._ime_voice_capture_samples
        self._logger.info(
            "ime voice utterance %s: reason=%s frames=%s samples=%s handoff=%s",
            decision,
            reason,
            frames,
            samples,
            bool(self._ime_voice_handoff_pending),
        )

    def _handle_ime_voice_capture_frame_locked(
        self, samples, generation: Optional[int]
    ) -> None:
        """缓存一帧 PCM。确认前走 0.4s 环形窗；冻结后进非覆盖直播积压。"""

        if not self._accepts_ble_callback(generation):
            return
        frame = array.array("h", samples)
        if not frame:
            return
        if self._ime_voice_prefix_frozen and self._ime_voice_handoff_pending:
            # 新按下独立缓存，不得进入上一会话的直播积压。
            self._ime_voice_capture_frames.append(frame)
            self._ime_voice_capture_samples += len(frame)
            limit = self._ime_voice_inter_utterance_ring_samples_locked()
            while (
                self._ime_voice_capture_samples > limit
                and self._ime_voice_capture_frames
            ):
                dropped = self._ime_voice_capture_frames.pop(0)
                self._ime_voice_capture_samples -= len(dropped)
            return
        if self._ime_voice_prefix_frozen:
            cap = int(_IME_VOICE_SAMPLE_RATE * _IME_VOICE_LIVE_BACKLOG_SECONDS)
            if self._ime_voice_live_backlog_samples + len(frame) > cap:
                self._logger.warning(
                    "ime voice live backlog backpressure: dropping incoming "
                    "frame samples=%s cap=%s queued=%s",
                    len(frame),
                    cap,
                    self._ime_voice_live_backlog_samples,
                )
                return
            self._ime_voice_live_backlog.append(frame)
            self._ime_voice_live_backlog_samples += len(frame)
            return
        self._ime_voice_capture_frames.append(frame)
        self._ime_voice_capture_samples += len(frame)
        # 确认长按之前才允许环形覆盖：只保留最近 0.4s。确认之后到冻结
        # 之前的采样都是前缀的一部分，不得丢掉未播放的帧。
        if self._ime_voice_delivery_token is not None:
            return
        # Ring must cover the live classify window (card delay can be 500ms).
        limit = int(
            _IME_VOICE_SAMPLE_RATE
            * max(_IME_VOICE_PREROLL_SECONDS, self._ime_voice_classify_seconds())
        )
        while (
            self._ime_voice_capture_samples > limit
            and self._ime_voice_capture_frames
        ):
            dropped = self._ime_voice_capture_frames.pop(0)
            self._ime_voice_capture_samples -= len(dropped)

    def _begin_ime_voice_delivery_locked(
        self,
        slot: Optional[int],
        *,
        confirm_release: Optional[bool] = None,
    ) -> bool:
        """KEY_DOWN 已落地：先等输入法武装，再按实时节奏只播放冻结前缀。

        调用方持有 ``_voice_shortcut.lock``。这里不睡眠、不把缓冲突发
        写入 CABLE。settle 定时器若启动失败，必须安全中止，不能跳过
        settle 直接预卷（那会重现「输入法还没开始听」的原问题）。

        ``confirm_release`` 是本轮话语是否已确认松开。交接路径必须在清掉
        共享的 ``_ime_voice_pending_confirm_release`` 之后，把已经读到的
        事实传进来；不能再根据已清空的共享标志重新推断，把 KEY_UP 债务抹掉。
        """

        self._voice_pcm_forwarding_enabled = False
        if confirm_release is None:
            confirm_release = bool(self._ime_voice_pending_confirm_release)
        self._ime_voice_key_up_after_preroll = bool(confirm_release)
        # 上一轮已交接完毕（或本轮即将开始投递）；不能把本轮前缀结束
        # 再误当成 handoff 而立刻 KEY_UP。
        self._ime_voice_handoff_pending = False
        if not self._ime_voice_capture_pending:
            self._ime_voice_capture_pending = True
            self._ime_voice_capture_slot = slot
        self._ime_voice_delivery_token = object()
        self._ime_voice_prefix_frozen = False
        writer = getattr(self._voice_audio, "writer", None)
        self._ime_voice_output_generation = self._ime_voice_delivery_token
        voice_setup_verification.bind_output(
            self, getattr(self, "_voice_press_snapshot", None), slot,
            self._ime_voice_output_generation,
        )
        if writer is not None and hasattr(writer, "set_output_generation"):
            writer.set_output_generation(self._ime_voice_delivery_token)
        return self._arm_ime_voice_settle_locked(
            slot, self._ime_voice_delivery_token
        )

    def _arm_ime_voice_settle_locked(
        self, slot: Optional[int], token: object
    ) -> bool:
        """在已经 KEY_DOWN 之后挂一段短 settle，到期再冻结前缀并预卷。"""

        self._cancel_ime_voice_settle_locked()
        plugin = getattr(self, "_wetype_auto", None)
        if plugin and plugin.start(slot, token):
            return True
        try:
            delay_seconds = _IME_VOICE_ARM_SETTLE_SECONDS
            if delay_seconds <= 0:
                self._abort_ime_voice_delivery_locked(
                    "IME settle duration is not positive",
                    result=bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED,
                )
                return False
            timer = self._ime_voice_settle_timer_factory(
                delay_seconds,
                lambda token=token: self._ime_voice_settle_elapsed(token),
            )
            if isinstance(timer, threading.Thread):
                timer.daemon = True
            self._ime_voice_settle_token = token
            self._ime_voice_settle_timer = timer
            self._ime_voice_settle_slot = slot
            self._logger.info(
                "ime voice hold confirmed: KEY_DOWN landed, waiting %.0fms "
                "IME settle before paced preroll: slot=%s buffered_frames=%s samples=%s",
                delay_seconds * 1000.0,
                slot,
                len(self._ime_voice_capture_frames),
                self._ime_voice_capture_samples,
            )
            timer.start()
        except BaseException as exc:  # noqa: BLE001 - abort rather than skip settle
            self._cancel_ime_voice_settle_locked()
            self._logger.error(
                "ime voice settle timer failed: error_type=%s; aborting session",
                type(exc).__name__,
            )
            self._abort_ime_voice_delivery_locked(
                "IME settle timer failed to start",
                result=bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED,
            )
            return False
        return True

    def _ime_voice_settle_elapsed(self, token: object) -> None:
        """输入法武装窗口走完：冻结前缀前先启动预卷线程（含最短前缀等待）。"""

        with self._voice_shortcut.lock:
            if not self._ime_delivery_owns_token_locked(token):
                return
            if token is not self._ime_voice_settle_token:
                return
            slot = self._ime_voice_settle_slot
            self._ime_voice_settle_token = None
            self._ime_voice_settle_timer = None
            self._ime_voice_settle_slot = None
            if not self._ime_voice_capture_pending and not self._ime_voice_key_up_after_preroll:
                return
            hold_still_owed = (
                self._voice_shortcut.controller.active
                or self._ime_voice_key_up_after_preroll
                or self._voice_shortcut.pending_tokens is not None
                or self._physical_voice_button_is_down_locked()
                or self._voice_delayed_press_token is not None
                or self._ime_voice_pending_confirm_action is not None
            )
            if not hold_still_owed:
                self._cancel_ime_voice_capture_locked("hold ended before IME settle")
                return
            retry = getattr(self, "_retry_ime_capture_switch_after_hotkey_locked", None)
            if callable(retry):
                retry()
            self._start_ime_voice_preroll_playback_locked(slot, token)

    def _start_ime_voice_preroll_playback_locked(
        self, slot: Optional[int], token: object
    ) -> None:
        """启动预卷线程。调用方持有锁；线程只为这一次 delivery token 工作。"""

        if not self._ime_delivery_owns_token_locked(token):
            return
        if self._ime_voice_preroll_playing:
            return
        writer = getattr(self._voice_audio, "writer", None)
        if writer is not None and hasattr(writer, "set_output_generation"):
            writer.set_output_generation(token)
        self._ime_voice_preroll_playing = True
        self._ime_voice_preroll_slot = slot
        self._ime_voice_preroll_submitted_frames = 0
        self._ime_voice_preroll_submitted_samples = 0
        thread = threading.Thread(
            target=self._ime_voice_preroll_playback_loop,
            args=(token,),
            name="ime-voice-preroll",
            daemon=True,
        )
        self._ime_voice_preroll_thread = thread
        thread.start()

    def _freeze_ime_voice_prefix_locked(self, token: object) -> bool:
        """把确认+settle（及最短前缀等待）结束时的缓存冻结成只读前缀。"""

        if not self._ime_delivery_owns_token_locked(token):
            return False
        if self._ime_voice_prefix_frozen:
            return True
        self._ime_voice_prefix_frames = list(self._ime_voice_capture_frames)
        self._ime_voice_prefix_samples = self._ime_voice_capture_samples
        self._ime_voice_capture_frames = []
        self._ime_voice_capture_samples = 0
        self._ime_voice_prefix_frozen = True
        self._logger.info(
            "ime voice prefix frozen: frames=%s samples=%s slot=%s",
            len(self._ime_voice_prefix_frames),
            self._ime_voice_prefix_samples,
            self._ime_voice_preroll_slot or self._ime_voice_capture_slot,
        )
        return True

    def _pop_ime_voice_prefix_frame_locked(self, token: object):
        if not self._ime_delivery_owns_token_locked(token):
            return None
        if not self._ime_voice_prefix_frames:
            return None
        frame = self._ime_voice_prefix_frames.pop(0)
        self._ime_voice_prefix_samples -= len(frame)
        if self._ime_voice_prefix_samples < 0:
            self._ime_voice_prefix_samples = 0
        return frame

    def _submit_ime_voice_preroll_frame_locked(
        self, token: object, frame, slot: Optional[int], *, block_timeout: Optional[float] = None
    ) -> bool:
        if not self._ime_delivery_owns_token_locked(token):
            return False
        sink = self._voice_audio.sink
        if sink is None or not self._voice_audio.ensure_writer(sink):
            self._logger.warning(
                "ime voice preroll skipped: playback writer unavailable; slot=%s",
                slot,
            )
            return False
        writer = self._voice_audio.writer
        scaled = self._apply_voice_gain(
            frame,
            self._frame_gain_locked(slot, frame),
        )
        accepted = writer is not None and writer.submit(
            scaled,
            generation=token,
            block_timeout=block_timeout,
        )
        if not accepted:
            if writer is not None and getattr(writer, "failure", None) is None and block_timeout is not None:
                return False
            self._logger.warning(
                "ime voice preroll submit failed after frames=%s samples=%s",
                self._ime_voice_preroll_submitted_frames,
                self._ime_voice_preroll_submitted_samples,
            )
            return False
        self._ime_voice_preroll_submitted_frames += 1
        self._ime_voice_preroll_submitted_samples += len(scaled)
        return True

    def _enqueue_ime_voice_frame(
        self,
        token: object,
        frame,
        slot: Optional[int],
        *,
        block_timeout: Optional[float] = None,
    ) -> str:
        """Prepare under the voice lock, enqueue outside it. Returns ok/stale/failed/full."""

        with self._voice_shortcut.lock:
            if not self._ime_delivery_owns_token_locked(token):
                return "stale"
            sink = self._voice_audio.sink
            if sink is None or not self._voice_audio.ensure_writer(sink):
                return "failed"
            writer = self._voice_audio.writer
            scaled = self._apply_voice_gain(
                frame,
                self._frame_gain_locked(slot, frame),
            )
            if writer is None:
                return "failed"
        accepted = writer.submit(
            scaled,
            generation=token,
            block_timeout=block_timeout,
        )
        if accepted:
            with self._voice_shortcut.lock:
                if self._ime_delivery_owns_token_locked(token):
                    self._ime_voice_preroll_submitted_frames += 1
                    self._ime_voice_preroll_submitted_samples += len(scaled)
            return "ok"
        if getattr(writer, "failure", None) is not None:
            return "failed"
        return "full"

    def _catch_up_ime_live_backlog_locked(self, token: object) -> bool:
        """前缀已按实时节奏送完：尽快把积压补进 CABLE，再切直播。

        慢 sink 导致队列暂时满时，必须在锁外等待容量，不能把 Full 记成
        播放线程的永久失败。
        """

        slot = self._ime_voice_preroll_slot or self._ime_voice_capture_slot
        while self._ime_voice_live_backlog:
            if not self._ime_delivery_owns_token_locked(token):
                return False
            frame = self._ime_voice_live_backlog[0]
            if self._submit_ime_voice_preroll_frame_locked(
                token, frame, slot, block_timeout=0.25
            ):
                self._ime_voice_live_backlog.pop(0)
                self._ime_voice_live_backlog_samples -= len(frame)
                if self._ime_voice_live_backlog_samples < 0:
                    self._ime_voice_live_backlog_samples = 0
                continue
            writer = getattr(self._voice_audio, "writer", None)
            if writer is not None and getattr(writer, "failure", None) is not None:
                return False
            if not self._ime_delivery_owns_token_locked(token):
                return False
            # 暂时满：把锁交给调用方（预卷循环在锁外重试）。
            return True
        return True

    def _pop_ime_voice_live_backlog_frame_locked(self, token: object):
        if not self._ime_delivery_owns_token_locked(token):
            return None
        if not self._ime_voice_live_backlog:
            return None
        frame = self._ime_voice_live_backlog.pop(0)
        self._ime_voice_live_backlog_samples -= len(frame)
        if self._ime_voice_live_backlog_samples < 0:
            self._ime_voice_live_backlog_samples = 0
        return frame

    def _ime_voice_newer_press_owns_controller_locked(self) -> bool:
        """A deferred physical down has not acquired the next controller yet."""

        press = getattr(self, "_voice_press_snapshot", None)
        if (
            press is not None
            and press.up_at is not None
            and press.is_tap(self._voice_clock_now())
            and self._ime_voice_pending_confirm_action is None
        ):
            return False
        if (self._ime_voice_handoff_pending
                or self._voice_delayed_press_token is not None
                or self._ime_voice_pending_confirm_action is not None):
            return True
        if (self._ime_voice_deferred_repress is not None
                and press is not None and press.up_at is not None):
            return False
        return self._physical_voice_button_is_down_locked()

    def _apply_ime_voice_key_up_locked(self, reason: str, *, defer_route_restore: bool = False) -> bool:
        """前缀已结束或会话中止时补一次 KEY_UP，不再走延期分支。"""

        def restored() -> bool:
            if self._restore_ime_capture_switch_locked() is True:
                return True
            self._set_runtime_voice_result(
                bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED
            )
            self._logger.info(
                "ime capture restore incomplete on %s; snapshot retained, requesting reconnect",
                reason,
            )
            self._supervisor.request_reconnect()
            return False

        def release_route() -> bool:
            return (defer_route_restore and self._defer_ime_capture_restore_locked()) or restored()

        self._ime_voice_key_up_after_preroll = False
        if self._ime_voice_newer_press_owns_controller_locked():
            # 新按下已进入分类/holding；这里只抬上一轮已落地的宿主键。
            released = True
            if self._voice_shortcut.pending_tokens is not None:
                released = self._voice_shortcut.release_pending()
                if released:
                    self._voice_shortcut.pending_tokens = None
            if released:
                self._cancel_voice_hold_watchdog_locked()
                self._stop_committed_playback_unmute_locked()
                if not release_route():
                    return False
                self._logger.info(
                    "voice shortcut edge released on %s (kept newer press holding)",
                    reason,
                )
                return True
            self._set_runtime_voice_result(
                bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED
            )
            self._logger.info(
                "voice shortcut edge release failed on %s; state retained, requesting reconnect",
                reason,
            )
            self._stop_committed_playback_unmute_locked()
            self._supervisor.request_reconnect()
            return False
        action = self._voice_shortcut.controller.on_mic_button_released()
        if action is None:
            self._cancel_voice_hold_watchdog_locked()
            self._stop_committed_playback_unmute_locked()
            if getattr(self, "_ime_capture_restore_timer", None) is None and not restored():
                return False
            self._mark_ime_voice_release_debounce_locked()
            return True
        if self._voice_shortcut.apply(action):
            self._cancel_voice_hold_watchdog_locked()
            self._stop_committed_playback_unmute_locked()
            self._logger.info("voice shortcut edge released on %s", reason)
            # 松手时因预卷延期的手势结束在 KEY_UP 后补上，否则映射会一直挂起。
            self._finish_voice_mic_gesture()
            self._apply_pending_voice_settings_if_idle_locked()
            if not release_route():
                return False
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
        self._stop_committed_playback_unmute_locked()
        self._supervisor.request_reconnect()
        return False

    def _finish_ime_voice_preroll_locked(self, token: object, *, live: bool) -> None:
        if not self._ime_delivery_owns_token_locked(token):
            return
        slot = self._ime_voice_preroll_slot or self._ime_voice_capture_slot
        submitted = self._ime_voice_preroll_submitted_frames
        samples = self._ime_voice_preroll_submitted_samples
        defer = self._ime_voice_key_up_after_preroll or self._ime_voice_handoff_pending
        self._ime_voice_preroll_playing = False
        self._ime_voice_preroll_slot = None
        # 交接中的新按缓存不能清掉。
        if not self._ime_voice_handoff_pending:
            self._reset_ime_voice_capture_locked()
        self._reset_ime_voice_prefix_and_backlog_locked()
        if defer or not live:
            # Scheduling the tail re-enables forwarding for this utterance
            # unless a newer press has already taken the producer.
            # 保留 delivery token，直到 flush 屏障走完再 KEY_UP。
            self._schedule_ime_output_flush_then_key_up_locked("ime preroll finished")
            if defer and not self._ime_voice_handoff_pending:
                self._release_voice_mic_gesture_latch_locked()
        else:
            self._voice_pcm_forwarding_enabled = True
            self._ime_voice_delivery_token = None
        self._logger.info(
            "ime voice preroll finished: paced frames=%s samples=%s then %s: slot=%s",
            submitted,
            samples,
            "flush_then_key_up" if defer or not live else "live",
            slot,
        )

    def _abort_ime_voice_delivery_locked(
        self,
        reason: str,
        *,
        result: Optional[str] = None,
    ) -> None:
        """安全中止：不作跳过 settle 的预卷，不把剩余前缀切到直播。"""

        had_down = (
            self._voice_shortcut.controller.active
            or self._ime_voice_key_up_after_preroll
        )
        if result == bridge_runtime_status.VOICE_RUNTIME_OUTPUT_WRITE_FAILED:
            voice_setup_verification.mark_output(
                self, getattr(self, "_ime_voice_output_generation", None),
                written=False, released=True,
            )
        self._cancel_ime_voice_capture_locked(reason)
        self._voice_pcm_forwarding_enabled = False
        if had_down:
            self._apply_ime_voice_key_up_locked(reason)
        self._finish_voice_mic_gesture()
        if result is not None:
            self._set_runtime_voice_result(result)
        self._logger.error("ime voice delivery aborted: %s", reason)

    def _abort_ime_voice_submit_failed_locked(self, token: object) -> None:
        """writer.submit 失败：剩余前缀不送、不切直播、抬起已按下的键。"""

        if not self._ime_delivery_owns_token_locked(token):
            return
        remaining_frames = len(self._ime_voice_prefix_frames)
        remaining_samples = self._ime_voice_prefix_samples
        self._logger.error(
            "ime voice preroll submit failed: remaining prefix frames=%s samples=%s "
            "will not be written; not splicing live",
            remaining_frames,
            remaining_samples,
        )
        self._abort_ime_voice_delivery_locked(
            "playback writer submit failed",
            result=bridge_runtime_status.VOICE_RUNTIME_OUTPUT_WRITE_FAILED,
        )

    def _ime_voice_can_start_new_press_locked(self) -> bool:
        """上一记已经松手（或仅音频路径已停），但预卷还在，允许开新会话。"""

        previous_released = self._voice_mic_gesture_hid_released or (
            not self._voice_mic_gesture_sources_down
            and not self._voice_shortcut_physical_sources_down
            and (
                self._ime_voice_key_up_after_preroll
                or self._voice_mic_gesture_audio_stopped
            )
        )
        if not previous_released:
            return False
        return (
            self._ime_prefix_delivery_incomplete_locked()
            or self._ime_voice_key_up_after_preroll
            or self._ime_voice_delivery_token is not None
            or (
                self._voice_mic_gesture_active
                and self._voice_shortcut.controller.active
            )
        )

    def _ime_voice_session_needs_handoff_locked(self) -> bool:
        # controller.active is also True during the classify window of the
        # current press, before KEY_DOWN has actually been delivered. Only a
        # landed host key or an in-flight delivery counts as a previous hold.
        flush = self._ime_voice_flush_thread
        host_key_down = self._voice_shortcut.pending_tokens is not None
        return bool(
            self._ime_prefix_delivery_incomplete_locked()
            or self._ime_voice_delivery_token is not None
            or self._ime_voice_key_up_after_preroll
            or self._voice_pcm_forwarding_enabled
            or host_key_down
            or (flush is not None and flush.is_alive())
        )

    def _begin_ime_voice_handoff_locked(self, reason: str, *, keep_gesture: bool = False) -> None:
        """上一轮已确认的音频必须送完再 KEY_UP；新按下立刻独立缓存。"""

        already = self._ime_voice_handoff_pending
        if (
            self._ime_voice_delivery_token is not None
            and not self._ime_voice_prefix_frozen
        ):
            self._freeze_ime_voice_prefix_locked(self._ime_voice_delivery_token)
        self._ime_voice_key_up_after_preroll = True
        self._ime_voice_handoff_pending = True
        self._voice_pcm_forwarding_enabled = False
        if not already and not keep_gesture:
            # Detach the old physical gesture once so the new press can start
            # immediately, without KEY_UP or dropping committed audio.
            # A second arm (capture after the new gesture is booked) must not
            # clear the new press sources, or the later release is ignored.
            self._voice_mic_gesture_active = False
            self._voice_mic_gesture_hid_released = False
            self._voice_mic_gesture_sources_down.clear()
            self._voice_shortcut_physical_sources_down.clear()
            self._voice_gesture.reset()
        if not self._ime_prefix_delivery_incomplete_locked():
            self._schedule_ime_output_flush_then_key_up_locked(reason)
        self._logger.info("ime voice handoff armed: %s", reason)

    def _ime_voice_should_flush_before_key_up_locked(self) -> bool:
        if (
            self._ime_voice_handoff_pending
            or self._ime_voice_delivery_token is not None
            or self._voice_pcm_forwarding_enabled
        ):
            return True
        writer = getattr(self._voice_audio, "writer", None)
        if writer is None:
            return False
        return bool(getattr(writer, "pending_count", 0))

    def _ime_voice_should_classify_during_release_locked(self) -> bool:
        """True while the previous utterance still owes its tail or flush."""

        if self._ime_voice_release_tail_timer is not None:
            return True
        flush = self._ime_voice_flush_thread
        if flush is not None and flush.is_alive():
            return True
        return bool(self._ime_voice_key_up_after_preroll)

    def _defer_ime_voice_press_if_releasing_locked(
        self, button_id: str, event_source: str
    ) -> bool:
        """Remember a press that arrived during the post-KEY_UP debounce.

        Presses that arrive during the release tail or output flush are
        classified in place and get a producer immediately. Do not wait
        to replay an empty press after the previous KEY_UP.
        """

        should_classify = getattr(
            self, "_ime_voice_should_classify_during_release_locked", None
        )
        if callable(should_classify) and should_classify():
            return False
        if not self._ime_voice_press_is_debounced_locked():
            return False
        # KEY_UP and IME restore are already done. A post-release debounce
        # must not park this press and later drop it as "owner released".
        self._ime_voice_release_debounce_until = 0.0
        self._logger.info(
            "voice press after completed utterance starts immediately: button=%s source=%s",
            button_id,
            event_source,
        )
        return False

    def _schedule_deferred_ime_voice_retry_locked(self, edges) -> None:
        delay = max(0.0, self._ime_voice_release_debounce_until
                    - float(self._ime_voice_release_debounce_clock()))
        deferred_generation = self._ime_voice_deferred_repress
        try:
            timer = threading.Timer(
                delay, lambda generation=deferred_generation: self._retry_deferred_ime_voice_press(generation)
            )
            timer.daemon = True
            timer.start()
        except Exception as exc:
            deferred = self._ime_voice_deferred_repress
            if deferred is deferred_generation:
                self._ime_voice_deferred_repress = None
            self._logger.warning(
                "deferred voice retry timer failed: error_type=%s", type(exc).__name__
            )

    def _retry_deferred_ime_voice_press(self, expected_generation=None) -> None:
        # Preserve physical times, but never replay a superseded session/press.
        with self._input_arbitration_lock:
            with self._voice_shortcut.lock:
                deferred = self._ime_voice_deferred_repress
                if deferred is None:
                    return
                if expected_generation is not None and deferred is not expected_generation:
                    return
                if not (self._accept_input_events and self._accept_ble_events):
                    self._ime_voice_deferred_repress = None
                    return
                flush = self._ime_voice_flush_thread
                if (self._ime_voice_release_tail_timer is not None
                        or (flush is not None and flush.is_alive())):
                    return  # This release owner retries only after its KEY_UP.
                self._ime_voice_deferred_repress = None
                button_id, event_source, edges = deferred
                with self._voice_edge_condition:
                    if (edges is None or edges is not self._voice_edge_current
                            or edges.attached or edges.down_at is None
                            or (edges.up_at is None and not edges.sources_down)):
                        self._logger.info("deferred voice press dropped; owner invalid or superseded")
                        return
                    up_at = edges.up_at
                self._ime_voice_release_debounce_until = 0.0
                self._ime_voice_tail_already_waited = False
            self._voice_event_observed_at = edges.down_at
            self._voice_event_edges = edges
            self._logger.info(
                "retrying observed voice press after session end: "
                "button=%s source=%s already_up=%s down_at=%s",
                button_id, event_source, up_at is not None, edges.down_at,
            )
            self._on_button_event_serialized(button_id, True, event_source=event_source)
            if up_at is not None:
                self._voice_event_observed_at = up_at
                self._voice_event_edges = edges
                self._on_button_event_serialized(button_id, False, event_source=event_source)

    def _notify_rejected_voice_press(self, message: str = "这次按压未生效，请稍候重按。") -> None:
        self._logger.warning("voice press rejected before admission; retry required")
        try:
            theme = config.voice_cycle_toast_theme(self._config)
            if theme != config.VOICE_CYCLE_TOAST_OFF:
                self._voice_mode_toast.show(
                    message, theme, config.voice_cycle_toast_offset(self._config),
                )
        except Exception as exc:
            self._logger.warning("voice retry notice failed: error_type=%s", type(exc).__name__)

    def _ime_voice_press_is_debounced_locked(self) -> bool:
        """True while the release tail/flush is running, or shortly after KEY_UP."""

        if self._voice_shortcut_physical_sources_down:
            return False
        if self._ime_voice_release_tail_timer is not None:
            return True
        flush = self._ime_voice_flush_thread
        if flush is not None and flush.is_alive():
            return True
        clock = self._ime_voice_release_debounce_clock
        try:
            now = float(clock())
        except Exception:
            return False
        return now < self._ime_voice_release_debounce_until

    def _mark_ime_voice_release_debounce_locked(self) -> None:
        # A release tail already delayed KEY_UP. Do not add another full
        # tail-length window after that, or a new hold that begins as the
        # tail ends is discarded for its whole duration.
        if self._ime_voice_tail_already_waited:
            self._ime_voice_tail_already_waited = False
            self._ime_voice_release_debounce_until = 0.0
            return
        delay = max(0.0, float(self._ime_voice_release_debounce_seconds))
        if delay <= 0:
            self._ime_voice_release_debounce_until = 0.0
            return
        self._ime_voice_release_debounce_until = (
            float(self._ime_voice_release_debounce_clock()) + delay
        )

    def _cancel_ime_voice_release_tail_locked(self) -> None:
        timer = self._ime_voice_release_tail_timer
        self._ime_voice_release_tail_timer = None
        self._ime_voice_release_tail_token = None
        if timer is None:
            return
        cancel = getattr(timer, "cancel", None)
        if not callable(cancel):
            return
        try:
            cancel()
        except BaseException as exc:  # noqa: BLE001 - token already cleared
            self._logger.warning(
                "ime voice release tail cancel failed: error_type=%s",
                type(exc).__name__,
            )
        try:
            from . import task_switcher_diagnostics
            task_switcher_diagnostics.notify_ime_tail(phase="cancelled", reason="cancelled")
        except Exception:
            pass

    def _ime_voice_should_release_tail_locked(self) -> bool:
        if float(self._ime_voice_release_tail_seconds) <= 0:
            return False
        return bool(
            self._voice_shortcut.controller.active
            or self._voice_shortcut.pending_tokens is not None
            or (self._ime_capture_snapshot is not None
                and getattr(self, "_ime_capture_restore_timer", None) is None)
            or self._ime_voice_key_up_after_preroll
            or self._voice_pcm_forwarding_enabled
        )

    def _start_ime_voice_flush_thread_locked(self, token: object, reason: str) -> None:
        thread = self._ime_voice_flush_thread
        if thread is not None and thread.is_alive():
            return
        self._ime_voice_flush_reason = reason
        owner = object()
        self._ime_voice_flush_owner = owner
        thread = threading.Thread(
            target=self._ime_voice_flush_then_key_up,
            args=(token, reason, owner),
            name="ime-voice-flush",
            daemon=True,
        )
        self._ime_voice_flush_thread = thread
        thread.start()

    def _arm_ime_voice_release_tail_locked(
        self, token: object, reason: str, tail: float
    ) -> None:
        owner = object()
        try:
            timer = self._ime_voice_release_tail_timer_factory(
                tail,
                lambda token=token, reason=reason, owner=owner: self._ime_voice_release_tail_elapsed(
                    token, reason, owner=owner
                ),
            )
            if isinstance(timer, threading.Thread):
                timer.daemon = True
            self._ime_voice_release_tail_token = owner
            self._ime_voice_release_tail_timer = timer
            self._logger.info(
                "ime voice release tail armed: %.0fms reason=%s",
                tail * 1000.0,
                reason,
            )
            try:
                from . import task_switcher_diagnostics
                task_switcher_diagnostics.notify_ime_tail(phase="armed", reason=str(reason))
            except Exception:
                pass
            timer.start()
        except BaseException as exc:  # noqa: BLE001 - still flush and KEY_UP
            self._ime_voice_release_tail_timer = None
            self._ime_voice_release_tail_token = None
            self._logger.info(
                "ime voice release tail timer failed: error_type=%s; flushing now",
                type(exc).__name__,
            )
            self._start_ime_voice_flush_thread_locked(token, reason)

    def _ime_voice_release_tail_elapsed(self, token: object, reason: str, *, owner: object = None) -> None:
        with self._voice_shortcut.lock:
            if (self._ime_voice_release_tail_timer is None
                    or owner is None or owner is not self._ime_voice_release_tail_token):
                return
            self._ime_voice_release_tail_timer = None
            self._ime_voice_release_tail_token = None
            self._ime_voice_tail_already_waited = True
            self._logger.info("ime voice release tail finished: %s", reason)
            try:
                from . import task_switcher_diagnostics
                task_switcher_diagnostics.notify_ime_tail(phase="finished", reason=str(reason))
            except Exception:
                pass
            self._start_ime_voice_flush_thread_locked(token, reason)

    def _schedule_ime_output_flush_then_key_up_locked(self, reason: str) -> None:
        """Keep CABLE and the hold hotkey through a short tail, then KEY_UP."""

        self._ime_voice_key_up_after_preroll = True
        # Physical release often already turned forwarding off. The tail
        # must turn it back on for late frames of this utterance. A new
        # press will switch the producer to the next capture ring via
        # handoff; do not feed the next utterance into this one.
        if not self._ime_voice_handoff_pending:
            self._voice_pcm_forwarding_enabled = True
        token = self._ime_voice_delivery_token
        self._ime_voice_flush_reason = reason
        if self._ime_voice_release_tail_timer is not None:
            return
        thread = self._ime_voice_flush_thread
        if thread is not None and thread.is_alive():
            return
        tail = max(0.0, float(self._ime_voice_release_tail_seconds))
        if tail > 0:
            self._arm_ime_voice_release_tail_locked(token, reason, tail)
            return
        self._start_ime_voice_flush_thread_locked(token, reason)

    def _ime_voice_flush_then_key_up(self, token: object, reason: str, owner: object = None) -> None:
        with self._voice_shortcut.lock:
            if owner is None or owner is not self._ime_voice_flush_owner:
                return
            if token is not None and not self._ime_delivery_owns_token_locked(token):
                return
            audio = self._voice_audio
            output_generation = getattr(self, "_ime_voice_output_generation", None)
        flush_result = None
        try:
            if audio is not None:
                flush_result = audio.flush("ime output complete")
        except BaseException as exc:  # noqa: BLE001 - still release the host key
            self._logger.warning(
                "ime voice output flush failed on %s: error_type=%s",
                reason,
                type(exc).__name__,
            )
        with self._voice_shortcut.lock:
            if owner is not self._ime_voice_flush_owner:
                return
            if token is not None and not self._ime_delivery_owns_token_locked(token):
                return
            self._ime_voice_flush_owner = None
            writer = getattr(audio, "writer", None)
            written = voice_setup_verification.output_written(
                writer, output_generation, flush_result
            )
            if writer is not None and hasattr(writer, "set_output_generation"):
                # 已提交的上一会话帧已过屏障；之后队列里残留的旧 generation 不再写入。
                writer.set_output_generation(object())
            self._ime_voice_output_generation = None
            self._ime_voice_delivery_token = None
            self._voice_pcm_forwarding_enabled = False
            plugin = getattr(self, "_wetype_auto", None)
            native_hold = self._voice_shortcut.pending_tokens if plugin else None
            if plugin:
                draft = plugin.pending
                owns_output = output_generation is not None and draft is not None and draft.token is output_generation
                # Protocol 0.4.15 tracked only RAlt and supplied no key snapshot.
                # This fallback settles an existing release; it never sends a down.
                expected_hold = (getattr(draft, "hold_tokens", ("ralt",)) if owns_output
                                 else getattr(plugin, "watch_tokens", ("ralt",)))
                owns_hold = native_hold is not None and native_hold == expected_hold
                if owns_output and native_hold is not None and not owns_hold:
                    # This drained audio belongs to the draft. The current key
                    # and its watchdog belong to another owner.
                    self._ime_voice_flush_thread = None
                    plugin.completed(output_generation, written, False)
                    voice_setup_verification.mark_output(self, output_generation, written=written, released=False)
                    return
            released = self._apply_ime_voice_key_up_locked(
                reason, defer_route_restore=bool(written),
            )
            if plugin:
                if (owns_output and owns_hold and released
                        and self._voice_shortcut.pending_tokens == native_hold):
                    released = self._voice_shortcut.release_pending()
                native_up = owns_hold and released and self._voice_shortcut.pending_tokens is None
                plugin.completed(output_generation, written, native_up)
                if native_up:
                    plugin.native_released()
            voice_setup_verification.mark_output(
                self, output_generation, written=written, released=released
            )
            # The flush thread is still this call; do not let a new press
            # that arrives as KEY_UP finishes be classified as debounced.
            self._ime_voice_flush_thread = None
            if not released:
                # Key release or capture restoration is incomplete. Never
                # inject a second down/tap; normal reconnect cleanup retries
                # the retained key and/or original capture-snapshot debt.
                self._accept_ble_events = False
                self._ble_callback_generation += 1
                self._invalidate_ime_voice_release_intents_locked()
                return
            retry_after_release = self._ime_voice_deferred_repress is not None
            if self._ime_voice_handoff_pending:
                self._maybe_start_ime_voice_handoff_delivery_locked()
                retry_after_release = False
            elif not self._ime_voice_newer_press_owns_controller_locked():
                self._finish_voice_mic_gesture()
            self._flush_pending_short_tap_cycle_locked()
        if retry_after_release:
            threading.Timer(0.0, self._retry_deferred_ime_voice_press).start()

    def _maybe_start_ime_voice_handoff_delivery_locked(self) -> None:
        action = self._ime_voice_pending_confirm_action
        slot = self._ime_voice_pending_confirm_slot
        released = self._ime_voice_pending_confirm_release
        if action is None:
            # 新按下可能还在分类窗口里缓存，不能把新捕获清掉，
            # 也不能清掉 handoff_pending，否则后续 PCM 会走错缓冲。
            if (
                self._voice_delayed_press_token is not None
                or self._ime_voice_capture_pending
            ):
                return
            self._ime_voice_handoff_pending = False
            self._ime_voice_pending_confirm_release = False
            self._finish_voice_mic_gesture()
            if getattr(self, "_ime_capture_restore_timer", None) is None:
                self._restore_ime_capture_switch_locked()
            return
        self._ime_voice_pending_confirm_action = None
        self._ime_voice_pending_confirm_slot = None
        self._ime_voice_pending_confirm_release = False
        self._ime_voice_handoff_pending = False
        plugin = getattr(self, "_wetype_auto", None)
        if (not (plugin and plugin.armed)
                and getattr(self, "_voice_network_monitor", None) is not None
                and not self._wetype_network_allows_delivery_locked(slot, prepared=True)):
            return
        released_handoff = bool(released)
        needs_key_up = released_handoff or not self._physical_voice_button_is_down_locked()
        draft = self._wetype_continuation_press_locked()
        if draft is not None:
            # The new producer can be ATVV-only. A's key-up debt and the absence
            # of a HID down do not show that this particular press has ended.
            released_handoff = needs_key_up = draft.physical_up is not None or draft.press.up_at is not None
        owner = self._playback_owner_locked()
        if released_handoff:
            # This confirm was physically released before delivery. Do not arm
            # another playback generation for that already-released handoff.
            self._revoke_physical_playback_locked(owner)
        else:
            self._begin_playback_unmute_locked()
        if self._apply_ime_capture_switch_locked() is False:
            self._cancel_uncommitted_playback_unmute_locked()
        if plugin and plugin.confirm(slot, released=needs_key_up):
            return
        self._switch_voice_tsf_locked(slot)
        if released_handoff:
            delivered = bool(self._voice_shortcut.apply(
                action,
                voice_slot=slot,
                inject_mode=self._voice_slot_inject_mode(slot),
            ))
        else:
            delivered = self._deliver_playback_unmute_hotkey_locked(
                lambda: self._voice_shortcut.apply(
                    action,
                    voice_slot=slot,
                    inject_mode=self._voice_slot_inject_mode(slot),
                )
            )
        if not delivered:
            if plugin:
                plugin.original_failed()
            voice_setup_verification.mark_press(
                self, getattr(self, "_voice_press_snapshot", None),
                voice_setup_verification.HOTKEY_FAILED,
            )
            self._cancel_ime_voice_capture_locked(
                "handoff delayed voice shortcut press delivery failed"
            )
            self._voice_shortcut.controller.cancel_pending()
            self._finish_voice_mic_gesture()
            return
        log_target = getattr(self, "_log_voice_hotkey_injection_target_locked", None)
        if callable(log_target):
            log_target(self._voice_slot_inject_mode(slot))
        started = self._begin_ime_voice_delivery_locked(
            slot, confirm_release=needs_key_up
        )
        if needs_key_up:
            # Keep the legal tail on flush-then-KEY_UP even if a later edit
            # reintroduces initializer wipe. Do not reopen playback permission.
            self._ime_voice_key_up_after_preroll = True
        self._logger.info(
            "ime voice handoff started new delivery: slot=%s delivery=%s "
            "released=%s confirm_release=%s",
            slot,
            started,
            released,
            needs_key_up,
        )

    def _supersede_ime_voice_session_locked(self, reason: str) -> None:
        """新按下不得截断上一轮已确认的话语；只启动交接。"""

        if not self._ime_voice_session_needs_handoff_locked():
            return
        self._begin_ime_voice_handoff_locked(reason)

    def _ime_voice_preroll_playback_loop(self, token: object) -> None:
        """只播放冻结前缀：用单调时钟期限按实时节奏写入，再追赶积压并切直播。"""

        current = threading.current_thread()
        try:
            self._ime_voice_preroll_playback_loop_body(token)
        finally:
            with self._voice_shortcut.lock:
                if self._ime_voice_preroll_thread is current:
                    self._ime_voice_preroll_playing = False

    def _ime_voice_preroll_playback_loop_body(self, token: object) -> None:
        clock = self._ime_voice_preroll_clock
        sleeper = self._ime_voice_preroll_sleep
        # 1) 若前缀过短且用户还按着，先在未冻结的捕获缓冲里再等一小段。
        wait_seconds = 0.0
        with self._voice_shortcut.lock:
            if not self._ime_delivery_owns_token_locked(token):
                return
            if not self._ime_voice_key_up_after_preroll:
                have = self._ime_voice_capture_samples / float(_IME_VOICE_SAMPLE_RATE)
                minimum = float(self._ime_voice_min_preroll_seconds)
                if have < minimum:
                    wait_seconds = minimum - have
        if wait_seconds > 0:
            deadline = clock() + wait_seconds
            remaining = deadline - clock()
            if remaining > 0:
                try:
                    sleeper(remaining)
                except BaseException:  # noqa: BLE001 - still freeze what we have
                    pass
        with self._voice_shortcut.lock:
            if not self._ime_delivery_owns_token_locked(token):
                return
            if not self._freeze_ime_voice_prefix_locked(token):
                return
        # 2) 按单调期限只播放冻结前缀，工作耗时从睡眠里扣掉。
        deadline = clock()
        while True:
            sleep_seconds = 0.0
            with self._voice_shortcut.lock:
                if not self._ime_delivery_owns_token_locked(token):
                    return
                frame = self._pop_ime_voice_prefix_frame_locked(token)
                if frame is None:
                    break
                slot = self._ime_voice_preroll_slot
            if frame is None:
                break
            # 提交不在语音锁里阻塞：慢 sink 只阻塞预卷线程。
            status = "full"
            while status == "full":
                status = self._enqueue_ime_voice_frame(
                    token, frame, slot, block_timeout=0.25
                )
                if status == "ok":
                    break
                if status == "stale":
                    return
                if status == "failed":
                    with self._voice_shortcut.lock:
                        self._abort_ime_voice_submit_failed_locked(token)
                    return
                try:
                    sleeper(0.01)
                except BaseException:  # noqa: BLE001 - retry enqueue
                    pass
            deadline += len(frame) / float(_IME_VOICE_SAMPLE_RATE)
            remaining = deadline - clock()
            if remaining > 0:
                try:
                    sleeper(remaining)
                except BaseException:  # noqa: BLE001 - keep draining this token
                    pass
        # 积压在锁外按帧追赶，队列暂时满时等待而不是永久失败。
        while True:
            frame = None
            slot = None
            with self._voice_shortcut.lock:
                if not self._ime_delivery_owns_token_locked(token):
                    return
                frame = self._pop_ime_voice_live_backlog_frame_locked(token)
                slot = self._ime_voice_preroll_slot or self._ime_voice_capture_slot
                if frame is None:
                    self._finish_ime_voice_preroll_locked(token, live=True)
                    return
            status = "full"
            while status == "full":
                status = self._enqueue_ime_voice_frame(
                    token, frame, slot, block_timeout=0.25
                )
                if status == "ok":
                    break
                if status == "stale":
                    return
                if status == "failed":
                    with self._voice_shortcut.lock:
                        self._abort_ime_voice_submit_failed_locked(token)
                    return
                try:
                    sleeper(0.01)
                except BaseException:  # noqa: BLE001 - retry enqueue
                    pass

    def _discard_ime_voice_new_utterance_capture_locked(self, reason: str) -> None:
        """Drop only the next-utterance ring; keep the previous delivery."""

        frames = len(self._ime_voice_capture_frames)
        samples = self._ime_voice_capture_samples
        if self._ime_voice_handoff_pending or self._ime_voice_key_up_after_preroll:
            self._ime_voice_capture_frames = []
            self._ime_voice_capture_samples = 0
            self._ime_voice_capture_pending = False
            self._ime_voice_pending_confirm_action = None
            self._ime_voice_pending_confirm_slot = None
            self._ime_voice_pending_confirm_release = False
            self._ime_voice_handoff_pending = False
            delayed = getattr(self, "_voice_delayed_press_token", None)
            if delayed is not None:
                self._drop_voice_delayed_press_locked()
            self._log_ime_voice_capture_decision_locked("dropped", reason)
            return
        self._cancel_ime_voice_capture_locked(reason)
        self._logger.info(
            "ime voice utterance dropped: reason=%s frames=%s samples=%s",
            reason,
            frames,
            samples,
        )

    def _apply_or_run_voice_short_tap_action_locked(self, action, reason: str) -> None:
        if action is None:
            return
        if action.kind != key_mapping.ActionKind.VOICE_MODE_CYCLE:
            self._apply_button_action(action)
            return
        self._run_voice_short_tap_cycle_locked(reason)

    def _flush_pending_short_tap_cycle_locked(self) -> None:
        if not self._ime_voice_pending_short_tap_cycle:
            return
        self._ime_voice_pending_short_tap_cycle = False
        action = self._ime_voice_pending_short_tap_action
        self._ime_voice_pending_short_tap_action = None
        if action is None:
            return
        self._apply_or_run_voice_short_tap_action_locked(
            action, "queued short tap after IME release"
        )

    def _handle_rc003_voice_short_tap_locked(self, reason: str) -> None:
        """One physical mic short press: switch the active voice mode.

        短按（延迟窗口内松手）一个键都不发，所以这里只推进循环游标并提示
        气泡。
        """

        press = getattr(self, "_voice_press_snapshot", None)
        if press is None or not press.is_tap(self._voice_clock_now()) or press.tap_sent:
            return
        plugin = getattr(self, "_wetype_auto", None)
        if plugin and not plugin.drop_producer:
            plugin.cancel_arm()
        action = press.policy.action
        if action is None:
            return
        press.tap_sent = True
        if self._ime_voice_should_classify_during_release_locked():
            self._ime_voice_pending_short_tap_cycle = True
            # Keep the immutable policy of the accepted tap. A later press or
            # settings reload must not supply its action when flush completes.
            self._ime_voice_pending_short_tap_action = action
            self._discard_ime_voice_new_utterance_capture_locked(
                "short tap during release tail"
            )
            self._logger.info(
                "voice short press queued until previous IME release finishes: "
                "reason=%s",
                reason,
            )
            return
        self._apply_or_run_voice_short_tap_action_locked(action, reason)

    def _ensure_voice_diagnostic_attempt(
        self,
        *,
        effective_hotkey_tokens: Optional[Tuple[str, ...]] = None,
    ) -> None:
        if self._voice_attempt_id is not None:
            return
        self._voice_shortcut.ui_confirmation = "unknown"
        self._voice_text_observation = "unknown"
        if not self._diagnostic_trace.enabled:
            # Preserve the active-attempt sentinel without collecting diagnostics.
            self._voice_attempt_id = ""
            return
        backend = _VOICE_HOTKEY_BACKEND_MARKED
        tokens = effective_hotkey_tokens or self._voice_shortcut.recorded_tokens()
        shortcut_mode = "hold"
        physicalizer_generation = -1
        physicalizer_installation_epoch = -1
        physicalizer_observed_generation = -1
        physicalizer_observed_installation_epoch = -1
        physicalizer_binding = "not_required"
        physicalizer_observation = "not_required"
        try:
            uses_right_alt = (
                win32_keys.VK_CODES["ralt"]
                in win32_keys.resolve_vk_codes(tokens)
            )
        except win32_keys.UnknownKeyTokenError:
            uses_right_alt = False
        if uses_right_alt and backend in {_VOICE_HOTKEY_BACKEND_MARKED}:
            with self._voice_key_physicalizer_lifecycle_lock:
                physicalizer = self._voice_key_physicalizer
                if physicalizer is not None:
                    physicalizer_observed_generation = int(
                        getattr(physicalizer, "tracker_generation", -1)
                    )
                    physicalizer_observed_installation_epoch = int(
                        getattr(physicalizer, "installation_epoch", -1)
                    )
                    physicalizer_binding = "observed"
                    physicalizer_observation = (
                        "accepting"
                        if bool(getattr(physicalizer, "accepts_new_down", True))
                        else "degraded"
                    )
                else:
                    physicalizer_binding = "unbound"
                    physicalizer_observation = "missing"
        self._voice_attempt_id = self._diagnostic_trace.begin_attempt(
            self._diagnostic_trace.current_gesture("mic"),
            provider="recorded_hotkey",
        )
        self._diagnostic_trace.emit(
            "voice_attempt_context",
            **self._diagnostic_trace.current_context(),
            backend=str(backend),
            provider_shortcut_mode=shortcut_mode,
            hotkey_tokens=list(tokens),
            physicalizer_binding=physicalizer_binding,
            physicalizer_generation=physicalizer_generation,
            physicalizer_installation_epoch=physicalizer_installation_epoch,
            physicalizer_observation=physicalizer_observation,
            physicalizer_observed_generation=physicalizer_observed_generation,
            physicalizer_observed_installation_epoch=(
                physicalizer_observed_installation_epoch
            ),
            **diagnostic_trace.foreground_context(),
        )

    def _finish_voice_diagnostic_attempt(
        self, result: str, **fields: object
    ) -> None:
        payload = {
            "host_ui": getattr(self._voice_shortcut, "ui_confirmation", "") or "unknown",
            "text_state": self._voice_text_observation or "unknown",
        }
        payload.update(fields)
        self._diagnostic_trace.end_attempt(
            self._voice_attempt_id,
            str(result),
            **payload,
        )
        self._voice_attempt_id = None

    def _wetype_network_for_slot_locked(self, slot: Optional[int]):
        monitor = getattr(self, "_voice_network_monitor", None)
        if monitor is None or slot is None:
            return None
        data = self._config
        cached_data, slots = getattr(self, "_voice_network_slots_cache", (None, set()))
        if data is not cached_data:
            from . import quick_setup_windows, wetype_voice_hotkey_windows

            entries = [entry for entry in config.enabled_voice_key_configs(data)
                       if entry["hotkey"] and not entry["plugin"]]
            automatic = data.get("voice_hotkey_source") == config.VOICE_HOTKEY_SOURCE_AUTO
            profiles = set()
            if any(entry["tsf_profile"] or entry["name"] == config.WETYPE_VOICE_KEY_NAME
                   for entry in entries):
                profiles = {item["id"].lower() for item in quick_setup_windows.wetype_input_methods()}
            detected = ""
            if automatic and any(entry["id"] == 1 for entry in entries):
                detected = wetype_voice_hotkey_windows.detect_wetype_hold_shortcut().hotkey
            slots = set()
            for entry in entries:
                if entry["tsf_profile"]:
                    matches = entry["tsf_profile"].lower() in profiles
                else:
                    matches = (
                        entry.get("provider") == config.VOICE_PROVIDER_WETYPE
                        or (entry["name"] == config.WETYPE_VOICE_KEY_NAME and bool(profiles))
                        or (entry["id"] == 1 and automatic and detected == entry["hotkey"])
                    )
                if matches:
                    slots.add(entry["id"])
            self._voice_network_slots_cache = data, slots
        return monitor if slot in slots else None

    def _warm_wetype_network(self, slot: int) -> None:
        monitor = self._wetype_network_for_slot_locked(slot)
        if monitor is not None:
            monitor.watch(probe=True)

    def _wetype_network_status_locked(self, slot: Optional[int]):
        monitor = self._wetype_network_for_slot_locked(slot)
        if monitor is None:
            return None
        monitor.watch(probe=True)
        return monitor.current()

    def _report_wetype_network_locked(self, status: voice_network.VoiceNetwork) -> None:
        message = voice_network.MESSAGES.get(status, "")
        self._set_runtime_voice_network_notice(status.value if message else "")
        if not message:
            self._voice_network_toast.hide()
            return
        self._logger.info("WeType voice network preflight: %s", status.value)
        theme = config.voice_cycle_toast_theme(self._config)
        color = ("#9a4c00" if theme == "light" else "#ffbf69") if status.permits_start else (
            "#a51425" if theme == "light" else "#ff9b9b"
        )
        self._voice_network_toast.show(
            ui_translation.translate_user_text(message),
            theme, config.voice_cycle_toast_offset(self._config) + 40, text_color=color,
        )

    def _cancel_wetype_network_wait_locked(self) -> None:
        waiting = getattr(self, "_voice_network_wait", None)
        self._voice_network_wait = None
        if waiting is not None:
            if waiting.timer is not None:
                waiting.timer.cancel()
            self._reset_wetype_extra_wait_locked(waiting)

    def _wait_for_wetype_network_locked(
        self, slot: int, send_device_open: bool, extra_button: str,
    ) -> bool:
        # There is no host hotkey or opened audio output owned by this wait.
        # The input thread never waits for the connectivity sampler.
        self._cancel_wetype_network_wait_locked()
        pending = voice_network.PendingVoiceStart(
            self._config, getattr(self, "_voice_press_snapshot", None),
            self._ble_callback_generation, slot, send_device_open, extra_button,
            time.monotonic() + voice_network.START_BUDGET,
        )
        self._voice_network_wait = pending
        return self._schedule_wetype_network_wait_locked(pending)

    def _schedule_wetype_network_wait_locked(self, pending: voice_network.PendingVoiceStart) -> bool:
        delay = min(0.05, max(0.0, pending.deadline - time.monotonic()))
        try:
            pending.timer = threading.Timer(delay, self._resume_wetype_network_start, (pending,))
            pending.timer.daemon = True
            pending.timer.start()
        except (OSError, RuntimeError):
            self._voice_network_wait = None
            self._reject_wetype_network_start_locked(voice_network.VoiceNetwork.UNKNOWN)
            return False
        return True

    def _resume_wetype_network_start(self, pending: voice_network.PendingVoiceStart) -> None:
        with self._voice_shortcut.lock:
            if self._voice_network_wait is not pending:
                return
            if pending.extra_button:
                owned = (self._extra_voice_slot_active == pending.slot
                         and pending.extra_button in self._voice_shortcut_physical_sources_down)
            else:
                press = getattr(self, "_voice_press_snapshot", None)
                owned = (self._voice_mic_gesture_active and press is not None
                         and press is pending.press and press.up_at is None
                         and self._active_rc003_voice_slot() == pending.slot)
            if (not owned or not self._accept_input_events or not self._accept_ble_events
                    or self._config is not pending.config
                    or self._ble_callback_generation != pending.ble_generation):
                self._cancel_wetype_network_wait_locked()
                return
            status = self._wetype_network_status_locked(pending.slot)
            if time.monotonic() >= pending.deadline:
                status = voice_network.VoiceNetwork.UNKNOWN
            elif status is voice_network.VoiceNetwork.UNKNOWN:
                if not self._schedule_wetype_network_wait_locked(pending):
                    self._reset_wetype_extra_wait_locked(pending)
                return
            self._voice_network_wait = None
            if status is not None and status.permits_start:
                started = self._handle_mic_button_pressed(
                    send_device_open=pending.send_device_open, voice_slot=pending.slot,
                    extra_button=pending.extra_button, network_classified=True,
                    allow_network_wait=False,
                )
                if started:
                    return
            elif status is not None:
                self._reject_wetype_network_start_locked(status)
            self._reset_wetype_extra_wait_locked(pending)

    def _reset_wetype_extra_wait_locked(self, pending: voice_network.PendingVoiceStart) -> None:
        if pending.extra_button and self._extra_voice_slot_active == pending.slot:
            self._voice_shortcut_physical_sources_down.discard(pending.extra_button)
            self._extra_voice_slot_active = None
            self._extra_voice_gestures[pending.slot].reset()

    def _wetype_audio_rejected_for_current_press_locked(self) -> bool:
        rejected = getattr(self, "_voice_network_denied_press", None)
        return rejected is not None and rejected is getattr(self, "_voice_press_snapshot", None)

    def _ignore_rejected_wetype_control_press_locked(self) -> bool:
        if not self._wetype_audio_rejected_for_current_press_locked():
            return False
        if (self._physical_voice_button_is_down_locked() or self._voice_audio_stream_active
                or self._unsolicited_mic_close_pending
                or self._voice_clock_now() - self._voice_network_denied_at < voice_network.CONTROL_RETRY_DELAY):
            return True
        # Some remotes never send audio or a matching stop without MIC_OPEN.
        # A later independent control press can start a fresh preflight.
        self._voice_network_denied_press = None
        self._finish_voice_mic_gesture()
        return False

    def _close_rejected_wetype_audio_locked(self) -> None:
        self._voice_pcm_forwarding_enabled = False
        if self._ble_session is None or self._unsolicited_mic_close_pending:
            return
        self._unsolicited_mic_close_pending = True
        try:
            self._ble_session.send_mic_close_threadsafe()
        except (OSError, RuntimeError) as exc:
            self._unsolicited_mic_close_pending = False
            self._logger.warning("WeType preflight MIC_CLOSE failed: %s", type(exc).__name__)

    def _finish_uncommitted_wetype_audio_stop_locked(self) -> bool:
        waiting = getattr(self, "_voice_network_wait", None)
        if waiting is None and not self._wetype_audio_rejected_for_current_press_locked():
            return False
        if self._ime_voice_session_needs_handoff_locked():
            # Audio may still belong to a committed previous turn.
            return False
        self._voice_audio_stream_active = False
        self._voice_audio_stop_processed = True
        self._voice_mic_gesture_audio_started = False
        self._voice_mic_gesture_audio_stopped = True
        self._unsolicited_mic_close_pending = False
        if not self._physical_voice_button_is_down_locked():
            self._cancel_wetype_network_wait_locked()
            self._voice_network_denied_press = None
            self._finish_voice_mic_gesture()
            self._apply_pending_voice_settings_if_idle_locked()
        return True

    def _reject_wetype_network_start_locked(
        self, status: voice_network.VoiceNetwork, *, prepared: bool = False,
    ) -> None:
        self._finish_voice_diagnostic_attempt("failed_before_send", reason=f"network_{status.value}")
        rejected_press = (getattr(self, "_voice_press_snapshot", None)
                          if self._voice_mic_gesture_active else None)
        if prepared:
            audio_started = self._voice_audio_stream_active
            # A confirmed, prepared press may already have opened the device or
            # routed local capture. Only use this path after old KEY_UP debt is
            # settled. Clear the logical down without emitting an orphan UP.
            self._cancel_ime_voice_capture_locked("WeType network preflight")
            self._voice_shortcut.controller.cancel_pending()
            self._force_voice_hold_release_locked("WeType network preflight", reconnect=False)
            self._voice_network_denied_press = rejected_press
            if rejected_press is not None and audio_started:
                self._unsolicited_mic_close_pending = True
        elif not self._ime_voice_session_needs_handoff_locked():
            self._voice_network_denied_press = getattr(self, "_voice_press_snapshot", None)
            self._voice_pcm_forwarding_enabled = False
            if self._voice_audio_stream_active:
                self._close_rejected_wetype_audio_locked()
        if self._wetype_audio_rejected_for_current_press_locked():
            self._voice_network_denied_at = self._voice_clock_now()
        if rejected_press is not None:
            voice_setup_verification.mark_press(
                self, rejected_press, voice_setup_verification.NETWORK_BLOCKED,
            )
        self._report_wetype_network_locked(status)

    def _wetype_network_allows_delivery_locked(self, slot: Optional[int], *, prepared: bool) -> bool:
        status = self._wetype_network_status_locked(slot)
        if status is None:
            return True
        if not status.permits_start:
            self._reject_wetype_network_start_locked(status, prepared=prepared)
            return False
        self._report_wetype_network_locked(status)
        return True

    def _handle_mic_button_pressed(
        self,
        *,
        send_device_open: bool = True,
        voice_slot: Optional[int] = None,
        extra_button: str = "",
        network_classified: bool = False,
        allow_network_wait: bool = True,
    ) -> bool:
        """Resolve and open the user-selected output endpoint FIRST; only
        send the hotkey if that succeeds, and only send MIC_OPEN if the
        hotkey itself fully delivered. This is the fail-closed ordering
        XRBM-014 review RETRY P1 #3 (endpoint) and review round 2 P1 #6
        (hotkey) both require: a device streaming audio into Windows
        without the configured hotkey having actually engaged voice typing
        is exactly the "opens after host-trigger failure" defect - so
        failure at either step suppresses MIC_OPEN, not just a missing
        endpoint.

        ``voice_slot`` names the hold-to-talk slot this press belongs to;
        the physical microphone resolves it from its own binding when the
        caller (an extra voice key) does not supply one.
        """

        if voice_slot is None:
            # 当前可用槽（循环游标或话筒键任意手势绑到的槽），不只看点按主绑定。
            voice_slot = self._active_rc003_voice_slot()
        elif extra_button:
            voice_setup_verification.skip_non_mic_shortcut(self)

        begin_realtime = getattr(self, "_try_begin_realtime_rc003_locked", None)
        candidate = (begin_realtime(voice_slot, send_device_open=send_device_open,
                                   classified=network_classified)
                     if callable(begin_realtime) else None)
        if candidate is not None:
            return candidate
        guard = getattr(self._voice_shortcut, "phone_voice_guard", None)
        if guard is not None and not guard.claim():
            return False

        plugin_voice = self._voice_slot_is_plugin(voice_slot)
        if (getattr(self, "_ime_capture_restore_timer", None) is not None
                and (plugin_voice or not self._ime_capture_switch_enabled())
                and not self._restore_ime_capture_switch_locked()):
            self._fail_deferred_ime_capture_restore_locked()
            return False

        plugin = getattr(self, "_wetype_auto", None)
        if plugin and not plugin.arm(voice_slot):
            return False
        if plugin_voice:
            # 插件模式（Vokie）：插件已连接时长按会把遥控器的 PCM 直接推给
            # 它；插件没连上时退回只重放它的那条快捷键。两种都不开虚拟声卡。
            self._drop_voice_delayed_press_locked()
            self._voice_pcm_forwarding_enabled = False
            if self._voice_shortcut.pending_tokens is not None:
                if not self._voice_shortcut.release_pending():
                    if self._voice_shortcut.pending_tokens == ("rctrl",):
                        if plugin:
                            plugin.cancel_arm()
                        self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED)
                        return False
                    self._voice_shortcut.pending_tokens = None
            self._force_release_plugin_voice_tokens_locked(
                "plugin voice press superseded"
            )
            # 短按只切换模式，绝不惊动 Vokie：按下先开话筒、把 PCM 缓起来，
            # 按满长按阈值才开插件会话并把缓冲补发过去。
            self._plugin_voice_started_this_press = False
            self._arm_plugin_voice_capture_locked(voice_slot)
            if not self._schedule_plugin_voice_hold_locked(voice_slot):
                self._set_runtime_voice_result(
                    bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED
                )
                return False
            self._logger.info(
                "plugin voice key armed for long press: slot=%s", voice_slot
            )
            return True

        # 插件那次按压如果没收干净（插件中途断开、松手事件丢了），
        # 残留的会话会继续吞普通语音，“这次跟 Vokie 说过话”的标记也会
        # 一直留着，让短按切换永远被跳过。没有真正在进行的插件按压时，
        # 普通按下从这里把插件状态清干净再继续。
        bridge = vokie_bridge.active_bridge()
        plugin_press_pending = bool(
            bridge is not None
            and bridge.connected()
            and (
                self._plugin_voice_press_token is not None
                or self._plugin_voice_capture_pending
                or self._plugin_voice_audio_active
                or self._plugin_voice_injected_tokens is not None
            )
        )
        if not plugin_press_pending:
            self._force_release_plugin_voice_tokens_locked(
                "plugin state cleared before normal press"
            )
            self._plugin_voice_started_this_press = False

        if self._defer_ime_voice_press_if_releasing_locked("mic", "mic_button"):
            return False

        # 用户又按下了话筒：还没落地的延迟按下让位给这次真实按下。
        self._drop_voice_delayed_press_locked()

        self._ensure_voice_diagnostic_attempt()
        self._voice_network_denied_press = None
        if not self._accept_input_events or not self._accept_ble_events:
            self._voice_pcm_forwarding_enabled = False
            self._finish_voice_diagnostic_attempt(
                "failed_before_send", reason="input_unavailable"
            )
            return False

        if self._ble_session is None:
            self._voice_pcm_forwarding_enabled = False
            self._logger.info("voice ignored: BLE voice session is not connected")
            self._finish_voice_diagnostic_attempt(
                "failed_before_send", reason="ble_unavailable"
            )
            return False

        status = (self._wetype_network_status_locked(voice_slot)
                  if getattr(self, "_voice_network_monitor", None) is not None else None)
        if status is not None and not status.permits_start and not (plugin and plugin.armed):
            if not network_classified and self._voice_shortcut_press_delay_enabled(voice_slot):
                # Keep the existing tap classifier, but do not prepare any
                # capture or host keys until the hold and network are ready.
                return self._arm_voice_shortcut_press_delay_locked(
                    partial(
                        self._handle_mic_button_pressed, send_device_open=send_device_open,
                        voice_slot=voice_slot, extra_button=extra_button, network_classified=True,
                    ),
                    voice_slot,
                )
            press = getattr(self, "_voice_press_snapshot", None)
            if (status is voice_network.VoiceNetwork.UNKNOWN and allow_network_wait
                    and (extra_button or (press is not None and press.up_at is None))):
                return self._wait_for_wetype_network_locked(voice_slot, send_device_open, extra_button)
            self._reject_wetype_network_start_locked(status)
            return False
        if network_classified and not extra_button:
            press = getattr(self, "_voice_press_snapshot", None)
            if press is None or press.up_at is not None:
                return False

        if self._voice_shortcut.pending_tokens is not None:
            flush = self._ime_voice_flush_thread
            previous_ime_key_still_owed = (
                self._ime_voice_delivery_token is not None
                or self._ime_voice_key_up_after_preroll
                or self._ime_prefix_delivery_incomplete_locked()
                or self._ime_voice_handoff_pending
                or (flush is not None and flush.is_alive())
            )
            if previous_ime_key_still_owed:
                self._logger.info(
                    "voice press keeping previous host key down until IME output flush"
                )
            elif not self._voice_shortcut.release_pending():
                if self._voice_shortcut.pending_tokens == ("rctrl",):
                    if plugin:
                        plugin.cancel_arm()
                    self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_HOST_STOP_FAILED)
                    self._finish_voice_diagnostic_attempt("failed_before_send", reason="right_ctrl_pending")
                    return False
                self._logger.info(
                    "voice earlier hotkey release failed; clearing pending state for a new press"
                )
                self._voice_shortcut.pending_tokens = None
                self._voice_shortcut.controller.cancel_pending()
            else:
                self._voice_shortcut.pending_tokens = None

        # 打开输出可能要一百多毫秒：先把预录缓冲挂上，这段时间到达的 PCM
        # 不会丢，也不会在输入法尚未武装时漏进 CABLE。
        # 播放恢复与采集切换并行，不改变分类窗、settle 或 release tail。
        should_classify = getattr(
            self, "_ime_voice_should_classify_during_release_locked", None
        )
        previous_release_owed = bool(should_classify()) if callable(should_classify) else False
        if previous_release_owed:
            # The previous utterance still owns the unmute generation and
            # capture switch. Arm a producer only; open the next generation
            # after that KEY_UP and restore, when this press's own hotkey lands.
            self._logger.info(
                "voice press deferred unmute and capture switch until previous IME release"
            )
            _trace_ime_capture_route(self, "prepare", "deferred_previous_release")
        else:
            self._begin_playback_unmute_locked()
            # 先把输入法的每应用捕获切到 CABLE Output，再缓存 / 发输入法热键。
            # Capture-switch failure must not leave a just-started unmute
            # generation armed, but it also must not change classify / settle /
            # release-tail control flow or suppress a later hotkey.
            if self._apply_ime_capture_switch_locked() is False:
                self._cancel_uncommitted_playback_unmute_locked()
        if not self._voice_slot_is_plugin(voice_slot):
            self._arm_ime_voice_capture_locked(voice_slot)

        if not self._voice_audio.open():
            if plugin:
                plugin.cancel_arm()
            self._voice_pcm_forwarding_enabled = False
            voice_setup_verification.mark_press(
                self, getattr(self, "_voice_press_snapshot", None),
                voice_setup_verification.AUDIO_FAILED,
            )
            self._set_runtime_voice_result(
                bridge_runtime_status.VOICE_RUNTIME_OUTPUT_OPEN_FAILED
            )
            self._logger.info(
                "voice failing closed: no usable output endpoint; hotkey/MIC_OPEN suppressed"
            )
            self._cancel_ime_voice_capture_locked("output open failed")
            self._cancel_uncommitted_playback_unmute_locked()
            self._restore_ime_capture_switch_locked()
            self._finish_voice_diagnostic_attempt(
                "failed_before_send", reason="output_open_failed"
            )
            return False

        self._capture_voice_focus_before()
        action = self._voice_shortcut.controller.on_mic_button_pressed()
        press_delayed = False
        if not self._voice_slot_is_plugin(voice_slot):
            # Classify only a valid tap; otherwise confirm immediate PTT.
            if not network_classified and self._voice_shortcut_press_delay_enabled(voice_slot):
                press_delayed = self._arm_voice_shortcut_press_delay_locked(action, voice_slot)
            elif self._ime_voice_session_needs_handoff_locked():
                # No classifier: confirm immediately, queue only for the old release debt.
                if plugin:
                    plugin.classified()
                self._ime_voice_pending_confirm_action = action
                self._ime_voice_pending_confirm_slot = voice_slot
                self._ime_voice_pending_confirm_release = False
                press_delayed = True
            else:
                press_delayed = False
            if (not network_classified and self._voice_shortcut_press_delay_enabled(voice_slot)
                    and not press_delayed):
                self._voice_pcm_forwarding_enabled = False
                self._cancel_ime_voice_capture_locked(
                    "classify timer failed to start"
                )
                self._cancel_uncommitted_playback_unmute_locked()
                self._restore_ime_capture_switch_locked()
                self._voice_shortcut.controller.cancel_pending()
                self._set_runtime_voice_result(
                    bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED
                )
                self._logger.info(
                    "voice failing closed: classify timer failed to start; "
                    "hotkey/MIC_OPEN suppressed"
                )
                self._finish_voice_diagnostic_attempt(
                    "failed_before_send", reason="classify_timer_failed"
                )
                return False
        action_delivered = True
        if not press_delayed and action is not None and plugin and plugin.confirm(voice_slot):
            press_delayed = True
            press = getattr(self, "_voice_press_snapshot", None)
            if press is not None:
                press.hold_sent = True
        if not press_delayed:
            if (getattr(self, "_voice_network_monitor", None) is not None
                    and not self._wetype_network_allows_delivery_locked(voice_slot, prepared=True)):
                return False
            self._switch_voice_tsf_locked(voice_slot)
            action_delivered = self._deliver_playback_unmute_hotkey_locked(
                lambda: self._voice_shortcut.apply(
                    action,
                    voice_slot=voice_slot,
                    inject_mode=self._voice_slot_inject_mode(voice_slot),
                )
            )
        if action_delivered and not press_delayed:
            press = getattr(self, "_voice_press_snapshot", None)
            if press is not None:
                press.hold_sent = True
            log_target = getattr(self, "_log_voice_hotkey_injection_target_locked", None)
            if callable(log_target):
                log_target(self._voice_slot_inject_mode(voice_slot))
        if not action_delivered:
            if plugin:
                plugin.original_failed()
            voice_setup_verification.mark_press(
                self, getattr(self, "_voice_press_snapshot", None),
                voice_setup_verification.HOTKEY_FAILED,
            )
            self._voice_focus_before = None
            self._voice_focus_provider = ""
            self._voice_focus_submit_method = ""
            self._voice_pcm_forwarding_enabled = False
            self._cancel_ime_voice_capture_locked("hotkey delivery failed")
            self._cancel_uncommitted_playback_unmute_locked()
            self._restore_ime_capture_switch_locked()
            self._set_runtime_voice_result(
                bridge_runtime_status.VOICE_RUNTIME_HOST_START_FAILED
            )
            # Nothing physically landed (win32_input.py's own batching already
            # rolled back any partial key-down), so clear the logical hold
            # without attempting a second delivery.
            self._voice_shortcut.controller.cancel_pending()
            self._logger.info(
                "voice failing closed: host hotkey delivery failed; device command suppressed"
            )
            self._finish_voice_diagnostic_attempt(
                "failed_after_send", reason="hotkey_delivery_failed"
            )
            return False

        if press_delayed:
            # 分类窗口内不写 CABLE、不下发热键；长按确认后由
            # ``_voice_shortcut_press_delay_elapsed`` 补 KEY_DOWN，等输入法
            # 武装后再按实时节奏预卷并打开实时转发。看门狗也等到热键真正
            # 落地再挂。若定时器在 arm 时同步触发（测试夹具），elapsed
            # 可能已经开始投递，这里不能把正在进行的投递关掉。
            if self._voice_delayed_press_token is not None:
                self._voice_pcm_forwarding_enabled = False
        else:
            if self._ime_voice_capture_pending:
                self._begin_ime_voice_delivery_locked(voice_slot)
            else:
                self._voice_pcm_forwarding_enabled = True
            self._diagnostic_trace.emit(
                "hotkey_sent",
                **self._diagnostic_trace.current_context(),
                backend=_VOICE_HOTKEY_BACKEND_MARKED,
            )
        self._set_runtime_voice_result(bridge_runtime_status.VOICE_RUNTIME_ACTIVE)
        self._set_runtime_voice_active(True)
        if not press_delayed and not self._arm_voice_hold_watchdog_locked():
            self._force_voice_hold_release_locked(
                "voice hold safety timer unavailable"
            )
            return False
        if self._uses_local_voice_microphone():
            # 模式2：声音来自插在这台电脑上的麦克风，遥控器那条流不需要
            # 开，也不该被转发（否则两路声音会叠在一起）。
            if not self._start_local_voice_capture_locked():
                self._logger.info(
                    "voice failing closed: local microphone unavailable"
                )
                self._force_voice_hold_release_locked(
                    "local voice microphone unavailable"
                )
                return False
        elif send_device_open and self._ble_session is not None:
            self._ble_session.send_mic_open_threadsafe()
        return True

    def _abort_voice_audio_start_locked(self, reason: str) -> None:
        self._voice_audio_stream_active = False
        self._voice_audio_stop_processed = True
        self._voice_audio_start_fallback_pending = False
        self._voice_raw_input_trigger_pending = False
        self._voice_pcm_forwarding_enabled = False
        self._set_runtime_voice_active(False)
        flush_result = self._voice_audio.flush(reason)
        if flush_result.error is not None:
            self._logger.error(
                "voice audio start rollback flush failed: %s",
                flush_result.error,
            )
        if self._voice_mic_gesture_active:
            self._voice_mic_gesture_audio_started = False
            self._voice_mic_gesture_audio_stopped = True
            if not self._voice_mic_gesture_sources_down:
                self._finish_voice_mic_gesture()

    def _capture_voice_focus_before(self) -> None:
        self._voice_focus_provider = "recorded_hotkey"
        self._voice_focus_submit_method = "hotkey_hold"
        snapshot = voice_interaction_diagnostics_windows.capture_focus_snapshot()
        self._voice_focus_before = snapshot
        self._diagnostic_trace.emit(
            "voice_focus_snapshot",
            **self._diagnostic_trace.current_context(),
            phase="before",
            provider=self._voice_focus_provider,
            submit_method=self._voice_focus_submit_method,
            supported=bool(snapshot.supported),
            foreground_pid=int(snapshot.foreground_pid),
            foreground_class=snapshot.foreground_class or "unknown",
            focus_handle=int(snapshot.focus_handle),
            focus_class=snapshot.focus_class or "unknown",
            text_length=(
                int(snapshot.text_length)
                if snapshot.text_length is not None
                else -1
            ),
            diagnostic=snapshot.error or "captured",
            voice_ui="unknown",
            foreground_executable=snapshot.foreground_executable,
            process_query_status=snapshot.process_query_status,
            foreground_thread_id=snapshot.foreground_thread_id,
            foreground_handle=snapshot.foreground_handle,
            foreground_stable=snapshot.foreground_stable,
            keyboard_layout=snapshot.keyboard_layout,
        )
        self._logger.info(
            "voice interaction start: provider=%s method=%s foreground_pid=%s "
            "foreground_class=%s focus_class=%s text_length=%s diagnostic=%s program=%s keyboard_layout=%s",
            self._voice_focus_provider,
            self._voice_focus_submit_method,
            snapshot.foreground_pid,
            snapshot.foreground_class or "unknown",
            snapshot.focus_class or "unknown",
            snapshot.text_length if snapshot.text_length is not None else "unavailable",
            snapshot.error or "captured",
            snapshot.foreground_executable or "unknown",
            snapshot.keyboard_layout,
        )

    def _log_voice_submission_observation(self):
        before = self._voice_focus_before
        if before is None:
            return None
        after = voice_interaction_diagnostics_windows.capture_focus_snapshot()
        observation = voice_interaction_diagnostics_windows.compare_submission(
            before,
            after,
        )
        self._voice_text_observation = str(observation.text_state)
        self._diagnostic_trace.emit(
            "voice_submission_observation",
            **self._diagnostic_trace.current_context(),
            provider=self._voice_focus_provider or "unknown",
            submit_method=self._voice_focus_submit_method or "unknown",
            supported=bool(after.supported),
            foreground_pid=int(after.foreground_pid),
            foreground_class=after.foreground_class or "unknown",
            focus_handle=int(after.focus_handle),
            focus_class=after.focus_class or "unknown",
            text_length=(
                int(after.text_length) if after.text_length is not None else -1
            ),
            focus_state=str(observation.focus_state),
            text_state=str(observation.text_state),
            text_delta=(
                int(observation.text_delta)
                if observation.text_delta is not None
                else -1
            ),
            diagnostic=after.error or "captured",
            voice_ui=getattr(self._voice_shortcut, "ui_confirmation", "") or "unknown",
            foreground_executable=after.foreground_executable,
            process_query_status=after.process_query_status,
            foreground_thread_id=after.foreground_thread_id,
            foreground_handle=after.foreground_handle,
            foreground_stable=after.foreground_stable,
            keyboard_layout=after.keyboard_layout,
            keyboard_layout_change=(
                "changed" if before.keyboard_layout != after.keyboard_layout else "same"
            ) if before.keyboard_layout and after.keyboard_layout and before.foreground_stable and after.foreground_stable else "unknown",
        )
        self._logger.info(
            "voice interaction result: provider=%s method=%s focus=%s "
            "text_length=%s delta=%s; host control completion alone does not prove "
            "text insertion",
            self._voice_focus_provider or "unknown",
            self._voice_focus_submit_method or "unknown",
            observation.focus_state,
            observation.text_state,
            (
                observation.text_delta
                if observation.text_delta is not None
                else "unavailable"
            ),
        )
        self._voice_focus_before = None
        self._voice_focus_provider = ""
        self._voice_focus_submit_method = ""
        return observation

    def _on_pcm_frame(
        self,
        samples,
        *,
        _ble_generation: Optional[int] = None,
        _arrival_sequence: Optional[int] = None,
    ) -> None:
        """Queue one immutable PCM frame without blocking the BLE worker."""

        with self._voice_shortcut.lock:
            candidate = getattr(self, "_realtime_rc003", None)
            if candidate is not None:
                # A retained closed adapter also consumes late PCM until a
                # fresh accepted press selects its next source/route.
                if (self._accepts_ble_callback(_ble_generation)
                        and candidate.ble_generation == self._ble_callback_generation):
                    candidate.write(samples)
                return
            if self._voice_pcm_forwarding_enabled:
                guard = getattr(self._voice_shortcut, "phone_voice_guard", None)
                if guard is not None and not guard.claim():
                    return
            if self._plugin_voice_audio_active:
                # 插件会话：遥控器的 PCM 直接经回环桥交给 Vokie 的插件，
                # 不碰虚拟声卡。
                if (
                    not self._accepts_ble_callback(_ble_generation)
                    or not self._voice_pcm_forwarding_enabled
                ):
                    return
                bridge = vokie_bridge.active_bridge()
                if bridge is None:
                    self._voice_pcm_forwarding_enabled = False
                    return
                frame = self._apply_voice_gain(
                    samples,
                    self._frame_gain_locked(self._plugin_voice_press_slot, samples),
                )
                if self._plugin_voice_mode_is_quick_note:
                    # 闪记没有 Vokie 自己的提示，波形直接画在这边的电平胶囊上。
                    self._update_voice_meter_locked(frame)
                if not bridge.send_audio(array.array("h", frame).tobytes()):
                    self._voice_pcm_forwarding_enabled = False
                return
            if self._plugin_voice_capture_pending:
                # 还没说话：先把 PCM 攒着，不惊动 Vokie。
                self._handle_plugin_voice_capture_frame_locked(
                    samples, _ble_generation
                )
                return
            if self._uses_local_voice_microphone() and _ble_generation is not None:
                # 模式2：远端 PCM 在分类缓存和直播里都要丢掉，不能混进本机前缀。
                return
            plugin = getattr(self, "_wetype_auto", None)
            if plugin and self._accepts_ble_callback(_ble_generation) and plugin.frame(samples):
                return
            if self._ime_voice_capture_pending:
                # 长按尚未确认，或确认后仍在 settle/预卷：PCM 只进预录
                # 缓冲，绝不抢先漏进 CABLE。
                self._handle_ime_voice_capture_frame_locked(
                    samples, _ble_generation
                )
                return
            sink = self._voice_audio.sink
            if (
                sink is None
                or not self._accepts_ble_callback(_ble_generation)
                or not self._voice_pcm_forwarding_enabled
            ):
                return
            if self._uses_local_voice_microphone() and _ble_generation is not None:
                # 模式2 的声音只来自本机麦克风。遥控器如果因为话筒键被按住
                # 也在送音频，一律丢掉，避免两路声音叠在一起。
                return
            if not self._voice_audio.ensure_writer(sink):
                self._voice_pcm_forwarding_enabled = False
                return
            writer = self._voice_audio.writer
            scaled = self._apply_voice_gain(
                samples,
                self._frame_gain_locked(self._active_rc003_voice_slot(), samples),
            )
            if writer is None or not writer.submit(
                scaled,
                generation=self._ime_voice_output_generation,
            ):
                self._voice_pcm_forwarding_enabled = False

    def _on_plugin_voice_session_accepted(self) -> None:
        """Vokie 接下会话：闪记的电平胶囊保持显示，其它模式照旧收气泡。"""

        if self._plugin_voice_mode_is_quick_note:
            return
        self._hide_voice_mode_toast()

    def _on_plugin_voice_link_lost(self) -> None:
        """插件链路断了：电平胶囊没人来收，这边自己收掉。"""

        self._plugin_voice_mode_is_quick_note = False
        self._hide_voice_level_capsule()
        self._hide_voice_mode_toast()
