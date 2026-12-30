"""Hermetic host integration. Only PCM source, OS hotkey/endpoint and receipts are fakes."""
import array
import asyncio
import json
import logging
import os
import threading
import time
import tempfile
import unittest
import wave
from contextlib import contextmanager, ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from motedeck.voice_recovery_files import MAX_PENDING, reserve
from motedeck.wetype_continuation.continuation import Continuation, save_draft
from motedeck.wetype_continuation.recovery import recover


def until(pred, timeout=5):
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "deadline"
        time.sleep(.005)


class Witness:
    def __init__(self):
        self.applied = False
        self.focus = True
        self.visible = False
        self.ended = False
        self.busy = False
        self.lost_reason = None

    def released(self): self.ended = True
    def close(self): pass
    def retain(self): return self
    def output_visible(self): return self.ended and self.focus and (self.applied or self.visible)
    def committed(self): return self.applied
    def writing(self): return self.busy and not self.applied
    def same_target(self): return self.focus
    def same_target_fast(self): return self.focus


def _close_bridge(host):
    continuation = host._wetype_auto
    with ExitStack() as cleanup:
        if continuation is not None:
            cleanup.callback(continuation.shutdown)
        cleanup.callback(_close_bridge_audio, host._voice_audio)
        with host._voice_shortcut.lock:
            if continuation is not None:
                continuation.invalidate()
            host._cancel_voice_hold_watchdog_locked()


def _close_bridge_audio(audio):
    if not audio.stop_writer():
        raise AssertionError("continuation fixture audio writer did not stop")
    audio.close_sink()


@contextmanager
def _observe_trace_close(trace_type):
    close = Mock(wraps=trace_type.close)

    def observed(trace):
        return close(trace)

    # A Python descriptor binds the instance for both source and Cython classes.
    with patch.object(trace_type, "close", observed):
        yield close


@contextmanager
def bridge(tmp_path, hold_key="ralt", detect_hold=None, preferences=None, *, seed=True, composition=False):
    from motedeck import (
        config, diagnostic_trace, element_navigation_runtime, logging_setup,
        voice_key_physicalizer_windows, win32_input,
    )
    from motedeck.app import RC003App

    # The source-only sandbox has a fixed root. Override the resolver before
    # construction and keep the override active until every owned worker stops.
    root = tmp_path / "config"
    root.mkdir(parents=True, exist_ok=True)
    logger = logging.Logger("continuation-fixture")
    logger.addHandler(logging.NullHandler())
    with ExitStack() as owned:
        owned.enter_context(patch.dict(
            os.environ, REMOTE_MIC_ISOLATED_TEST="1", RC003_DISABLE_LIVE_INPUT="1",
            CLICKPILOT_WETYPE_AUTO_CONTINUATION="0",
        ))
        owned.enter_context(patch.object(config, "config_root", return_value=root))
        owned.enter_context(patch.object(logging_setup, "get_logger", return_value=logger))
        for module in (win32_input, voice_key_physicalizer_windows, element_navigation_runtime):
            owned.enter_context(patch.object(module, "_diagnostic_trace", None))
        loop = asyncio.new_event_loop()
        owned.callback(loop.close)
        asyncio.set_event_loop(loop)
        owned.callback(asyncio.set_event_loop, None)

        make_trace = diagnostic_trace.DiagnosticTrace

        def own_trace(*args, **kwargs):
            trace = make_trace(*args, **kwargs)
            owned.callback(trace.close)
            return trace

        # Register the trace as soon as it exists, even if RC003App fails later
        # in __init__ before returning an application to the fixture.
        with patch.object(diagnostic_trace, "DiagnosticTrace", side_effect=own_trace):
            host = RC003App()
        owned.callback(_close_bridge, host)
        yield _start_bridge(host, tmp_path, hold_key, detect_hold, preferences,
                            seed=seed, composition=composition)


def _start_bridge(h, tmp_path, hold_key, detect_hold, preferences, *, seed, composition):
    from motedeck import config, hotkey, voice_network

    h._config = dict(h._config, voice_hotkey_source="manual", voice_cycle_short_press=False,
                     ime_capture_switch=False, playback_unmute_on_voice=False,
                     output_endpoint_name="CABLE Input (VB-Audio Virtual Cable)",
                     voice_key_configs=[config._default_voice_key_config(
                         name="QA", hotkey=hold_key, provider=config.VOICE_PROVIDER_WETYPE)])
    h._voice_shortcut.hotkey = hotkey.HotkeySpec.parse(hold_key)
    ctx = SimpleNamespace(written=array.array("h"), keys=[], key_times=[], stages=[], receipts=[], messages=[],
                          network=voice_network.VoiceNetwork.ONLINE, host=h)
    h._voice_network_monitor = SimpleNamespace(current=lambda:ctx.network, watch=lambda **kw:None)
    h._accept_ble_events = True
    h._ble_session = SimpleNamespace(send_mic_close_threadsafe=lambda:None)
    ctx.key_tokens = []
    def record_key(action, tokens, *args, **kwargs):
        ctx.key_times.append(time.monotonic())
        ctx.keys.append(action.value)
        ctx.key_tokens.append(tokens)
    h._voice_shortcut.send_action = record_key
    h._voice_audio.adopt(SimpleNamespace(write=ctx.written.extend, close=lambda:None, ready=True,
                                         endpoint_name=h._config["output_endpoint_name"]))
    ctx.notice_times = []
    ctx.hidden = []
    ctx.focus = (1, 2, 3)
    ctx.editor = (42, 1)
    ctx.composition_state = "inactive"
    ctx.composition_query = lambda: (ctx.editor, ctx.composition_state)
    def record_notice(message, *args, duration_ms=None):
        ctx.messages.append(message)
        ctx.notice_times.append(duration_ms)
    h._voice_mode_toast.show = record_notice
    h._voice_mode_toast.hide = lambda: ctx.hidden.append(time.monotonic())
    h._capture_voice_focus_before = lambda:None
    h._ime_voice_release_tail_seconds = .02
    h._ime_voice_preroll_sleep = lambda delay:time.sleep(min(delay,.004))
    def watch(previous=None, *, hold_key):
        result = Witness()
        result.hold_key = hold_key
        ctx.receipts.append(result)
        return result
    ctx.cycle = lambda authorized: False
    ctx.capture = lambda: "cable" if h._voice_shortcut.pending_tokens else "idle"
    p = h._wetype_auto = Continuation(
        h, watch=watch, mic=lambda: ctx.capture(),
        cycle=lambda authorized:ctx.cycle(authorized), close_probe=lambda:None, keys_free=lambda:True,
        path=tmp_path / "pending.wav", output_timeout=.22, rate=None if preferences else 1,
        preferences=preferences,
        detect_hold=detect_hold or (lambda:SimpleNamespace(hotkey=hold_key)), editing_keys_up=lambda: True,
        focus_target=lambda:ctx.focus,
        composition_query=(lambda _:ctx.composition_query()) if composition else None)
    p.report = ctx.stages.append
    def down():
        with h._voice_shortcut.lock:
            assert h._begin_voice_mic_gesture("hid_tap", physical_down=True)
            return h._handle_mic_button_pressed(send_device_open=False, voice_slot=1)
    def up():
        with h._voice_shortcut.lock:
            h._voice_mic_gesture_sources_down.clear()
            h._voice_shortcut_physical_sources_down.clear()
            h._voice_mic_gesture_hid_released = True
            h._voice_press_snapshot.release(h._voice_clock_now())
            h._release_voice_shortcut_edge_locked("synthetic physical up")
            h._finish_voice_mic_gesture()
    ctx.down, ctx.up = down, up
    ctx.pcm = lambda data:h._on_pcm_frame(data, _ble_generation=0)
    if seed:
        assert down()
        initial = p.pending
        ctx.pcm(array.array("h", [7])*320)
        up()
        assert initial.done.wait(2)
        assert ctx.keys == ["key_down","key_up"]
    del ctx.written[:]
    ctx.messages.clear()
    ctx.notice_times.clear()
    ctx.stages.clear()
    return ctx


def long_buffer_and_inflight_frames_arrive_in_order(bridge):
    c, expected = bridge, array.array("h")
    # Keep the earlier write in flight until the test has fed the backlog.
    c.receipts[0].busy = True
    assert c.down()
    draft = c.host._wetype_auto.pending
    for number in range(1, 151):
        frame = array.array("h", [number])*320
        expected.extend(frame)
        c.pcm(frame)
    assert list(c.written) == []
    assert c.keys == ["key_down","key_up"]
    c.receipts[0].applied = True
    until(lambda:not draft.capture_only)
    for number in range(151, 331):
        frame = array.array("h", [number])*320
        expected.extend(frame)
        c.pcm(frame)
    c.receipts[1].visible = True
    c.up()
    assert draft.done.wait(7)
    assert c.written == expected
    assert draft.finished is True and c.stages[-1] == "delivered"
    assert c.keys == ["key_down","key_up"]*2
    assert not list(c.host._wetype_auto.path.parent.glob("*.wav"))


def offline_second_press_preserves_received_samples(bridge):
    from motedeck import voice_network
    c = bridge
    c.network = voice_network.VoiceNetwork.OFFLINE
    assert c.down()
    draft = c.host._wetype_auto.pending
    frame = array.array("h", [13,21,34])*300
    c.pcm(frame)
    c.up()
    assert draft.done.wait(3)
    assert c.keys == ["key_down","key_up"]
    with wave.open(str(draft.reservation.path)) as wav:
        assert wav.readframes(wav.getnframes()) == frame.tobytes()


def recovery_requires_unique_bounded_slot(tmp_path):
    first = tmp_path / "pending.wav"
    claims = [reserve(first) for _ in range(MAX_PENDING)]
    assert all(claims) and reserve(first) is None
    for i,claim in enumerate(claims):
        save_draft(array.array("h",[i]).tobytes(),claim.path)
        claim.close()
    assert reserve(first) is None
    with unittest.TestCase().assertRaises(FileExistsError):
        save_draft(b"\0\0", first)
    claims[-1].path.unlink()
    fresh = reserve(first)
    assert fresh.path == claims[-1].path
    fresh.close()


def recovery_has_at_most_one_guarded_retry(gap):
    state = SimpleNamespace(now=gap, held=False, down=[], up=0, cycle=[])
    def down():
        state.held = True
        state.down.append(state.now)
        return True
    def up():
        state.held = False
        state.up += 1
        return True
    def cycle(allowed):
        assert allowed()
        state.cycle.append(state.now)
        return True
    result = recover(witnessed=lambda:state.now>=2, focused=lambda:True, valid=lambda:True,
                     mic=lambda:"cable" if state.held and len(state.down)==2 else "idle",
                     cycle=cycle, down=down, up=up, playback=lambda:True, report=lambda _:None,
                     released_at=0, keys_free=lambda:state.now>=2.17, clock=lambda:state.now,
                     sleep=lambda delta:setattr(state,"now",state.now+delta))
    assert result == "delivered"
    assert 2.17 <= state.down[0] <= 2.20
    assert len(state.down)==2 and 6.5 <= state.down[1] < 6.51
    assert state.up==1 and 5.94 <= state.cycle[0] < 5.96


