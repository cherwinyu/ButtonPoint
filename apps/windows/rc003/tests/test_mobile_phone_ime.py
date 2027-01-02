"""The worker, protocol and route tests never send real key or microphone input."""
from __future__ import annotations

import contextlib
import json
import os
import socket
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from motedeck import audio_output, ime_capture_switch as routing
from motedeck.mobile_controller.windows import ime_session as ime
from motedeck.mobile_controller.windows import ime_key
from motedeck.mobile_controller.windows.protocol import Decoder, encode
from motedeck.mobile_controller.windows.server import MobileServer
from motedeck.mobile_controller.windows.voice import PhoneDictation, VoiceError


class FakeSession:
    def __init__(self, root, profile, allowed):
        self.allowed = allowed
        self.audio = []
        self.cleaned = 0

    def prepare(self):
        self.check()

    def check(self):
        if not self.allowed():
            raise VoiceError("voice_cancelled")

    def deliver(self, audio):
        self.check()
        self.audio.append(bytes(audio))

    def close(self):
        self.cleaned += 1


class WorkerTest(unittest.TestCase):
    def start(self, factory=FakeSession, *, streaming=False):
        self.sessions = []
        def create(*args):
            session = factory(*args)
            self.sessions.append(session)
            return session
        backend = PhoneDictation(None, session_factory=create)
        job = backend.begin("phone", "current", lambda: True, streaming=streaming)
        self.addCleanup(job.end, cancel=True)
        self.assertEqual(job.events.get(timeout=2), ("voice_ready", None))
        return backend, job

    def test_explicit_release_delivers_once_and_erases_pcm(self):
        backend, job = self.start()
        with self.assertRaisesRegex(VoiceError, "voice_busy"):
            backend.begin("other", "current", lambda: True)
        job.write(b"\x11\x00")
        self.assertEqual(self.sessions[0].audio, [])
        job.end(cancel=False)
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].audio, [b"\x11\x00"])
        self.assertEqual(job.buffer, b"")
        self.assertEqual(job.events.get_nowait(), ("voice_done", None))

    def test_cancel_and_duplicate_release_never_deliver(self):
        _, job = self.start()
        job.write(b"\x11\x00")
        job.end(cancel=True)
        job.end(cancel=False)
        self.assertTrue(job.closed.wait(2))
        self.assertEqual((self.sessions[0].audio, job.buffer), ([], b""))

    def test_stream_delivers_while_held_and_drains_tail_in_order(self):
        played = threading.Event()

        class Streaming(FakeSession):
            def start_stream(self):
                self.audio.append("ready")

            def write_frame(self, pcm):
                self.audio.append(pcm)
                played.set()

            def drain(self):
                self.audio.append("drained")

        _, job = self.start(Streaming, streaming=True)
        job.write(b"\x01\x00")
        self.assertTrue(played.wait(2))
        self.assertEqual(self.sessions[0].audio, ["ready", b"\x01\x00"])
        job.write(b"\x02\x00")
        job.end(cancel=False)
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].audio, ["ready", b"\x01\x00", b"\x02\x00", "drained"])
        self.assertEqual(job.events.get_nowait(), ("voice_done", None))

    def test_stream_saturation_fails_and_never_drains_discarded_frames(self):
        writing, unblock = threading.Event(), threading.Event()
        self.addCleanup(unblock.set)

        class Blocked(FakeSession):
            def start_stream(self):
                pass

            def write_frame(self, pcm):
                writing.set()
                unblock.wait(2)
                self.audio.append(pcm)

            def drain(self):
                raise AssertionError("cancelled audio must not drain")

        _, job = self.start(Blocked, streaming=True)
        job.write(b"\x01\x00")
        self.assertTrue(writing.wait(2))
        for _ in range(24):
            job.write(b"\x02\x00" * 320)
        job.write(b"\x02\x00" * 319)
        with self.assertRaisesRegex(VoiceError, "voice_playback_backlog"):
            job.write(b"\x03\x00")
        unblock.set()
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].audio, [b"\x01\x00"])
        self.assertEqual(job.events.get_nowait(), ("voice_error", "voice_playback_backlog"))

    def test_stream_cancel_signals_abort_before_waiting_for_blocked_writer(self):
        entered, unblock, abort_requested = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(unblock.set)

        class Blocked(FakeSession):
            def start_stream(self):
                pass

            def write_frame(self, pcm):
                entered.set()
                unblock.wait(2)
                self.audio.append(pcm)

            def request_abort(self):
                abort_requested.set()

            def drain(self):
                raise AssertionError("cancelled session must not drain")

        backend, job = self.start(Blocked, streaming=True)
        job.write(b"\x01\x00")
        self.assertTrue(entered.wait(2))
        job.write(b"\x02\x00")
        self.assertIs(backend.cancel_active(), job)
        self.assertTrue(abort_requested.is_set())
        self.assertFalse(job.closed.is_set())
        with self.assertRaisesRegex(VoiceError, "voice_busy|voice_cleanup_unconfirmed"):
            backend.begin("new", "current", lambda: True, streaming=True)
        unblock.set()
        self.assertTrue(backend.cleanup())
        self.assertEqual(self.sessions[0].audio, [b"\x01\x00"])

    def test_cleanup_failure_keeps_ownership_until_retry(self):
        class FailOnce(FakeSession):
            def close(self):
                super().close()
                if self.cleaned == 1:
                    raise OSError("fixture")
        backend, job = self.start(FailOnce)
        job.end(cancel=True)
        self.assertEqual(job.events.get(timeout=2), ("voice_error", "voice_cleanup_unconfirmed"))
        with self.assertRaisesRegex(VoiceError, "voice_cleanup_unconfirmed"):
            backend.begin("new", "current", lambda: True)
        self.assertTrue(backend.cleanup())
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].cleaned, 2)


