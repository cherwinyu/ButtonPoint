"""Phone dictation uses the selected WeType hold key and only verified VB-CABLE audio."""
from __future__ import annotations

import array
import ctypes
from ctypes import wintypes
from functools import lru_cache
import logging
import re
import threading
import time

from .voice import VoiceError

# An early RFCOMM burst can reach the 60 ms PCM threshold before the
# receive path has accumulated enough reserve. The measured callback
# replay supports one more 20 ms source block of start delay.
_PHONE_MIN_START_DELAY_NS = 125_000_000

LOG = logging.getLogger(__name__)


class VoiceLease:
    """A named kernel object shared by the bridge and phone receiver across processes."""

    def __init__(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateMutexW
        create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        create.restype = wintypes.HANDLE
        self._close = kernel.CloseHandle
        self._close.argtypes = (wintypes.HANDLE,)
        self._close.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        self.handle = create(None, False, r"Local\ClickPilot.PhoneAndRemoteVoice.v1")
        error = ctypes.get_last_error()
        if not self.handle:
            raise VoiceError("voice_route_unavailable")
        if error == 183:
            self.close()
            raise VoiceError("voice_busy")

    def close(self):
        if self.handle:
            if not self._close(self.handle):
                raise VoiceError("voice_cleanup_unconfirmed")
            self.handle = None


class PhysicalVoiceGuard:
    """Called under the existing shortcut lock at physical voice admission points."""

    def __init__(self, owner, *, lease=VoiceLease):
        self.owner, self.lease = owner, lease
        self.held = self.extra_busy = None

    def claim(self, extra_busy=None):
        if self.held is None:
            try:
                self.held = self.lease()
            except (OSError, VoiceError):
                return False
            try:
                threading.Thread(target=self._release_when_idle, name="ButtonPoint-voice-owner",
                                 daemon=True).start()
            except RuntimeError:
                self.held.close()
                self.held = None
                return False
        if extra_busy is not None:
            self.extra_busy = extra_busy
        return True

    def _release_when_idle(self):
        while True:
            time.sleep(.08)
            with self.owner._voice_shortcut.lock:
                if self.extra_busy and self.extra_busy():
                    continue
                if not self.owner._voice_settings_idle_locked():
                    continue
                if any(getattr(self.owner, key, False) for key in (
                    "_voice_pcm_forwarding_enabled", "_plugin_voice_capture_pending",
                    "_plugin_voice_audio_active", "_ime_voice_capture_pending",
                    "_ime_voice_flush_owner", "_ime_voice_release_tail_timer", "_ime_capture_snapshot",
                    "_voice_network_wait", "_voice_delayed_press_timer",
                )):
                    continue
                try:
                    self.held.close()
                except VoiceError:
                    continue
                self.held = self.extra_busy = None
                return


class _GuiInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD)] + [
        (name, wintypes.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")
    ] + [("bounds", wintypes.RECT)]


@lru_cache(maxsize=1)
def _focus_api():
    user = ctypes.WinDLL("user32")
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.GetGUIThreadInfo.argtypes = (wintypes.DWORD, ctypes.POINTER(_GuiInfo))
    return user


def focused_target():
    from motedeck import win32_input
    from .backend import _eligible
    if not _eligible(win32_input):
        return None
    user = _focus_api()
    hwnd = user.GetForegroundWindow()
    pid = wintypes.DWORD()
    thread = user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) if hwnd else 0
    info = _GuiInfo()
    info.size = ctypes.sizeof(info)
    if thread and user.GetGUIThreadInfo(thread, ctypes.byref(info)) and info.focus and not info.flags & ~1:
        return hwnd, info.focus, pid.value
    return None


def selected_profile(root, *, requested_slot=None):
    from motedeck import __version__, config, key_mapping, single_instance, wetype_voice_hotkey_windows as wetype
    from motedeck import bridge_runtime_status as runtime
    data = config.load_config(config.config_path(root))
    bindings = config.load_key_bindings(config.key_bindings_path(root))
    action = key_mapping.voice_action_for_button(bindings, "mic")
    mapped = key_mapping.voice_slot_for_action(action) if action else None
    slots = config.voice_cycle_slot_ids(data)
    status = runtime.read_status(root)
    if single_instance.bridge_instance_running() and (
            status is None or status.app_version != __version__
            or not 0 <= time.time() - status.updated_at < 15):
        raise VoiceError("voice_busy")
    if requested_slot is not None:
        # A physical press already resolved its slot. Runtime status is an
        # asynchronous snapshot and must not substitute a prior cycle's slot.
        if type(requested_slot) is not int or requested_slot not in slots:
            raise VoiceError("voice_profile_unavailable")
        slot = requested_slot
    else:
        slot = mapped if mapped in slots else next(iter(slots), None)
        if status and 0 <= time.time() - status.updated_at < 15 and status.voice_active_slot in slots:
            slot = status.voice_active_slot
    entry = config.voice_key_config(data, slot) if slot is not None else {}
    detected = wetype.detect_wetype_hold_shortcut().hotkey
    identified = (entry and (entry.get("provider") == config.VOICE_PROVIDER_WETYPE
                  or entry.get("name") == config.WETYPE_VOICE_KEY_NAME
                  or (slot == 1 and data.get("voice_hotkey_source") == config.VOICE_HOTKEY_SOURCE_AUTO)))
    if (not identified or entry.get("plugin") or entry.get("source") != config.VOICE_INPUT_SOURCE_REMOTE
            or not detected or detected != entry.get("hotkey") or entry.get("tsf_switch")):
        raise VoiceError("voice_profile_unavailable")
    return data, (detected,), slot


