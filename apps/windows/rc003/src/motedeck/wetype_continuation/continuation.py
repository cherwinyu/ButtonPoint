"""Remote PCM owner and adapter to ButtonPoint's normal paced CABLE delivery."""
from __future__ import annotations

import array
import itertools
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
import wave

from .. import atvv_protocol, audio_output, config, voice_continuation_settings, wetype_voice_hotkey_windows
from ..voice_recovery_files import expire_recordings, reserve
from . import commit_witness, editor_receipt, focus_diagnostics, focus_recovery
from .composition_guard import CompositionMonitor, CompositionSession
from .focus_recovery import FocusRecovery
from .recovery import MIN_RELEASE_GAP, modifiers_free, recover

SAMPLE_RATE = 16000
WAIT_NOTICE_MS = 18000
CACHE_NOTICE_DELAY = .4
COMPOSITION_GUARD_SECONDS = 4.
FOCUS_GRACE_SECONDS = .25
CLICK_NOTICE = "语音正在缓存 · 请保持按住语音键，点击当前窗口的输入框"
CLICK_AGAIN = "输入框还没有焦点 · 请继续按住语音键，再点一下输入框"
CACHE_NOTICE = "语音正在缓存，可以继续说"
NO_AUDIO_NOTICE = "仍未收到录音 · 请松开并检查遥控器连接"
WAKE_WAIT_REASONS = {
    "previous_release": "上一段还在收尾，等待松键",
    "previous_delivery": "上一段还在送音",
    "previous_capture": "上一段录音端点仍在使用",
    "previous_write": "上一段正在写入文字",
    "previous_composition_active": "等待上一段文字收尾",
    "previous_composition_uncertain": "等待确认上一段文字收尾",
}
# First absolute int16 level crossing (~-36 dBFS). This is a signal marker, not VAD.
ONSET_LEVEL = 512
_DEFAULT_CYCLE = object()
# Space can insert text and Shift/Win can change language or open Start if
# WeType does not intercept them. Keep those continuations as original WAVs.
_LOCAL_ONLY_HOLDS = {"space", "lshift", "rshift", "lwin", "rwin"}
# A missing editor receipt after audio delivery is diagnostic, even if backup fails.
_QUIET_RECEIPTS = {
    "text_unconfirmed": "音频已送完，未确认出字",
    "text_receipt_unavailable": "已送音，此输入框不支持出字确认",
    "text_receipt_interrupted": "已送音，下一段开始前未等到出字确认",
}


def _editing_keys_up():
    # An outgoing Ctrl must not complete a held editing shortcut. Sample
    # only a boolean at an imminent key attempt; never persist other input.
    import ctypes
    down = ctypes.windll.user32.GetAsyncKeyState
    edit_keys = (1, 2, 4, 8, 9, 13, 27, 32, *range(0x21, 0x2F), *range(0x30, 0x3A), *range(0x41, 0x5B))
    return not any(down(key) & 0x8000 for key in edit_keys)


def recovery_file(root=None):
    # Windows and explicit migration overrides keep %LOCALAPPDATA%\ClickPilot.
    # A missing variable is the normal Linux case and uses the same root as config.
    if root is None:
        if "LOCALAPPDATA" in os.environ:
            root = Path(os.environ["LOCALAPPDATA"]) / "ClickPilot"
        else:
            root = config.config_root()
    return Path(root) / "WeTypeRecovery" / "pending.wav"


