"""Opt-in, read-only host evidence on a separate, bounded diagnostic worker.

Active capture is evidence that WeType opened a microphone stream, not that it
recognized this recording. Editable length changes are evidence of input activity,
not its author. No GetText/Value/Name, clipboard, audio, device changes or input.
Native COM calls can stall: capture and editable probes have separate bounded
workers, isolated from keys and log writing. Stalled workers are never replaced.
"""
from __future__ import annotations

import ctypes
import hashlib
import queue
import sys
import threading
import time

from .ime_capture_switch import IME_CAPTURE_IMAGE_NAMES, is_cable_output_name
from .voice_edit_diagnostics_worker import AsyncEditableProbe

SAMPLE_SECONDS = 0.5
RELEASE_SAMPLE_SECONDS = 0.2
FAST_RELEASE_SECONDS = 4.0
RELEASE_TAIL_SECONDS = 15.0
MAX_HOLD_SECONDS = 150.0
MAX_EDIT_CHARACTERS = 1000000
TEXT_CHANGE_EVENTS_PER_SECOND = 40
_IMAGES = frozenset(n.casefold() for n in IME_CAPTURE_IMAGE_NAMES)
_WORKER_GATE = threading.Lock()


def capture_sessions(processes: dict[int, str], *, active_only: bool = False, cable_id: str = "") -> dict:
    """Enumerate existing capture-session state; never create a capture client."""
    result = dict(status="unknown", complete=False, sessions=[], active_count=0)
    if sys.platform != "win32":
        return dict(result, status="unsupported_platform")
    if not processes:
        return dict(result, status="no_verified_processes")
    from . import voice_playback_session_windows as core

    class Census(core._Session):
        def _find(self):
            deadline = time.monotonic() + .2
            self.complete, self.rows, self.errors = True, [], []
            self.reasons = set()
            self.endpoints_scanned = 0
            self.cable_endpoints_seen = self.cable_endpoints_covered = 0
            enumerator, devices = self._pointer(), self._pointer()
            clsid = core._guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
            iid = core._guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
            core._check(int(self._ole.CoCreateInstance(ctypes.byref(clsid), None, 1,
                ctypes.byref(iid), ctypes.byref(enumerator))))
            core._call(enumerator, 3, (core._I, core._U, core._P), 1, 1, ctypes.byref(devices))
            count = core._U()
            core._call(devices, 3, (core._P,), ctypes.byref(count))
            self.complete = count.value <= 32
            self.endpoint_count = int(count.value)
            if not self.complete:
                self.reasons.add('endpoint_limit')
            scanned = 0
            for index in range(min(count.value, 32)):
                if time.monotonic() > deadline:
                    self.complete = False
                    self.reasons.add('time_budget')
                    break
                try:
                    self.endpoints_scanned += 1
                    stage = 'endpoint'
                    device, manager, sessions = self._pointer(), self._pointer(), self._pointer()
                    core._call(devices, 4, (core._U, core._P), index, ctypes.byref(device))
                    endpoint = self._string(device, 5)
                    is_cable = (endpoint.casefold() == cable_id.casefold() if cable_id
                                else is_cable_output_name(self._device_name(device)))
                    self.cable_endpoints_seen += is_cable
                    endpoint_complete = True
                    manager_id = core._guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
                    stage = 'session_manager'
                    core._call(device, 3, (core._P, core._U, core._P, core._P),
                        ctypes.byref(manager_id), 23, None, ctypes.byref(manager))
                    core._call(manager, 5, (core._P,), ctypes.byref(sessions))
                    size = core._I()
                    core._call(sessions, 3, (core._P,), ctypes.byref(size))
                    if not 0 <= size.value <= 128:
                        self.complete = False
                        self.reasons.add('session_limit')
                        continue
                    for session_index in range(size.value):
                        stage = 'session'
                        scanned += 1
                        if scanned > 128 or time.monotonic() > deadline:
                            self.complete = False
                            self.reasons.add('session_limit' if scanned > 128 else 'time_budget')
                            endpoint_complete = False
                            break
                        control, control2 = self._pointer(), self._pointer()
                        core._call(sessions, 4, (core._I, core._P), session_index, ctypes.byref(control))
                        control_id = core._guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
                        core._call(control, 0, (core._P, core._P), ctypes.byref(control_id), ctypes.byref(control2))
                        pid, state = core._U(), core._I()
                        if active_only:
                            core._call(control2, 3, (core._P,), ctypes.byref(state))
                            if state.value in (0, 2):
                                continue
                            if state.value != 1:
                                raise ValueError("unexpected capture session state")
                        hr = core._hr(control2, 14, (core._P,), ctypes.byref(pid))
                        owner = core.interpret_process_id(hr, int(pid.value))
                        if owner not in processes:
                            # Multi-process sessions cannot be attributed to their creator PID.
                            if hr != core.S_OK:
                                self.complete = False
                                self.reasons.add('session_owner_unattributed')
                                endpoint_complete = False
                            continue
                        if core.process_image_name(owner).casefold() != processes[owner].casefold():
                            self.complete = False
                            self.reasons.add('process_identity_changed')
                            endpoint_complete = False
                            continue
                        if not active_only:
                            core._call(control2, 3, (core._P,), ctypes.byref(state))
                        instance = self._string(control2, 13)
                        self.rows.append(dict(pid=owner, state=int(state.value),
                            session_ref=hashlib.sha256((endpoint + "|" + instance).encode()).hexdigest()[:16],
                            endpoint_kind="virtual_cable" if is_cable else "other"))
                    self.cable_endpoints_covered += is_cable and endpoint_complete
                except Exception as exc:
                    self.complete = False
                    self.reasons.add('query_failed')
                    if len(self.errors) < 8:
                        self.errors.append(dict(stage=stage, error_type=type(exc).__name__))
            self.scanned = scanned

    try:
        with Census() as census:
            rows = census.rows
            return dict(result, status="captured" if census.complete else "partial",
                complete=census.complete, sessions=rows,
                query_errors=census.errors, sessions_scanned=census.scanned,
                partial_reasons=sorted(census.reasons), endpoint_count=census.endpoint_count,
                endpoints_scanned=census.endpoints_scanned,
                cable_endpoints_seen=census.cable_endpoints_seen,
                cable_endpoints_covered=census.cable_endpoints_covered,
                active_count=sum(r["state"] == 1 for r in rows))
    except Exception as exc:
        return dict(result, status="query_failed", error_type=type(exc).__name__)


