"""Remote source-boundary and real application-entry tests; no hardware claim."""
import array
import queue
import threading
import unittest
from unittest import mock

from motedeck import app_voice_config, ime_capture_switch, realtime_rc003
from motedeck.atvv_session import AudioStarted, AudioStopped, MicButtonPressed
from motedeck.mobile_controller.windows.voice import VoiceError


class _ManualThread:
    def __init__(self, **kwargs):
        self.target = kwargs["target"]

    def start(self):
        pass


class _Job:
    def __init__(self):
        self.closed, self.retry = threading.Event(), threading.Event()
        self.cancelled = threading.Event()
        self.events = queue.SimpleQueue()
        self.pcm, self.ends = [], []
        self.cleanup_pending = False
        self.audio_summary = {"source_kind": "rc003", "drained": False}
        self.reject_write = None

    def write(self, pcm):
        if self.reject_write:
            raise VoiceError(self.reject_write)
        self.pcm.append(pcm)

    def end(self, *, cancel):
        self.ends.append(cancel)
        if cancel:
            self.cancelled.set()


class _Core:
    def __init__(self):
        self.jobs, self.calls = [], []

    def begin(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        job = _Job()
        self.jobs.append(job)
        return job


class SourceBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.core = _Core()
        self.actions, self.states = [], []
        self.now = [0.0]
        self.adapter = realtime_rc003.RC003RealtimeAdapter(
            self.core, admitted=lambda: True,
            mic_open=lambda: self.actions.append("open"),
            mic_close=lambda: self.actions.append("close"),
            status=lambda *event: self.states.append(event),
            clock=lambda: self.now[0], thread_factory=_ManualThread,
        )

    def begin(self, **kwargs):
        self.adapter.begin(press_owner=object(), ble_generation=3, **kwargs)
        return self.core.jobs[-1]

    def test_uses_same_core_and_opens_only_after_ready(self):
        job = self.begin()
        self.assertEqual(self.core.calls[0][0][:2], ("rc003", "current"))
        self.assertEqual(self.core.calls[0][1], {"allow_preroll": True})
        self.assertEqual(self.actions, [])
        job.events.put(("voice_ready", None))
        self.adapter.poll()
        self.assertEqual(self.actions, ["open"])

    def test_decoded_preroll_is_immutable_and_chunked_without_sample_loss(self):
        frame = array.array("h", range(1001))
        expected = frame.tobytes()
        job = self.begin(preroll=(frame,))
        frame[0] = 32767
        self.assertEqual(b"".join(job.pcm), expected)
        self.assertEqual(list(map(len, job.pcm)), [1920, 82])
        self.assertEqual(self.adapter.source_samples, 1001)

    def test_release_keeps_final_pcm_until_ordered_audio_stop(self):
        job = self.begin(already_started=True)
        self.adapter.write([1, 2])
        self.adapter.release()
        self.assertEqual(job.ends, [])
        self.assertTrue(self.adapter.write([3]))
        self.adapter.device_stopped(physical_down=False)
        self.assertEqual(job.ends, [False])
        self.assertEqual(b"".join(job.pcm), array.array("h", [1, 2, 3]).tobytes())
        self.assertFalse(self.adapter.write([4]))
        self.adapter.device_stopped(physical_down=False)
        self.assertEqual(job.ends, [False])

    def test_missing_audio_stop_cancels_instead_of_reporting_complete(self):
        job = self.begin(already_started=True)
        self.adapter.write([7])
        self.adapter.release()
        self.now[0] = realtime_rc003.SOURCE_STOP_TIMEOUT
        self.adapter.poll()
        self.assertEqual(job.ends, [True])
        self.assertIn(("voice_error", "voice_source_end_unconfirmed"), self.states)
        self.assertFalse(self.adapter.write([8]))

    def test_cancel_drops_tail_and_can_cancel_after_normal_end(self):
        job = self.begin(already_started=True)
        self.adapter.device_stopped(physical_down=False)
        self.adapter.cancel()
        self.assertEqual(job.ends, [False, True])
        self.assertFalse(self.adapter.write([7]))
        job.events.put(("voice_done", None))
        self.adapter.poll()
        self.assertNotIn(("voice_done", None), self.states)

    def test_device_stream_stop_is_not_release_of_a_still_held_ptt(self):
        job = self.begin(already_started=True)
        self.adapter.device_stopped(physical_down=True)
        self.assertEqual(job.ends, [])
        self.adapter.device_started()
        self.adapter.write([9])
        self.adapter.release()
        self.assertEqual(job.ends, [])
        self.adapter.device_stopped(physical_down=False)
        self.assertEqual(job.ends, [False])

    def test_release_after_already_observed_source_stop_finishes_immediately(self):
        job = self.begin(already_started=True)
        self.adapter.write([9])
        self.adapter.device_stopped(physical_down=True)
        self.adapter.release()
        self.assertEqual(job.ends, [False])
        self.assertIsNone(self.adapter.stop_deadline)

    def test_ready_after_early_release_cannot_reopen_microphone(self):
        job = self.begin()
        self.adapter.release()
        job.events.put(("voice_ready", None))
        self.adapter.poll()
        self.assertNotIn("open", self.actions)
        self.assertEqual(job.ends, [False])

    def test_preroll_overflow_is_cancellation_not_silent_drop(self):
        job = self.begin()
        job.reject_write = "voice_playback_backlog"
        self.assertFalse(self.adapter.write([1]))
        self.assertEqual(job.ends, [True])
        self.assertEqual(self.adapter.source_samples, 0)
        self.assertIn(("voice_error", "voice_playback_backlog"), self.states)

    def test_failed_microphone_close_cancels(self):
        job = self.begin(already_started=True)
        self.adapter.mic_close = mock.Mock(side_effect=RuntimeError("closed"))
        self.adapter.release()
        self.assertEqual(job.ends, [True])
        self.assertIn(("voice_error", "voice_source_close_failed"), self.states)

    def test_core_error_retains_cleanup_owner_and_closes_source(self):
        job = self.begin(already_started=True)
        job.cleanup_pending = True
        job.events.put(("voice_error", "voice_cleanup_unconfirmed"))
        self.adapter.poll()
        self.assertFalse(self.adapter.closed)
        self.assertTrue(self.adapter.cancelled)
        self.assertIn("close", self.actions)
        job.closed.set()
        self.adapter.poll()
        self.assertTrue(self.adapter.closed)
        self.assertEqual([kind for kind, _ in self.states].count("closed"), 1)

    def test_core_already_closed_as_cancelled_never_reports_normal_done(self):
        job = self.begin()
        job.cancelled.set()
        job.events.put(("voice_done", None))
        job.closed.set()
        self.adapter.poll()
        self.assertTrue(self.adapter.cancelled)
        self.assertNotIn(("voice_done", None), self.states)
        self.assertIn(("voice_error", "voice_cancelled"), self.states)

    def test_real_watcher_uses_nonreentrant_application_lock_without_deadlock(self):
        owner_lock = threading.Lock()
        ready, closed = threading.Event(), threading.Event()
        core = _Core()
        adapter = realtime_rc003.RC003RealtimeAdapter(
            core, admitted=lambda: True, mic_open=lambda: None, mic_close=lambda: None,
            status=lambda kind, _payload: (ready.set() if kind == "voice_ready" else
                                           closed.set() if kind == "closed" else None),
            lock=owner_lock,
        )
        with owner_lock:
            adapter.begin(press_owner=object(), ble_generation=1)
            core.jobs[0].events.put(("voice_ready", None))
        try:
            self.assertTrue(ready.wait(1))
            with owner_lock:
                adapter.cancel()
                core.jobs[0].closed.set()
            self.assertTrue(closed.wait(1))
        finally:
            core.jobs[0].closed.set()


# These tests exercise the real public application callbacks and the actual
# mixins; only native output and the shared core's hardware session are fake.
from . import test_app_wiring as wiring


class ApplicationEntryTests(wiring._AppWiringTestCase):
    def setUp(self):
        super().setUp()
        self.qa = mock.patch.dict("os.environ", {"CLICKPILOT_REALTIME_DICTATION_QA": "1"})
        self.qa.start()
        self.addCleanup(self.qa.stop)
        self.core = _Core()
        self.app._realtime_rc003_core = self.core
        self.app._ble_session.dropped_event_count = 0
        wiring._stamp_voice_key(self.app._config, 1,
                                name=wiring.config.WETYPE_VOICE_KEY_NAME,
                                source=wiring.config.VOICE_INPUT_SOURCE_REMOTE)
        wiring.config.save_config(self.app._config_path, self.app._config)
        self.app._config_mtime_ns = self.app._settings_file_mtime_ns(self.app._config_path)
        self.guard = mock.Mock()
        self.app._voice_shortcut.phone_voice_guard = self.guard
        adapter_type = realtime_rc003.RC003RealtimeAdapter
        self.manual = mock.patch.object(
            realtime_rc003, "RC003RealtimeAdapter",
            side_effect=lambda *args, **kwargs: adapter_type(*args, **kwargs, thread_factory=_ManualThread),
        )
        self.manual.start()
        self.addCleanup(self.manual.stop)

    def tearDown(self):
        for job in self.core.jobs:
            job.closed.set()
        super().tearDown()

    def test_real_ptt_pcm_and_atvv_stop_use_shared_core_without_old_output(self):
        app = self.app
        with mock.patch.object(app._voice_shortcut, "apply") as legacy_key, \
                mock.patch.object(app._voice_audio, "open") as legacy_output:
            app._on_button_event("mic", True)
            self.assertEqual(len(self.core.jobs), 1)
            self.assertEqual(self.core.calls[0][0][1], "rc003:1")
            job = self.core.jobs[0]
            job.events.put(("voice_ready", None))
            app._realtime_rc003.poll()
            app._on_control_event(AudioStarted(session_id=1))
            app._on_pcm_frame([10, 20], _ble_generation=app._ble_callback_generation)
            app._on_button_event("mic", False)
            self.assertEqual(job.ends, [])
            app._on_pcm_frame([30], _ble_generation=app._ble_callback_generation)
            app._on_control_event(AudioStopped())
            self.assertEqual(job.ends, [False])
            self.assertEqual(b"".join(job.pcm), array.array("h", [10, 20, 30]).tobytes())
            legacy_key.assert_not_called()
            legacy_output.assert_not_called()
            self.guard.claim.assert_not_called()

    def test_atvv_only_ptt_and_duplicate_trigger_share_one_core_job(self):
        app = self.app
        app._on_control_event(MicButtonPressed())
        self.assertEqual(len(self.core.jobs), 1)
        app._on_control_event(AudioStarted(session_id=2))
        app._on_control_event(MicButtonPressed())
        app._on_pcm_frame([1, 2])
        app._on_control_event(AudioStopped())
        self.assertEqual(len(self.core.jobs), 1)
        self.assertEqual(self.core.jobs[0].ends, [False])

    def _schedule_previous_route_restore(self):
        snapshot = ime_capture_switch.CaptureSnapshot(
            cable_endpoint="test-cable", restore_roles={123: {"console"}},
        )
        self.app._ime_capture_snapshot = snapshot
        with mock.patch.object(app_voice_config.threading, "Timer", side_effect=
                               lambda _seconds, callback: wiring._ManualTimer(callback)) as timer:
            self.assertTrue(self.app._defer_ime_capture_restore_locked())
        self.assertEqual(timer.call_args.args[0], 2.0)
        return snapshot, self.app._ime_capture_restore_timer

    def _restore_previous_route(self, timer):
        restore = type(self.app)._restore_ime_capture_switch_locked.__get__(self.app)
        result = ime_capture_switch.ProcessSwitchResult(123, "qa", True, "ok", (("console", "ok"),))
        with mock.patch.object(self.app, "_restore_ime_capture_switch_locked", restore), \
                mock.patch.object(ime_capture_switch, "restore_ime_capture",
                                  return_value=([123], [], [result])):
            timer.fire()

    def test_restore_wait_rejects_current_gesture_even_after_callback_succeeds(self):
        app = self.app
        snapshot, timer = self._schedule_previous_route_restore()
        with mock.patch.object(app._voice_mode_toast, "show") as toast, \
                mock.patch.object(app._voice_shortcut, "apply") as legacy_key, \
                mock.patch.object(app._voice_audio, "open") as legacy_output:
            app._on_button_event("mic", True)
            owner = app._voice_press_snapshot.owner
            app._on_control_event(MicButtonPressed())
            app._on_button_event("mic", True)
            app._on_pcm_frame([42])
            toast.assert_called_once()
            self.assertIn("上一段仍在收尾", toast.call_args.args[0])
            self.assertIs(app._ime_capture_snapshot, snapshot)
            self.assertIs(app._ime_capture_restore_timer, timer)
            self.assertEqual(self.core.jobs, [])
            self._restore_previous_route(timer)
            self.assertIsNone(app._ime_capture_snapshot)
            self.assertIsNone(app._ime_capture_restore_timer)
            app._on_control_event(MicButtonPressed())
            app._on_button_event("mic", True)
            self.assertEqual(self.core.jobs, [])
            app._on_button_event("mic", False)
            app._on_button_event("mic", True)
            self.assertIsNot(app._voice_press_snapshot.owner, owner)
            self.assertEqual(len(self.core.jobs), 1)
            self.assertEqual(self.core.jobs[0].pcm, [])
            legacy_key.assert_not_called()
            legacy_output.assert_not_called()

    def test_restore_failure_keeps_route_debt_and_rejects_old_ble_callback(self):
        app = self.app
        snapshot, timer = self._schedule_previous_route_restore()
        old_generation = app._ble_callback_generation
        with mock.patch.object(app, "_restore_ime_capture_switch_locked", return_value=False):
            app._on_control_event(MicButtonPressed(), _ble_generation=old_generation)
            self.assertIsNotNone(app._voice_press_snapshot.owner)
            timer.fire()
        self.assertIs(app._ime_capture_snapshot, snapshot)
        self.assertFalse(app._accept_ble_events)
        self.assertGreater(app._ble_callback_generation, old_generation)
        app._on_control_event(MicButtonPressed(), _ble_generation=old_generation)
        self.assertEqual(self.core.jobs, [])

    def test_cancelled_restore_does_not_release_route_or_admit_new_gesture(self):
        app = self.app
        snapshot, timer = self._schedule_previous_route_restore()
        app._config["voice_cycle_toast_theme"] = wiring.config.VOICE_CYCLE_TOAST_OFF
        with mock.patch.object(app._voice_mode_toast, "show") as toast, \
                mock.patch.object(app, "_restore_ime_capture_switch_locked", return_value=False) as restore:
            app._on_button_event("mic", True)
            app._cancel_deferred_ime_capture_restore_locked()
            timer.callback()
            restore.assert_not_called()
            self.assertIs(app._ime_capture_snapshot, snapshot)
            app._on_button_event("mic", False)
            app._on_button_event("mic", True)
            self.assertEqual(self.core.jobs, [])
            toast.assert_not_called()

    def test_notice_failure_does_not_admit_or_repeat_rejected_press(self):
        app = self.app
        self._schedule_previous_route_restore()
        with mock.patch.object(app._voice_mode_toast, "show", side_effect=RuntimeError) as toast:
            app._on_button_event("mic", True)
            app._on_control_event(MicButtonPressed())
            toast.assert_called_once()
        self.assertEqual(self.core.jobs, [])

    def test_delayed_classifier_cannot_restart_rejected_press_after_restore(self):
        app = self.app
        timers = self._enable_tap_classifier()
        app._on_button_event("mic", True)
        classifier = timers.pop(0)
        _snapshot, restore_timer = self._schedule_previous_route_restore()
        with mock.patch.object(app._voice_mode_toast, "show") as toast:
            classifier.fire()
            toast.assert_called_once()
            self.assertEqual(self.core.jobs, [])
            self._restore_previous_route(restore_timer)
            classifier.callback()
            self.assertEqual(self.core.jobs, [])

    def test_input_shutdown_revokes_real_candidate_and_rejects_stale_pcm(self):
        app = self.app
        app._on_button_event("mic", True)
        job = self.core.jobs[0]
        generation = app._ble_callback_generation
        app._invalidate_ime_voice_release_intents_locked()
        app._on_pcm_frame([99], _ble_generation=generation)
        self.assertEqual(job.ends, [True])
        self.assertEqual(job.pcm, [])

    def test_forced_stop_reaches_job_after_source_end(self):
        app = self.app
        app._on_control_event(MicButtonPressed())
        app._on_control_event(AudioStarted(session_id=4))
        app._on_control_event(AudioStopped())
        job = self.core.jobs[0]
        app._force_voice_hold_release_locked("QA emergency", reconnect=False)
        self.assertEqual(job.ends, [False, True])

    def test_atvv_first_then_physical_adoption_releases_same_job(self):
        app = self.app
        with mock.patch.object(app._voice_shortcut, "apply") as legacy_key:
            app._on_control_event(MicButtonPressed())
            app._on_control_event(AudioStarted(session_id=5))
            app._on_button_event("mic", True)
            candidate = app._realtime_rc003
            self.assertIs(candidate.press_owner, app._voice_press_snapshot.owner)
            app._on_pcm_frame([1])
            app._on_button_event("mic", False)
            self.assertTrue(candidate.released)
            app._on_pcm_frame([2])
            app._on_control_event(AudioStopped())
            self.assertEqual(self.core.jobs[0].ends, [False])
            legacy_key.assert_not_called()

    def test_old_job_cannot_close_or_open_replacement_ble_session(self):
        app = self.app
        app._on_button_event("mic", True)
        candidate, job = app._realtime_rc003, self.core.jobs[0]
        replacement = wiring._FakeBleSession()
        app._ble_session = replacement
        app._ble_callback_generation += 1
        job.events.put(("voice_ready", None))
        candidate.poll()
        self.assertTrue(candidate.cancelled)
        app._on_pcm_frame([99], _ble_generation=app._ble_callback_generation)
        job.closed.set()
        candidate.poll()
        self.assertEqual(replacement.mic_open_calls, 0)
        self.assertEqual(replacement.mic_close_calls, 0)
        self.assertEqual(job.pcm, [])

    def test_transport_drop_cannot_be_reported_as_complete_decoded_pcm(self):
        app = self.app
        app._on_button_event("mic", True)
        app._on_control_event(AudioStarted(session_id=6))
        app._on_pcm_frame([1])
        app._ble_session.dropped_event_count += 1
        app._on_pcm_frame([2])
        app._on_control_event(AudioStopped())
        self.assertEqual(self.core.jobs[0].ends, [True])
        self.assertEqual(self.core.jobs[0].pcm, [array.array("h", [1]).tobytes()])

    def _enable_tap_classifier(self):
        app = self.app
        app._config["voice_cycle_short_press"] = True
        wiring.config.save_config(app._config_path, app._config)
        app._config_mtime_ns = app._settings_file_mtime_ns(app._config_path)
        app._voice_shortcut_press_delay_enabled = (
            type(app)._voice_shortcut_press_delay_enabled.__get__(app, type(app)))
        # The manual timer advances the physical clock to the threshold. Host
        # scheduling must not advance it before the test fires that timer.
        event_time = app._voice_clock_now()
        app._voice_event_clock = lambda: event_time + self._voice_clock_offset
        return self._use_manual_press_timers()

    def test_classifier_keeps_preroll_then_routes_confirmed_hold_to_core(self):
        timers = self._enable_tap_classifier()
        app = self.app
        app._on_button_event("mic", True)
        app._on_pcm_frame([10, 20])
        self.assertEqual(self.core.jobs, [])
        while timers:
            timers.pop(0).fire()
        self.assertEqual(len(self.core.jobs), 1)
        app._on_pcm_frame([30])
        self.assertEqual(b"".join(self.core.jobs[0].pcm), array.array("h", [10, 20, 30]).tobytes())

    def test_short_tap_never_starts_shared_native_job(self):
        timers = self._enable_tap_classifier()
        app = self.app
        app._on_button_event("mic", True)
        app._on_pcm_frame([10])
        app._on_button_event("mic", False)
        while timers:
            timers.pop(0).fire()
        self.assertEqual(self.core.jobs, [])


if __name__ == "__main__":
    unittest.main()