class ProtocolTest(unittest.TestCase):
    def test_cancel_during_blocking_preparation_keeps_connection_and_lease_alive(self):
        entered, resume = threading.Event(), threading.Event()
        class Slow(FakeSession):
            def prepare(self):
                entered.set()
                resume.wait(3)
                self.check()
        voice = PhoneDictation(None, session_factory=Slow)
        registry = SimpleNamespace(observe=lambda _: None, lease=lambda _: 7,
                                   profile=lambda _: {"revision": 1, "bindings": {}})
        service = MobileServer(None, None, registry, voice)
        client, peer = socket.socketpair()
        self.addCleanup(client.close)
        self.addCleanup(peer.close)
        client.settimeout(2)
        peer.settimeout(.03)
        def run():
            try:
                service.handle(peer, "AABBCCDDEEFF")
            except (EOFError, OSError):
                pass
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        decoder = Decoder()
        client.sendall(encode({"v": 1, "type": "hello"}))
        session = decoder.receive(client)["session"]
        def send(kind, seq, **fields):
            client.sendall(encode(dict(v=1, type=kind, seq=seq, session=session, **fields)))
        try:
            send("voice_start", 1, request="abc")
            self.assertTrue(entered.wait(2))
            send("ping", 2)
            self.assertEqual(decoder.receive(client)["type"], "pong")
            send("voice_cancel", 3, request="abc")
            send("ping", 4)
            self.assertEqual(decoder.receive(client)["type"], "pong")
            resume.set()
            self.assertEqual(decoder.receive(client)["type"], "voice_done")
            send("ping", 5)
            self.assertEqual(decoder.receive(client)["type"], "pong")
        finally:
            resume.set()
            client.shutdown(socket.SHUT_RDWR)
            worker.join(2)


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.lease = self.mock(ime, "VoiceLease").return_value
        self.target = self.mock(ime, "focused_target", return_value=(1, 2, 3))
        self.mock(ime, "selected_profile", return_value=({"ime_capture_switch": True}, ("ralt",), 2))
        self.mock(ime, "phone_endpoint", return_value=audio_output.AudioEndpoint("CABLE Input", "Windows WASAPI"))
        self.capture = self.mock(ime, "current_capture", side_effect=["idle", "idle", "cable", "cable", "cable"])
        self.row = routing.ProcessCapture(123, "wetype_server.exe", "old", "old", "old")
        self.snapshot = routing.CaptureSnapshot(processes=[self.row], cable_endpoint="line")
        self.mock(routing, "snapshot_ime_capture", return_value=self.snapshot)
        self.mock(routing, "list_ime_processes", return_value=[(123, "wetype_server.exe")])
        self.switch = self.mock(routing, "set_ime_capture_to_cable")
        self.switch.side_effect = lambda snap: snap.restore_roles.update({123: {"console"}})
        self.routed = self.mock(routing, "read_process_captures", return_value=[
            routing.ProcessCapture(123, "wetype_server.exe", "line", "line", "line")])
        self.routed.side_effect = lambda _: self.routed.return_value if self.snapshot.restore_roles else [self.row]
        self.restore = self.mock(routing, "restore_ime_capture", side_effect=lambda snap: snap.restore_roles.clear())
        from motedeck import audio_playback, win32_input
        self.sink = self.mock(audio_playback, "EndpointPlaybackSink").return_value
        self.down = self.mock(win32_input, "send_key_combo_down")
        self.up = self.mock(win32_input, "send_key_combo_up")
        def own(keys, target):
            hold = Mock()
            hold.press.side_effect = lambda: self.down(keys)
            hold.close.side_effect = lambda: self.up(keys) if hold.press.called else None
            return hold
        self.mock(ime_key, "TrackedHold", side_effect=own)
        self.session = ime.WeTypeSession(None, "current", lambda: True)

    def mock(self, owner, name, **kwargs):
        return self.stack.enter_context(patch.object(owner, name, **kwargs))

    def test_pcm_only_after_cable_capture_and_no_enter(self):
        self.session.prepare()
        self.down.assert_not_called()
        self.session.deliver(b"\x01\x00\xff\xff")
        self.session.close()
        self.assertEqual(list(self.sink.write.call_args.args[0]), [1, -1])
        self.sink.drain_cable.assert_called_once()
        self.sink.close.assert_called_once_with()
        self.down.assert_called_once_with(("ralt",))
        self.up.assert_called_once_with(("ralt",))
        self.restore.assert_called_once()
        self.lease.close.assert_called_once()

    def test_realtime_start_reserve_only_applies_to_phone(self):
        for profile, expected_delay in (("current", 125_000_000), ("rc003:2", 0)):
            with self.subTest(profile=profile):
                self.capture.side_effect = ["idle", "idle", "cable", "cable", "cable"]
                self.sink.reset_mock()
                session = ime.WeTypeSession(None, profile, lambda: True)
                session.prepare()
                try:
                    session.start_stream()
                    self.sink.use_streaming_callback.assert_called_once_with(
                        min_start_delay_ns=expected_delay)
                finally:
                    session.close()

    def test_internal_remote_profile_pins_slot_for_prepare_and_start(self):
        self.session.profile = "rc003:2"
        with patch.object(ime, "selected_profile", return_value=(
                {"ime_capture_switch": True}, ("ralt",), 2)) as selected:
            self.session.prepare()
            self.session.deliver(b"\x01\x00")
            self.assertEqual(selected.call_count, 2)
            for call in selected.call_args_list:
                self.assertEqual(call.kwargs, {"requested_slot": 2})
            self.session.close()

    def test_cancel_during_drain_aborts_before_releasing_hotkey_and_route(self):
        allowed = True
        self.session.admitted = lambda: allowed

        def cancel_at_drain(check):
            nonlocal allowed
            allowed = False
            check()

        self.sink.drain_cable.side_effect = cancel_at_drain
        self.session.prepare()
        with self.assertRaisesRegex(VoiceError, "voice_cancelled"):
            self.session.deliver(bytes(20))
        self.session.close()
        self.sink.close.assert_called_once_with(discard_pending=True)
        self.up.assert_called_once()
        self.restore.assert_called_once()

    def test_drain_failure_keeps_its_error_after_successful_cleanup(self):
        from motedeck.audio_playback import PlaybackDrainError
        self.sink.drain_cable.side_effect = PlaybackDrainError("render stalled")
        self.session.prepare()
        with self.assertRaisesRegex(VoiceError, "voice_drain_unconfirmed"):
            self.session.deliver(bytes(20))
        self.session.close()
        self.sink.close.assert_called_once_with(discard_pending=True)
        self.lease.close.assert_called_once()

    def test_incomplete_route_readback_never_starts_key_or_plays_audio(self):
        self.routed.return_value = [self.row]
        self.session.prepare()
        with self.assertRaisesRegex(VoiceError, "voice_route_unavailable"):
            self.session.deliver(bytes(20))
        self.session.close()
        self.down.assert_not_called()
        self.sink.write.assert_not_called()
        self.restore.assert_called_once()

    def test_inactive_wetype_logs_actionable_warning_and_fails_closed(self):
        self.switch.side_effect = routing.ImeCaptureSessionInactiveError("inactive")
        self.routed.return_value = [self.row]
        self.session.prepare()
        with self.assertLogs("motedeck.mobile_controller.windows.ime_session", level="WARNING") as captured:
            with self.assertRaisesRegex(VoiceError, "voice_route_unavailable"):
                self.session.deliver(bytes(20))
        self.session.close()
        self.assertTrue(
            any("wetype_ime_inactive" in line and "WeChat IME" in line for line in captured.output),
            captured.output,
        )
        self.down.assert_not_called()
        self.sink.write.assert_not_called()

    def test_existing_physical_voice_is_never_rerouted(self):
        self.capture.side_effect = ["other"]
        with self.assertRaisesRegex(VoiceError, "voice_busy"):
            self.session.prepare()
        self.session.close()
        self.switch.assert_not_called()
        self.down.assert_not_called()
        self.sink.write.assert_not_called()

    def test_foreground_change_drops_buffer_without_sending_keys(self):
        self.session.prepare()
        self.target.return_value = (1, 4, 3)
        with self.assertRaisesRegex(VoiceError, "voice_focus_changed"):
            self.session.deliver(bytes(20))
        self.session.close()
        self.down.assert_not_called()
        self.sink.write.assert_not_called()

    def test_active_physical_capture_after_hotkey_never_receives_pcm(self):
        self.capture.side_effect = ["idle", "idle", "other"]
        self.session.prepare()
        with self.assertRaisesRegex(VoiceError, "voice_route_unavailable"):
            self.session.deliver(bytes(20))
        self.session.close()
        self.sink.write.assert_not_called()
        self.up.assert_called_once()
        self.restore.assert_called_once()

    def test_unconfirmed_restore_retries_only_the_owned_role(self):
        self.session.prepare()
        self.session.deliver(bytes(20))
        self.routed.side_effect = [self.routed.return_value, [self.row]]
        with self.assertRaisesRegex(VoiceError, "voice_cleanup_unconfirmed"):
            self.session.close()
        self.lease.close.assert_not_called()
        self.session.close()
        self.assertEqual(self.restore.call_count, 2)
        self.sink.close.assert_called_once()
        self.up.assert_called_once()