def _make_text_change_handler(interface, event_id, target_ref, notify):
    from comtypes import COMObject

    class Handler(COMObject):
        _com_interfaces_ = [interface]

        def __init__(self):
            super().__init__()
            self.active = True
            self.lock = threading.Lock()
            self.second = None
            self.count = 0

        def HandleAutomationEvent(self, sender, eventId):
            if eventId != event_id:
                return
            timestamp = time.monotonic_ns() // 1_000_000
            second = timestamp // 1000
            with self.lock:
                if not self.active:
                    return
                if self.second != second:
                    self.second, self.count = second, 0
                self.count = min(self.count + 1, TEXT_CHANGE_EVENTS_PER_SECOND + 2)
                if self.count <= TEXT_CHANGE_EVENTS_PER_SECOND:
                    notify("voice_editor_text_changed", target_ref=target_ref,
                           notification_monotonic_ms=timestamp, content_observed=False)
                elif self.count == TEXT_CHANGE_EVENTS_PER_SECOND + 1:
                    notify("voice_editor_event_status", target_ref=target_ref, status="rate_limited")

    return Handler()


class EditableLengthProbe:
    """One thread-owned UIA client; observe length, composition and change events.

Only the focused Edit control in the target process is eligible. Passwords,
documents, missing TextPattern and changed focus are explicitly unavailable.
Length sampling cannot detect same-length replacement. Event coverage depends
on which notifications the provider emits.
"""
    def __init__(self):
        self.client = self.types = self.target = None
        self.identity = None
        self.owns_com = False
        self.notify = None
        self.change_handler = None
        self.change_status = "disabled"
        self.removal_failed = False

    def reset(self):
        self._stop_changes()
        self.notify = None
        self.target = self.identity = None

    def observe_changes(self, notify):
        self.notify = notify
        self.change_status = "waiting_for_target" if notify else "disabled"

    def _stop_changes(self):
        handler, self.change_handler = self.change_handler, None
        if handler is None:
            return
        with handler.lock:
            handler.active = False
        try:
            self.client.RemoveAutomationEventHandler(self.types.UIA_Text_TextChangedEventId,
                                                     self.target, handler)
        except Exception:
            self.removal_failed = True  # Do not add more subscriptions to this client.
        self.change_status = "waiting_for_target"

    def _start_changes(self, target_ref):
        if self.change_status != "waiting_for_target":
            return
        if self.removal_failed:
            self.change_status = "cleanup_failed"
        elif not self.owns_com:
            self.change_status = "mta_unavailable"
        else:
            try:
                event_id = self.types.UIA_Text_TextChangedEventId
                handler = _make_text_change_handler(self.types.IUIAutomationEventHandler,
                                                    event_id, target_ref, self.notify)
                self.client.AddAutomationEventHandler(event_id, self.target,
                    self.types.TreeScope_Element, None, handler)
                self.change_handler, self.change_status = handler, "listening"
            except Exception:
                self.change_status = "subscribe_failed"
        self.notify("voice_editor_event_status", target_ref=target_ref, status=self.change_status)

    def _open(self):
        import comtypes
        import comtypes.client
        if not self.owns_com:
            try:
                comtypes.CoInitializeEx(0)
                self.owns_com = True
            except OSError as exc:
                # comtypes can initialize its first importing thread as STA.
                # Synchronous UIA reads also work in an existing apartment.
                if (getattr(exc, 'winerror', 0) or 0) & 0xffffffff != 0x80010106:
                    raise
        self.types = comtypes.client.GetModule("UIAutomationCore.dll")
        self.client = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
            interface=self.types.IUIAutomation)

    def sample(self, expected_pid: int) -> dict:
        result = dict(status="unknown", content_observed=False, input_origin="unknown")
        if sys.platform != "win32":
            return dict(result, status="unsupported_platform")
        if expected_pid <= 0:
            return dict(result, status="target_process_unavailable")
        try:
            if self.client is None:
                self._open()
            status, element, identity = self._focused_edit(expected_pid)
            if status != "captured":
                self._stop_changes()
                return dict(result, status=status)
            if self.identity is None:
                self.identity, self.target = identity, element
            elif identity != self.identity:
                self._stop_changes()
                return dict(result, status="target_focus_changed")
            target_ref = hashlib.sha256(repr(identity).encode()).hexdigest()[:16]
            self._start_changes(target_ref)
            pattern = self.target.GetCurrentPattern(10014).QueryInterface(self.types.IUIAutomationTextPattern)
            span = pattern.DocumentRange.Clone()
            span.MoveEndpointByRange(1, span, 0)  # Collapse end to start.
            count = span.MoveEndpointByUnit(1, 0, MAX_EDIT_CHARACTERS)  # End, Character.
            return dict(result, status="captured", character_count=int(count),
                length_capped=count >= MAX_EDIT_CHARACTERS,
                target_ref=target_ref, text_event_status=self.change_status,
                composition_state=self._composition_state())
        except Exception as exc:
            return dict(result, status="query_failed", error_type=type(exc).__name__)

    def _focused_edit(self, expected_pid, *, identify_nonedit=False):
        element = self.client.GetFocusedElement()
        if not element or element.CurrentProcessId != expected_pid:
            return "focused_edit_unavailable", None, None
        if element.CurrentIsPassword:
            return "password_excluded", None, None
        if element.CurrentControlType != 50004:  # UIA_EditControlTypeId
            identity = tuple(element.GetRuntimeId()) if identify_nonedit else None
            return "focused_edit_unavailable", None, identity or None
        return "captured", element, tuple(element.GetRuntimeId()) or None

    def sample_composition(self, expected_pid, *, observe=None):
        # The recovery worker only uses editor identity and TextEdit metadata.
        if sys.platform != "win32" or expected_pid <= 0:
            return None, "unsupported"
        if self.client is None:
            self._open()
        status, element, identity = self._focused_edit(expected_pid, identify_nonedit=True)
        if status != "captured" or identity is None:
            return identity, status
        if observe is not None:
            observe(element, identity)
        state = self._composition_state(element)
        after, _, focused_identity = self._focused_edit(expected_pid, identify_nonedit=True)
        if after != "captured" or focused_identity != identity:
            return focused_identity, "focus_changed_during_query"
        return identity, state

    def _composition_state(self, element=None):
        try:
            pattern = (self.target if element is None else element).GetCurrentPattern(10032)  # UIA_TextEditPatternId
            if not pattern:
                return "unsupported"
            text_edit = pattern.QueryInterface(self.types.IUIAutomationTextEditPattern)
            return "active" if text_edit.GetActiveComposition() else "inactive"
        except Exception:
            return "query_failed"

    def close(self):
        self.reset()
        self.client = self.types = None
        if self.owns_com:
            import comtypes
            comtypes.CoUninitialize()
            self.owns_com = False