def save_draft(pcm, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".wav.part")
    handle = temporary.open("xb")
    try:
        with handle, wave.open(handle, "wb") as out:
            out.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
            out.writeframes(pcm)
        # NTFS publishes only if the destination does not already exist.
        os.link(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            logging.getLogger(__name__).warning("wetype_continuation temporary_wav_cleanup_failed")


class Draft:
    def __init__(self, slot, previous, reservation, released_at, config_snapshot, sequence, target,
                 hold_tokens, hold_issue, press=None, recording_seconds=voice_continuation_settings.MAX_RECORDING_SECONDS):
        self.slot = slot
        self.previous = previous
        self.continuing = False
        self.reservation = reservation
        self.released_at = released_at
        self.config_snapshot = config_snapshot
        self.sequence = sequence
        self.target = target
        self.focus_origin = None
        self.focus_result = "original" if target else "unavailable"
        self.armed_at = time.monotonic()
        self.composition = CompositionSession(sequence, target)
        self.previous_composition = None
        self.composition_pending_at_press = False
        self.capture_switch_deferred = False
        self.hold_tokens = hold_tokens
        self.hold_issue = hold_issue
        self.press = press
        self.recording_seconds = recording_seconds
        self.device_stream_started = False
        self.device_stream_overlap = False
        self.device_stop_at = None
        self.device_quiet_since = None
        self.device_stop_observation = 2 * atvv_protocol.LATE_AUDIO_GUARD_SECONDS
        self.device_stop_contested = False
        self.device_end_uncertain = False
        self.next_binding_check = 0.0
        self.pcm = bytearray()
        self.token = None
        self.capture_only = True
        self.overflow = False
        self.input_closed = False
        self.superseded = False
        self.finished = None
        self.receipt_expected = False
        self.output_lease = None
        self.output_flushed_at = None
        self.confirmed_at = None
        self.physical_up = None
        self.first_pcm_at = None
        self.opened = False
        self.retried = False
        self.submitted = 0
        self.first_write_at = None
        self.last_write_at = None
        self.enqueued = False
        self.onset_enqueued = 0
        self.level_seen = False
        self.attempted_hold = False
        self.output_error = None
        self.capture_checked = None
        self.stream = None
        self.arm_timer = None
        self.expired = False
        self.route_changed = False
        self.target_lost = False
        self.focus_deadline = None
        self.native_returned_at = None
        self.focus_restored_at = None
        self.focus_notice = None
        self.sealed = False
        self.done = threading.Event()

    def append(self, samples):
        raw = array.array("h", samples).tobytes()
        room = 2 * SAMPLE_RATE * self.recording_seconds - len(self.pcm)
        self.pcm.extend(raw[:room])
        self.overflow |= len(raw) > room


class Continuation:
    def __init__(self, host, *, watch=None, mic=None, cycle=_DEFAULT_CYCLE, close_probe=None, path=None,
                 keys_free=modifiers_free, retry_after=6.5, output_timeout=6.0, rate=None,
                 strategy=None, first_delay=None, retry_delay=None, detect_hold=None,
                 editing_keys_up=_editing_keys_up, preferences=None, focus_target=commit_witness.target,
                 composition_query=None):
        from . import cycle_windows
        self.host = host
        self.host_routes_producer_release = callable(getattr(host, "_wetype_continuation_press_locked", None))
        self.watch = watch or commit_witness.watch
        self.mic = mic or cycle_windows.read_mic
        if cycle is _DEFAULT_CYCLE:
            strategy = strategy or ("legacy_once" if os.environ.get("CLICKPILOT_WETYPE_CYCLE") == "1" else "multi_cycle")
            cycle = cycle_windows.cycle_status_if_safe
        self.cycle = None if strategy == "key_only" else cycle
        self.strategy = strategy or ("multi_cycle" if cycle is not None else "key_only")
        profile_root = getattr(host, "_config_root", None)
        if preferences is None and path is None and profile_root is not None:
            preferences = getattr(host, "_voice_cache_preferences", None)
            if preferences is None:
                try:
                    preferences = voice_continuation_settings.load(profile_root, "wetype")
                except ValueError as exc:
                    raise OSError(f"invalid voice continuation profile: {exc}") from exc
        self.preferences = voice_continuation_settings.validated(preferences or {})
        self.commit_window = self.preferences["retry_budget_seconds"]
        self.first_delay = (self.preferences["first_retry_ms"] / 1000 - MIN_RELEASE_GAP
                            if first_delay is None else first_delay)
        self.retry_delay = self.preferences["retry_interval_ms"] / 1000 if retry_delay is None else retry_delay
        self.detect_hold = detect_hold or wetype_voice_hotkey_windows.detect_wetype_hold_shortcut
        self.rate = self.preferences["catchup_rate"] if rate is None else rate
        self.close_probe = close_probe or cycle_windows.close_probe
        self.path = path or recovery_file(profile_root)
        if mic is None:
            cycle_windows.ensure_probe_executable()
            cycle_windows.warm_probe()
        self.keys_free = keys_free
        self.editing_keys_up = editing_keys_up
        self.focus_target = focus_target
        self.press_sample = commit_witness.focus_sample if focus_target is commit_witness.target else focus_target
        self.focus_sample = self.press_sample
        self.focus_recovery = FocusRecovery()
        # Button routing and voice capture hold different locks. Neither
        # should have to acquire the other to exchange a click receipt.
        self._click_lock = threading.Lock()
        self._click_wait = None
        self.composition_monitor = (CompositionMonitor(focus_target, query=composition_query)
                                    if composition_query is not None or
                                    (os.name == "nt" and focus_target is commit_witness.target) else None)
        self.watch_composition = None
        self.retry_after = retry_after
        self.output_timeout = output_timeout
        self.witness = None
        self.witness_slot = None
        self.released_at = None
        self.expiry = None
        self.armed = None
        self.pending = None
        self.jobs = set()
        self.drop_producer = False
        self.sequences = itertools.count(1)
        self.watch_sequence = None
        self.watch_target = None
        self.watch_tokens = None
        self.latest_notice_sequence = 0
        self.last_notice = None
        self.gesture_sequence = None
        self.gesture_pcm = False
        self.gesture_confirmed = False
        self.silence_timer = None
        self.results_lock = threading.Lock()

    def report(self, stage):
        self.host._logger.info("wetype_continuation %s", stage)

    def _event(self, sequence, stage, details=""):
        self.host._logger.info("wetype_segment segment=%d t=%.6f stage=%s %s",
                               sequence, time.monotonic(), stage, details)

    def _input_onset(self, sequence, samples, offset, count, route):
        # Called only until the first threshold crossing. Record its source position
        # and the frame's local observation time; never store sample values in logs.
        if offset == 0:
            self._event(sequence, "first_pcm", f"route={route} samples={count}")
        for index, sample in enumerate(itertools.islice(samples, count)):
            if sample >= ONSET_LEVEL or sample <= -ONSET_LEVEL:
                self._event(sequence, "first_level_crossing",
                            f"route={route} source_sample={offset + index} threshold={ONSET_LEVEL}")
                return True
        return False

    def _audio_result(self, draft, outcome):
        self._event(draft.sequence, "result",
                    f"outcome={outcome} source_samples={len(draft.pcm) // 2} "
                    f"focus={draft.focus_result} "
                    f"onset_enqueued_samples={draft.onset_enqueued} "
                    f"onset_flushed_samples={min(draft.onset_enqueued, draft.submitted)}")

    def _record_result(self, draft, message):
        if draft.reservation is None:
            return
        journal = draft.reservation.path.with_name("recent.json")
        with self.results_lock:
            temporary = None
            try:
                try:
                    records = json.loads(journal.read_text(encoding="utf-8"))
                except (FileNotFoundError, ValueError):
                    records = []
                records = records[-7:] if isinstance(records, list) else []
                records.append(dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), result=message))
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=journal.parent, delete=False) as f:
                    temporary = Path(f.name)
                    json.dump(records, f, ensure_ascii=False)
                os.replace(temporary, journal)
            except OSError:
                self.report("recent_status_unavailable")
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        self.report("recent_status_cleanup_failed")

    def _trace_focus(self, sequence, stage, target):
        if sequence is not None:
            self.host._logger.info("wetype_focus segment=%d stage=%s %s", sequence, stage,
                                   json.dumps(focus_diagnostics.snapshot(
                                       target, sample_ime=stage in ("before_native_hold", "first_down",
                                                                    "retry_down", "native_released")),
                                       ensure_ascii=True))

    def _forget(self, *, keep_composition=None):
        if self.composition_monitor:
            self.composition_monitor.observe(keep_composition)
        self.watch_composition = None
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None
        if self.witness:
            self.witness.close()
            self.witness = None
        self.witness_slot = None
        self.released_at = None
        self.watch_sequence = self.watch_target = None
        self.watch_tokens = None

    def _hold_issue(self, tokens):
        if not tokens or len(tokens) != 1:
            return "unsupported_hold_mapping"
        result = self.detect_hold()
        detected = result.hotkey
        # The host deliberately never auto-configures a printable binding. Only
        # this local recording path interprets WeType's exact single-Space label.
        if not detected and getattr(result, "label", "").strip().casefold() in {"空格", "空格键", "space", "spacebar"}:
            detected = "space"
        if not detected:
            return "wetype_hold_unknown"
        if tokens[0] != detected:
            return "wetype_hold_mismatch"
        if detected in _LOCAL_ONLY_HOLDS:
            return "hold_may_edit_or_activate"
        return None

    def _eligible(self, slot):
        return self._bypass_reason(slot) is None

    def untracked_hold(self, slot):
        if self.host._wetype_network_for_slot_locked(slot) is None:
            return
        sequence = next(self.sequences)
        self._event(sequence, "gesture_rejected", "reason=hold_tracking_unavailable")
        self._toast(sequence, "当前语音键无法用于遥控器长按 · 本次未收音，请检查语音键设置", 8000)

    def _bypass_reason(self, slot):
        h = self.host
        if slot is None:
            return "no_voice_slot"
        tokens = h._voice_slot_tokens(slot)
        if (not tokens or len(tokens) != 1
                or (tokens[0] not in commit_witness.HOLD_CODES and tokens[0] not in _LOCAL_ONLY_HOLDS)):
            return "unsupported_hold_mapping"
        if h._voice_slot_uses_local_microphone(slot):
            return "local_microphone"
        if h._wetype_network_for_slot_locked(slot) is None:
            return "wetype_monitor_unavailable"
        if not self._cable_route():
            return "cable_render_unavailable"
        return None

    def _cable_route(self):
        configured = self.host._config.get("output_endpoint_name") or ""
        if configured and not audio_output.is_cable_render_endpoint(configured):
            return False
        sink = self.host._voice_audio.sink
        if sink is not None:
            return (getattr(sink, "ready", False) and
                    audio_output.is_cable_render_endpoint(getattr(sink, "endpoint_name", "") or ""))
        return bool(configured)

    def cancel_arm(self):
        if self.armed:
            old = self.armed
            self.armed = None
            if self.composition_monitor:
                if self.witness_slot is None:
                    self.composition_monitor.observe(None)
                elif self.composition_monitor.session is old.composition:
                    self.composition_monitor.observe(self.watch_composition)
            if old.arm_timer:
                old.arm_timer.cancel()
            if old.confirmed_at is not None:
                self._save_armed(old, "handoff_cancelled")
            elif old.reservation is not None:
                old.reservation.close()
            if self.released_at is not None:
                self._schedule_expiry()

    def _save_armed(self, draft, reason):
        # The old native delivery still owns the host. Only seal this local
        # recording; never cancel or release that older generation here.
        if draft.sealed:
            return
        draft.input_closed = draft.sealed = True
        self.jobs.add(draft)
        def write():
            try:
                saved = self._preserve(draft, reason)
                self._audio_result(draft, reason + ("_saved" if saved else "_not_saved"))
            finally:
                if draft.reservation is not None:
                    draft.reservation.close()
                with self.host._voice_shortcut.lock:
                    draft.pcm.clear()
                    self.jobs.discard(draft)
                    draft.done.set()
        threading.Thread(target=write, name="wetype-local-save", daemon=True).start()

    def _expire_arm(self, draft):
        with self.host._voice_shortcut.lock:
            if self.armed is not draft or draft.sealed:
                return
            draft.expired = True
            if self._input_ended(draft) or draft.overflow or time.monotonic() - draft.confirmed_at >= draft.recording_seconds:
                self._save_armed(draft, "previous_release_timeout")
                return
            draft.arm_timer = threading.Timer(.25, self._expire_arm, args=(draft,))
            draft.arm_timer.daemon = True
            draft.arm_timer.start()

    def invalidate(self):
        self.focus_recovery.reset()
        self._end_feedback()
        self.cancel_arm()
        self._forget()
        for draft in self.jobs:
            draft.superseded = True

    def shutdown(self):
        """Called outside the voice lock during normal bridge exit."""
        with self.host._voice_shortcut.lock:
            self.invalidate()
            jobs = tuple(self.jobs)
        for draft in jobs:
            # In-flight OS probes return within 3s; a private WAV write may
            # take longer. Normal process exit must retain its active recorder.
            draft.done.wait()
        if self.composition_monitor:
            self.composition_monitor.close()
        self.close_probe()

    def _toast(self, sequence, message, duration_ms=None):
        # A receipt or disk write can finish after a newer voice gesture.
        # Keep only the sequence number, never the recording or editor lease.
        if sequence < self.latest_notice_sequence:
            return
        if self.last_notice == (sequence, message):
            return
        self.last_notice = sequence, message
        self.latest_notice_sequence = sequence
        h = self.host
        h._logger.info("wetype_feedback segment=%d t=%.6f", sequence, time.monotonic())
        h._voice_mode_toast.show(message, config.VOICE_CYCLE_TOAST_DARK,
                                 config.voice_cycle_toast_offset(h._config), duration_ms=duration_ms)

    def _notice(self, draft, message, duration_ms=None):
        self._toast(draft.sequence, message, duration_ms)

    def _note_idle(self, draft, sampled):
        with self.host._voice_shortcut.lock:
            if (self._valid_locked(draft) and self._focused(draft) and draft.first_pcm_at is not None
                    and sampled >= draft.first_pcm_at + CACHE_NOTICE_DELAY
                    and not draft.opened and not draft.superseded
                    and draft.physical_up is None and not draft.input_closed
                    and (self.last_notice is None or self.last_notice[0] != draft.sequence
                         or self.last_notice[1] == NO_AUDIO_NOTICE)):
                self._notice(draft, CACHE_NOTICE, WAIT_NOTICE_MS)

    def _clear_waiting_notice(self, draft):
        if self.last_notice is not None and (
                self.last_notice[0] < draft.sequence
                or self.last_notice in ((draft.sequence, CACHE_NOTICE), (draft.sequence, NO_AUDIO_NOTICE),
                                        (draft.sequence, CLICK_NOTICE), (draft.sequence, CLICK_AGAIN))):
            self.host._voice_mode_toast.hide()
            self.last_notice = None
            self._event(draft.sequence, "notice_cleared_on_open")

    def _end_feedback(self):
        if self.silence_timer:
            self.silence_timer.cancel()
            self.silence_timer = None
        self.gesture_sequence = None
        self.gesture_confirmed = False

    def classified(self):
        seq = self.gesture_sequence
        if seq is None or self.gesture_confirmed:
            return
        self.gesture_confirmed = True
        self._event(seq, "long_press_confirmed")
        draft = self.armed
        if draft:
            draft.confirmed_at = time.monotonic()
            if draft.continuing and draft.released_at is None:
                self._event(draft.sequence, "wait_previous_release")
                self._notice(draft, f"{CACHE_NOTICE} · {WAKE_WAIT_REASONS['previous_release']}", WAIT_NOTICE_MS)
                draft.arm_timer = threading.Timer(self.commit_window, self._expire_arm, args=(draft,))
                draft.arm_timer.daemon = True
                draft.arm_timer.start()
        if not self.gesture_pcm:
            def check():
                with self.host._voice_shortcut.lock:
                    if (self.gesture_sequence == seq and not self.gesture_pcm and self.gesture_confirmed
                            and (draft is None or not draft.opened)):
                        self._toast(seq, NO_AUDIO_NOTICE, 120000)
            self.silence_timer = threading.Timer(1, check)
            self.silence_timer.daemon = True
            self.silence_timer.start()

    def physical_released(self):
        if self.gesture_sequence is not None:
            self._event(self.gesture_sequence, "physical_release")
        draft = self.armed or self.pending
        if (draft and draft.sequence == self.gesture_sequence and draft.physical_up is None
                and (not self.host_routes_producer_release or
                     draft.press is getattr(self.host, "_voice_press_snapshot", None))):
            draft.physical_up = time.monotonic()
        elif self.gesture_confirmed and not self.gesture_pcm:
            self._toast(self.gesture_sequence, "本次未收到录音 · 请检查遥控器连接", 8000)
        self._end_feedback()

    def device_stopped(self, draft, physical_down):
        # ATVV stop has no session ID. An uninterrupted producer can disprove it.
        if physical_down or draft.press.physical_seen or draft.physical_up is not None:
            return
        if not draft.device_stream_started:
            draft.device_stream_overlap = True
        if draft.device_stop_at is not None:
            if not draft.device_stop_contested:
                return  # duplicate; keep the original tail deadline
            draft.device_stream_overlap = False
        packet = getattr(self.host, "_wetype_atvv_packet", None)
        if packet and packet[0] == self.host._ble_callback_generation and 0 < packet[1] <= 0xffff:
            # A stop suppresses decoder output for 300 ms; allow two complete
            # negotiated ADPCM packets (two decoded samples/byte) after it.
            draft.device_stop_observation = atvv_protocol.LATE_AUDIO_GUARD_SECONDS + 4 * packet[1] / SAMPLE_RATE
        draft.device_stop_contested = False
        draft.device_stop_at = draft.device_quiet_since = time.monotonic()
        self._event(draft.sequence, "device_stop_pending")

    def _reserve_recovery(self):
        try:
            claim = reserve(self.path)
            if claim is None and expire_recordings(self.path, self.preferences["retention_minutes"], self.host._logger):
                claim = reserve(self.path)
            return claim
        except OSError:
            return None

    def arm(self, slot):
        """Set up the PCM producer. False rejects an overlapping gesture."""
        if self.armed and self.armed.confirmed_at is not None and slot == self.armed.slot:
            self.armed.input_closed = True
            self.drop_producer = True
            self._end_feedback()
            rejected = next(self.sequences)
            self._event(rejected, "gesture_rejected", f"reason=armed_busy owner_segment={self.armed.sequence}")
            self._toast(rejected, "上一段仍在等待接续 · 本次按键未接管", WAIT_NOTICE_MS)
            return False
        self.cancel_arm()
        self._end_feedback()
        self.gesture_pcm = False
        reason = self._bypass_reason(slot)
        if reason is not None:
            self.focus_recovery.reset()
            self.latest_notice_sequence = next(self.sequences)
            self._event(self.latest_notice_sequence, "gesture_bypassed", f"reason={reason}")
            self.drop_producer = False
            if self.pending:
                self.pending.superseded = True
                self._abort_locked(self.pending)
            self._forget()
            return True
        previous = self.pending
        handoff = previous is not None and previous.opened and previous.physical_up is not None
        if previous and previous.finished is None and not handoff:
            self.pending.input_closed = True
            self.drop_producer = True
            rejected = next(self.sequences)
            self._event(rejected, "gesture_rejected", f"reason=pending_busy owner_segment={self.pending.sequence}")
            self._toast(rejected, "上一段仍在等待接续 · 本次按键未接管", WAIT_NOTICE_MS)
            return False
        # Pin the window before checking old receipts, reserving a recording
        # or reading the IME binding. All three may outlast a window switch.
        sample = self.press_sample()
        target = sample if sample and sample[2] else None
        self.drop_producer = False
        self.gesture_sequence = next(self.sequences)
        self.latest_notice_sequence = self.gesture_sequence
        tokens = self.host._voice_slot_tokens(slot)
        self._event(self.gesture_sequence, "gesture_down",
                    f"previous_segment={self.watch_sequence} hold={tokens[0]}")
        age = time.monotonic() - self.released_at if self.released_at is not None else 0
        recent = self.witness_slot is not None and age <= self.commit_window
        committed = recent and self.witness is not None and self.witness.committed()
        continuing = handoff or (recent and slot == self.witness_slot and (
            age <= self.preferences["continuation_ms"] / 1000
            or (not committed and self.witness is not None and self.witness.same_target_fast())))
        claim = self._reserve_recovery()
        issue = "hold_changed" if continuing and tokens != self.watch_tokens else self._hold_issue(tokens)
        self.armed = Draft(slot, self.witness if continuing else None, claim, self.released_at, self.host._config,
                           self.gesture_sequence, target, tokens, issue,
                           getattr(self.host, "_voice_press_snapshot", None), self.preferences["recording_seconds"])
        if sample and target is None:
            self.armed.focus_origin = sample[:2]
            self.armed.focus_result = "missing"
        self.armed.continuing = continuing
        if self.composition_monitor:
            previous_session = self.watch_composition
            # A retained editor range must not block a new gesture for the
            # full receipt window. The new wake still checks the capture endpoint.
            if (recent and age < COMPOSITION_GUARD_SECONDS
                    and previous_session is not None and not previous_session.focus_changed_at
                    and previous_session.matches(self.armed.target, recent=recent)):
                self.armed.previous_composition = previous_session
                self.composition_monitor.observe(previous_session)
                self.armed.composition_pending_at_press = previous_session.decision() is not None
                if self.armed.composition_pending_at_press:
                    self._event(self.armed.sequence, "previous_composition_at_gesture", previous_session.evidence())
            else:
                self.composition_monitor.observe(self.armed.composition)
        self.armed.device_stream_started = bool(getattr(self.host, "_voice_mic_gesture_audio_started", False))
        if issue:
            self._event(self.gesture_sequence, "hold_local_only", f"reason={issue}")
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None
        return True

    def frame(self, samples):
        if self.drop_producer:
            return True
        draft = self.armed or self.pending
        if len(samples) and self.gesture_sequence is not None and not self.gesture_pcm:
            self.gesture_pcm = True
        if not draft or draft.superseded:
            return draft is not None
        if draft.token is not None and not self._owns(draft):
            return False
        if draft.device_stop_at is not None and len(samples) and draft.physical_up is None:
            now = time.monotonic()
            if draft.press.physical_seen:
                draft.device_stop_at = None  # the admitted HID now owns release
            else:
                draft.device_quiet_since = now
                if (not draft.device_stop_contested
                        and now - draft.device_stop_at >= self.host._ime_voice_release_tail_seconds):
                    draft.device_stop_contested = True
                    # A stop may have discarded compressed packets upstream.
                    # Keep the decoded source even when a later stop is genuine.
                    draft.device_end_uncertain = True
                    self._event(draft.sequence, "device_stop_continued_pcm")
        offset = len(draft.pcm) // 2
        if draft.input_closed or self._input_ended(draft):
            return True
        if len(samples) and draft.first_pcm_at is None:
            draft.first_pcm_at = time.monotonic()
        draft.append(samples)
        if not draft.level_seen:
            retained = len(draft.pcm) // 2 - offset
            if retained:
                draft.level_seen = self._input_onset(draft.sequence, samples, offset, retained, "buffer")
        return True

    def _input_ended(self, draft):
        if (draft.device_stop_at is not None and draft.physical_up is None
                and not draft.press.physical_seen
                and time.monotonic() - draft.device_stop_at >= draft.device_stop_observation
                and time.monotonic() - draft.device_quiet_since >= self.host._ime_voice_release_tail_seconds):
            draft.device_end_uncertain |= draft.device_stream_overlap
            draft.physical_up = draft.device_quiet_since
            draft.press.release(self.host._voice_clock_now())
            self._event(draft.sequence, "device_end_uncertain" if draft.device_end_uncertain else "device_release_confirmed")
            if self.gesture_sequence == draft.sequence:
                self._end_feedback()
        return draft.input_closed or (draft.physical_up is not None and
            time.monotonic() >= draft.physical_up + self.host._ime_voice_release_tail_seconds)

    def _track(self, slot, *, draft=None, witness=None):
        if draft is not None and draft.previous is self.witness:
            self.witness = None  # The worker still owns the preceding receipt.
        self._forget(keep_composition=draft.composition if draft else None)
        self.witness_slot = slot
        tokens = draft.hold_tokens if draft else self.host._voice_slot_tokens(slot)
        self.watch_tokens = tokens
        self.watch_sequence = draft.sequence if draft else (self.gesture_sequence or next(self.sequences))
        if draft:
            self.watch_target = draft.target
            self.watch_composition = draft.composition
            self.witness = witness
            return
        issue = self._hold_issue(tokens)
        self.witness = None if issue else self.watch(hold_key=tokens[0])
        if issue:
            self._event(self.watch_sequence, "hold_witness_unavailable", f"reason={issue}")
        self.latest_notice_sequence = self.watch_sequence
        try:
            self.watch_target = self.focus_target()
        except OSError:
            self.watch_target = None
        if self.composition_monitor:
            self.watch_composition = CompositionSession(self.watch_sequence, self.watch_target)
            self.composition_monitor.observe(self.watch_composition)
        self._trace_focus(self.watch_sequence, "before_native_hold", self.watch_target)

    def native_released(self):
        if self.witness_slot is None or self.released_at is not None:
            return
        self.released_at = time.monotonic()
        if self.watch_composition is not None:
            self.watch_composition.released_at = self.released_at
        self._event(self.watch_sequence, "native_release")
        self._trace_focus(self.watch_sequence, "native_released", self.watch_target)
        if self.armed and self.armed.previous is self.witness:
            self.armed.released_at = self.released_at
        if self.witness:
            self.witness.released()
        self._schedule_expiry()

    def submit_key_sent(self):
        """Button routing is about to inject an Enter-family key.

        Called without the voice lock; it only stamps the watched session.
        """
        session, sequence = self.watch_composition, self.watch_sequence
        if session is None or session.released_at is None:
            return
        try:
            target = self.focus_target()
        except OSError:
            return
        now = time.monotonic()
        if target is None or target != session.target or now <= session.released_at:
            return
        session.submitted(now)
        if sequence is not None:
            self._event(sequence, "submit_key_observed")

    def _schedule_expiry(self):
        if self.expiry:
            self.expiry.cancel()
        marked = self.released_at
        def expire():
            with self.host._voice_shortcut.lock:
                if self.released_at == marked and not self.armed and self.pending is None:
                    self._forget()
        delay = max(0.0, marked + self.commit_window - time.monotonic())
        self.expiry = threading.Timer(delay, expire)
        self.expiry.daemon = True
        self.expiry.start()

    def confirm(self, slot, *, released=False):
        if not self._eligible(slot):
            if self.armed is None:
                self._forget()
                return False
            self.armed.route_changed = True
        self.classified()
        draft = self.armed
        if draft is None:
            self._track(slot)
            return False
        self.armed = None
        if draft.arm_timer:
            draft.arm_timer.cancel()
        if draft.sealed:
            self._forget()
            self.host._cancel_ime_voice_capture_locked("continuation already saved locally")
            return True
        # Count only confirmed holds. A tap or an overlapping rejected press
        # must not consume a recovery or turn one miss into several.
        retry = self.focus_recovery.begin(draft.sequence, draft.target)
        draft.focus_notice = self.focus_recovery.message(draft.sequence)
        self._event(draft.sequence, "focus_entry", f"state={draft.focus_result}")
        if retry:
            # A new press authorizes only its own audio. Drop an obsolete
            # editor receipt, never a live handoff or composition guard.
            if (self.pending is None and self.host._voice_shortcut.pending_tokens is None
                    and draft.previous_composition is None and draft.released_at is not None
                    and time.monotonic() - draft.released_at >= MIN_RELEASE_GAP):
                draft.previous = None
                draft.continuing = False
            self._event(draft.sequence, "focus_retry", f"standalone={not draft.continuing}")
        self.pending = draft
        if released and draft.physical_up is None:
            draft.physical_up = time.monotonic()
        self._trace_focus(draft.sequence, "capture_confirmed", draft.target)
        self.host._begin_ime_voice_delivery_locked(slot, confirm_release=released)
        return True

    def start(self, slot, token):
        draft = self.pending
        if draft is None or draft.token is not None:
            return False
        draft.token = token
        self.host._ime_voice_settle_token = token
        self.host._ime_voice_settle_slot = slot
        scheduled_at = time.monotonic()
        worker = threading.Thread(target=self._work, args=(draft, scheduled_at), name="wetype-continuation", daemon=True)
        worker.start()
        self.jobs.add(draft)  # caller holds voice lock through worker startup
        return True

    def _owns(self, draft):
        return (self.pending is draft and draft.token is not None
                and self.host._ime_voice_output_generation is draft.token)

    def completed(self, generation, written, released):
        draft = self.pending
        if draft is not None and draft.token is generation and generation is not None:
            draft.finished = bool(written and released)
            self._event(draft.sequence, "delivery_completed", f"written={bool(written)} released={bool(released)}")
            if draft.finished:
                draft.output_flushed_at = time.monotonic()
                if self.last_notice is not None and self.last_notice[0] == draft.sequence:
                    self.host._voice_mode_toast.hide()
                    self.last_notice = None
                self.pending = None
                self.report("audio_flushed")

    def _receipt(self, draft):
        """Return (verdict, evidence); verdict is confirmed, unconfirmed,
        interrupted or unavailable.

        The playback owner is already free. Keep only this draft's PCM
        reservation and its own editor receipts. Never inject in this phase.
        """
        lease = draft.output_lease
        session = draft.composition if self.composition_monitor else None
        since = draft.first_write_at or draft.output_flushed_at
        flushed = draft.output_flushed_at
        editor = editor_receipt.capable(session)
        end = max(flushed + self.output_timeout if lease is not None else flushed,
                  flushed + editor_receipt.RECEIPT_WINDOW if editor else flushed)
        while True:
            if lease is not None and lease.output_visible():
                return "confirmed", "witness"
            if self.gesture_sequence is not None and self.gesture_sequence > draft.sequence:
                return ("unconfirmed" if lease is not None else "interrupted"), None
            evidence = editor_receipt.observed(session, since)
            if evidence:
                return "confirmed", evidence
            left = end - time.monotonic()
            if left <= 0 or draft.superseded:
                break
            time.sleep(min(.06, left))
            if not editor and editor_receipt.capable(session):
                editor = True
                end = max(end, flushed + editor_receipt.RECEIPT_WINDOW)
        if lease is not None or editor:
            return "unconfirmed", None
        return "unavailable", None

    def _valid(self, draft):
        with self.host._voice_shortcut.lock:
            if not self._valid_locked(draft):
                return False
            now = time.monotonic()
            if now >= draft.next_binding_check:
                draft.next_binding_check = now + .5
                return self._binding_valid(draft)
            return not draft.hold_issue

    def _binding_valid(self, draft):
        issue = (self._hold_issue(draft.hold_tokens)
                 if self.host._voice_slot_tokens(draft.slot) == draft.hold_tokens else "hold_changed")
        if issue and not draft.hold_issue:
            self._event(draft.sequence, "hold_binding_lost", f"reason={issue}")
            draft.hold_issue = issue
        return not draft.hold_issue

    def _focused(self, draft):
        return self._check_target(draft, self.focus_target())

    def before_editor_click(self):
        # Called from the button lock. The receipt belongs only to the wait
        # object that existed before this particular click was dispatched.
        with self._click_lock:
            wait = self._click_wait
            if wait is None:
                return None
            finish = wait.before_tap()

        def complete(success):
            with self._click_lock:
                if self._click_wait is wait:
                    finish(success)
        return complete

    def _await_initial_click(self, draft):
        """Worker only. Keep caching until the user selects a verified editor."""
        origin = draft.focus_origin
        deadline = draft.confirmed_at + min(8., self.commit_window - 1.)
        lock = self.host._voice_shortcut.lock
        attempts = 0

        def report(stage, reason):
            elapsed = int((time.monotonic() - draft.confirmed_at) * 1000)
            self._event(draft.sequence, stage, f"reason={reason} elapsed_ms={elapsed} attempts={attempts}")

        def reject(reason):
            draft.focus_result = reason
            report("focus_unavailable", reason)
            return False

        if not origin:
            return reject("unsafe_sample")
        if not self.composition_monitor or draft.previous_composition is not None:
            return reject("editor_guard_unavailable")
        wait = None
        try:
            with lock:
                if not self._can_select_editor(draft):
                    return reject("hold_ended")
                with self._click_lock:
                    wait = self._click_wait = focus_recovery.ClickWait(origin[0])
                self._notice(draft, CLICK_NOTICE, WAIT_NOTICE_MS)
                self._event(draft.sequence, "focus_wait_click")
            candidate = None
            while time.monotonic() < deadline:
                with lock:
                    if not self._can_select_editor(draft):
                        return reject("released" if draft.physical_up is not None else "hold_ended")
                    with self._click_lock:
                        sample = self.focus_sample()
                        point = wait.poll() if candidate is None else None
                        interrupted = wait.conflict if candidate is None else wait.interrupted()
                    if interrupted:
                        return reject("another_click")
                    if not sample:
                        return reject("unsafe_sample")
                    if sample[:2] != origin:
                        return reject("window_changed")
                    if candidate is None:
                        if point is not None:
                            attempts += 1
                            if not sample[2]:
                                # Never reuse an old click for a later focus.
                                report("focus_click_retry", "still_missing")
                                self._notice(draft, CLICK_AGAIN, WAIT_NOTICE_MS)
                            else:
                                candidate = sample
                                # One asynchronous UIA observation binds both the
                                # click and subsequent playback to the same editor.
                                draft.composition = CompositionSession(draft.sequence, candidate)
                                draft.composition.click_point = point
                                self.composition_monitor.observe(draft.composition)
                                deadline = min(deadline, time.monotonic() + 1.)
                    else:
                        session = draft.composition
                        if sample != candidate or session.editor_changed or session.focus_changed_at:
                            return reject("editor_changed")
                        if session.latest.finished:
                            if not session.click_current():
                                return reject("edit_not_verified")
                            if not self._binding_valid(draft):
                                return reject("binding_changed")
                            if not self._previous_cleared(draft):
                                return reject("previous_busy")
                            with self._click_lock:
                                interrupted = wait.interrupted()
                                if not interrupted:
                                    self._click_wait = None
                            if interrupted:
                                return reject("another_click")
                            draft.target = candidate
                            draft.focus_notice = None
                            draft.focus_result = "click_verified"
                            self.focus_recovery.reset()
                            report("focus_click_verified", "same_window")
                            return True
                time.sleep(.008)
            return reject("editor_timeout" if candidate else "click_timeout")
        finally:
            with self._click_lock:
                if self._click_wait is wait:
                    self._click_wait = None

    def _previous_cleared(self, draft):
        # A fresh selection may clear a stale receipt, never a live hold or flush.
        return not draft.continuing or (
            draft.released_at is not None and time.monotonic() - draft.released_at >= MIN_RELEASE_GAP
            and draft.previous is self.witness and self.host._ime_voice_flush_owner is None
            and not (draft.previous and draft.previous.writing())
            and not (self.watch_composition and self.watch_composition.decision()))

    def _can_select_editor(self, draft):
        return (self._valid_locked(draft) and not self._input_ended(draft)
                and draft.physical_up is None and (draft.press is None or draft.press.up_at is None)
                and self.host._voice_shortcut.pending_tokens is None)

    def _lose_focus(self, draft, reason):
        if not draft.target_lost:
            draft.target_lost = True
            draft.focus_result = reason
            self._event(draft.sequence, "focus_aborted", f"reason={reason} opened={draft.opened}")
        return False

    def _check_target(self, draft, sample):
        previous = draft.previous
        if draft.target_lost:
            return False
        if draft.target is None or sample is None:
            return self._lose_focus(draft, "unsafe_sample")
        if sample != draft.target:
            return self._lose_focus(draft, "window_changed" if sample[:2] != draft.target[:2] else "control_changed")
        if draft.composition.editor_changed:
            return self._lose_focus(draft, "editor_changed")
        if draft.focus_origin and not draft.composition.click_current():
            return self._lose_focus(draft, "editor_unconfirmed")
        if previous is not None and getattr(previous, "lost_reason", None) in ("native_focus", "target"):
            return self._lose_focus(draft, "previous_target_lost")
        return (self.strategy != "legacy_once" or previous is None or previous.same_target_fast())

    def _focus_ready_locked(self, draft):
        """True for the original control, None to pause, False for permanent loss.

        Playback and its capture monitor share one deadline per gesture. A
        missing foreground, failed query or actual change gets no grace.
        """
        origin = draft.target
        if draft.target_lost or origin is None:
            return False
        # Electron and Chromium can change editable controls without ever
        # changing the native focus handle. That evidence is terminal.
        session = draft.composition
        if session.editor_changed:
            return self._lose_focus(draft, "editor_changed")
        sample = self.focus_sample()
        now = time.monotonic()
        missing = sample == (origin[0], origin[1], None)
        if draft.focus_deadline is None:
            if not missing or draft.focus_restored_at is not None:
                return self._check_target(draft, sample)
            if self.composition_monitor and origin[0] == origin[2] and session.identity is None:
                # A shared native window is not a specific editor. An identity
                # first learned after the gap cannot prove where we started.
                return self._lose_focus(draft, "unknown_original_editor")
            draft.focus_deadline = now + FOCUS_GRACE_SECONDS
            self._event(draft.sequence, "focus_paused")
        if (now >= draft.focus_deadline or (not missing and sample != origin)
                or getattr(draft.previous, "lost_reason", None) in ("native_focus", "target")):
            return self._lose_focus(draft, "gap_timeout" if now >= draft.focus_deadline else "gap_target_changed")
        if missing:
            draft.native_returned_at = None
            return None
        # Chromium may reuse the same HWND across editors. Where UIA had
        # identified the editor, require a new matching observation as well.
        if session.identity is not None:
            if draft.native_returned_at is None:
                draft.native_returned_at = now
            evidence = session.latest
            if (not evidence.same_editor or evidence.started <= draft.native_returned_at
                    or evidence.state not in ("active", "inactive", "unsupported")):
                return None
        if not self._check_target(draft, sample) or not self._binding_valid(draft):
            return False
        draft.focus_deadline = None
        draft.focus_restored_at = now
        if draft.opened:
            draft.capture_checked = None
        self._event(draft.sequence, "focus_resumed")
        return True

    def _wait_for_focus(self, draft):
        # Worker only. Never sleep under the lock needed by physical up or cancellation.
        # On a shared native window allow the already running UIA probe to
        # flag a protected field before key-down. Do not wait indefinitely
        # for applications with an unresponsive accessibility provider.
        initial_deadline = time.monotonic() + FOCUS_GRACE_SECONDS
        while True:
            with self.host._voice_shortcut.lock:
                if not self._valid_locked(draft):
                    return False
                ready = self._focus_ready_locked(draft)
                if (ready and not draft.attempted_hold and draft.target[0] == draft.target[2]
                        and self.composition_monitor and self.composition_monitor.session is draft.composition
                        and not draft.composition.latest.finished and time.monotonic() < initial_deadline):
                    ready = None
                if ready is not None:
                    return ready
            time.sleep(.01)

    def _valid_locked(self, draft):
        if (not self._owns(draft) or draft.overflow or draft.superseded
                or draft.config_snapshot is not self.host._config or not self._cable_route()
                or self.host._voice_audio.sink is None or (not draft.pcm and self._input_ended(draft))):
            return False
        monitor = self.host._wetype_network_for_slot_locked(draft.slot)
        return monitor is not None and monitor.current().permits_start

    def _abort_locked(self, draft):
        if not self._owns(draft):
            return
        h = self.host
        writer = getattr(h._voice_audio, "writer", None)
        if writer is not None:
            writer.set_output_generation(object())
        h._ime_voice_output_generation = None
        if h._voice_shortcut.pending_tokens is None:
            h._voice_shortcut.controller.cancel_pending()
        h._cancel_ime_voice_capture_locked("continuation cancelled")
        if h._voice_shortcut.pending_tokens is not None and (
                not draft.attempted_hold or h._voice_shortcut.pending_tokens != draft.hold_tokens):
            self._event(draft.sequence, "foreign_hold_left_to_owner")
            return
        if h._force_voice_hold_release_locked("continuation cancelled", reconnect=False) and self.watch_sequence == draft.sequence:
            self.native_released()

    def _stop_output_keep_recording(self, draft):
        h = self.host
        if not self._owns(draft):
            return
        # The old writer, flush and paced playback must immediately lose their
        # output token. The physical producer and its pending release survive.
        writer = h._voice_audio.writer
        if writer is not None:
            writer.set_output_generation(object())
        h._ime_voice_flush_owner = None
        h._cancel_ime_voice_release_tail_locked()
        released = h._ime_voice_key_up_after_preroll
        h._cancel_ime_voice_capture_locked("continuation switched to local recording")
        h._ime_voice_key_up_after_preroll = released
        h._ime_voice_delivery_token = object()
        h._ime_voice_settle_token = h._ime_voice_delivery_token
        h._ime_voice_output_generation = draft.token
        h._voice_pcm_forwarding_enabled = False
        draft.capture_only = True
        if h._voice_shortcut.pending_tokens is not None and (
                not draft.attempted_hold or h._voice_shortcut.pending_tokens != draft.hold_tokens):
            self._event(draft.sequence, "foreign_hold_left_to_owner")
            return
        if h._voice_shortcut.pending_tokens:
            if not h._voice_shortcut.release_pending():
                self._abort_locked(draft)
                return
            if self.watch_sequence == draft.sequence:
                self.native_released()
        h._cancel_voice_hold_watchdog_locked()

    def _stream(self, draft):
        """One paced writer from the original PCM, including frames received during recovery."""
        h = self.host
        deadline = time.monotonic()
        cursor = 0
        engine = None
        onset_limit = SAMPLE_RATE * 720 // 1000  # raw-speed fallback when the optional processor is unavailable
        try:
            from .catchup import AdaptivePCM, PROTECTED_ONSET
            onset_limit = PROTECTED_ONSET
            engine = AdaptivePCM(rate=self.rate)
        except (ImportError, OSError, ValueError):
            self.report("original_speed_fallback")
        try:
            while True:
                with h._voice_shortcut.lock:
                    if not self._owns(draft) or draft.capture_only or draft.superseded:
                        return
                    if draft.overflow:
                        raise RuntimeError("source_limit")
                    closed = self._input_ended(draft)
                    if (not self.host_routes_producer_release and not closed
                            and h._ime_voice_key_up_after_preroll and draft.physical_up is None):
                        draft.physical_up = time.monotonic()
                    if engine:
                        try:
                            frame = engine.next_frame(draft.pcm, closed=closed)
                        except Exception:
                            if draft.submitted:
                                raise
                            engine = None
                            self.report("original_speed_fallback")
                            continue
                        finished = engine.finished
                    else:
                        frame = array.array("h", draft.pcm[cursor*2:(cursor+320)*2])
                        cursor += len(frame)
                        finished = closed and cursor * 2 == len(draft.pcm)
                    if not frame and finished:
                        if engine:
                            self.report(f"catchup_end segment={draft.sequence} fast_samples={engine.fast_output_samples} output={engine.output_samples} normal_from={engine.normal_from} residual={engine.switch_residual}")
                        h._ime_voice_settle_token = None
                        h._ime_voice_settle_slot = None
                        h._ime_voice_capture_pending = False
                        if draft.last_write_at is not None:
                            self._event(draft.sequence, "tail_write",
                                        f"written_at={draft.last_write_at:.6f} samples={draft.submitted}")
                        h._start_ime_voice_flush_thread_locked(draft.token, "continuation drained")
                        return
                if not frame:
                    time.sleep(.008)
                    deadline = time.monotonic()
                    continue
                while True:
                    with h._voice_shortcut.lock:
                        if not self._owns(draft) or draft.capture_only or draft.superseded:
                            return
                        if (not self._valid_locked(draft) or h._voice_shortcut.pending_tokens != draft.hold_tokens
                                or self._focus_ready_locked(draft) is False):
                            raise RuntimeError("focus_network_or_key_lost")
                        fresh = (draft.focus_deadline is None and draft.capture_checked is not None
                                 and time.monotonic() - draft.capture_checked <= .4)
                        writer = h._voice_audio.writer
                    if not fresh:
                        # A slow OS audio-session query cannot authorize another
                        # frame. Keep this one in order until the monitor replies.
                        time.sleep(.02)
                        continue
                    status = h._enqueue_ime_voice_frame(draft.token, frame, draft.slot, block_timeout=.1)
                    if status == "ok":
                        draft.enqueued = True
                        if draft.submitted < onset_limit:
                            draft.onset_enqueued = min(onset_limit, draft.submitted + len(frame))
                            if draft.onset_enqueued == onset_limit:
                                self._event(draft.sequence, "onset_enqueued", f"samples={onset_limit}")
                        break
                    if status != "full":
                        raise RuntimeError("writer_" + status)
                    time.sleep(.005)
                # The adaptive cursor must follow completed sink writes. A
                # queued frame could still be behind a blocked audio device.
                writer = writer or h._voice_audio.writer
                if writer is None or not writer.flush().ok or not writer.has_written(draft.token):
                    raise RuntimeError("sink_write_unconfirmed")
                draft.last_write_at = time.monotonic()
                draft.submitted += len(frame)
                if draft.submitted - len(frame) < onset_limit <= draft.submitted:
                    self._event(draft.sequence, "onset_flushed", f"samples={onset_limit}")
                if draft.submitted == len(frame):
                    draft.first_write_at = draft.last_write_at
                    self._event(draft.sequence, "first_write", f"written_at={draft.last_write_at:.6f} samples={len(frame)}")
                    self.report(f"first_write segment={draft.sequence} t={draft.last_write_at:.6f}")
                deadline = max(deadline, time.monotonic() - .02) + len(frame) / SAMPLE_RATE
                time.sleep(max(0, deadline - time.monotonic()))
        except Exception as exc:
            h._logger.exception("wetype ordered playback interrupted")
            with h._voice_shortcut.lock:
                draft.output_error = type(exc).__name__
                if self._owns(draft):
                    self._stop_output_keep_recording(draft)

    def _locked_wake_cancel(self, cancel, ordinal):
        with self.host._voice_shortcut.lock:
            return cancel(ordinal)

    def _work(self, draft, scheduled_at):
        from . import cycle_windows

        h, prev = self.host, draft.previous
        hold_witness = None
        legacy = self.strategy == "legacy_once" and draft.continuing
        self._event(draft.sequence, "wake_worker_started",
                    f"schedule_ms={(time.monotonic() - scheduled_at) * 1000:.1f}")

        def focused():
            return (self._focused(draft) and
                    (prev is None or (not legacy and not prev.same_target_fast()) or prev.same_target()))

        def previous_activity():
            if h._ime_voice_flush_owner is not None:
                return "previous_delivery"
            if prev is not None and prev.writing():
                return "previous_write"

        composition = draft.previous_composition
        waited_for_composition = draft.composition_pending_at_press
        composition_checkpoint = None
        retained_first_hold = False

        def retained_evidence():
            return composition.retained_evidence(composition.latest.started)

        def composition_decision(checkpoint, *, first_hold):
            # A retry may also use a proven retained range; only the bounded
            # guard expiry below is limited to the first hold.
            activity = composition.decision(sampled_after=checkpoint, allow_retained=True)
            if (first_hold and activity == "previous_composition_active"
                    and composition.released_at is not None
                    and time.monotonic() - composition.released_at >= COMPOSITION_GUARD_SECONDS):
                return (None if composition.latest.started > (checkpoint or composition.released_at)
                        else "previous_composition_uncertain")
            return activity

        def composition_activity():
            nonlocal waited_for_composition
            if composition is None:
                return None
            activity = composition_decision(composition_checkpoint, first_hold=True)
            waited_for_composition |= activity is not None and composition.latest.seen_active
            return activity

        def wake_cancel(ordinal):
            protected = (composition is not None and
                         (waited_for_composition or composition.latest.unresolved or
                          (bool(ordinal) and composition.identity is not None)))
            if protected and (composition.focus_changed_at >= draft.armed_at
                              or composition.decision(sampled_after=0.) == "previous_composition_focus_changed"):
                draft.target_lost = True
                return "previous_composition_focus_changed"
            if ordinal or protected or draft.focus_origin is not None:
                if self._input_ended(draft) or draft.physical_up is not None or (
                        draft.press is not None and draft.press.up_at is not None):
                    return "wake_released_before_hold"
            if protected:
                if not self._focused(draft):
                    return "previous_composition_focus_changed"
                if not self._valid_locked(draft):
                    return "wake_invalid_before_hold"
            return None

        def wake_recheck(ordinal, deadline):
            nonlocal composition_checkpoint
            if (composition is None or composition.identity is None
                    or (not ordinal and not waited_for_composition)):
                return None
            requested = time.monotonic()
            while True:
                with h._voice_shortcut.lock:
                    cancelled = wake_cancel(ordinal)
                    if cancelled or not self._valid_locked(draft):
                        return cancelled or "wake_invalid_before_retry"
                activity = composition_decision(requested, first_hold=not ordinal)
                if activity == "previous_composition_focus_changed":
                    draft.target_lost = True
                if activity is None:
                    composition_checkpoint = requested
                    return None
                if activity != "previous_composition_uncertain":
                    return activity
                recheck_deadline = deadline if composition.latest.seen_active else min(deadline, requested + .35)
                remaining = recheck_deadline - time.monotonic()
                if remaining <= 0:
                    composition_checkpoint = None
                    return "previous_composition_uncertain_timeout" if composition.latest.seen_active else None
                time.sleep(min(.025, remaining))

        def safe_to_switch():
            with h._voice_shortcut.lock:
                return (self._owns(draft) and h._voice_shortcut.pending_tokens is None
                        and not (draft.focus_origin and draft.composition.latest.state == "active")
                        and not wake_cancel(1)
                        and (composition is None or not composition.decision(allow_retained=True)))

        def after_first_miss(result):
            if not retained_first_hold:
                return result
            evidence = retained_evidence()
            if evidence is not None:
                self._event(draft.sequence, "retained_range_cycle_allowed",
                            f"evidence={evidence} " + composition.evidence() + " " + composition.events.evidence())
                return result
            self._event(draft.sequence, "retained_range_wait_for_release")
            deadline = draft.confirmed_at + draft.recording_seconds
            while time.monotonic() < deadline:
                with h._voice_shortcut.lock:
                    cancelled = wake_cancel(0)
                    if cancelled == "wake_released_before_hold":
                        return "retained_range_no_capture"
                    if cancelled or not self._valid_locked(draft) or not self._focused(draft):
                        return cancelled or "wake_invalid_before_retry"
                time.sleep(.025)
            return "retained_range_no_capture"

        def notice_after():
            if draft.first_pcm_at is not None:
                return draft.first_pcm_at + CACHE_NOTICE_DELAY

        def keys_free():
            return (self.keys_free() and
                    (draft.hold_tokens[0] not in ("lctrl", "rctrl") or self.editing_keys_up()))

        def key_up_locked():
            if not self._owns(draft) or h._voice_shortcut.pending_tokens != draft.hold_tokens:
                return False
            released = h._voice_shortcut.release_pending()
            if released:
                if self.watch_sequence == draft.sequence:
                    self.native_released()
                else:
                    self._event(draft.sequence, "native_release")
                    self._trace_focus(draft.sequence, "native_released", draft.target)
                h._cancel_voice_hold_watchdog_locked()
            return released

        def discard_hold_witness():
            nonlocal hold_witness
            if hold_witness is not None:
                witness, hold_witness = hold_witness, None
                try:
                    witness.close()
                except OSError:
                    h._logger.exception("wetype commit witness cleanup failed")

        def down():
            nonlocal hold_witness, retained_first_hold
            from motedeck.voice_controller import VoiceHostAction
            self._event(draft.sequence, "wake_hold_preparing")
            started = time.monotonic()
            with h._voice_shortcut.lock:
                locked_at = time.monotonic()
                if (not self._valid_locked(draft) or not self._binding_valid(draft) or h._voice_shortcut.pending_tokens is not None
                        or not keys_free() or not self._focused(draft)):
                    return False
                checked_at = time.monotonic()
                if not draft.continuing and not draft.attempted_hold:
                    h._switch_voice_tsf_locked(draft.slot)
                    if not self._focused(draft) or not keys_free():
                        return False
                tsf_checked_at = time.monotonic()
                # Arm the browser receipt before key-down. Publish it as the
                # preceding utterance only when this hold can actually send audio.
                hold_witness = self.watch(previous=prev, hold_key=draft.hold_tokens[0])
                self._trace_focus(draft.sequence, "before_native_hold", draft.target)
                if (not self._focused(draft) or not keys_free() or (not legacy and previous_activity())
                        or wake_cancel(attempt_number) or composition_activity()):
                    return False
                if composition is not None and composition.latest.state == "active":
                    evidence = retained_evidence()
                    if attempt_number:
                        if evidence is None or composition_decision(composition_checkpoint, first_hold=False):
                            return False
                    elif composition_decision(composition_checkpoint, first_hold=True):
                        return False
                    else:
                        retained_first_hold = True
                    self._event(draft.sequence, "previous_composition_retained_range",
                                f"attempt={attempt_number + 1} evidence={evidence or 'guard_expired'} "
                                + composition.evidence() + " " + composition.events.evidence())
                if draft.capture_switch_deferred:
                    if h._apply_ime_capture_switch_locked() is False:
                        h._cancel_uncommitted_playback_unmute_locked()
                    draft.capture_switch_deferred = False
                    if not self._focused(draft) or not keys_free() or wake_cancel(attempt_number):
                        return False
                dispatch_at = time.monotonic()
                landed = h._deliver_playback_unmute_hotkey_locked(lambda: h._voice_shortcut.apply(
                    VoiceHostAction.KEY_DOWN, voice_slot=draft.slot, tokens_override=draft.hold_tokens,
                    inject_mode=h._voice_slot_inject_mode(draft.slot)))
                pressed_at = time.monotonic()
                if landed:
                    draft.composition.native_down_at = pressed_at
                draft.attempted_hold |= bool(landed or h._voice_shortcut.pending_tokens == draft.hold_tokens)
                if landed and not h._arm_voice_hold_watchdog_locked():
                    key_up_locked()
                    return False
            self._event(draft.sequence, "wake_hold_dispatched",
                        f"landed={bool(landed)} elapsed_ms={(pressed_at - dispatch_at) * 1000:.1f} "
                        f"voice_lock_ms={(locked_at - started) * 1000:.1f} "
                        f"guard_ms={(checked_at - locked_at) * 1000:.1f} "
                        f"tsf_and_recheck_ms={(tsf_checked_at - checked_at) * 1000:.1f} "
                        f"witness_and_recheck_ms={(dispatch_at - tsf_checked_at) * 1000:.1f}")
            return pressed_at if landed else False

        def up():
            with h._voice_shortcut.lock:
                try:
                    return key_up_locked()
                finally:
                    discard_hold_witness()

        def playback():
            nonlocal hold_witness
            with h._voice_shortcut.lock:
                if (not self._valid_locked(draft) or h._voice_shortcut.pending_tokens != draft.hold_tokens
                        or not self._focused(draft) or (not legacy and previous_activity())):
                    return False
                if composition_checkpoint is not None:
                    draft.composition.identity = composition.identity
                self._track(draft.slot, draft=draft, witness=hold_witness)
                hold_witness = None
                if self.witness and (draft.continuing or draft.retried):
                    draft.receipt_expected = True
                    draft.output_lease = self.witness.retain()
                draft.capture_only = False
                draft.opened = True
                draft.capture_checked = time.monotonic()
                self._clear_waiting_notice(draft)
                if draft.retried:
                    self._notice(draft, "微信已开麦 · 正在从句首送音", WAIT_NOTICE_MS)
                draft.stream = threading.Thread(target=self._stream, args=(draft,), name="wetype-ordered-pcm", daemon=True)
                draft.stream.start()
                return True

        attempt_number = 0
        def stage(name):
            nonlocal attempt_number
            if name in ("first_down", "retry_down"):
                attempt_number += 1
            if name == "retry_down":
                draft.retried = True
            details = f"hold={draft.hold_tokens[0]} attempt={attempt_number}"
            if name == "cable_verified":
                with h._voice_shortcut.lock:
                    frames = len(draft.pcm) // 2
                details += f" cached_samples={frames} cached_seconds={frames / SAMPLE_RATE:.3f}"
            if composition is not None and "previous_composition" in name:
                details += " " + composition.evidence()
            self._event(draft.sequence, name, details)
            self.report(name)
            if name.startswith("cycle_begin_"):
                ordinal = name.rsplit("_", 1)[1]
                with h._voice_shortcut.lock:
                    self._notice(draft, f"语音正在缓存 · 第 {ordinal} 次短切", WAIT_NOTICE_MS)
            elif name.startswith("wait_") and name[5:] in WAKE_WAIT_REASONS:
                with h._voice_shortcut.lock:
                    self._notice(draft, f"{CACHE_NOTICE} · {WAKE_WAIT_REASONS[name[5:]]}", WAIT_NOTICE_MS)
            if name in ("first_down", "retry_down", "cable_verified"):
                self._trace_focus(draft.sequence, name, draft.target)

        def timing(phase, ordinal, result, duration):
            self._event(draft.sequence, "wake_timing",
                        f"phase={phase} switch={ordinal} result={result} elapsed_ms={duration * 1000:.1f}")

        def pre_hold_probe(phase, ordinal):
            started = time.monotonic()
            timings = {}
            if self.mic is cycle_windows.read_mic:
                capture = self.mic(timings=timings)
            else:
                capture = self.mic()
            elapsed_ms = (time.monotonic() - started) * 1000
            details = " ".join(f"{key}={value:.1f}" for key, value in timings.items())
            self._event(draft.sequence, "wake_pre_hold_probe",
                        f"phase={phase} switch={ordinal} capture={capture} "
                        f"elapsed_ms={elapsed_ms:.1f} {details}".rstrip())
            return capture

        status = "worker_failed"
        try:
            if (not draft.route_changed and not draft.expired and not draft.hold_issue
                    and draft.target is None and self._await_initial_click(draft)):
                prev = draft.previous = None
                legacy = draft.continuing = False
            if draft.route_changed:
                status = "route_changed"
            elif draft.expired:
                status = "previous_release_timeout"
            elif draft.hold_issue:
                status = draft.hold_issue
            elif draft.target is None:
                status = "focus_unavailable"
            elif legacy and prev is None:
                status = "no_supported_commit_witness"
            elif composition is None and not self._wait_for_focus(draft):
                status = "target_changed_or_cancelled"
            else:
                strategy = "multi_cycle" if self.strategy == "legacy_once" and not legacy else self.strategy
                status = recover(witnessed=lambda: prev is not None and bool(draft.pcm) and prev.committed(),
                                 focused=focused, valid=lambda:self._valid(draft), mic=self.mic, cycle=self.cycle,
                                 down=down, up=up, playback=playback, report=stage,
                                 released_at=lambda: draft.released_at, retry_after=self.retry_after,
                                 strategy=strategy, first_delay=self.first_delay, retry_delay=self.retry_delay,
                                 commit_timeout=self.commit_window, open_window=self.preferences["mic_wait_ms"] / 1000,
                                 max_switches=self.preferences["max_switches"],
                                 initial_open_window=None if legacy else self.preferences["initial_hold_ms"] / 1000,
                                 standalone=not draft.continuing,
                                 idle_observed=lambda sampled: self._note_idle(draft, sampled),
                                 notice_after=notice_after,
                                 safe_to_switch=safe_to_switch,
                                 previous_activity=None if legacy else previous_activity,
                                 timing=timing,
                                 confirmed_at=draft.confirmed_at,
                                 hold_active=lambda: self._owns(draft) and h._voice_shortcut.pending_tokens == draft.hold_tokens,
                                 keys_free=keys_free, focused_fast=lambda: self._focused(draft),
                                 pre_hold_probe=pre_hold_probe, wake_activity=composition_activity,
                                 wake_cancel=lambda ordinal: self._locked_wake_cancel(wake_cancel, ordinal),
                                 wake_recheck=wake_recheck, after_first_miss=after_first_miss)
            if status == "delivered":
                while True:
                    time.sleep(.12)
                    with h._voice_shortcut.lock:
                        if draft.output_error:
                            status = "playback_interrupted"
                            break
                        if draft.finished is not None:
                            status = "delivered" if draft.finished else "flush_or_release_failed"
                            break
                    focused_now = self._valid(draft) and self._wait_for_focus(draft)
                    restored_at = draft.focus_restored_at
                    if not focused_now or self.mic() != "cable":
                        with h._voice_shortcut.lock:
                            if draft.finished is True:
                                break
                            status = "playback_interrupted"
                            if self._owns(draft):
                                self._stop_output_keep_recording(draft)
                        break
                    # A probe overlapping the focus gap cannot resume the writer.
                    with h._voice_shortcut.lock:
                        if draft.focus_deadline is None and restored_at == draft.focus_restored_at:
                            draft.capture_checked = time.monotonic()
            if status == "delivered" and draft.device_end_uncertain:
                status = "ambiguous_device_stop"
            if status == "delivered" and (draft.continuing or draft.retried or
                                          (self.composition_monitor and editor_receipt.capable(draft.composition))):
                verdict, evidence = self._receipt(draft)
                if verdict == "confirmed":
                    self._event(draft.sequence, "text_confirmed", f"evidence={evidence}")
                    self.report("text_confirmed")
                    self._record_result(draft, "已在原输入框出字")
                else:
                    status = {"unconfirmed": "text_unconfirmed",
                              "interrupted": "text_receipt_interrupted"}.get(verdict, "text_receipt_unavailable")
        except Exception:
            h._logger.exception("wetype continuation failed")
            status = "text_unconfirmed" if draft.finished is True else "worker_failed"
        finally:
            try:
                discard_hold_witness()
                if status != "delivered":
                    with h._voice_shortcut.lock:
                        if (self._owns(draft) and draft.attempted_hold
                                and h._voice_shortcut.pending_tokens == draft.hold_tokens):
                            self._stop_output_keep_recording(draft)
                        if (self._owns(draft) and not draft.opened and (draft.pcm or draft.focus_notice)
                                and draft.physical_up is None
                                and (draft.press is None or draft.press.up_at is None)
                                and not self._input_ended(draft)):
                            self._notice(draft, f"{self._reason(draft, status)} · 正在缓存，松开后尝试保存原录音",
                                         WAIT_NOTICE_MS)
                if status != "delivered" or draft.superseded:
                    if composition is not None and (waited_for_composition or composition.latest.unresolved) and not draft.opened:
                        self._event(draft.sequence, "previous_composition_terminated",
                                    f"reason={status} " + composition.evidence())
                    self._trace_focus(draft.sequence, status, draft.target)
                    saved = self._preserve(draft, status)
                    if status in _QUIET_RECEIPTS:
                        status += "_saved" if saved else "_save_failed"
            finally:
                try:
                    with h._voice_shortcut.lock:
                        if prev is not None and prev is not self.witness:
                            try:
                                prev.close()
                            except OSError:
                                h._logger.exception("wetype commit witness cleanup failed")
                        if self.pending is draft:
                            self.pending = None
                            if (status == "previous_composition_focus_changed"
                                    and composition is not None and self.watch_composition is composition):
                                # The stopped gesture has finished audio recovery.
                                # A later press must establish its own editor context.
                                self._forget()
                        if (self.composition_monitor and self.composition_monitor.session is draft.composition
                                and self.watch_composition is not draft.composition):
                            self.composition_monitor.observe(self.watch_composition)
                        if self.pending is None and self.armed is None:
                            if self.released_at is not None:
                                self._schedule_expiry()
                            elif self.composition_monitor and self.witness_slot is None:
                                self.composition_monitor.observe(None)
                    if draft.output_lease is not None:
                        draft.output_lease.close()
                    if draft.stream:
                        draft.stream.join()
                    if draft.reservation is not None:
                        draft.reservation.close()
                    self._audio_result(draft, status)
                    self.report(status)
                finally:
                    with h._voice_shortcut.lock:
                        self.jobs.discard(draft)
                        draft.done.set()

    def original_failed(self):
        if self.gesture_sequence is not None:
            self._toast(self.gesture_sequence, "微信语音启动失败 · 请松开再试", 8000)
        self._end_feedback()
        self.cancel_arm()
        self._forget()

    def _preserve(self, draft, reason):
        h = self.host
        released = None
        # A missed activation may be known before the speaker finishes.
        # Keep the same producer until physical release plus the configured tail.
        until = time.monotonic() + draft.recording_seconds
        while time.monotonic() < until:
            with h._voice_shortcut.lock:
                if not self._owns(draft) or draft.overflow or draft.superseded or self._input_ended(draft):
                    break
                if not self.host_routes_producer_release and h._ime_voice_key_up_after_preroll:
                    if released is None:
                        released = time.monotonic()
                    if time.monotonic() - released >= h._ime_voice_release_tail_seconds:
                        break
            time.sleep(.025)
        with h._voice_shortcut.lock:
            self._abort_locked(draft)
            pcm = draft.pcm
        saved = False
        quiet = reason in _QUIET_RECEIPTS
        lead = _QUIET_RECEIPTS.get(reason)
        if pcm and draft.reservation is None:
            draft.reservation = self._reserve_recovery()
        if not pcm:
            message = "接续未完成，未收到遥控器音频"
            if draft.focus_notice:
                message = f"{draft.focus_notice} · {message}"
        elif draft.reservation is None:
            self.report("recovery_unavailable")
            message = f"{lead or self._reason(draft, reason)} · 原录音未保存（录音位置已满或不可写）"
        else:
            try:
                save_draft(pcm, draft.reservation.path)
            except OSError:
                self.report("save_failed")
                message = f"{lead or draft.focus_notice or '语音接续失败'} · 录音保存失败"
            else:
                saved = True
                self.report(f"saved_{draft.recording_seconds}s_limit" if draft.overflow else "saved_pending_wav")
                name = draft.reservation.path.name
                if quiet:
                    message = f"{lead} · 原录音已保存为 {name}"
                elif reason == "ambiguous_device_stop":
                    message = f"{self._reason(draft, reason)} · 已收到的录音已保存为 {name}"
                else:
                    message = f"{self._reason(draft, reason)} · 原录音已保存为 {name}"
                if draft.enqueued and not lead:
                    message += " · 请先核对输入框"
                if draft.overflow:
                    message += f"（仅保存了前 {draft.recording_seconds} 秒）"
                message += f" · 保留 {self.preferences['retention_minutes']} 分钟"
        h._logger.info("wetype_continuation recovery segment=%d reason=%s saved=%s",
                       draft.sequence, reason, saved)
        self._record_result(draft, message)
        if not quiet:
            with h._voice_shortcut.lock:
                self._notice(draft, message, 10000)
        return saved

    def _reason(self, draft, reason):
        if draft.composition.protected_input:
            return "此输入框不支持语音输入"
        if draft.hold_issue == "hold_may_edit_or_activate":
            return "此按住键可能改变输入框或系统界面，已停止自动唤醒"
        if draft.hold_issue:
            return "无法确认微信当前的按住说话键与本段相同"
        if reason == "no_supported_commit_witness":
            return "当前编辑器无法确认出字"
        if reason == "route_changed":
            return "录音设备或语音设置已变化"
        if reason == "ambiguous_device_stop":
            return "遥控器停录信号无法归属，未确认整段送达"
        if reason == "english_reopen_unconfirmed":
            return "未确认微信输入法已从英文恢复到中文，微信未开麦"
        if reason == "cycle_not_confirmed":
            return "未确认短切切回微信，已停止重试"
        if reason == "key_up_failed":
            return "未确认语音键已松开，已停止重试"
        if draft.focus_notice:
            return draft.focus_notice
        monitor = self.host._wetype_network_for_slot_locked(draft.slot)
        if monitor and not monitor.current().permits_start:
            return "网络暂不可用"
        if (draft.target_lost or reason in ("target_changed", "capture_or_focus_changed")
                or (draft.previous and getattr(draft.previous, "lost_reason", None) == "native_focus")):
            return "输入框已切换"
        if reason == "wake_released_before_hold":
            return "等待唤醒时已松手"
        if (reason.startswith("previous_composition_") or
                reason in ("previous_release_timeout", "commit_or_idle_timeout", "previous_end_unconfirmed")):
            return "上一段仍未确认结束"
        if reason == "retry_deadline":
            return "语音唤醒等待已超时"
        if reason in ("retry_missed", "capture_unavailable", "unexpected_capture", "late_capture_after_up"):
            return "未确认微信在虚拟声卡上开麦"
        return "微信语音未能接续"