class CaptureTest(unittest.TestCase):
    def test_remote_press_slot_overrides_stale_runtime_cycle_and_rejects_disabled_slot(self):
        from motedeck import config, single_instance, wetype_voice_hotkey_windows as wetype
        from motedeck import bridge_runtime_status as runtime
        data = config.default_config()
        data["voice_key_configs"] = [
            {"id": slot, "name": config.WETYPE_VOICE_KEY_NAME,
             "provider": config.VOICE_PROVIDER_WETYPE, "hotkey": "ralt",
             "source": config.VOICE_INPUT_SOURCE_REMOTE, "enabled": True}
            for slot in (1, 2)
        ]
        status = SimpleNamespace(updated_at=time.time(), voice_active_slot=1)
        with patch.object(config, "load_config", return_value=data), \
                patch.object(config, "load_key_bindings", return_value={}), \
                patch.object(single_instance, "bridge_instance_running", return_value=False), \
                patch.object(runtime, "read_status", return_value=status), \
                patch.object(wetype, "detect_wetype_hold_shortcut", return_value=SimpleNamespace(hotkey="ralt")):
            self.assertEqual(ime.selected_profile(None)[2], 1)
            self.assertEqual(ime.selected_profile(None, requested_slot=2)[2], 2)
            data["voice_key_configs"][1]["enabled"] = False
            with self.assertRaisesRegex(VoiceError, "voice_profile_unavailable"):
                ime.selected_profile(None, requested_slot=2)

    def test_gain_uses_the_selected_slot_and_leaves_a_zero_setting_unchanged(self):
        from motedeck import config
        data = config.default_config()
        quiet = b"\xe8\x03" * 50
        self.assertEqual(ime.recording_gain(data, 1, quiet), 1.)
        manual = config.set_voice_key_config_gain(data, 1, 2, False)
        self.assertAlmostEqual(ime.recording_gain(manual, 1, quiet), 10 ** .6)
        auto = config.set_voice_key_config_gain(data, 1, 0, True)
        self.assertEqual(ime.recording_gain(auto, 1, quiet), 6.)
        self.assertEqual(ime.recording_gain(auto, 1, bytes(100)), 1.)

    def test_active_only_census_rejects_other_owners_and_ambiguous_capture(self):
        from motedeck import voice_host_diagnostics_windows as diagnostics
        processes = {123: "wetype_server.exe", 456: "wetype_update.exe"}
        result = dict(complete=True, cable_endpoints_covered=1, sessions=[
            dict(pid=456, endpoint_kind="virtual_cable", state=1)])
        with patch.object(routing, "list_ime_processes", return_value=list(processes.items())), \
                patch.object(diagnostics, "capture_sessions", return_value=result) as census:
            self.assertEqual(ime.current_capture(processes, "line", routed={123}), "other")
            self.assertEqual(ime.current_capture(processes, "line", routed={456}), "cable")
            census.assert_called_with(processes, active_only=True, cable_id="line")
            result["complete"] = False
            with self.assertRaisesRegex(VoiceError, "voice_route_unavailable"):
                ime.current_capture(processes, "line", routed={456})