def sample_host() -> dict:
    from .voice_gesture_diag import list_known_ime_processes
    from .voice_response_diagnostics_windows import window_activity, microphone_history
    started = time.monotonic()
    processes = {int(pid): image for pid, image in list_known_ime_processes()
                 if image.casefold() in _IMAGES}
    capture = capture_sessions(processes)
    capture_finished = time.monotonic()
    windows = window_activity({pid: "wetype" for pid in processes})
    history = microphone_history({name.casefold(): "wetype" for name in processes.values()})
    # This class is shared by WeType settings and recorder windows. Never call
    # it a verified voice panel based on class, size or visibility alone.
    visible_windows = [
        dict(window_ref=hashlib.sha256(f"{w['pid']}:{w['hwnd']}".encode()).hexdigest()[:16],
             class_name=w["class_name"], width=w["width"], height=w["height"])
        for w in windows.get("windows", [])
        if w.get("visible_style") and not w.get("minimized") and w.get("cloaked") is False
    ]
    return dict(capture=capture, wetype_window_visible=bool(visible_windows),
        wetype_visible_windows=visible_windows,
        window_status=windows.get("status", "unknown"), voice_panel_confirmation="unknown",
        voice_process_count=len(processes), voice_microphone_history=history,
        capture_query_duration_ms=int((capture_finished - started) * 1000))