class ContinuationFixtureIsolationTests(unittest.TestCase):
    def test_fixture_does_not_use_the_shared_config_or_bindings(self):
        from motedeck import config, dev_session, key_mapping

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / "simulated-shared-sandbox"
            shared.mkdir()
            hostile_config = config.config_path(shared)
            hostile_bindings = config.key_bindings_path(shared)
            config_bytes = b'{"remote_recording_limit_seconds": -123}\n'
            bindings_bytes = b'{"bindings": {"mic": {"kind": "escape", "keys": []}}}\n'
            hostile_config.write_bytes(config_bytes)
            hostile_bindings.write_bytes(bindings_bytes)
            with self.assertRaises(config.ConfigFormatError):
                config.load_config(hostile_config)
            saved_mic = config.load_key_bindings(hostile_bindings)["bindings"]["mic"]
            self.assertEqual(key_mapping.ButtonAction.from_dict(saved_mic).kind,
                             key_mapping.ActionKind.ESCAPE)

            with (
                patch.object(dev_session, "isolated_root", return_value=shared) as shared_root,
                patch.object(config, "load_config", wraps=config.load_config) as load_config,
                patch.object(config, "load_key_bindings", wraps=config.load_key_bindings) as load_bindings,
            ):
                for label in ("first", "second", "first"):
                    with self.subTest(label=label), tempfile.TemporaryDirectory(
                        prefix=label + "-", dir=root
                    ) as fixture:
                        path = Path(fixture)
                        with bridge(path, seed=False) as c:
                            self.assertEqual(config.config_root(), path / "config")
                            self.assertEqual(c.host._config_root, config.config_root())
                            load_config.assert_called_with(path / "config" / config.CONFIG_FILENAME)
                            load_bindings.assert_called_with(path / "config" / config.KEY_BINDINGS_FILENAME)
                            self.assertNotEqual(c.host._bindings["bindings"]["mic"], saved_mic)
                        self.assertTrue(c.host._event_loop.is_closed())
                shared_root.assert_not_called()
            self.assertEqual(hostile_config.read_bytes(), config_bytes)
            self.assertEqual(hostile_bindings.read_bytes(), bindings_bytes)

    def test_constructor_failure_releases_the_owned_loop_and_trace(self):
        from motedeck import config, diagnostic_trace, win32_input
        from motedeck.app import RC003App

        observed = {}

        def fail_after_trace(app):
            observed.update(loop=asyncio.get_event_loop(), trace=app._diagnostic_trace)
            raise RuntimeError("synthetic constructor failure")

        saved_root = config.config_root
        saved_trace = win32_input._diagnostic_trace
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(RC003App, "_record_device_diagnostic_context", fail_after_trace),
            _observe_trace_close(diagnostic_trace.DiagnosticTrace) as close_trace,
        ):
            with self.assertRaisesRegex(RuntimeError, "synthetic constructor failure"):
                with bridge(Path(directory), seed=False):
                    self.fail("fixture yielded a partially initialized bridge")
        self.assertTrue(observed["loop"].is_closed())
        close_trace.assert_called_once_with(observed["trace"])
        self.assertIs(config.config_root, saved_root)
        self.assertIs(win32_input._diagnostic_trace, saved_trace)

    def test_close_failure_still_closes_trace_and_event_loop_and_removes_patches(self):
        from motedeck import config, diagnostic_trace, win32_input

        saved_root = config.config_root
        saved_trace = win32_input._diagnostic_trace

        close_audio = _close_bridge_audio

        def close_audio_then_fail(audio):
            close_audio(audio)
            raise RuntimeError("synthetic close failure")

        with (
            tempfile.TemporaryDirectory() as directory,
            _observe_trace_close(diagnostic_trace.DiagnosticTrace) as close_trace,
            patch(f"{__name__}._close_bridge_audio", side_effect=close_audio_then_fail),
            self.assertRaisesRegex(RuntimeError, "synthetic close failure"),
            bridge(Path(directory), seed=False) as c,
        ):
            host = c.host
        self.assertTrue(host._event_loop.is_closed())
        close_trace.assert_called_once_with(host._diagnostic_trace)
        self.assertIs(config.config_root, saved_root)
        self.assertIs(win32_input._diagnostic_trace, saved_trace)