def phone_endpoint(data):
    from motedeck import audio_output
    outputs = audio_output.enumerate_output_endpoints()
    name = data.get("output_endpoint_name")
    if name:
        endpoint = audio_output.resolve_selected_endpoint(outputs, name, data.get("output_endpoint_host_api"))
    elif data.get("ime_capture_switch") is True:
        endpoint = audio_output.select_recommended_output_endpoint(outputs)
    else:
        raise VoiceError("voice_route_unavailable")
    if not audio_output.is_cable_render_endpoint(endpoint.name):
        raise VoiceError("voice_route_unavailable")
    return endpoint


def current_capture(processes, cable_id="", *, routed=None):
    from motedeck import ime_capture_switch as routing
    from motedeck.voice_host_diagnostics_windows import capture_sessions
    if routed is not None and dict(routing.list_ime_processes()) != processes:
        raise VoiceError("voice_route_unavailable")
    census = capture_sessions(processes, active_only=True, cable_id=cable_id)
    if not census.get("complete") or census.get("cable_endpoints_covered") != 1:
        raise VoiceError("voice_route_unavailable")
    active = [row for row in census["sessions"] if row["state"] == 1]
    if not active:
        return "idle"
    return "cable" if all(row["endpoint_kind"] == "virtual_cable"
                          and (routed is None or row["pid"] in routed) for row in active) else "other"


def recording_gain(data, slot, pcm):
    from motedeck import config
    if not config.voice_key_gain_auto(data, slot):
        return config.voice_key_gain_scale(data, slot)
    # The complete utterance is available here. Apply the desktop voice
    # profile's 70% peak target and 0.5–6x limits once, avoiding gain pumping.
    with memoryview(pcm).cast("h") as samples:
        peak = max(max(samples, default=0), -min(samples, default=0))
    return min(6., max(.5, .7 * 32768 / peak)) if peak else 1.