class HostObservation:
    """Pure attempt ledger, including late release and the next physical press."""
    def __init__(self, emit, *, clock=time.monotonic):
        self.emit, self.clock = emit, clock
        self.context = {}
        self.previous_id = ""
        self.previous_release = None
        self.released_at = None
        self.key_up_monotonic_ms = None
        self.fast_sample_until = 0.0
        self.deadline = 0.0
        self.phase = "before_hotkey"
        self.baseline_length = None
        self.last_fields = None
        self.last_emitted = 0.0
        self.capture_seen = self.input_seen = False
        self.foreground_pid = 0
        self.started_at = None
        self.first_active_refs = None
        self.sample_count = self.held_samples = self.partial_samples = self.gap_count = 0
        self.last_sample_at = None
        self.route_at_hotkey = "unknown"
        self.route_expected = False
        self.audio_ms = 0.0
        self.target_polls = 0
        self.target_seen = self.other_seen = self.target_seen_after_release = False
        self.native_down_observed = False

    def accept(self, item):
        event = item.get("event")
        if event == "attempt_started":
            if self.context:
                self.finish("superseded_by_next_attempt")
            self.context = {k: str(item.get(k) or "") for k in ("attempt_id", "gesture_id", "provider")}
            self.phase, self.released_at = "before_hotkey", None
            self.key_up_monotonic_ms = None
            self.fast_sample_until = 0.0
            self.deadline = self.clock() + MAX_HOLD_SECONDS
            self.baseline_length, self.last_fields = None, None
            self.capture_seen = self.input_seen = False
            self.foreground_pid = 0
            self.started_at = item.get("wall_time")
            self.first_active_refs = None
            self.sample_count = self.held_samples = self.partial_samples = self.gap_count = 0
            self.last_sample_at = None
            self.route_at_hotkey = "unknown"
            self.route_expected = False
            self.audio_ms = 0.0
            self.target_polls = 0
            self.target_seen = self.other_seen = self.target_seen_after_release = False
            self.native_down_observed = False
            return "new"
        if not self.context or item.get("attempt_id") != self.context.get("attempt_id"):
            return None
        if event == "voice_gesture_diag":
            if item.get("phase") == "before_press":
                self.foreground_pid = int(item.get("foreground_pid") or 0)
            elif item.get("phase") == "after_native_down":
                self.native_down_observed = bool(item.get("native_call_returned"))
                self.phase = "held" if self.native_down_observed else "hotkey_failed"
            elif item.get("phase") == "after_native_up":
                delivered = bool(item.get("native_call_returned"))
                self.phase = "after_release" if delivered else "key_up_failed"
                self.released_at = item.get("wall_time") if delivered else None
                self.key_up_monotonic_ms = item.get("monotonic_ms") if delivered else None
                now = self.clock()
                self.deadline = now + RELEASE_TAIL_SECONDS
                if delivered:
                    self.fast_sample_until = now + FAST_RELEASE_SECONDS
                    return "released"
        elif event == "attempt_finished":
            if self.released_at is None and self.phase != "key_up_failed":
                self.phase = "transport_finished_waiting_key_up"
            self.deadline = self.clock() + RELEASE_TAIL_SECONDS
        elif event == "audio_summary":
            audio_ms = item.get("audio_ms")
            if type(audio_ms) in (int, float):
                self.audio_ms = audio_ms
        elif event == "voice_ime_capture_route" and item.get("phase") == "hotkey_delivered":
            self.route_expected = item.get("route_expected") is True
            if not self.route_expected:
                self.route_at_hotkey = "disabled"
            elif not item.get("snapshot_present"):
                self.route_at_hotkey = "snapshot_missing"
            elif item.get("snapshot_attempt_id") == self.context["attempt_id"]:
                self.route_at_hotkey = "snapshot_for_attempt"
            else:
                self.route_at_hotkey = "snapshot_owner_unconfirmed"
        return "updated"

    def sample_interval(self, now):
        if self.phase == "after_release" and now < self.fast_sample_until:
            return RELEASE_SAMPLE_SECONDS
        return SAMPLE_SECONDS

    def observe(self, host, edit, **timing):
        capture = host.get("capture", {})
        active = capture.get("active_count", 0) > 0
        active_refs = {r["session_ref"] for r in capture.get("sessions", [])
                       if r.get("state") == 1 and r.get("session_ref")}
        # Missing/partial census is not evidence of an empty baseline.
        if self.first_active_refs is None and capture.get("complete"):
            self.first_active_refs = active_refs
        length = edit.get("character_count") if edit.get("status") == "captured" and not edit.get("length_capped") else None
        if self.baseline_length is None and length is not None:
            self.baseline_length = length
        changed = length is not None and self.baseline_length is not None and length != self.baseline_length
        self.capture_seen |= active
        self.input_seen |= changed
        self.sample_count += 1
        self.held_samples += self.phase == "held"
        self.partial_samples += not bool(capture.get("complete"))
        if self.native_down_observed:
            sessions = capture.get("sessions", ())
            target = [row for row in sessions if row.get("endpoint_kind") == "virtual_cable"]
            target_active = any(row.get("state") == 1 for row in target)
            if self.phase in {"held", "transport_finished_waiting_key_up"}:
                covered = capture.get("cable_endpoints_covered", 0)
                cable_census_complete = covered > 0 and covered == capture.get("cable_endpoints_seen")
                self.target_polls += bool(target or cable_census_complete)
                self.target_seen |= target_active
                self.other_seen |= any(row.get("state") == 1 and row.get("endpoint_kind") == "other"
                                       for row in sessions)
            elif self.phase == "after_release":
                self.target_seen_after_release |= target_active
        # Privacy history is executable-name-bound and may update late. Preserve
        # timestamps as a hint, never as proof of this process/session or text.
        history_starts = [r.get('last_start') for r in host.get('voice_microphone_history', {}).get('entries', [])]
        history_starts = [v for v in history_starts if type(v) is int and v > 116444736000000000]
        history_started = (any(self.started_at <= (v - 116444736000000000) / 10000000
                               <= timing.get('sample_finished_wall_time', time.time()) for v in history_starts)
                           if self.started_at is not None and history_starts else None)
        fields = dict(phase=self.phase, **host, target_input=edit,
            native_key_up_monotonic_ms=self.key_up_monotonic_ms,
            input_length_changed=changed, input_origin="unknown",
            capture_active_observed=active, recognition_success="unknown",
            capture_evidence="active_observed" if active else "not_observed",
            microphone_history_start_since_attempt=history_started,
            capture_active_at_first_complete_sample=(bool(self.first_active_refs)
                if self.first_active_refs is not None else None),
            capture_started_since_first_sample=(bool(active_refs - self.first_active_refs)
                if self.first_active_refs is not None else None),
            capture_still_active_after_release=(active if self.released_at is not None
                and (active or capture.get("complete")) else None),
            previous_attempt_id=self.previous_id,
            previous_key_up_at=self.previous_release,
            gap_since_previous_key_up_ms=(max(0, int((self.started_at - self.previous_release) * 1000))
                if self.started_at is not None and self.previous_release is not None else None),
            previous_tail_interrupted=self.previous_id != "" and self.previous_release is None)
        now = self.clock()
        self.emit("voice_host_observation", **self.context, **fields, **timing,
            sample_index=self.sample_count, sample_monotonic_ms=int(now * 1000),
            since_previous_sample_ms=(int((now - self.last_sample_at) * 1000)
                                      if self.last_sample_at is not None else None),
            sampling_interval_ms=int(self.sample_interval(now) * 1000))
        self.last_fields, self.last_emitted, self.last_sample_at = fields, now, now

    def finish(self, reason):
        if not self.context:
            return
        observed = {}
        if self.route_expected:
            observed = dict(route_at_hotkey=self.route_at_hotkey, audio_ms=self.audio_ms,
                            target_capture_poll_count=self.target_polls,
                            target_capture_active_observed=self.target_seen,
                            target_capture_active_after_release_observed=self.target_seen_after_release,
                            other_capture_active_observed=self.other_seen)
            # Two polls covering Cable (or showing an attributed Cable session)
            # and a real PCM duration warrant preserving the incident.
            # A session may still have opened between polls.
            if (not self.target_seen and not self.target_seen_after_release
                    and self.target_polls >= 2 and self.audio_ms >= 500
                    and reason != "event_queue_overflow"):
                observed["failure_key"] = "voice_target_capture_not_observed"
        self.emit("voice_host_summary", **self.context, reason=reason,
            capture_active_observed=self.capture_seen, input_length_changed=self.input_seen,
            key_up_observed=self.released_at is not None, recognition_success="unknown",
            input_origin="unknown", observation_window_complete=reason == "tail_elapsed",
            observation_complete=(reason == "tail_elapsed" and self.held_samples > 0
                                  and self.partial_samples == 0 and self.gap_count == 0),
            sample_count=self.sample_count, held_sample_count=self.held_samples,
            partial_capture_sample_count=self.partial_samples, crossed_edge_sample_count=self.gap_count,
            evidence_completeness="see_sample_statuses", **observed)
        self.previous_id = self.context["attempt_id"]
        self.previous_release = self.released_at
        self.context, self.deadline = {}, 0.0