class KeyWorkerTest(unittest.TestCase):
    def exercise(self, last, *, down_error=None):
        from motedeck import ble_candidate_probe_process, raw_input_windows, win32_input, wetype_voice_hotkey_windows
        with contextlib.ExitStack() as stack:
            incoming, unused = os.pipe()
            output, outgoing = os.pipe()
            for fd in (incoming, unused, output, outgoing):
                stack.callback(os.close, fd)
            mock = lambda owner, name, **kw: stack.enter_context(patch.object(owner, name, **kw))
            stack.enter_context(patch.object(ime_key.sys, "platform", "win32"))
            mock(ble_candidate_probe_process, "_pipe_fd", side_effect=[incoming, outgoing])
            mock(wetype_voice_hotkey_windows, "detect_wetype_hold_shortcut", return_value=SimpleNamespace(hotkey="ralt"))
            mock(ime, "focused_target", return_value=(1, 2, 3))
            mock(ime_key, "_native_edit", return_value=True)
            mock(win32_input, "can_begin_tracked_hold", return_value=False)
            listener = mock(raw_input_windows, "RawInputButtonListener").return_value
            down = mock(win32_input, "send_key_combo_down", side_effect=down_error)
            up = mock(win32_input, "send_key_combo_up")
            read = mock(ime_key, "_read_command", side_effect=[
                json.dumps(["ralt", [1, 2, 3]]).encode() + b"\n", b"hold\n", last])
            self.assertEqual(ime_key.child_main([]), 0)
            listener.start.assert_called_once_with(None, start_timeout=2)
            listener.stop.assert_called_once()
            down.assert_called_once_with(("ralt",))
            if down_error is None:
                up.assert_called_once_with(("ralt",))
                self.assertEqual(read.call_args.args[-1], 75)
            else:
                up.assert_not_called()
            return os.read(output, 64)

    def test_physical_key_down_is_not_released_by_phone(self):
        self.assertIn(b"unavailable", self.exercise(b"", down_error=OSError("already held")))

    def test_parent_eof_releases_its_own_hold(self):
        self.assertEqual(self.exercise(b""), b"ready\nheld\n")

    def test_focus_loss_and_timeout_release_without_parent(self):
        self.assertIn(b"focus", self.exercise(VoiceError("voice_focus_changed")))
        self.assertIn(b"unavailable", self.exercise(VoiceError("voice_limit")))