class WeTypeSession:
    """Own the focus, WeType hold, and endpoint for one dictation."""

    def __init__(self, root, profile, admitted):
        self.root, self.profile, self.admitted = root, profile, admitted
        self.lease = self.sink = self.snapshot = self.target = self.keys = None
        self.hold = None
        self.processes = {}
        self.route_config = ()
        self.streaming = False
        self.verified_phone_end_ns = None
        self.drained = False
        self.capture_observer = None
        self.capture_ready = False
        self.samples_written = 0
        self.requested_slot = None

    def _selected_profile(self):
        if self.requested_slot is None:
            return selected_profile(self.root)
        return selected_profile(self.root, requested_slot=self.requested_slot)

    def check(self):
        if not self.admitted():
            raise VoiceError("voice_cancelled")
        if self.target is None or focused_target() != self.target:
            raise VoiceError("voice_focus_changed")
        if self.hold is not None:
            self.hold.check()
        if self.capture_ready and self.capture_observer.status() != "cable":
            raise VoiceError("voice_route_unavailable")
        if self.streaming and self.sink is not None:
            self.sink.check_continuity()

    def prepare(self):
        from motedeck import audio_playback, ime_capture_switch as routing
        if self.profile not in (None, "current"):
            # Internal source context; ':' is rejected by the phone wire's
            # profile token validator. The real remote adapter supplies this.
            match = re.fullmatch(r"rc003:([1-9][0-9]*)", self.profile) if isinstance(self.profile, str) else None
            if match is None:
                raise VoiceError("voice_profile_unavailable")
            self.requested_slot = int(match.group(1))
        self.lease = VoiceLease()
        self.target = focused_target()
        self.check()
        data, self.keys, self.slot = self._selected_profile()
        self.route_config = tuple(data.get(k) for k in ("output_endpoint_name", "output_endpoint_host_api", "ime_capture_switch"))
        endpoint = phone_endpoint(data)
        self.sink = audio_playback.EndpointPlaybackSink(endpoint.name, endpoint.host_api)
        self.snapshot = routing.snapshot_ime_capture()
        # WeType may host capture in any of the four processes known to its
        # existing route adapter, including wetype_update.exe on some builds.
        self.processes = {p.pid: p.image for p in self.snapshot.processes}
        if not self.processes:
            raise VoiceError("voice_profile_unavailable")
        if current_capture(self.processes, self.snapshot.cable_endpoint) != "idle":
            raise VoiceError("voice_busy")
        self.switch = data.get("ime_capture_switch") is True
        if not self.switch and not any(routing._all_roles_are([row], self.snapshot.cable_endpoint)
                                       for row in self.snapshot.processes):
            raise VoiceError("voice_route_unavailable")
        from .ime_key import TrackedHold
        self.hold = TrackedHold(self.keys, self.target)
        self.hold.prepare()
        self.check()

    def deliver(self, pcm):
        from motedeck import audio_playback
        self.check()
        if not pcm:
            return
        self._start(pcm)
        for offset in range(0, len(pcm), 1280):
            self.write_frame(pcm[offset:offset + 1280])
        check_route_at = 0.

        def check_drain():
            nonlocal check_route_at
            self.check()
            if time.monotonic() >= check_route_at:
                self._verify_capture()
                check_route_at = time.monotonic() + .08

        LOG.info("buffered voice stage=draining source_samples=%d monotonic_ns=%d",
                 len(pcm) // 2, time.perf_counter_ns())
        try:
            self.sink.drain_cable(check_drain)
            self._verify_capture()
        except audio_playback.PlaybackDrainError as exc:
            LOG.info("buffered voice stage=drain_unconfirmed monotonic_ns=%d", time.perf_counter_ns())
            raise VoiceError("voice_drain_unconfirmed") from exc
        except VoiceError as exc:
            LOG.info("buffered voice stage=drain_interrupted code=%s monotonic_ns=%d",
                     exc.code, time.perf_counter_ns())
            raise
        self.drained = True
        LOG.info("buffered voice stage=render_advanced monotonic_ns=%d", time.perf_counter_ns())

    def start_stream(self):
        self.streaming = True
        self._start(None)

    def buffered_bytes(self):
        sink = self.sink
        return sink.buffered_source_bytes if sink is not None else 0

    def request_abort(self):
        sink, hold = self.sink, self.hold
        if sink is not None:
            sink.request_abort()
        if hold is not None:
            try:
                hold.request_release()
            except OSError:
                # The owner still retries and verifies key release in close().
                pass

    def _start(self, pcm):
        from motedeck import audio_playback, config, ime_capture_switch as routing
        self.check()
        data, keys, slot = self._selected_profile()
        current_route = tuple(data.get(k) for k in ("output_endpoint_name", "output_endpoint_host_api", "ime_capture_switch"))
        if keys != self.keys or slot != self.slot or current_route != self.route_config:
            raise VoiceError("voice_profile_unavailable")
        self.auto_scale = None
        self.realtime_gain = self.streaming and config.voice_key_gain_auto(data, slot)
        self.gain = config.voice_key_gain_scale(data, slot) if self.streaming else recording_gain(data, slot, pcm)
        # Snapshot immediately before our native changes. A user may have
        # chosen a different per-app input device during the phone hold.
        self.snapshot = routing.snapshot_ime_capture()
        self.processes = {p.pid: p.image for p in self.snapshot.processes}
        if not self.processes:
            raise VoiceError("voice_profile_unavailable")
        if current_capture(self.processes, self.snapshot.cable_endpoint) != "idle":
            raise VoiceError("voice_busy")
        if self.streaming:
            options = {"min_start_delay_ns": _PHONE_MIN_START_DELAY_NS if self.requested_slot is None else 0}
            if self.verified_phone_end_ns is not None:
                options["verified_end_ns"] = self.verified_phone_end_ns
            self.sink.use_streaming_callback(**options)
            self.sink.open()
        else:
            try:
                self.sink.open(track_cable_drain=True)
            except audio_playback.PlaybackDrainError as exc:
                raise VoiceError("voice_drain_unconfirmed") from exc
        if self.switch:
            try:
                routing.set_ime_capture_to_cable(self.snapshot)
            except routing.ImeCaptureSwitchError as exc:
                if getattr(exc, "reason_code", "") == routing.IME_CAPTURE_SESSION_INACTIVE_REASON:
                    LOG.warning(
                        "voice capture route unavailable: reason=%s hint=%s",
                        routing.IME_CAPTURE_SESSION_INACTIVE_REASON,
                        routing.WETYPE_INACTIVE_ACTIONABLE_HINT,
                    )
                # No audio session on a helper PID is a normal Windows reply.
                # Every other failed native call retains a role in the ledger.
                if routing.required_restore_roles(self.snapshot):
                    raise
        routing_rows = routing.read_process_captures(list(self.processes.items()))
        routed = {row.pid for row in routing_rows if routing._all_roles_are([row], self.snapshot.cable_endpoint)}
        if not routed or not set(routing.required_restore_roles(self.snapshot)).issubset(routed):
            raise VoiceError("voice_route_unavailable")
        self.check()
        self.hold.press()
        if self.streaming:
            from motedeck.voice_capture_observer import CaptureRouteObserver
            self.capture_observer = CaptureRouteObserver(current_capture, self.processes, self.snapshot.cable_endpoint, routed)
        deadline = time.monotonic() + 2
        while True:
            self.check()
            if self.capture_observer is None:
                state = current_capture(self.processes, self.snapshot.cable_endpoint, routed=routed)
            else:
                state = self.capture_observer.status()
            if state == "cable":
                break
            if state != "idle" or time.monotonic() >= deadline:
                raise VoiceError("voice_route_unavailable")
            if self.capture_observer is None:
                time.sleep(.04)
            else:
                self.capture_observer.wait(.04)
        self.capture_ready = self.capture_observer is not None
        self.routed = routed
        self.check_route_at = 0.

    def _verify_capture(self):
        self.check()
        if self.capture_observer is None and current_capture(
                self.processes, self.snapshot.cable_endpoint, routed=self.routed) != "cable":
            raise VoiceError("voice_route_unavailable")

    def write_frame(self, pcm):
        from motedeck import voice_pcm_gain
        self.check()
        if not self.streaming and time.monotonic() >= self.check_route_at:
            self._verify_capture()
            self.check_route_at = time.monotonic() + .24
        samples = array.array("h")
        samples.frombytes(pcm)
        gain = self.gain
        if self.realtime_gain:
            gain, self.auto_scale = voice_pcm_gain.next_auto_scale(samples, self.auto_scale)
        underflow = self.sink.write(voice_pcm_gain.apply_gain(samples, gain))
        if self.streaming and underflow and self.samples_written:
            raise VoiceError("voice_playback_gap")
        self.samples_written += len(samples)

    def drain(self):
        self._verify_capture()
        self.sink.drain(check=self.check)
        self.drained = True
        self._verify_capture()

    def close(self):
        from motedeck import ime_capture_switch as routing
        # Each successful release clears its own owner. A later retry picks up
        # only the debt left by native failures.
        errors = []
        if self.capture_observer is not None:
            if self.capture_observer.close(timeout=.04):
                self.capture_observer = None
                self.capture_ready = False
            else:
                errors.append(VoiceError("voice_cleanup_unconfirmed"))
        if self.sink is not None:
            try:
                if self.sink.owns_stream and (not self.drained or not self.admitted()):
                    self.sink.close(discard_pending=True)
                else:
                    self.sink.close()
                self.sink = None
            except Exception as exc:
                errors.append(exc)
        if self.hold is not None:
            try:
                self.hold.close()
                self.hold = None
            except Exception as exc:
                errors.append(exc)
        if self.snapshot is not None and self.hold is None:
            try:
                debt = routing.required_restore_roles(self.snapshot)
                if debt:
                    live = dict(routing.list_ime_processes())
                    if any(live.get(pid) != self.processes[pid] for pid in debt):
                        raise VoiceError("voice_cleanup_unconfirmed")
                    routing.restore_ime_capture(self.snapshot)
                    # The API accepting a restore does not prove it took effect.
                    # Verify only the roles owned by this attempt.
                    try:
                        actual = {row.pid: row for row in routing.read_process_captures(
                            [(pid, self.processes[pid]) for pid in debt])}
                        for row in self.snapshot.processes:
                            for role in debt.get(row.pid, ()):
                                if not routing._same_endpoint(getattr(actual[row.pid], role), getattr(row, role)):
                                    self.snapshot.restore_roles.setdefault(row.pid, set()).add(role)
                    except Exception:
                        for pid, roles in debt.items():
                            self.snapshot.restore_roles.setdefault(pid, set()).update(roles)
                        raise
                if routing.required_restore_roles(self.snapshot):
                    raise VoiceError("voice_cleanup_unconfirmed")
                self.snapshot = None
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise VoiceError("voice_cleanup_unconfirmed")
        if self.lease is not None:
            self.lease.close()
            self.lease = None