class VoiceHostDiagnostics:
    """A single lazy worker; native probes never run on the trace writer."""
    EVENTS = frozenset({"attempt_started", "attempt_finished", "voice_gesture_diag",
                        "audio_summary", "voice_ime_capture_route"})

    def __init__(self, emit, *, host=sample_host, edit_factory=None):
        self.emit, self.host = emit, host
        self.edit_factory = edit_factory or EditableLengthProbe
        self.edit_events = emit if edit_factory is None else None
        self.queue = queue.Queue(maxsize=64)
        self.stop = threading.Event()
        self.event_loss = threading.Event()
        self.ingress_lock = threading.Lock()
        self.thread = None

    def accept(self, item):
        event = item.get("event")
        if event not in self.EVENTS:
            return
        if event == "voice_ime_capture_route" and item.get("phase") != "hotkey_delivered":
            return
        gap = None
        with self.ingress_lock:
            if self.stop.is_set():
                return
            if self.thread is None:
                if item.get("event") != "attempt_started":
                    return
                if not _WORKER_GATE.acquire(blocking=False):
                    gap = "previous_voice_host_worker_still_running"
                else:
                    self.thread = threading.Thread(target=self._run, name="voice-host-diagnostics", daemon=True)
                    try:
                        self.thread.start()
                    except Exception:
                        self.thread = None
                        _WORKER_GATE.release()
                        return
            if gap is None:
                try:
                    self.queue.put_nowait(dict(item))
                except queue.Full:
                    self.event_loss.set()
                    gap = "voice_host_queue_overflow"
        if gap is not None:
            self.emit("voice_host_diagnostic_gap", attempt_id=item.get("attempt_id", ""),
                      status="incomplete", failure_key=gap)

    def _discard_lost_events(self):
        # Clear the untrusted backlog and loss marker together with respect to
        # producers. Do this before emitting a summary: an emit callback or a
        # concurrent producer may report a new overflow, which must remain set.
        with self.ingress_lock:
            if not self.event_loss.is_set():
                return False
            while True:
                try:
                    self.queue.get_nowait()
                except queue.Empty:
                    break
            self.event_loss.clear()
        return True

    def _run(self):
        ledger, edit = HostObservation(self.emit), None
        next_sample = 0.0
        try:
            edit = AsyncEditableProbe(self.edit_factory, emit=self.edit_events)
            while not self.stop.is_set():
                try:
                    item = self.queue.get(timeout=.1)
                    for index in range(self.queue.maxsize):
                        update = ledger.accept(item)
                        if update == "new":
                            edit.reset(ledger.context)
                        if update in ("new", "released"):
                            next_sample = 0.0
                        if index + 1 == self.queue.maxsize:
                            break  # Leave the next event queued for the next batch.
                        try:
                            item = self.queue.get_nowait()
                        except queue.Empty:
                            break
                except queue.Empty:
                    pass
                if self._discard_lost_events():
                    # Lost edges invalidate attribution. Resume at the next
                    # attempt_started, rather than silently trusting this ledger.
                    ledger.finish("event_queue_overflow")
                    edit.reset()
                    continue
                if not ledger.context:
                    continue
                now = time.monotonic()
                if now > ledger.deadline:
                    ledger.finish("tail_elapsed" if ledger.released_at is not None else "observation_limit")
                    edit.reset()
                    continue
                if now >= next_sample:
                    started = time.monotonic()
                    started_wall = time.time()
                    try:
                        host = self.host()
                    except Exception as exc:
                        host = dict(capture=dict(status="query_failed", error_type=type(exc).__name__))
                    if self.stop.is_set():
                        continue
                    try:
                        target = (edit.sample(ledger.foreground_pid) if ledger.foreground_pid > 0
                                  else dict(status="target_unavailable", content_observed=False))
                    except Exception as exc:
                        target = dict(status="query_failed", error_type=type(exc).__name__)
                    finished = time.monotonic()
                    timing = dict(sample_started_monotonic_ms=int(started * 1000),
                        sample_finished_monotonic_ms=int(finished * 1000),
                        sample_started_wall_time=started_wall, sample_finished_wall_time=time.time(),
                        sample_duration_ms=int((finished - started) * 1000))
                    if self.stop.is_set():
                        continue
                    if self.queue.empty():
                        ledger.observe(host, target, **timing)
                        next_sample = max(finished + .05, started + ledger.sample_interval(finished))
                    else:
                        # Retain host evidence across edges, but never assign it
                        # to a gesture/phase whose boundary the query crossed.
                        with self.queue.mutex:
                            edges = [{k: item.get(k) for k in ("event", "attempt_id", "phase")}
                                     for item in list(self.queue.queue)]
                        ledger.gap_count += 1
                        self.emit("voice_host_sample_unattributed", source_attempt_id=ledger.context.get("attempt_id"),
                            attribution="unknown_crossed_edge", crossed_events=edges, host=host,
                            target_input=target, recognition_success="unknown", **timing)
                        self.emit("voice_host_diagnostic_gap", **ledger.context,
                            status="incomplete", reason="edge_arrived_during_sample", **timing)
                        next_sample = 0.0  # Retry after draining edges, without a 500 ms blind delay.
        finally:
            try:
                ledger.finish("diagnostics_stopped")
            finally:
                try:
                    if edit is not None and not edit.close():
                        # Only this daemon waits for its owned native child. The
                        # caller's close remains bounded and reports incomplete.
                        # Retain the host gate until *both* workers really exit.
                        edit.thread.join()
                finally:
                    _WORKER_GATE.release()

    def close(self, timeout=.2):
        with self.ingress_lock:
            self.stop.set()
            thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, float(timeout)))
        return thread is None or not thread.is_alive()
