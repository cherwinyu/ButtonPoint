
"""Simulated IME voice-delivery tests (no Bluetooth, no live device).

The concurrency cases keep real sleep and thread interleaving. The enqueue
deadline cases use an explicit monotonic clock to exercise exact boundaries.
"""

from __future__ import annotations

import math
import threading
import time
import unittest
from unittest.mock import patch

from motedeck import app as app_module
from motedeck import bridge_runtime_status
from motedeck.atvv_session import AudioStarted, AudioStopped, MicButtonPressed

from tests import test_app_wiring as _app_wiring


def _frame(tag: int, samples: int = 240):
    """One 16 kHz frame (default 15 ms) tagged by a constant sample value."""

    return [tag] * samples


class _ImeVoiceSimulationTiming:
    def setUp(self):
        super().setUp()
        # Only manual classification and explicit test inputs advance the
        # physical key clock. Audio playback keeps its own pacing clock.
        self.app._voice_gesture._clock = lambda: 1_000.0
        self.app._ime_voice_preroll_sleep = time.sleep
        self.app._ime_voice_preroll_clock = time.monotonic
        self.app._ime_voice_min_preroll_seconds = (
            app_module._IME_VOICE_MIN_PREROLL_SECONDS
        )


class ImeVoiceDeliverySimulationTests(_ImeVoiceSimulationTiming, _app_wiring.VoiceRemoteMicrophoneModeTests):
    """Review-required simulation pass for prefix delivery and KEY_UP."""

    def _written(self):
        return [tuple(frame) for frame in self.app._voice_audio.sink.write_calls]

    def _wait_preroll_thread(self, timeout=3.0):
        thread = self.app._ime_voice_preroll_thread
        self.assertIsNotNone(thread)
        thread.join(timeout)
        self.assertFalse(thread.is_alive(), "paced preroll should finish")
        self._wait_flush_thread(timeout)

    def _wait_flush_thread(self, timeout=3.0):
        flush = getattr(self.app, "_ime_voice_flush_thread", None)
        if flush is not None and flush.is_alive():
            flush.join(timeout)
            self.assertFalse(flush.is_alive(), "output flush should finish before KEY_UP")

    def test_slow_enqueue_consumes_deadline_without_extra_sleep_or_key_up(self):
        self._check_enqueue_deadline(lambda now, deadline: now + 0.025, [])

    def test_enqueue_exactly_on_deadline_needs_no_sleep(self):
        self._check_enqueue_deadline(lambda now, deadline: deadline, [])

    def test_enqueue_before_deadline_still_waits_for_remaining_time(self):
        start = self._deadline_clock_start
        frame_seconds = 240 / 16_000
        remainder = ((start + frame_seconds) - (start + 0.010))
        self._check_enqueue_deadline(lambda now, deadline: now + 0.010, [remainder] * 2)

    def test_enqueue_one_clock_tick_before_deadline_still_waits(self):
        self._check_enqueue_deadline(
            lambda now, deadline: math.nextafter(deadline, now),
            [math.ulp(self._deadline_clock_start)] * 2,
        )

    _deadline_clock_start = float(2**17)

    def _check_enqueue_deadline(self, enqueue_time, expected_sleeps):
        timers = self._use_manual_press_timers()
        calls, sleeps = [], []
        prefix = [_frame(91), _frame(92)]  # 30 ms total audio.
        original_enqueue = self.app._enqueue_ime_voice_frame
        now = self._deadline_clock_start
        deadline = now

        def enqueue(token, frame, slot, **kwargs):
            nonlocal now, deadline
            deadline += len(frame) / 16_000
            now = enqueue_time(now, deadline)
            return original_enqueue(token, frame, slot, **kwargs)

        def paced_sleep(seconds):
            nonlocal now
            sleeps.append(seconds)
            now += seconds

        self.app._enqueue_ime_voice_frame = enqueue
        self.app._ime_voice_preroll_clock = lambda: now
        self.app._ime_voice_preroll_sleep = paced_sleep
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in prefix:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self.app._on_button_event("mic", False, event_source="hid")
            self.assertEqual(calls, [("down", ("ralt",))])
            self._complete_ime_settle_and_preroll()
            self._flush_playback()
            self.assertEqual(calls, [("down", ("ralt",)), ("up", ("ralt",))])
        self.assertEqual(self._written(), [tuple(frame) for frame in prefix])
        self.assertEqual(sleeps, expected_sleeps)

    def test_release_during_settle_key_up_only_after_prefix(self):
        timers = self._use_manual_press_timers()
        calls = []
        prefix = [_frame(11), _frame(12), _frame(13)]
        during_settle = _frame(14)
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in prefix:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self.assertEqual(calls, [("down", ("ralt",))])
            self.app._on_pcm_frame(during_settle)
            self.assertEqual(self.app._voice_audio.sink.write_calls, [])
            self.app._on_button_event("mic", False, event_source="hid")
            self.assertEqual(calls, [("down", ("ralt",))], "settle 期间松手还不能 KEY_UP")
            self._complete_ime_settle_and_preroll()
            self._flush_playback()
            self.assertEqual(calls, [("down", ("ralt",)), ("up", ("ralt",))])

        expected = [tuple(frame) for frame in prefix + [during_settle]]
        self.assertEqual(self._written(), expected)
        self.assertFalse(self.app._voice_pcm_forwarding_enabled)

    def test_release_during_preroll_key_up_only_after_prefix(self):
        timers = self._use_manual_press_timers()
        calls = []
        prefix = [_frame(21), _frame(22), _frame(23), _frame(24)]
        started = threading.Event()
        resume = threading.Event()
        first_sleep = True

        def gated_sleep(seconds):
            nonlocal first_sleep
            if first_sleep:
                first_sleep = False
                started.set()
                self.assertTrue(resume.wait(2.0), "preroll sleep was not resumed")
            time.sleep(seconds)

        self.app._ime_voice_preroll_sleep = gated_sleep
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in prefix:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self._ime_settle_timers.pop(0).fire()
            self.assertTrue(started.wait(2.0), "preroll should be sleeping mid-prefix")
            self.app._on_button_event("mic", False, event_source="hid")
            self.assertEqual(calls, [("down", ("ralt",))], "预卷未完成不能 KEY_UP")
            resume.set()
            self._wait_preroll_thread()
            self._flush_playback()
            self.assertEqual(calls, [("down", ("ralt",)), ("up", ("ralt",))])

        self.assertEqual(self._written(), [tuple(frame) for frame in prefix])

    def test_audio_stopped_after_hid_release_during_preroll_is_idempotent(self):
        timers = self._use_manual_press_timers()
        calls = []
        prefix = [_frame(31), _frame(32), _frame(33), _frame(34)]
        started = threading.Event()
        resume = threading.Event()
        first_sleep = True

        def gated_sleep(seconds):
            nonlocal first_sleep
            if first_sleep:
                first_sleep = False
                started.set()
                self.assertTrue(resume.wait(2.0))
            time.sleep(seconds)

        self.app._ime_voice_preroll_sleep = gated_sleep
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            self.app._on_control_event(AudioStarted(session_id=21))
            for frame in prefix:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self._ime_settle_timers.pop(0).fire()
            self.assertTrue(started.wait(2.0))
            self.app._on_button_event("mic", False, event_source="hid")
            self.assertEqual(calls, [("down", ("ralt",))])
            self.app._on_control_event(AudioStopped(reason=0))
            self.assertEqual(
                calls,
                [("down", ("ralt",))],
                "AudioStopped 在前缀送完前必须保持延期，不能二次抬键",
            )
            resume.set()
            self._wait_preroll_thread()
            self._flush_playback()
            self.assertEqual(calls, [("down", ("ralt",)), ("up", ("ralt",))])

        self.assertEqual(self._written(), [tuple(frame) for frame in prefix])

    def test_hid_release_after_audio_stopped_during_preroll_is_idempotent(self):
        timers = self._use_manual_press_timers()
        calls = []
        prefix = [_frame(41), _frame(42), _frame(43), _frame(44)]
        started = threading.Event()
        resume = threading.Event()
        first_sleep = True

        def gated_sleep(seconds):
            nonlocal first_sleep
            if first_sleep:
                first_sleep = False
                started.set()
                self.assertTrue(resume.wait(2.0))
            time.sleep(seconds)

        self.app._ime_voice_preroll_sleep = gated_sleep
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            self.app._on_control_event(AudioStarted(session_id=22))
            for frame in prefix:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self._ime_settle_timers.pop(0).fire()
            self.assertTrue(started.wait(2.0))
            self.app._on_control_event(AudioStopped(reason=0))
            self.assertEqual(calls, [("down", ("ralt",))])
            self.app._on_button_event("mic", False, event_source="hid")
            self.assertEqual(
                calls,
                [("down", ("ralt",))],
                "HID 再松开也必须保持延期，不能提前 KEY_UP",
            )
            resume.set()
            self._wait_preroll_thread()
            self._flush_playback()
            self.assertEqual(calls, [("down", ("ralt",)), ("up", ("ralt",))])

        self.assertEqual(self._written(), [tuple(frame) for frame in prefix])

    def test_audio_trigger_only_defers_key_up(self):
        timers = self._use_manual_press_timers()
        calls = []
        prefix = [_frame(51), _frame(52), _frame(53)]
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_control_event(AudioStarted(session_id=23))
            for frame in prefix:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self.assertEqual(calls, [("down", ("ralt",))])
            self.app._on_control_event(AudioStopped(reason=0))
            self.assertEqual(calls, [("down", ("ralt",))], "纯音频松开也要等前缀")
            self._complete_ime_settle_and_preroll()
            self._flush_playback()
            self.assertEqual(calls, [("down", ("ralt",)), ("up", ("ralt",))])

        self.assertEqual(self._written(), [tuple(frame) for frame in prefix])

    def test_cancelled_preroll_thread_must_not_act_for_new_session(self):
        timers = self._use_manual_press_timers()
        calls = []
        first = [_frame(61), _frame(62), _frame(63), _frame(64)]
        second = [_frame(71), _frame(72), _frame(73)]
        started = threading.Event()
        resume = threading.Event()
        first_sleep = True

        def gated_sleep(seconds):
            nonlocal first_sleep
            if first_sleep:
                first_sleep = False
                started.set()
                self.assertTrue(resume.wait(2.0))
                return
            time.sleep(seconds)

        self.app._ime_voice_preroll_sleep = gated_sleep
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in first:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self._ime_settle_timers.pop(0).fire()
            self.assertTrue(started.wait(2.0))
            old_thread = self.app._ime_voice_preroll_thread
            old_token = self.app._ime_voice_delivery_token
            written_before_new = list(self.app._voice_audio.sink.write_calls)
            self.app._on_button_event("mic", False, event_source="hid")
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in second:
                self.app._on_pcm_frame(frame)
            # 新按下立刻独立缓存，但不得截断上一轮已确认的投递。
            self.assertIs(self.app._ime_voice_delivery_token, old_token)
            resume.set()
            old_thread.join(3.0)
            self.assertFalse(old_thread.is_alive())
            self._wait_flush_thread()
            written_after_old = self._written()
            for frame in first:
                self.assertEqual(
                    written_after_old.count(tuple(frame)),
                    1,
                    "first hold confirmed frames must each be delivered once",
                )
            self.assertFalse(
                any(tuple(frame) in written_after_old for frame in second),
                "already-queued or in-flight old audio must not include the new hold",
            )
            self.assertIn(("up", ("ralt",)), calls)
            self.assertTrue(self.app._ime_voice_capture_pending)
            self.assertGreaterEqual(len(timers), 1)
            timers.pop(0).fire()
            self._complete_ime_settle_and_preroll()
            self._flush_playback()
            self.app._on_button_event("mic", False, event_source="hid")
            self._wait_flush_thread()

        written = self._written()
        for frame in first:
            self.assertEqual(written.count(tuple(frame)), 1)
        for frame in second:
            self.assertEqual(
                written.count(tuple(frame)),
                1,
                "second hold confirmed prefix must be written completely, once",
            )
        self.assertEqual(
            calls,
            [
                ("down", ("ralt",)),
                ("up", ("ralt",)),
                ("down", ("ralt",)),
                ("up", ("ralt",)),
            ],
            "consecutive holds must pair KEY_DOWN/KEY_UP with no extra KEY_UP",
        )

    def test_new_press_while_previous_preroll_unfinished(self):
        timers = self._use_manual_press_timers()
        calls = []
        first = [_frame(81), _frame(82), _frame(83), _frame(84)]
        second = [_frame(91), _frame(92), _frame(93), _frame(94)]
        started = threading.Event()
        resume = threading.Event()
        first_sleep = True

        def gated_sleep(seconds):
            nonlocal first_sleep
            if first_sleep:
                first_sleep = False
                started.set()
                self.assertTrue(resume.wait(2.0))
                return
            time.sleep(seconds)

        self.app._ime_voice_preroll_sleep = gated_sleep
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in first:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self._ime_settle_timers.pop(0).fire()
            self.assertTrue(started.wait(2.0))
            self.app._on_button_event("mic", False, event_source="hid")
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in second:
                self.app._on_pcm_frame(frame)
            self.assertEqual(
                self.app._ime_voice_capture_samples,
                sum(len(frame) for frame in second),
                "new press must start a fresh capture, not inherit the old prefix",
            )
            resume.set()
            self._wait_preroll_thread()
            written_after_old = self._written()
            for frame in first:
                self.assertEqual(written_after_old.count(tuple(frame)), 1)
            self.assertFalse(
                any(tuple(frame) in written_after_old for frame in second)
            )
            self.assertGreaterEqual(len(timers), 1)
            timers.pop(0).fire()
            self._complete_ime_settle_and_preroll()
            self._flush_playback()
            self.app._on_button_event("mic", False, event_source="hid")
            self._wait_flush_thread()

        written = self._written()
        for frame in first:
            self.assertEqual(written.count(tuple(frame)), 1)
        for frame in second:
            self.assertEqual(
                written.count(tuple(frame)),
                1,
                "second hold confirmed prefix must be written completely, once",
            )
        self.assertEqual(
            calls,
            [
                ("down", ("ralt",)),
                ("up", ("ralt",)),
                ("down", ("ralt",)),
                ("up", ("ralt",)),
            ],
            "consecutive holds must pair KEY_DOWN/KEY_UP with no extra KEY_UP",
        )

    def test_settle_timer_start_failure_aborts_safely(self):
        timers = self._use_manual_press_timers()
        calls = []
        def boom(*_a, **_k):
            raise RuntimeError("settle start failed")
        self.app._ime_voice_settle_timer_factory = boom
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            self.app._on_pcm_frame(_frame(1))
            timers.pop(0).fire()
            self.app._on_button_event("mic", False, event_source="hid")
            self._wait_flush_thread()
        self.assertIn(("down", ("ralt",)), calls)
        self.assertIn(("up", ("ralt",)), calls)
        self.assertFalse(self.app._voice_shortcut.controller.active)
        self.assertFalse(self.app._voice_pcm_forwarding_enabled)

    def test_short_press_still_discards_and_does_not_write_cable(self):
        timers = self._use_manual_press_timers()
        clock = [10.0]
        from motedeck import voice_gesture
        self.app._voice_gesture = voice_gesture.VoiceGestureLatch(
            clock=lambda: clock[0]
        )
        calls = []
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            self.app._on_pcm_frame(_frame(9))
            clock[0] += 0.05
            self.app._on_button_event("mic", False, event_source="hid")
            self._fire_press_timers(timers)
        self.assertEqual(calls, [])
        self.assertEqual(self._written(), [])