class ContinuationTests(unittest.TestCase):
    def _active_composition(self, c):
        p = c.host._wetype_auto
        previous = p.watch_composition
        self.assertIsNotNone(previous.released_at)
        self.assertEqual(p.mic(), "idle")
        self.assertFalse(c.host._diagnostic_trace.enabled)
        c.composition_state = "active"
        until(lambda: previous.decision() == "previous_composition_active")
        self.assertGreaterEqual(previous.latest.started, previous.released_at)
        self.assertTrue(c.down())
        draft = p.pending
        frame = array.array("h", [721, 615, -813, 190]) * 160
        c.pcm(frame)
        until(lambda: "wait_previous_composition_active" in c.stages)
        self.assertTrue(draft.capture_only)
        self.assertEqual(draft.pcm, frame.tobytes())
        self.assertEqual(c.keys, ["key_down", "key_up"])
        self.assertFalse(any(stage.startswith("cycle_begin") for stage in c.stages))
        return p, draft, frame

    def _assert_local(self, c, draft, frame, reason, *, misses=0):
        self.assertTrue(draft.done.wait(4))
        self.assertIn(reason, c.stages)
        self.assertEqual(c.keys, ["key_down", "key_up"] * (1 + misses))
        self.assertIsNone(c.host._voice_shortcut.pending_tokens)
        self.assertFalse(c.written)
        with wave.open(str(draft.reservation.path)) as wav:
            self.assertEqual(wav.readframes(wav.getnframes()), frame.tobytes())

    def test_retained_range_evidence_authorizes_only_a_normal_first_hold(self):
        from motedeck.wetype_continuation.composition_guard import CompositionSession
        session = CompositionSession(1, (1, 2, 3))
        session.native_down_at = 9.
        session.released_at = 10.
        session.events.enabled = True
        session.events.composition(10.2)
        session.events.text_changed("voice_editor_text_changed", notification_monotonic_ms=10220)
        with patch("motedeck.wetype_continuation.composition_guard.time.monotonic", return_value=10.9):
            session.publish((42, 1), "active", 10.85, 10.87)
            self.assertEqual(session.decision(allow_retained=True), "previous_composition_active")
            session.events.text_changed("voice_editor_text_changed", notification_monotonic_ms=10450)
            self.assertIsNone(session.decision(allow_retained=True))
            self.assertEqual(session.decision(), "previous_composition_active")
            self.assertEqual(session.decision(sampled_after=10.85, allow_retained=True),
                             "previous_composition_uncertain")
            session.events.composition(10.89)
            self.assertEqual(session.decision(allow_retained=True), "previous_composition_active")
            session.events.text_changed("voice_editor_event_status", status="rate_limited")
            session.publish((42, 1), "query_failed", 10.9, 10.9)
            self.assertEqual(session.decision(allow_retained=True), "previous_composition_uncertain")

    def test_resubscribing_does_not_reuse_old_editor_event_proof(self):
        from motedeck.wetype_continuation import composition_guard as guard
        session = guard.CompositionSession(1, (1, 2, 3))
        session.native_down_at, session.released_at = 8., 9.
        session.events.enabled = True
        session.events.composition(9.1)
        session.events.text_changed("voice_editor_text_changed", notification_monotonic_ms=9500)
        self.assertTrue(session.events.settled(8., 9., 10.))
        old_events = session.events
        probe = guard._CompositionProbe(lambda: session.target, None)
        probe.owns_com = True
        probe.event_client = object()

        def subscription(_, __, ___, events):
            def start():
                events.enabled = True
            return Mock(start=start)

        with patch.object(guard, "_EditorSubscription", side_effect=subscription), patch(
                "motedeck.voice_playback_session_windows.process_image_name", return_value="ChatGPT.exe"):
            probe._subscribe(session, object(), (42, 1))
        self.assertIsNot(session.events, old_events)
        old_events.text_changed("voice_editor_text_changed", notification_monotonic_ms=11000)
        self.assertFalse(session.events.settled(8., 9., 12.))

    def _retained_range_first_miss(self, c, prove):
        p, draft, frame = self._active_composition(c)
        switched = threading.Event()

        def cycle(authorized):
            self.assertTrue(authorized())
            switched.set()
            return "ready"

        c.cycle = cycle
        c.capture = lambda: "cable" if switched.is_set() and c.host._voice_shortcut.pending_tokens else "idle"
        previous = draft.previous_composition
        prove(previous)
        return p, draft, frame, switched

    def test_retained_range_first_hold_miss_short_switches_with_editor_evidence(self):
        def events(previous):
            previous.events.enabled = True
            previous.events.composition(time.monotonic())
            time.sleep(.13)
            previous.events.text_changed("voice_editor_text_changed",
                                         notification_monotonic_ms=time.monotonic_ns() // 1_000_000)

        def submit(previous):
            time.sleep(.02)
            previous.submitted(time.monotonic())

        for name, prove in (("events", events), ("submit", submit)):
            with self.subTest(evidence=name), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), composition=True, preferences={
                        "initial_hold_ms": 275, "mic_wait_ms": 250, "catchup_rate": 1}) as c:
                p, draft, frame, switched = self._retained_range_first_miss(c, prove)
                until(lambda: draft.opened)
                self.assertTrue(switched.is_set())
                self.assertIn("first_hold_missed", c.stages)
                self.assertIn("retry_down", c.stages)
                self.assertNotIn("retained_range_no_capture", c.stages)
                c.up()
                self.assertTrue(draft.done.wait(6))
                self.assertEqual(c.written, frame)
                self.assertEqual(c.keys, ["key_down", "key_up"] * 3)

    def test_retained_range_first_hold_miss_without_evidence_waits_for_release(self):
        from motedeck.wetype_continuation.continuation import COMPOSITION_GUARD_SECONDS

        def expire_only(previous):
            previous.released_at -= COMPOSITION_GUARD_SECONDS

        with tempfile.TemporaryDirectory() as directory, bridge(
                Path(directory), composition=True, preferences={
                    "initial_hold_ms": 275, "mic_wait_ms": 250, "catchup_rate": 1}) as c:
            p, draft, frame, switched = self._retained_range_first_miss(c, expire_only)
            until(lambda: len(c.keys) == 3)
            time.sleep(.45)
            self.assertEqual(c.keys, ["key_down", "key_up", "key_down"])
            self.assertFalse(draft.opened)
            c.up()
            self._assert_local(c, draft, frame, "retained_range_no_capture", misses=1)
            self.assertFalse(switched.is_set())
            self.assertNotIn("retry_down", c.stages)

    def test_live_composition_after_release_never_short_switches(self):
        with tempfile.TemporaryDirectory() as directory, bridge(
                Path(directory), composition=True, preferences={
                    "initial_hold_ms": 275, "mic_wait_ms": 250, "catchup_rate": 1}) as c:
            p, draft, frame = self._active_composition(c)
            c.cycle = lambda _: self.fail("a live composition must not short switch")
            previous = draft.previous_composition
            previous.events.enabled = True
            previous.submitted(time.monotonic())
            stop = threading.Event()

            def composing():
                while not stop.is_set():
                    previous.events.composition(time.monotonic())
                    time.sleep(.03)

            worker = threading.Thread(target=composing, daemon=True)
            worker.start()
            try:
                time.sleep(.8)
                self.assertEqual(c.keys, ["key_down", "key_up"])
                self.assertFalse(draft.opened)
                self.assertIsNone(previous.retained_evidence(previous.latest.started))
            finally:
                stop.set()
                worker.join()
            c.up()
            self.assertTrue(draft.done.wait(4))
            self.assertFalse(c.written)

    def test_previous_composition_waits_with_pcm_then_first_hold_delivers_once(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), composition=True) as c:
            p, draft, frame = self._active_composition(c)
            c.cycle = lambda _: self.fail("a natural wake must not short switch")
            c.pcm(frame)
            self.assertEqual(draft.pcm, frame.tobytes() * 2)
            c.composition_state = "inactive"
            until(lambda: draft.opened)
            self.assertIn("previous_composition_resumed", c.stages)
            self.assertIn("first_down", c.stages)
            self.assertNotIn("retry_down", c.stages)
            c.receipts[-1].visible = True
            c.up()
            tail = array.array("h", [991, -992]) * 160
            c.pcm(tail)
            self.assertTrue(draft.done.wait(4))
            self.assertEqual(c.written, frame + frame + tail)
            self.assertEqual(c.keys, ["key_down", "key_up"] * 2)
            self.assertEqual(c.stages[-1], "delivered")
            self.assertIsNone(c.host._voice_shortcut.pending_tokens)

    def test_previous_composition_expires_during_the_same_press(self):
        from motedeck.wetype_continuation.continuation import COMPOSITION_GUARD_SECONDS
        from motedeck.wetype_continuation.recovery import MIN_RELEASE_GAP

        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), composition=True) as c:
            p, draft, frame = self._active_composition(c)
            c.cycle = lambda _: self.fail("an expired composition must not switch input methods")
            # Expire only after the minimum key gap so that the wait reason
            # observed next is the composition, not release_gap.
            until(lambda: time.monotonic() - p.released_at > MIN_RELEASE_GAP + .05)
            draft.previous_composition.released_at -= COMPOSITION_GUARD_SECONDS
            until(lambda: draft.opened)
            self.assertEqual(c.composition_state, "active")
            self.assertIn("previous_composition_resumed", c.stages)
            self.assertNotIn("retry_down", c.stages)
            c.receipts[-1].visible = True
            c.up()
            self.assertTrue(draft.done.wait(4))
            self.assertEqual(c.written, frame)

    def test_first_utterance_with_retracted_preedit_keeps_original_audio(self):
        with tempfile.TemporaryDirectory() as directory, bridge(
                Path(directory), seed=False, composition=True) as c:
            c.composition_query = lambda: (c.editor, c.composition_state, 31)
            pcm = array.array("h", [89]) * 1600
            with patch("motedeck.wetype_continuation.editor_receipt.RECEIPT_WINDOW", .4):
                self.assertTrue(c.down())
                draft = c.host._wetype_auto.pending
                c.pcm(pcm)
                until(lambda: draft.composition.length == 31 and draft.opened)
                c.composition_state = "active"
                until(lambda: draft.composition.latest.unresolved)
                c.up()
                until(lambda: draft.finished is True)
                c.composition_state = "inactive"
                self.assertTrue(draft.done.wait(3))
            self.assertIn("text_unconfirmed_saved", c.stages)
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), pcm.tobytes())

    def test_previous_composition_cancellation_keeps_pcm(self):
        from motedeck.voice_network import VoiceNetwork
        for reason in ("release", "focus", "network", "timeout", "error", "stalled"):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), composition=True, preferences={"retry_budget_seconds": 3, "catchup_rate": 1}) as c:
                p, draft, frame = self._active_composition(c)
                unstall = threading.Event()
                try:
                    if reason == "focus":
                        c.editor = (42, 2)  # Same foreground HWND and native focus.
                        expected = "previous_composition_focus_changed"
                    elif reason == "network":
                        c.network = VoiceNetwork.OFFLINE
                        expected = "wake_invalid_before_hold"
                    elif reason in ("timeout", "error", "stalled"):
                        if reason == "error":
                            def unavailable():
                                raise OSError("private test content")
                            c.composition_query = unavailable
                        elif reason == "stalled":
                            def blocked():
                                unstall.wait(8)
                                return c.editor, "inactive"
                            c.composition_query = blocked
                        expected = ("previous_composition_active_timeout" if reason == "timeout"
                                    else "previous_composition_uncertain_timeout")
                    else:
                        expected = "wake_released_before_hold"
                    if reason != "release":
                        until(lambda: c.messages and "松开后尝试保存原录音" in c.messages[-1])
                        self.assertEqual(c.keys, ["key_down", "key_up"])
                    c.up()
                    self._assert_local(c, draft, frame, expected)
                    if reason == "release":
                        self.assertFalse(any("松开后尝试保存" in m for m in c.messages))
                    self.assertFalse(any(stage.startswith("cycle_begin") for stage in c.stages))
                finally:
                    unstall.set()

    def test_editor_change_after_receipt_expiry_does_not_block_the_next_gesture(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), composition=True) as c:
            p = c.host._wetype_auto
            previous = p.watch_composition
            c.composition_state = "active"
            until(lambda: previous.decision() == "previous_composition_active")
            with c.host._voice_shortcut.lock:
                p.released_at -= p.commit_window
                p._schedule_expiry()
            until(lambda: p.composition_monitor.session is None)

            c.editor = (42, 2)  # Native focus is unchanged, but the editor has changed.
            c.composition_state = "inactive"
            frame = array.array("h", [721]) * 320
            self.assertTrue(c.down())
            next_draft = p.pending
            self.assertIsNone(next_draft.previous_composition)
            c.pcm(frame)
            until(lambda: next_draft.opened)
            c.receipts[-1].visible = True
            c.up()
            self.assertTrue(next_draft.done.wait(4))
            self.assertEqual(c.written, frame)
            self.assertEqual(c.keys, ["key_down", "key_up"] * 2)
            self.assertEqual(c.stages[-1], "delivered")
            until(lambda: p.watch_composition.identity == (42, 2))

    def test_composition_retry_rechecks_same_editor_and_physical_release(self):
        cases = ("recovers", "release_before_switch", "focus_before_switch",
                 "release_after_restore", "focus_after_restore")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), composition=True, preferences={
                        "initial_hold_ms": 275, "mic_wait_ms": 250, "catchup_rate": 1}) as c:
                p, draft, frame = self._active_composition(c)
                cycles = []
                cancelled = threading.Event()

                def change():
                    if case.startswith("release"):
                        c.up()
                    else:
                        c.editor = (42, 2)
                    cancelled.set()

                def mic():
                    if case.endswith("before_switch") and not cancelled.is_set() and "first_hold_missed" in c.stages:
                        change()
                    return "cable" if cycles and c.host._voice_shortcut.pending_tokens else "idle"

                def cycle(allowed):
                    self.assertTrue(allowed())
                    cycles.append(True)
                    if case.endswith("after_restore"):
                        change()
                    return True

                c.capture = mic
                c.cycle = cycle
                c.composition_state = "inactive"
                if case == "recovers":
                    until(lambda: draft.opened)
                    c.receipts[-1].visible = True
                    c.up()
                    self.assertTrue(draft.done.wait(4))
                    self.assertEqual(c.written, frame)
                    self.assertEqual(c.keys, ["key_down", "key_up"] * 3)
                    self.assertIn("retry_down", c.stages)
                    self.assertEqual(c.stages[-1], "delivered")
                    self.assertEqual(cycles, [True])
                else:
                    self.assertTrue(cancelled.wait(4))
                    if case.startswith("focus"):
                        until(lambda: draft.target_lost)
                        c.up()
                    expected = ("wake_released_before_hold" if case.startswith("release")
                                else "previous_composition_focus_changed")
                    self._assert_local(c, draft, frame, expected, misses=1)
                    self.assertEqual(len(cycles), int(case.endswith("after_restore")))
                    self.assertNotIn("retry_down", c.stages)

    def test_retry_rejects_changed_editor_even_without_active_composition(self):
        for boundary in ("before_switch", "after_restore"):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), composition=True, preferences={
                        "initial_hold_ms": 275, "mic_wait_ms": 250, "catchup_rate": 1}) as c:
                p = c.host._wetype_auto
                until(lambda: p.watch_composition.latest.state == "inactive")
                self.assertFalse(p.watch_composition.latest.seen_active)
                cycles = []

                def mic():
                    if boundary == "before_switch" and "first_hold_missed" in c.stages:
                        c.editor = (42, 2)
                    return "idle"

                def cycle(allowed):
                    self.assertTrue(allowed())
                    cycles.append(True)
                    c.editor = (42, 2)
                    return True

                c.capture = mic
                c.cycle = cycle
                self.assertTrue(c.down())
                draft = p.pending
                frame = array.array("h", [751]) * 480
                c.pcm(frame)
                until(lambda: draft.target_lost)
                c.up()
                self._assert_local(c, draft, frame, "previous_composition_focus_changed", misses=1)
                self.assertEqual(len(cycles), int(boundary == "after_restore"))
                self.assertNotIn("retry_down", c.stages)

    def test_an_editor_after_a_settled_editor_has_its_own_composition_identity(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), composition=True) as c:
            p = c.host._wetype_auto
            until(lambda: p.watch_composition.latest.state == "inactive")
            self.assertEqual(p.watch_composition.identity, (42, 1))
            c.editor = (42, 2)  # Another editor with the same native focus tuple.
            until(lambda: p.watch_composition.latest.state == "editor_changed")
            self.assertTrue(c.down())
            second = p.pending
            self.assertIsNone(second.previous_composition)
            frame = array.array("h", [741]) * 480
            c.pcm(frame)
            until(lambda: second.opened)
            c.receipts[-1].visible = True
            c.up()
            self.assertTrue(second.done.wait(4))
            until(lambda: p.watch_composition.identity == (42, 2))
            c.composition_state = "active"
            until(lambda: p.watch_composition.decision() == "previous_composition_active")
            self.assertTrue(c.down())
            third = p.pending
            c.pcm(frame)
            until(lambda: "wait_previous_composition_active" in c.stages)
            self.assertEqual(c.keys, ["key_down", "key_up"] * 2)
            self.assertEqual(third.pcm, frame.tobytes())
            c.up()
            self.assertTrue(third.done.wait(4))
            self.assertEqual(c.keys, ["key_down", "key_up"] * 2)
            self.assertTrue(third.reservation.path.is_file())

    def test_stale_composition_does_not_block_a_new_press(self):
        for boundary in ("expiry_timer", "expired_before_timer", "focus_return", "retained_after_nine_seconds"):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), composition=True, preferences={"retry_budget_seconds": 12}) as c:
                p = c.host._wetype_auto
                previous = p.watch_composition
                c.composition_state = "active"
                until(lambda: previous.decision() == "previous_composition_active")
                if boundary == "focus_return":
                    original_focus = c.focus
                    c.focus = (4, 5, 6)
                    until(lambda: previous.latest.state == "native_focus_changed")
                    c.focus = original_focus
                    until(lambda: previous.decision() == "previous_composition_active")
                else:
                    with c.host._voice_shortcut.lock:
                        p.expiry.cancel()
                        p.released_at -= 9 if boundary == "retained_after_nine_seconds" else p.commit_window
                        if boundary == "expiry_timer":
                            p._schedule_expiry()
                    if boundary == "expiry_timer":
                        until(lambda: p.composition_monitor.session is None)
                        self.assertIsNone(p.watch_composition)
                self.assertTrue(c.down())
                draft = p.pending
                self.assertIsNone(draft.previous_composition)
                frame = array.array("h", [721]) * 320
                c.pcm(frame)
                until(lambda: draft.opened)
                c.receipts[-1].visible = True
                c.up()
                self.assertTrue(draft.done.wait(4))
                self.assertEqual(c.written, frame)
                self.assertEqual(c.keys, ["key_down", "key_up"] * 2)

    def test_cancelled_arm_restores_previous_composition_monitor_or_stops_it(self):
        for seed in (False, True):
            with self.subTest(seed=seed), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), composition=True, seed=seed) as c:
                p = c.host._wetype_auto
                previous = p.watch_composition
                c.focus = (4, 5, 6)
                with c.host._voice_shortcut.lock:
                    self.assertTrue(p.arm(1))
                    self.assertIs(p.composition_monitor.session, p.armed.composition)
                    p.cancel_arm()
                    self.assertIs(p.composition_monitor.session, previous)
                    self.assertIsNone(p.armed)

    def test_settled_and_unsupported_composition_do_not_gate_normal_wake(self):
        for state in ("inactive", "unsupported"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), composition=True) as c:
                p = c.host._wetype_auto
                previous = p.watch_composition
                if state == "inactive":
                    c.composition_state = "active"
                    until(lambda: previous.decision() == "previous_composition_active")
                c.composition_state = state
                until(lambda: previous.latest.state == state)
                self.assertIsNone(previous.decision())
                self.assertTrue(c.down())
                draft = p.pending
                frame = array.array("h", [710]) * 320
                c.pcm(frame)
                until(lambda: draft.opened)
                c.receipts[-1].visible = True
                c.up()
                self.assertTrue(draft.done.wait(4))
                self.assertEqual(c.written, frame)
                self.assertFalse(any("composition" in stage for stage in c.stages))
                self.assertEqual(c.keys, ["key_down", "key_up"] * 2)

    def test_wake_log_orders_both_preflight_checks_before_the_hold(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), seed=False) as c:
            p = c.host._wetype_auto
            with self.assertLogs(c.host._logger, level="INFO") as logs:
                self.assertTrue(c.down())
                draft = p.pending
                c.pcm(array.array("h", [750]) * 320)
                until(lambda: draft.opened)
                c.up()
                self.assertTrue(draft.done.wait(2))

            expected = [
                "stage=wake_worker_started schedule_ms=",
                "stage=wake_pre_hold_probe phase=guarded_gap switch=0 capture=idle",
                "stage=wake_pre_hold_probe phase=final_idle_check switch=0 capture=idle",
                "stage=wake_hold_preparing",
                "stage=wake_hold_dispatched landed=True",
                "stage=first_down",
            ]
            lines = [line for line in logs.output if f"wetype_segment segment={draft.sequence} " in line]
            indexes = [next(i for i, line in enumerate(lines) if part in line) for part in expected]
            self.assertEqual(indexes, sorted(indexes))
            self.assertIn("voice_lock_ms=", lines[indexes[-2]])
            self.assertIn("witness_and_recheck_ms=", lines[indexes[-2]])

    def test_first_frame_boundary_and_late_open_drains_once(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), seed=False) as c:
            p = c.host._wetype_auto
            cable = threading.Event()
            p.mic = lambda: "cable" if cable.is_set() and c.host._voice_shortcut.pending_tokens else "idle"
            self.assertTrue(c.down())
            draft = p.pending
            first = array.array("h", [101, -102]) * 320
            c.pcm(first)
            p._note_idle(draft, draft.first_pcm_at + .399)
            self.assertEqual(c.messages, [])
            p._note_idle(draft, draft.first_pcm_at + .400)
            self.assertEqual(c.messages, ["语音正在缓存，可以继续说"])
            until(lambda: c.keys == ["key_down"])
            self.assertEqual(c.written, array.array("h"))
            cable.set()
            until(lambda: draft.opened)
            tail = array.array("h", [701, -702]) * 320
            c.pcm(tail)
            c.up()
            self.assertTrue(draft.done.wait(2))
            self.assertEqual(c.keys, ["key_down", "key_up"])
            self.assertEqual(c.written, first + tail)
            self.assertEqual(len(c.hidden), 1)
            self.assertFalse(draft.reservation.path.exists())

    def test_ordinary_fast_open_after_previous_window_needs_no_popup(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            p.witness = None  # Codex desktop has no editor receipt.
            p.released_at -= 1.31
            self.assertTrue(c.down())
            draft = p.pending
            self.assertFalse(draft.continuing)
            source = array.array("h", [9, -35]) * 640
            c.pcm(source)
            until(lambda: draft.opened)
            c.up()
            self.assertTrue(draft.done.wait(2))
            self.assertEqual(c.written, source)
            self.assertEqual(c.messages, [])
            self.assertFalse(draft.reservation.path.exists())

    def test_english_reopen_retries_the_same_hold_and_sends_buffered_audio(self):
        options = dict(initial_hold_ms=300, mic_wait_ms=250)
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), preferences=options, seed=False) as c:
            p = c.host._wetype_auto
            p.watch = lambda **kwargs: None
            reopened = threading.Event()

            def cycle(authorized):
                self.assertTrue(authorized())
                self.assertEqual(c.keys, ["key_down", "key_up"])
                reopened.set()
                return "ready_english_reopened"

            p.cycle = cycle
            p.mic = lambda: "cable" if reopened.is_set() and c.host._voice_shortcut.pending_tokens else "idle"
            source = array.array("h", [620, -503]) * 320
            self.assertTrue(c.down())
            draft = p.pending
            c.pcm(source)
            until(lambda: draft.opened)
            c.up()
            self.assertTrue(draft.done.wait(2))
            self.assertIn("cycle_native_1_ready_english_reopened", c.stages)
            self.assertEqual(c.keys, ["key_down", "key_up"] * 2)
            self.assertEqual(c.written, source)

    def test_missed_hold_does_not_replace_last_open_recording(self):
        options = dict(initial_hold_ms=300, mic_wait_ms=250, max_switches=0)
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), preferences=options) as c:
            p = c.host._wetype_auto
            p.witness = None  # The previous recording went to an editor without a receipt.
            p.watch = lambda **kwargs: None
            p.mic = lambda: "idle"
            p.released_at -= 2
            last_release = p.released_at
            last_recording = p.watch_sequence
            p.cycle = lambda _: self.fail("short switches are disabled")
            source = array.array("h", [41, -17]) * 160

            for _ in range(2):
                self.assertTrue(c.down())
                missed = p.pending
                self.assertFalse(missed.continuing)
                c.pcm(source)
                until(lambda: "first_hold_missed" in c.stages)
                c.up()
                self.assertTrue(missed.done.wait(2))
                self.assertEqual(c.stages[-1], "retry_missed")
                self.assertEqual(p.watch_sequence, last_recording)
                self.assertEqual(p.released_at, last_release)
                with wave.open(str(missed.reservation.path)) as wav:
                    self.assertEqual(wav.readframes(320), source.tobytes())
                c.stages.clear()

    def test_long_drained_without_receipt_then_second_switch_sends_one_complete_segment(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), seed=False) as c:
            p = c.host._wetype_auto
            p.watch = lambda **kwargs: None
            long_pcm = array.array("h", [11, -23]) * (207 * 800)
            self.assertTrue(c.down())
            previous = p.pending
            c.pcm(long_pcm)
            until(lambda: previous.opened)
            c.up()
            self.assertTrue(previous.done.wait(25))
            self.assertTrue(previous.finished)
            self.assertEqual(c.written, long_pcm)
            last_release = p.released_at
            switches = []

            def cycle(authorized):
                self.assertTrue(authorized())
                switches.append(time.monotonic())
                return "ready"

            p.cycle = cycle
            p.mic = lambda: "cable" if len(switches) == 2 and c.host._voice_shortcut.pending_tokens else "idle"
            first = array.array("h", [620, -503]) * 320
            middle = array.array("h", [1120, -1703]) * 320
            tail = array.array("h", [2120, -2703]) * 320
            with self.assertLogs(c.host._logger, level="INFO") as logs:
                self.assertTrue(c.down())
                current = p.pending
                self.assertTrue(current.continuing)
                c.pcm(first)
                until(lambda: c.keys == ["key_down", "key_up"] * 2 + ["key_down"])
                self.assertLess(c.key_times[2] - last_release, 1)
                c.pcm(middle)
                self.assertEqual(len(c.written), len(long_pcm))
                until(lambda: current.opened)
                c.pcm(tail)
                c.up()
                self.assertTrue(current.done.wait(3))
            self.assertEqual(c.keys, ["key_down", "key_up"] * 4)
            self.assertGreaterEqual(switches[0] - c.key_times[3], .15)
            self.assertGreaterEqual(switches[1] - c.key_times[5], .15)
            self.assertLess(switches[1] - c.key_times[5], .35)
            self.assertEqual(c.written, long_pcm + first + middle + tail)
            self.assertEqual(c.stages[-1], "text_receipt_unavailable_saved")
            self.assertTrue(any("第 1 次短切" in m for m in c.messages))
            self.assertTrue(any("第 2 次短切" in m for m in c.messages))
            self.assertTrue(any("从句首送音" in m for m in c.messages))
            self.assertFalse(any("音频已送完" in message for message in c.messages))
            self.assertIn("previous_release_and_idle_verified", c.stages)
            self.assertNotIn("previous_commit_verified", c.stages)
            self.assertTrue(any("stage=tail_write" in line for line in logs.output))
            self.assertEqual(sum("phase=windows_switch" in line for line in logs.output), 2)
            with wave.open(str(current.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), (first + middle + tail).tobytes())

    def test_prior_write_defers_switch_then_same_press_recovers(self):
        options = dict(initial_hold_ms=300, mic_wait_ms=250)
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), preferences=options) as c:
            p = c.host._wetype_auto
            previous = c.receipts[0]
            switches = []
            def cycle(authorized):
                self.assertTrue(authorized())
                switches.append(time.monotonic())
                return "ready"

            p.cycle = cycle

            def mic():
                if switches and c.host._voice_shortcut.pending_tokens:
                    return "cable"
                if c.host._voice_shortcut.pending_tokens:
                    previous.busy = True
                return "idle"

            p.mic = mic
            self.assertTrue(c.down())
            current = p.pending
            source = array.array("h", [901, -640]) * 320
            c.pcm(source)
            until(lambda: "wait_previous_write" in c.stages)
            self.assertFalse(switches)
            self.assertFalse(c.written)
            self.assertIn("上一段正在写入文字", c.messages[-1])
            previous.busy = False
            until(lambda: current.opened)
            c.receipts[-1].applied = True
            c.up()
            self.assertTrue(current.done.wait(2))
            self.assertEqual(len(switches), 1)
            self.assertEqual(c.keys, ["key_down", "key_up"] * 3)
            self.assertEqual(c.written, source)

    def test_full_recovery_store_allows_short_switch_and_next_press(self):
        options = dict(initial_hold_ms=300, mic_wait_ms=250)
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), preferences=options, seed=False) as c:
            p = c.host._wetype_auto
            originals = {}
            for i in range(MAX_PENDING):
                path = p.path if i == 0 else p.path.with_stem(f"pending-{i + 1}")
                save_draft(array.array("h", [i + 1] * 320).tobytes(), path)
                originals[path] = path.read_bytes()
            switches = []

            def cycle(authorized):
                self.assertTrue(authorized())
                switches.append(True)
                return "ready"

            p.cycle = cycle
            p.mic = lambda: "cable" if switches and c.host._voice_shortcut.pending_tokens else "idle"
            source = array.array("h", [83, 91]) * 160
            self.assertTrue(c.down())
            recovered = p.pending
            c.pcm(source)
            until(lambda: recovered.opened)
            c.up()
            self.assertTrue(recovered.done.wait(2))
            self.assertEqual(switches, [True])
            self.assertEqual(c.written, source)
            self.assertIn("recovery_unavailable", c.stages)
            self.assertFalse(any("录音位置已满或不可写" in m for m in c.messages))
            hidden_before = len(c.hidden)

            c.receipts[-1].applied = True
            self.assertTrue(c.down())
            next_draft = p.pending
            c.pcm(source)
            until(lambda: next_draft.opened)
            self.assertEqual(len(c.hidden), hidden_before)
            c.receipts[-1].visible = True
            c.up()
            self.assertTrue(next_draft.done.wait(2))
            self.assertEqual(c.stages[-1], "delivered")
            self.assertEqual(c.written, source * 2)
            self.assertEqual(switches, [True])
            self.assertEqual({path: path.read_bytes() for path in p.path.parent.glob("*.wav")}, originals)

    def test_unwritable_recovery_store_only_reports_when_preservation_fails(self):
        options = dict(initial_hold_ms=300, mic_wait_ms=250, max_switches=0)
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), preferences=options, seed=False) as c:
            p = c.host._wetype_auto
            p.mic = lambda: "idle"
            source = array.array("h", [83, 91]) * 160
            with patch("motedeck.wetype_continuation.continuation.reserve", side_effect=PermissionError):
                self.assertTrue(c.down())
                draft = p.pending
                self.assertEqual(c.messages, [])
                c.pcm(source)
                until(lambda: "first_hold_missed" in c.stages)
                c.up()
                self.assertTrue(draft.done.wait(2))
                self.assertIn("录音位置已满或不可写", c.messages[-1])
                p.mic = lambda: "cable" if c.host._voice_shortcut.pending_tokens else "idle"
                self.assertTrue(c.down())
                newer = p.pending
                self.assertIsNone(newer.reservation)
                c.pcm(source)
                until(lambda: newer.opened)
                c.up()
                self.assertTrue(newer.done.wait(2))
                self.assertTrue(newer.finished)
            self.assertEqual(c.keys, ["key_down", "key_up"] * 2)
            self.assertEqual(c.written, source)

    def test_probe_unknown_without_idle_notice_saves_original(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), seed=False) as c:
            p = c.host._wetype_auto
            p.mic = lambda: "unknown" if c.host._voice_shortcut.pending_tokens else "idle"
            self.assertTrue(c.down())
            draft = p.pending
            source = array.array("h", [40, -700]) * 320
            c.pcm(source)
            c.up()
            self.assertTrue(draft.done.wait(2))
            self.assertEqual(c.keys, ["key_down", "key_up"])
            self.assertFalse(c.written)
            self.assertFalse(any("可以继续说" in message for message in c.messages))
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), source.tobytes())

    def test_profile_params_reach_live_segment_and_saved_recording(self):
        options = dict(retention_minutes=3, recording_seconds=1, retry_budget_seconds=4,
                       catchup_rate=1, first_retry_ms=350, retry_interval_ms=800)
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), preferences=options) as c:
            plugin = c.host._wetype_auto
            self.assertEqual((plugin.commit_window, plugin.rate, plugin.retry_delay), (4, 1, .8))
            self.assertAlmostEqual(plugin.first_delay, .2)
            plugin.witness = None
            self.assertTrue(c.down())
            draft = plugin.pending
            c.pcm(array.array("h", [123]) * 16320)
            c.up()
            self.assertTrue(draft.done.wait(3))
            self.assertIn("仅保存了前 1 秒", c.messages[-1])
            self.assertIn("保留 3 分钟", c.messages[-1])
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.getnframes(), 16000)

    def test_rejected_space_shows_no_recording_notice_before_gesture_admission(self):
        from motedeck import win32_input
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory), hold_key="space", seed=False) as c:
            h = c.host
            h._direct_hid_interception_armed = h._direct_hid_interception_ready = True
            h._reload_settings_if_changed = lambda: None
            before = list(c.keys)
            with patch.object(win32_input, "can_begin_tracked_hold", return_value=False):
                h._on_button_event("mic", True, event_source="hid_tap")
                h._on_button_event("mic", False, event_source="hid_tap")
            self.assertTrue(any("本次未收音" in message for message in c.messages))
            self.assertEqual(c.keys, before)
            self.assertIsNone(h._wetype_auto.armed)

    def test_atvv_stop_window_uses_only_this_connections_capabilities(self):
        from motedeck import atvv_session
        from motedeck.wetype_continuation.continuation import Draft
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            h, p = c.host, c.host._wetype_auto
            h._reload_settings_if_changed = lambda: None
            decoder = atvv_session.ATVVSession()
            for generation, packet_size, expected_window in ((0, 120, .33), (0, 320, .38),
                                                             (0, 480, .42), (999, 160, .42)):
                caps = decoder.handle_control(bytes((0x0b, 1, 0, 2, 3)) + packet_size.to_bytes(2,"big"))
                h._on_control_event(caps, _ble_generation=generation)
                draft = Draft(1, None, None, None, {}, 5, None, ("ralt",), None,
                              SimpleNamespace(physical_seen=False))
                p.device_stopped(draft, False)
                self.assertAlmostEqual(draft.device_stop_observation, expected_window)

    def test_unidentified_stop_waits_past_decoder_guard_and_keeps_recovered_pcm(self):
        from motedeck import atvv_protocol as proto, atvv_session
        from motedeck.wetype_continuation import continuation
        now = [20.0]
        clock = lambda: now[0]
        decoder = atvv_session.ATVVSession(clock=clock)
        decoder.handle_control(bytes((proto.OPCODE_AUDIO_START, 0, 0, 1)))
        decoder.handle_control(bytes((proto.OPCODE_AUDIO_START, 0, 0, 2)))
        decoder.handle_control(bytes((proto.OPCODE_AUDIO_STOP,)))
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c, ExitStack() as locked:
            self.assertTrue(c.down())
            locked.enter_context(c.host._voice_shortcut.lock)
            p, d = c.host._wetype_auto, c.host._wetype_auto.pending
            d.press = SimpleNamespace(physical_seen=False, release=lambda _: None)
            d.device_stream_started = d.device_stream_overlap = True
            c.host._ime_voice_release_tail_seconds = proto.LATE_AUDIO_GUARD_SECONDS
            expected = array.array("h")
            with patch.object(continuation, "time", SimpleNamespace(monotonic=clock)):
                p.device_stopped(d, False)
                for index in range(1, 66):
                    now[0] = 20.0 + index * .015
                    self.assertFalse(p._input_ended(d), "a live packet stream still owns this draft")
                    samples = decoder.handle_audio(bytes([0x11]) * proto.DEFAULT_FRAME_SIZE)
                    if samples:
                        expected.extend(samples)
                        p.frame(samples)
                self.assertGreater(len(expected), 0)
                self.assertLess(len(expected), 65 * proto.DEFAULT_FRAME_SIZE * 2)
                self.assertEqual(d.pcm, expected.tobytes())
                self.assertTrue(d.device_stop_contested)
                p.device_stopped(d, False)
                now[0] += d.device_stop_observation + .01
                self.assertTrue(p._input_ended(d))
                self.assertTrue(d.device_end_uncertain)

    def test_admitted_hid_and_atvv_handoff_ends_only_its_own_producer(self):
        from motedeck import win32_input
        from motedeck.atvv_session import AudioStarted, AudioStopped, MicButtonPressed
        for scenario in ("hid", "atvv", "late_hid", "early_hid", "early_stop", "late_previous_stop",
                         "continued_after_stop", "no_final_stop", "overlap_unresolved", "missing_start",
                         "disconnect"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
                h, p = c.host, c.host._wetype_auto
                with h._voice_shortcut.lock:
                    p.invalidate()
                h._direct_hid_interception_armed = h._direct_hid_interception_ready = True
                h._voice_key_physicalizer_ready = True
                h._reload_settings_if_changed = lambda: None
                h._handle_key_detection_mic_event = lambda *args: (False, False)
                h._switch_voice_tsf_locked = lambda *args: None
                h._ble_session.send_mic_open_threadsafe = lambda: None
                hid = lambda down: h._on_button_event("mic", down, event_source="hid_tap")
                device = lambda event: h._on_control_event(event, _ble_generation=0)
                enter_flush, release_flush = threading.Event(), threading.Event()
                flush = h._voice_audio.flush
                def gated_flush(reason):
                    if reason == "ime output complete" and not enter_flush.is_set():
                        enter_flush.set()
                        release_flush.wait(2)
                    return flush(reason)
                h._voice_audio.flush = gated_flush
                with patch.object(win32_input, "can_begin_tracked_hold", return_value=True):
                    hid(True)
                    if scenario in ("continued_after_stop", "no_final_stop", "overlap_unresolved"):
                        device(AudioStarted(session_id=1))
                    until(lambda: p.witness is not None)
                    first = p.witness
                    c.pcm(array.array("h", [20])*320)
                    until(lambda:len(c.written) == 320)
                    hid(False)
                    self.assertTrue(enter_flush.wait(2))
                    try:
                        if scenario in ("hid", "early_hid"):
                            hid(True)
                        else:
                            device(MicButtonPressed())
                            if scenario == "late_previous_stop":
                                device(AudioStopped(reason=0))
                            if scenario != "missing_start":
                                device(AudioStarted(session_id=2))
                        draft = p.armed
                        self.assertIsNotNone(draft)
                        expected = array.array("h", [1500])*320
                        c.pcm(expected)
                        if scenario == "early_stop":
                            device(AudioStopped(reason=0))
                        elif scenario == "early_hid":
                            hid(False)
                        else:
                            h._on_control_event(AudioStopped(reason=0), _ble_generation=999)
                    finally:
                        release_flush.set()
                    until(lambda: p.pending is draft)
                    if scenario == "early_hid":
                        self.assertIsNotNone(draft.physical_up)
                    elif scenario != "early_stop":
                        self.assertIsNone(draft.physical_up)
                    if scenario == "late_hid":
                        hid(True)
                        self.assertIs(p.pending, draft)
                        self.assertFalse(draft.input_closed)
                    first.applied = True
                    until(lambda: not draft.capture_only)
                    if scenario in ("continued_after_stop", "no_final_stop"):
                        device(AudioStopped(reason=0))
                        for _ in range(12):
                            frame = array.array("h", [1700])*80
                            c.pcm(frame)
                            expected.extend(frame)
                            time.sleep(.005)
                        self.assertTrue(draft.device_stop_contested)
                    if scenario not in ("early_stop", "early_hid"):
                        frame = array.array("h", [2399])*3200
                        c.pcm(frame)
                        expected.extend(frame)
                        self.assertIsNone(draft.physical_up)
                    c.receipts[-1].visible = True
                    if scenario == "disconnect":
                        h._ble_session.close = lambda: asyncio.sleep(0)
                        h._release_pending_button_inputs = lambda: True
                        asyncio.get_event_loop().run_until_complete(h._cleanup_attempt_resources())
                    elif scenario in ("hid", "late_hid"):
                        if scenario == "late_hid":
                            device(AudioStopped(reason=0))
                            self.assertIsNone(draft.physical_up)
                        hid(False)
                    elif scenario not in ("early_stop", "early_hid", "no_final_stop"):
                        device(AudioStopped(reason=0))
                    # Duplicate device stop must not shorten the tail or release a second key.
                    if scenario != "no_final_stop":
                        device(AudioStopped(reason=0))
                    self.assertTrue(draft.done.wait(3))
                    if scenario in ("continued_after_stop", "no_final_stop", "overlap_unresolved", "missing_start", "disconnect"):
                        self.assertNotEqual(c.stages[-1], "delivered")
                        self.assertIn("saved_pending_wav", c.stages)
                        with wave.open(str(draft.reservation.path)) as wav:
                            self.assertEqual(wav.readframes(wav.getnframes()), expected.tobytes())
                    else:
                        self.assertEqual(c.stages[-1], "delivered")
                    self.assertEqual(c.keys, ["key_down", "key_up"]*3)
                    if scenario != "disconnect":
                        self.assertEqual(array.array("h",(s for s in c.written if s>=1500)), expected)

    def test_configured_ctrl_or_alt_owns_both_sessions_and_receipts(self):
        for key in ("lctrl", "rctrl", "lalt", "ralt"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory, bridge(Path(directory), key) as c:
                p = c.host._wetype_auto
                if key.endswith("alt"):
                    p.editing_keys_up = lambda:self.fail("sampled ordinary keys for Alt")
                self.assertTrue(c.down())
                draft = p.pending
                c.pcm(array.array("h", [550]) * 960)
                c.receipts[0].applied = True
                until(lambda:draft.opened)
                self.assertEqual(c.host._voice_shortcut.pending_tokens, (key,))
                c.receipts[1].visible = True
                c.up()
                self.assertTrue(draft.done.wait(3))
                self.assertEqual([w.hold_key for w in c.receipts], [key, key])
                self.assertEqual(c.key_tokens, [(key,)] * 4)
                self.assertEqual(c.stages[-1], "delivered")

    def test_hold_mismatch_changed_setting_and_printable_space_keep_audio(self):
        for key, detected, reason in (("lctrl", "rctrl", "wetype_hold_mismatch"),
                                      ("rctrl", "", "wetype_hold_unknown"),
                                      ("space", "空格", "hold_may_edit_or_activate"),
                                      ("rwin", "rwin", "hold_may_edit_or_activate")):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory:
                current = SimpleNamespace(hotkey="" if key=="space" else detected,
                                          label=detected if key=="space" else "")
                with bridge(Path(directory), key, detect_hold=lambda:current, seed=False) as c:
                    self.assertTrue(c.down())
                    draft = c.host._wetype_auto.pending
                    self.assertEqual(draft.hold_issue, reason)
                    sample = array.array("h", [513, -899]) * 100
                    c.pcm(sample)
                    c.up()
                    self.assertTrue(draft.done.wait(3))
                    self.assertEqual(c.key_tokens, [])
                    self.assertFalse(c.written)
                    with wave.open(str(draft.reservation.path)) as wav:
                        self.assertEqual(wav.readframes(wav.getnframes()),sample.tobytes())

    def test_changed_wechat_key_or_held_editing_key_stops_ctrl_before_injection(self):
        for change_setting in (False, True):
            current = SimpleNamespace(hotkey="rctrl")
            with self.subTest(change=change_setting), tempfile.TemporaryDirectory() as d, bridge(
                    Path(d), "rctrl", detect_hold=lambda:current) as c:
                p=c.host._wetype_auto
                self.assertTrue(c.down())
                draft=p.pending
                c.pcm(array.array("h",[920])*320)
                if change_setting:
                    current.hotkey="lctrl"
                else:
                    p.editing_keys_up=lambda:False
                c.receipts[0].applied=True
                c.up()
                self.assertTrue(draft.done.wait(4))
                self.assertEqual(c.key_tokens,[("rctrl",)]*2)
                self.assertTrue(draft.reservation.path.exists())
                self.assertFalse(c.written)

    def test_strategy_defaults_preserve_explicit_disabled_cycle(self):
        from motedeck.wetype_continuation import cycle_windows
        h=SimpleNamespace()
        with patch.dict(os.environ, CLICKPILOT_WETYPE_CYCLE="0"):
            default=Continuation(h,mic=lambda:"idle")
            self.assertEqual(default.strategy,"multi_cycle")
            self.assertIs(default.cycle,cycle_windows.cycle_status_if_safe)
            self.assertIsNone(Continuation(h,mic=lambda:"idle",cycle=None).cycle)
            self.assertIsNone(Continuation(h,mic=lambda:"idle",strategy="key_only").cycle)
        with patch.dict(os.environ, CLICKPILOT_WETYPE_CYCLE="1"):
            self.assertEqual(Continuation(h,mic=lambda:"idle").strategy,"legacy_once")

    def test_recovery_path_keeps_windows_localappdata_without_requiring_it(self):
        from motedeck import config
        from motedeck.wetype_continuation.continuation import recovery_file
        host = SimpleNamespace()
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"LOCALAPPDATA": directory}):
                expected = Path(directory) / "ClickPilot" / "WeTypeRecovery" / "pending.wav"
                self.assertEqual(recovery_file(), expected)
                self.assertEqual(Continuation(host, mic=lambda: "idle").path, expected)
        removed = patch.dict(os.environ)
        removed.start()
        os.environ.pop("LOCALAPPDATA", None)
        try:
            self.assertNotIn("LOCALAPPDATA", os.environ)
            expected = config.config_root() / "WeTypeRecovery" / "pending.wav"
            self.assertEqual(recovery_file(), expected)
            built = Continuation(host, mic=lambda: "idle")
            self.assertEqual(built.path, expected)
            self.assertEqual(built.strategy, "multi_cycle")
        finally:
            removed.stop()

    def test_foreign_key_at_final_flush_is_left_to_its_owner(self):
        with tempfile.TemporaryDirectory() as d, bridge(Path(d), "rctrl") as c:
            h=c.host
            self.assertTrue(c.down())
            draft=h._wetype_auto.pending
            c.pcm(array.array("h",[777])*1280)
            c.receipts[0].applied=True
            until(lambda:draft.opened)
            real_flush=h._voice_audio.flush
            def foreign_starts_during_drain(reason):
                result=real_flush(reason)
                if reason=="ime output complete":
                    with h._voice_shortcut.lock:
                        h._voice_shortcut.pending_tokens=("lalt",)
                return result
            try:
                with patch.object(h._voice_audio, "flush", side_effect=foreign_starts_during_drain):
                    c.up()
                    self.assertTrue(draft.done.wait(3))
                self.assertEqual(h._voice_shortcut.pending_tokens,("lalt",))
                self.assertNotIn(("lalt",), c.key_tokens)
                self.assertTrue(draft.reservation.path.exists())
            finally:
                h._voice_shortcut.pending_tokens=None

    def test_old_plugin_without_key_snapshot_still_releases_its_right_alt(self):
        with tempfile.TemporaryDirectory() as d, bridge(Path(d)) as c:
            h=c.host
            p=h._wetype_auto
            p.invalidate()  # start an ordinary first hold
            self.assertTrue(c.down())
            c.pcm(array.array("h",[441])*320)
            seen=threading.Event()
            class Legacy:
                pending=None
                def native_released(self):
                    p.native_released()
                    seen.set()
                def __getattr__(self, name):
                    if name=="watch_tokens":
                        raise AttributeError(name)
                    return getattr(p,name)
            try:
                h._wetype_auto=Legacy()
                c.up()
                self.assertTrue(seen.wait(3))
                self.assertIsNone(h._voice_shortcut.pending_tokens)
                self.assertEqual(c.keys, ["key_down","key_up"]*2)
            finally:
                h._wetype_auto=p

    def test_onset_events_distinguish_local_signal_enqueue_flush_and_receipt(self):
        from motedeck.wetype_continuation.catchup import PROTECTED_ONSET
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            c.host._wetype_auto.rate = 2
            # Exercise the verified-commit branch even if the recovery worker
            # runs before the test has finished feeding the initial PCM.
            c.receipts[0].busy = True
            with self.assertLogs(c.host._logger, level="INFO") as logs:
                self.assertTrue(c.down())
                draft = c.host._wetype_auto.pending
                c.pcm(array.array("h"))
                c.pcm(array.array("h", [0]) * 320)
                c.pcm(array.array("h", [0, 511, -511, -512]))
                c.pcm(array.array("h", [3000]) * PROTECTED_ONSET)
                c.receipts[0].applied = True
                c.up()
                until(lambda:len(c.receipts) >= 2)
                c.receipts[1].visible = True
                self.assertTrue(draft.done.wait(4))
            events = [r.getMessage() for r in logs.records
                      if r.getMessage().startswith(f"wetype_segment segment={draft.sequence} ")]
            stages = [e.split("stage=", 1)[1].split()[0] for e in events]
            expected = ["gesture_down", "long_press_confirmed", "first_pcm", "first_level_crossing",
                        "previous_commit_verified", "first_down", "cable_verified", "onset_enqueued",
                        "onset_flushed", "delivery_completed", "text_confirmed", "result"]
            self.assertEqual([stage for stage in stages if stage in expected], expected)
            self.assertIn("route=buffer samples=320", events[stages.index("first_pcm")])
            self.assertIn("source_sample=323 threshold=512", events[stages.index("first_level_crossing")])
            self.assertIn(f"onset_enqueued_samples={PROTECTED_ONSET} onset_flushed_samples={PROTECTED_ONSET}",
                          events[-1])
            self.assertFalse(draft.reservation.path.exists())

    def test_unconfirmed_prefix_flush_records_only_acknowledged_samples(self):
        from motedeck.wetype_continuation.catchup import PROTECTED_ONSET, FRAME
        from motedeck.audio_playback_worker import PlaybackFlushResult
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            writer = c.host._voice_audio.writer
            real_flush = writer.flush
            def fail_on_last_onset_packet(*args, **kwargs):
                if draft.onset_enqueued == PROTECTED_ONSET and not draft.output_error:
                    return PlaybackFlushResult(False, OSError("synthetic unconfirmed write"))
                return real_flush(*args, **kwargs)
            with patch.object(writer, "flush", side_effect=fail_on_last_onset_packet), self.assertLogs(
                    c.host._logger, level="INFO") as logs:
                source = array.array("h", [0]) * PROTECTED_ONSET
                c.pcm(source)
                c.receipts[0].applied = True
                c.up()
                self.assertTrue(draft.done.wait(4))
            events = [r.getMessage() for r in logs.records
                      if r.getMessage().startswith(f"wetype_segment segment={draft.sequence} ")]
            self.assertTrue(any("stage=onset_enqueued " in s for s in events))
            self.assertFalse(any("stage=onset_flushed " in s or "stage=first_level_crossing " in s for s in events))
            self.assertIn(f"onset_enqueued_samples={PROTECTED_ONSET} onset_flushed_samples={PROTECTED_ONSET-FRAME}",
                          events[-1])
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), source.tobytes())

    def test_arm_bypass_and_busy_have_distinct_segment_reasons(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            with self.assertLogs(c.host._logger, level="INFO") as logs, c.host._voice_shortcut.lock:
                self.assertTrue(p.arm(1))
                owner = p.armed
                p.classified()
                self.assertFalse(p.arm(1))
                p.cancel_arm()
                self.assertTrue(p.arm(None))
                c.host._config["output_endpoint_name"] = "Speakers"
                self.assertTrue(p.arm(1))
            messages = [r.getMessage() for r in logs.records if "stage=gesture_" in r.getMessage()]
            self.assertEqual(len({x.split("segment=",1)[1].split()[0] for x in messages}), 4)
            self.assertTrue(any(f"reason=armed_busy owner_segment={owner.sequence}" in x for x in messages))
            self.assertTrue(any("reason=no_voice_slot" in x for x in messages))
            self.assertTrue(any("reason=cable_render_unavailable" in x for x in messages))

    def test_failed_native_up_is_paid_before_player_releases(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            real_up = c.host._voice_shortcut.release_pending
            calls = []
            def transient_failure():
                calls.append(time.monotonic())
                return len(calls) > 1 and real_up()
            with patch.object(c.host._voice_shortcut, "release_pending", transient_failure):
                p.mic = lambda: "idle"
                c.receipts[0].applied = True
                self.assertTrue(c.down())
                draft = p.pending
                frame = array.array("h", [82] * 320)
                c.pcm(frame)
                until(lambda: len(calls) >= 2 and c.host._voice_shortcut.pending_tokens is None)
                c.pcm(frame)
                c.up()
                self.assertTrue(draft.done.wait(2))
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(640), frame.tobytes() * 2)
            self.assertEqual(c.keys, ["key_down", "key_up"] * 2)

    def test_saved_result_matches_file_when_cleanup_is_denied(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            p.witness = None
            self.assertTrue(c.down())
            draft = p.pending
            frame = array.array("h", [313] * 320)
            c.pcm(frame)
            with patch.object(Path, "unlink", side_effect=PermissionError("directory cleanup denied")):
                c.up()
                self.assertTrue(draft.done.wait(2))
            recent = json.loads(p.path.with_name("recent.json").read_text(encoding="utf-8"))
            self.assertIn("原录音已保存", recent[-1]["result"])
            self.assertFalse(any("原录音已保存" in m for m in c.messages))
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(320), frame.tobytes())

    def test_zero_frames_after_tail_never_starts_empty_session(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            c.receipts[0].applied = True
            plugin = c.host._wetype_auto
            tail_elapsed = threading.Event()
            work = plugin._work

            def work_after_tail(draft, scheduled_at):
                tail_elapsed.wait()
                work(draft, scheduled_at)

            with patch.object(plugin, "_work", side_effect=work_after_tail):
                try:
                    self.assertTrue(c.down())
                    draft = plugin.pending
                    c.up()
                    with c.host._voice_shortcut.lock:
                        draft.physical_up -= c.host._ime_voice_release_tail_seconds
                        self.assertTrue(plugin._input_ended(draft))
                finally:
                    tail_elapsed.set()
                self.assertTrue(draft.done.wait(1))
            self.assertEqual(c.keys, ["key_down", "key_up"])
            self.assertIn("未收到遥控器音频", c.messages[-1])
            self.assertFalse(draft.reservation.path.exists())

    def test_late_unresolved_original_is_protected_but_expires(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            with c.host._voice_shortcut.lock:
                for age in (1.59, 1.61, 3, 5):
                    p.released_at = time.monotonic() - age
                    self.assertTrue(p.arm(1))
                    self.assertTrue(p.armed.continuing)
                    p.cancel_arm()
                p.released_at = time.monotonic() - 12.1
                self.assertTrue(p.arm(1))
                self.assertFalse(p.armed.continuing)
            self.assertEqual(c.keys, ["key_down", "key_up"])

    def test_confirmed_local_draft_survives_handoff_cancellation(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            with c.host._voice_shortcut.lock:
                p.released_at = None
                self.assertTrue(p.arm(1))
                p.classified()
                old = p.armed
                pcm = array.array("h", [5, 9] * 160)
                p.frame(pcm)
                self.assertFalse(p.arm(1))
                self.assertIs(old, p.armed)
                p.frame(array.array("h", [99] * 320))
                p.invalidate()
            self.assertTrue(old.done.wait(2))
            with wave.open(str(old.reservation.path)) as wav:
                self.assertEqual(wav.readframes(320), pcm.tobytes())
            self.assertEqual(c.keys, ["key_down", "key_up"])

    def test_focus_loss_stops_writer_while_operating_system_probe_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            probing, resume = threading.Event(), threading.Event()
            def mic():
                if p.pending and p.pending.submitted:
                    probing.set()
                    resume.wait(2)
                return "cable" if c.host._voice_shortcut.pending_tokens else "idle"
            p.mic = mic
            self.assertTrue(c.down())
            draft = p.pending
            original = array.array("h", [135]) * 48000
            c.pcm(original)
            c.receipts[0].applied = True
            try:
                self.assertTrue(probing.wait(2))
                c.focus = (4, 5, 6)
                until(lambda: draft.capture_only)
                count = len(c.written)
                time.sleep(.1)
                self.assertEqual(len(c.written), count)
                self.assertLess(count, len(original))
            finally:
                resume.set()
            c.up()
            self.assertTrue(draft.done.wait(2))
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(len(original)), original.tobytes())

    def test_waiting_notice_tracks_packets_and_real_capture_once(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            cable = threading.Event()
            c.host._wetype_auto.mic = lambda: "cable" if cable.is_set() and c.host._voice_shortcut.pending_tokens else "idle"
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            self.assertEqual(c.messages, [])
            c.pcm(array.array("h"))
            self.assertEqual(c.messages, [])
            for _ in range(10):
                c.pcm(array.array("h", [7]) * 320)
            self.assertEqual(c.messages, [])
            until(lambda:bool(c.messages))
            self.assertEqual(c.messages, ["语音正在缓存，可以继续说"])
            self.assertGreater(c.notice_times[-1], 6500)
            self.assertFalse(c.written)
            c.receipts[0].applied = True
            cable.set()
            until(lambda:draft.opened)
            self.assertEqual(len(c.hidden), 1)
            c.receipts[1].visible = True
            c.up()
            self.assertTrue(draft.done.wait(4))
            self.assertEqual(c.messages, ["语音正在缓存，可以继续说"])
            self.assertFalse(draft.reservation.path.exists())
            self.assertEqual(c.written, array.array("h", [7]) * 3200)

    def test_late_save_keeps_newer_notice_and_logs_status_without_path(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            plugin = c.host._wetype_auto
            plugin.output_timeout = 0
            self.assertTrue(c.down())
            older = plugin.pending
            older_pcm = array.array("h", [123]) * 1600
            c.pcm(older_pcm)
            c.receipts[0].applied = True
            until(lambda: len(c.receipts) == 2)
            release_old_receipt = threading.Event()
            def expired_receipt():
                release_old_receipt.wait(4)
                return False
            c.receipts[1].output_visible = expired_receipt
            c.up()
            until(lambda: older.finished is True)
            try:
                self.assertTrue(c.down())
                newer = plugin.pending
                c.pcm(array.array("h", [345]) * 1600)
                c.receipts[1].applied = True
                until(lambda: len(c.receipts) == 3)
                c.receipts[2].visible = True
                c.up()
                self.assertTrue(newer.done.wait(3))
                self.assertEqual(c.stages[-1], "delivered")
                notices = list(c.messages)
                with self.assertLogs(c.host._logger, level="INFO") as recorded:
                    release_old_receipt.set()
                    self.assertTrue(older.done.wait(3))
            finally:
                release_old_receipt.set()
            self.assertEqual(c.messages, notices)
            self.assertTrue(any(f"segment={older.sequence} reason=text_unconfirmed saved=True" in line
                                for line in recorded.output))
            self.assertFalse(any(str(older.reservation.path) in line for line in recorded.output))
            self.assertFalse(newer.reservation.path.exists())
            with wave.open(str(older.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), older_pcm.tobytes())

    def test_overflow_notice_identifies_saved_prefix(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            c.host._wetype_auto.witness = None
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            audio = array.array("h", [17]) * 16000
            for _ in range(121):
                c.pcm(audio)
            c.up()
            self.assertTrue(draft.done.wait(3))
            self.assertIn("仅保存了前 120 秒", c.messages[-1])
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.getnframes(), 120 * 16000)

    def _flush_without_text(self, c):
        self.assertTrue(c.down())
        draft = c.host._wetype_auto.pending
        pcm = array.array("h", (i % 501 - 250 for i in range(39524)))
        for pos in range(0,len(pcm),320):
            c.pcm(pcm[pos:pos+320])
        c.receipts[0].applied = True
        c.up()
        until(lambda:draft.finished is True)
        self.assertIsNone(c.host._wetype_auto.pending)
        self.assertEqual(c.written,pcm)
        return draft, pcm

    def test_full_audio_without_any_text_keeps_wav_once(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            draft, pcm = self._flush_without_text(c)
            self.assertTrue(draft.done.wait(3))
            self.assertIn("audio_flushed", c.stages)
            self.assertNotIn("delivered", c.stages)
            self.assertEqual(c.stages[-1], "text_unconfirmed_saved")
            self.assertFalse(any("未确认出字" in m for m in c.messages))
            self.assertFalse(any("等待微信出字" in m for m in c.messages))
            self.assertEqual(c.keys, ["key_down","key_up"]*2)
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), pcm.tobytes())

    def test_missing_receipt_with_full_recovery_slots_does_not_popup(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            with patch.object(p, "_reserve_recovery", return_value=None):
                draft, _ = self._flush_without_text(c)
                self.assertTrue(draft.done.wait(3))
            self.assertIn("text_unconfirmed_save_failed", c.stages)
            self.assertFalse(any("未确认出字" in m or "原录音未保存" in m for m in c.messages))

    def test_short_output_receipt_only_releases_its_own_draft(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            p.output_timeout = 2
            receipt_waiting = threading.Event()
            publish_receipt = threading.Event()
            check_receipt = p._receipt

            def check_after_observation(draft):
                receipt_waiting.set()
                if not publish_receipt.wait(2):
                    raise AssertionError("the fixture did not publish the editor observation")
                return check_receipt(draft)

            with patch.object(p, "_receipt", side_effect=check_after_observation):
                try:
                    b, pcm = self._flush_without_text(c)
                    self.assertTrue(receipt_waiting.wait(2))
                    # The new producer can cache while a busy modifier prevents its DOWN.
                    p.keys_free = lambda: False
                    self.assertTrue(c.down())
                    third = p.pending
                    self.assertIsNot(third, b)
                    later_pcm = array.array("h", [1234]) * 320
                    c.pcm(later_pcm)
                    self.assertEqual(third.pcm, later_pcm)
                    c.up()
                    self.assertFalse(b.done.is_set())
                    c.receipts[1].visible = True
                finally:
                    publish_receipt.set()
                self.assertTrue(b.done.wait(2))
            self.assertEqual(c.written, pcm)
            self.assertFalse(b.reservation.path.exists())
            self.assertEqual(c.keys, ["key_down","key_up"]*2)
            self.assertIn("text_confirmed", c.stages)
            p.shutdown()
            self.assertTrue(third.reservation.path.exists())
            with wave.open(str(third.reservation.path)) as saved:
                self.assertEqual(saved.readframes(saved.getnframes()), later_pcm.tobytes())

    def test_exit_during_unconfirmed_output_keeps_wav(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            p = c.host._wetype_auto
            p.output_timeout = 90
            b,pcm = self._flush_without_text(c)
            start=time.monotonic()
            p.shutdown()
            self.assertLess(time.monotonic()-start, 2)
            self.assertTrue(b.done.is_set())
            self.assertIn("text_unconfirmed_saved", c.stages)
            with wave.open(str(b.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), pcm.tobytes())

    def test_physical_up_retires_watchdog_while_tail_drains(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            h = c.host
            with h._voice_shortcut.lock:
                h._wetype_auto.original_failed()
            h._ime_voice_release_tail_seconds = .3
            self.assertTrue(c.down())
            c.pcm(array.array("h", [7])*640)
            draft = h._wetype_auto.pending
            until(lambda:draft.opened)
            ticket = h._voice_hold_watchdog_token
            self.assertIsNotNone(ticket)
            c.up()
            self.assertTrue(h._ime_voice_key_up_after_preroll)
            self.assertTrue(draft.done.wait(2))
            self.assertIsNone(h._voice_hold_watchdog_token)
            h._voice_hold_watchdog_expired(ticket)
            self.assertTrue(h._accept_ble_events)
            until(lambda:h._voice_shortcut.pending_tokens is None)

    def test_orderly_exit_persists_already_received_frames(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            self.assertTrue(c.down())
            frame = array.array("h", [7])*640
            c.pcm(frame)
            c.host._wetype_auto.shutdown()
            with wave.open(str(c.host._wetype_auto.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), frame.tobytes())

    def test_route_uses_open_sink_and_respects_selected_speaker(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            h = c.host
            p = h._wetype_auto
            h._config.pop("output_endpoint_name")
            h._voice_audio.sink.endpoint_name = "CABLE In 16ch (VB-Audio Virtual Cable)"
            self.assertTrue(p._eligible(1))
            h._config["output_endpoint_name"] = "Speakers"
            self.assertFalse(p._eligible(1))
            h._config["output_endpoint_name"] = "CABLE Input (VB-Audio Virtual Cable)"
            h._voice_audio.sink.endpoint_name = "Speakers"
            self.assertFalse(p._eligible(1))
            h._voice_audio.sink = None
            h._config.pop("output_endpoint_name")
            self.assertFalse(p._eligible(1))

    def test_disconnect_during_output_preserves_owned_frames(self):
        from motedeck import voice_network
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            frame = array.array("h", range(320))
            for _ in range(200):
                c.pcm(frame)
            c.receipts[0].applied = True
            until(lambda:not draft.capture_only)
            c.network = voice_network.VoiceNetwork.OFFLINE
            until(lambda:draft.capture_only)
            tail = array.array("h", [99])*320
            c.pcm(tail)
            c.up()
            self.assertTrue(draft.done.wait(3))
            self.assertNotIn("delivered", c.stages)
            self.assertEqual(c.keys, ["key_down","key_up"]*2)
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), frame.tobytes()*200 + tail.tobytes())

    def test_missing_witness_allows_a_natural_open_and_saves_if_text_unconfirmed(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as c:
            c.host._wetype_auto.witness = None
            self.assertTrue(c.down())
            draft = c.host._wetype_auto.pending
            frame = array.array("h", [3,1,4])*100
            c.pcm(frame)
            c.up()
            self.assertTrue(draft.done.wait(3))
            self.assertEqual(c.keys, ["key_down","key_up"] * 2)
            self.assertEqual(c.written, frame)
            self.assertFalse(any("未确认出字" in m for m in c.messages))
            with wave.open(str(draft.reservation.path)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), frame.tobytes())

    def test_short_switch_uses_editor_change_as_receipt_after_release(self):
        options = dict(initial_hold_ms=300, mic_wait_ms=250)
        for changed in (True, False):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), preferences=options, seed=False, composition=True) as c:
                p = c.host._wetype_auto
                p.watch = lambda **kwargs: None
                switched = threading.Event()

                def cycle(authorized):
                    self.assertTrue(authorized())
                    switched.set()
                    return "ready"

                p.cycle = cycle
                p.mic = lambda: "cable" if switched.is_set() and c.host._voice_shortcut.pending_tokens else "idle"
                source = array.array("h", [41, 82] * 160)
                self.assertTrue(c.down())
                draft = p.pending
                c.pcm(source)
                until(lambda: draft.opened)
                draft.composition.events.text_listening = True
                c.up()
                until(lambda: draft.finished is not None)
                if changed:
                    # WeType commits the final text after the native key-up.
                    time.sleep(.3)
                    draft.composition.events.text_changed(
                        "voice_editor_text_changed", notification_monotonic_ms=time.monotonic_ns() // 1_000_000)
                self.assertTrue(draft.done.wait(5))
                self.assertEqual(c.written, source)
                recent = json.loads(p.path.with_name("recent.json").read_text(encoding="utf-8"))[-1]["result"]
                if changed:
                    self.assertIn("text_confirmed", c.stages)
                    self.assertEqual(c.stages[-1], "delivered")
                    self.assertEqual(recent, "已在原输入框出字")
                    self.assertFalse(draft.reservation.path.exists())
                else:
                    self.assertEqual(c.stages[-1], "text_unconfirmed_saved")
                    self.assertIn("未确认出字", recent)
                    self.assertFalse(any("未确认出字" in m for m in c.messages))

    def test_short_switch_without_receipt_stays_quiet_even_if_backup_fails(self):
        options = dict(initial_hold_ms=300, mic_wait_ms=250)
        for save_ok in (True, False):
            with self.subTest(save_ok=save_ok), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), preferences=options, seed=False) as c:
                p = c.host._wetype_auto
                p.watch = lambda **kwargs: None
                p.output_timeout = 60
                switched = threading.Event()

                def cycle(authorized):
                    self.assertTrue(authorized())
                    switched.set()
                    return "ready"

                p.cycle = cycle
                p.mic = lambda: "cable" if switched.is_set() and c.host._voice_shortcut.pending_tokens else "idle"
                source = array.array("h", [41, 82] * 160)
                self.assertTrue(c.down())
                draft = p.pending
                c.pcm(source)
                until(lambda: draft.opened)
                notices = list(c.messages)
                cleared = len(c.hidden)
                if not save_ok:
                    save = patch("motedeck.wetype_continuation.continuation.save_draft", side_effect=PermissionError)
                else:
                    save = patch("motedeck.wetype_continuation.continuation.save_draft", wraps=save_draft)
                with save:
                    c.up()
                    self.assertTrue(draft.done.wait(2))
                self.assertEqual(c.written, source)
                self.assertEqual(c.keys, ["key_down", "key_up"] * 2)
                self.assertEqual(len(c.hidden), cleared + 1)
                self.assertNotIn("text_confirmed", c.stages)
                recent = json.loads(p.path.with_name("recent.json").read_text(encoding="utf-8"))[-1]["result"]
                self.assertIn("此输入框不支持出字确认", recent)
                self.assertNotIn("请先核对输入框", recent)
                if save_ok:
                    self.assertEqual(c.messages, notices)
                    self.assertEqual(c.stages[-1], "text_receipt_unavailable_saved")
                    with wave.open(str(draft.reservation.path)) as wav:
                        self.assertEqual(wav.readframes(wav.getnframes()), source.tobytes())
                else:
                    self.assertEqual(c.messages, notices)
                    self.assertIn("录音保存失败", recent)
                    self.assertEqual(c.stages[-1], "text_receipt_unavailable_save_failed")
                    self.assertFalse(draft.reservation.path.exists())

    def test_focus_loss_or_unconfirmed_restore_stops_before_any_retry_down(self):
        for failure in ("focus", "restore"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory, bridge(
                    Path(directory), preferences=dict(initial_hold_ms=300, mic_wait_ms=250), seed=False) as c:
                p = c.host._wetype_auto
                p.mic = lambda: "idle"

                def cycle(authorized):
                    self.assertTrue(authorized())
                    if failure == "focus":
                        c.focus = (4, 5, 6)
                        return "ready"
                    return "restore_unconfirmed"

                p.cycle = cycle
                self.assertTrue(c.down())
                draft = p.pending
                source = array.array("h", [91, -231]) * 160
                c.pcm(source)
                until(lambda: any("松开后尝试保存" in m for m in c.messages))
                c.up()
                self.assertTrue(draft.done.wait(2))
                self.assertEqual(c.keys, ["key_down", "key_up"])
                self.assertFalse(c.written)
                self.assertNotIn("cycle_begin_2", c.stages)
                self.assertIn("输入框已切换" if failure == "focus" else "未确认短切切回微信", c.messages[-1])
                with wave.open(str(draft.reservation.path)) as wav:
                    self.assertEqual(wav.readframes(320), source.tobytes())

    def test_long_buffer_and_inflight_audio(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as ctx:
            long_buffer_and_inflight_frames_arrive_in_order(ctx)

    def test_offline_second_press(self):
        with tempfile.TemporaryDirectory() as directory, bridge(Path(directory)) as ctx:
            offline_second_press_preserves_received_samples(ctx)

    def test_unique_bounded_slots(self):
        with tempfile.TemporaryDirectory() as directory:
            recovery_requires_unique_bounded_slot(Path(directory))

    def test_retry_time(self):
        for gap in (.5, 1.0):
            with self.subTest(gap=gap):
                recovery_has_at_most_one_guarded_retry(gap)