class LogicalFocusTest(unittest.TestCase):
    def test_native_edit_uses_its_child_handle_and_needs_no_uia(self):
        from motedeck import voice_edit_diagnostics_worker as worker
        target = (70, 71, 72)
        with patch.object(ime_key, "_native_edit", return_value=True), \
                patch.object(worker, "AsyncEditableProbe") as probe, \
                patch.object(ime, "focused_target", side_effect=[target, (70, 73, 72)]):
            guard = ime_key._FocusGuard(target)
            self.assertTrue(guard.confirm())
            self.assertFalse(guard.matches())
            probe.assert_not_called()

    def test_focus_change_during_capture_reaches_parent_before_key_request(self):
        hold = ime_key.TrackedHold(("ralt",), (1, 2, 3))
        hold.process = Mock()
        hold.replies.put_nowait(b"focus\n")
        with self.assertRaisesRegex(VoiceError, "voice_focus_changed"):
            hold.press()
        hold.process.stdin.write.assert_not_called()

    def test_two_editors_under_one_native_window_are_distinct_without_text_access(self):
        class Element:
            __slots__ = ("runtime",)
            CurrentProcessId = 21
            CurrentHasKeyboardFocus = True
            CurrentControlType = 50004
            def GetRuntimeId(self):
                return self.runtime
        element = Element()
        element.runtime = (42, 1)
        tracker = ime_key._ElementIdentity.__new__(ime_key._ElementIdentity)
        tracker.client = SimpleNamespace(GetFocusedElement=lambda: element)
        tracker.reset()
        self.assertEqual(tracker.sample(20)["status"], "same")
        element.runtime = (42, 2)
        self.assertEqual(tracker.sample(20)["status"], "changed")
        element.runtime = (42, 1)
        self.assertEqual(tracker.sample(20)["status"], "changed")

    def test_stalled_uia_cannot_block_key_release_or_accept_stale_identity(self):
        gate = threading.Event()
        class Stalled:
            def reset(self): pass
            def close(self): pass
            def sample(self, pid):
                gate.wait(4)
                return {"status": "same"}
        target = (50, 51, 52)
        with patch.object(ime_key, "_ElementIdentity", Stalled), \
                patch.object(ime_key, "_native_edit", return_value=False), \
                patch.object(ime, "focused_target", return_value=target):
            guard = ime_key._FocusGuard(target)
            try:
                started = time.monotonic()
                self.assertFalse(guard.confirm())
                self.assertLess(time.monotonic() - started, 2.5)
                self.assertFalse(guard.matches())
            finally:
                gate.set()
                guard.close()

    def test_unavailable_or_stale_identity_stops_a_hold(self):
        from motedeck import voice_edit_diagnostics_worker as worker
        target = (70, 71, 72)
        sample = Mock()
        with patch.object(ime_key, "_native_edit", return_value=False), \
                patch.object(worker, "AsyncEditableProbe", return_value=sample), \
                patch.object(ime, "focused_target", return_value=target):
            guard = ime_key._FocusGuard(target)
            sample.sample.return_value = {"status": "query_failed"}
            self.assertFalse(guard.confirm())
            sample.sample.return_value = {"status": "same", "sample_age_ms": 251, "query_duration_ms": 2}
            self.assertFalse(guard.matches())
            sample.sample.return_value = {"status": "same", "sample_age_ms": 0, "query_duration_ms": 251}
            self.assertFalse(guard.matches())


class LeaseTest(unittest.TestCase):
    def test_physical_owner_rejects_conflict_and_releases_only_after_idle(self):
        release, busy = threading.Event(), threading.Event()
        busy.set()
        shortcut = SimpleNamespace(lock=threading.RLock())
        owner = SimpleNamespace(_voice_shortcut=shortcut, _voice_settings_idle_locked=lambda: not busy.is_set())
        fake = Mock()
        fake.close.side_effect = release.set
        guard = ime.PhysicalVoiceGuard(owner, lease=Mock(side_effect=[VoiceError("voice_busy"), fake]))
        with shortcut.lock:
            self.assertFalse(guard.claim())
            self.assertTrue(guard.claim())
        self.assertFalse(release.wait(.1))
        busy.clear()
        self.assertTrue(release.wait(1))