class _BlockingPlaybackSink:
    """Writes only when the test opens the gate; records an ordered timeline."""

    def __init__(self):
        self.write_calls = []
        self.timeline = []
        self.closed = False
        self.close_calls = 0
        self._gate = threading.Event()
        self._write_started = threading.Event()
        self.timed_out = threading.Event()

    def allow(self):
        self._gate.set()

    def write(self, samples):
        self._write_started.set()
        self.timeline.append(("write_wait", tuple(samples)))
        if not self._gate.wait(3.0):
            self.timed_out.set()
            raise TimeoutError("blocking sink was not released")
        self.write_calls.append(samples)
        self.timeline.append(("written", tuple(samples)))

    def close(self):
        self.close_calls += 1
        self.closed = True


class ImeVoiceDeliveryReviewBTests(_ImeVoiceSimulationTiming, _app_wiring.VoiceRemoteMicrophoneModeTests):
    """Additional simulation coverage for flush-before-KEY_UP and Reviewer B."""

    def _written(self):
        return [tuple(frame) for frame in self.app._voice_audio.sink.write_calls]

    def _wait_flush(self, timeout=3.0):
        flush = getattr(self.app, "_ime_voice_flush_thread", None)
        if flush is not None and flush.is_alive():
            flush.join(timeout)
            self.assertFalse(flush.is_alive())

    def _release_while_sink_blocked(self):
        # Advance the fixture's tail without joining the flush that needs the
        # test thread to open the sink gate.
        with patch.object(self, "_wait_ime_output_flush", self._fire_ime_release_tail_timers):
            self.app._on_button_event("mic", False, event_source="hid")

    def _finish_blocked_write(self, sink):
        sink.allow()
        thread = self.app._ime_voice_preroll_thread
        if thread is not None:
            thread.join(3.0)
            self.assertFalse(thread.is_alive(), "preroll did not finish after opening the sink")
        self._fire_ime_release_tail_timers()
        self._wait_flush()

    def test_key_up_waits_for_blocking_sink_writes(self):
        sink = _BlockingPlaybackSink()
        self.app._voice_audio.sink = sink
        timers = self._use_manual_press_timers()
        calls = []
        prefix = [_frame(11), _frame(12), _frame(13), _frame(14)]
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            try:
                self.app._on_button_event("mic", True, event_source="hid")
                for frame in prefix:
                    self.app._on_pcm_frame(frame)
                timers.pop(0).fire()
                self._ime_settle_timers.pop(0).fire()
                self.assertTrue(sink._write_started.wait(2.0))
                self._release_while_sink_blocked()
                self.assertFalse(sink.timed_out.is_set())
                self.assertNotIn(("up", ("ralt",)), calls)
                self.assertEqual(sink.write_calls, [])
            finally:
                self._finish_blocked_write(sink)
            self.assertIn(("up", ("ralt",)), calls)
        for frame in prefix:
            self.assertIn(tuple(frame), self._written())

    def test_blocking_sink_is_released_when_start_assertion_fails(self):
        sink = _BlockingPlaybackSink()
        with patch(f"{__name__}._BlockingPlaybackSink", return_value=sink), \
                patch.object(sink._write_started, "wait", return_value=False):
            with self.assertRaisesRegex(AssertionError, "False is not true"):
                self.test_key_up_waits_for_blocking_sink_writes()
        self.assertTrue(sink._gate.is_set())
        self.assertFalse(sink.timed_out.is_set())
        preroll = self.app._ime_voice_preroll_thread
        self.assertTrue(preroll is None or not preroll.is_alive())
        down_patch, up_patch = self._patch_voice_keys([])
        with down_patch, up_patch:
            self.app._on_button_event("mic", False, event_source="hid")
            self._wait_flush()

    def test_audio_stopped_while_hid_held_does_not_end_hold(self):
        timers = self._use_manual_press_timers()
        calls = []
        prefix = [_frame(21), _frame(22), _frame(23), _frame(24)]
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in prefix:
                self.app._on_pcm_frame(frame)
            timers.pop(0).fire()
            self.assertEqual(calls, [("down", ("ralt",))])
            self.app._on_control_event(AudioStopped())
            self._complete_ime_settle_and_preroll()
            self.assertNotIn(("up", ("ralt",)), calls)
            self.assertTrue(self.app._voice_shortcut.controller.active)
            self.app._on_pcm_frame(_frame(25))
            self.app._on_button_event("mic", False, event_source="hid")
            self._wait_flush()
        self.assertIn(("up", ("ralt",)), calls)
        self.assertFalse(self.app._voice_shortcut.controller.active)

    def test_classify_ring_keeps_start_when_delay_is_500ms(self):
        self.app._config.setdefault("button_double_click_interval_ms", {})["mic"] = 500
        self.app._apply_double_click_interval()
        timers = self._use_manual_press_timers()
        calls = []
        frames = [_frame(30 + index, samples=250) for index in range(32)]
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            for frame in frames:
                self.app._on_pcm_frame(frame)
            self.assertGreaterEqual(self.app._ime_voice_capture_samples, 8000)
            self.assertEqual(tuple(self.app._ime_voice_capture_frames[0]), tuple(frames[0]))
            timers.pop(0).fire()
            self._complete_ime_settle_and_preroll()
            self.app._on_button_event("mic", False, event_source="hid")
            self._wait_flush()
        self.assertIn(tuple(frames[0]), self._written())

    def test_saved_voice_delay_400ms_and_500ms_applied_on_reconstruct(self):
        latch = self.app._voice_gesture
        from motedeck import voice_gesture as _voice_gesture
        for delay_ms, release_s in ((400, 0.300), (500, 0.400)):
            self.app._config.setdefault("button_double_click_interval_ms", {})["mic"] = delay_ms
            self.app._voice_gesture = type(latch)(
                tap_max_seconds=self.app._voice_tap_max_seconds()
            )
            self.app._apply_double_click_interval()
            self.assertGreaterEqual(self.app._voice_gesture._tap_max_seconds, delay_ms / 1000.0)
            clock = [10.0]
            gesture = type(latch)(
                tap_max_seconds=self.app._voice_tap_max_seconds(),
                clock=lambda: clock[0],
            )
            gesture.on_press()
            clock[0] += release_s
            decision = gesture.on_release()
            self.assertEqual(
                decision,
                _voice_gesture.VoiceGestureDecision.LATCH,
                f"release at {release_s*1000:.0f}ms must stay short after saving {delay_ms}ms",
            )

    def test_classify_timer_start_failure_is_fail_closed(self):
        self.app._voice_delayed_press_timer_factory = lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom"))
        calls = []
        down_patch, up_patch = self._patch_voice_keys(calls)
        with down_patch, up_patch:
            self.app._on_button_event("mic", True, event_source="hid")
            self.assertEqual(calls, [])
            self.assertFalse(self.app._voice_shortcut.controller.active)
            self.assertFalse(self.app._voice_pcm_forwarding_enabled)



    def test_consecutive_long_presses_write_each_prefix_once_with_paired_keys(self):
        """Blocking sink + timeline: second prefix is written after the first KEY_UP."""
        self._check_consecutive_presses(preroll_running=False)

    def test_consecutive_long_presses_release_while_preroll_is_running(self):
        self._check_consecutive_presses(preroll_running=True)

    def _check_consecutive_presses(self, *, preroll_running):
        sink = _BlockingPlaybackSink()
        self.app._voice_audio.sink = sink
        release_returned = threading.Event()
        pacing_started = threading.Event()
        if preroll_running:
            def hold_preroll(_seconds):
                pacing_started.set()
                release_returned.wait(2.0)

            self.app._ime_voice_min_preroll_seconds = 0.0
            self.app._ime_voice_preroll_sleep = hold_preroll
        timers = self._use_manual_press_timers()
        calls = []
        first = [_frame(81), _frame(82), _frame(83), _frame(84)]
        second = [_frame(91), _frame(92), _frame(93), _frame(94)]
        down_patch, up_patch = self._patch_voice_keys(calls)
        flush = self.app._voice_audio.flush

        def trace_flush(reason):
            result = flush(reason)
            sink.timeline.append(("flush", result.completed, result.error))
            return result

        def trace_key(direction, send):
            def capture(tokens):
                sink.timeline.append((direction, tokens))
                return send(tokens)
            return capture

        with down_patch as key_down, up_patch as key_up, \
                patch.object(self.app._voice_audio, "flush", side_effect=trace_flush):
            key_down.side_effect = trace_key("down", key_down.side_effect)
            key_up.side_effect = trace_key("up", key_up.side_effect)
            try:
                self.app._on_button_event("mic", True, event_source="hid")
                for frame in first:
                    self.app._on_pcm_frame(frame)
                timers.pop(0).fire()
                self._ime_settle_timers.pop(0).fire()
                self.assertTrue(sink._write_started.wait(2.0))
                preroll = self.app._ime_voice_preroll_thread
                self.assertIsNotNone(preroll)
                if preroll_running:
                    self.assertTrue(pacing_started.wait(2.0))
                    self.assertTrue(preroll.is_alive())
                else:
                    preroll.join(1.0)
                    self.assertFalse(preroll.is_alive())
                self._release_while_sink_blocked()
                release_returned.set()
                self.app._on_button_event("mic", True, event_source="hid")
                for frame in second:
                    self.app._on_pcm_frame(frame)
                self.assertEqual(
                    list(map(tuple, self.app._ime_voice_capture_frames)),
                    list(map(tuple, second)),
                )
                self.assertFalse(sink.timed_out.is_set())
                self.assertEqual(
                    calls,
                    [("down", ("ralt",))],
                    "must not KEY_UP before first prefix is written",
                )
                self.assertEqual(sink.write_calls, [])
            finally:
                release_returned.set()
                self._finish_blocked_write(sink)
            written_after_first = [tuple(frame) for frame in sink.write_calls]
            for frame in first:
                self.assertEqual(written_after_first.count(tuple(frame)), 1)
            self.assertFalse(
                any(tuple(frame) in written_after_first for frame in second)
            )
            self.assertEqual(calls, [("down", ("ralt",)), ("up", ("ralt",))])
            self.assertGreaterEqual(len(timers), 1)
            timers.pop(0).fire()
            self._complete_ime_settle_and_preroll()
            self.app._on_button_event("mic", False, event_source="hid")
            self._wait_flush()

        written = [tuple(frame) for frame in sink.write_calls]
        for frame in first + second:
            self.assertEqual(written.count(tuple(frame)), 1)
        self.assertEqual(
            calls,
            [
                ("down", ("ralt",)),
                ("up", ("ralt",)),
                ("down", ("ralt",)),
                ("up", ("ralt",)),
            ],
        )
        up_index = sink.timeline.index(("up", ("ralt",)))
        flush_index = sink.timeline.index(("flush", True, None))
        second_down_index = sink.timeline.index(("down", ("ralt",)), up_index + 1)
        self.assertLess(flush_index, up_index)
        self.assertLess(up_index, second_down_index)
        first_written = [
            event[1] for event in sink.timeline[:flush_index] if event[0] == "written"
        ]
        second_written = [
            event[1] for event in sink.timeline[up_index:] if event[0] == "written"
        ]
        self.assertEqual(first_written, [tuple(frame) for frame in first])
        self.assertEqual(second_written, [tuple(frame) for frame in second])
