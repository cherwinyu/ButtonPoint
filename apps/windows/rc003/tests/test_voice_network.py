"""Regression coverage for the WeType preflight with isolated device boundaries."""

import io
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError

from motedeck import app_profiles, config, voice_gesture, voice_network, win32_input
from motedeck import voice_setup_verification
from motedeck.atvv_session import AudioStarted, AudioStopped, MicButtonPressed

from . import test_app_wiring as wiring


State = voice_network.VoiceNetwork


class ConnectivityEvidenceTests(unittest.TestCase):
    def test_windows_combines_ipv4_and_ipv6_and_only_reports_portal_without_internet(self):
        manager = mock.Mock()
        manager.GetNetworks.return_value = [mock.Mock()]
        manager.GetNetworks.return_value[0].GetName.return_value = "test network"
        with mock.patch.object(voice_network, "_windows_reports_portal", return_value=True):
            for flags, expected in [(0, State.OFFLINE), (0x20, State.PORTAL), (0x400, State.ONLINE)]:
                with self.subTest(flags=flags):
                    manager.GetConnectivity.return_value = flags
                    self.assertIs(voice_network._read_windows_network(manager)[0], expected)

    def test_probe_evidence_and_system_status_have_distinct_meanings(self):
        timeout = voice_network._ProbeFailure.TRANSPORT
        for system, samples, expected in [
            (State.ONLINE, (), State.ONLINE),
            (State.ONLINE, (None, None, None), State.ONLINE),
            (State.ONLINE, (0.03, None, None), State.ONLINE),
            (State.ONLINE, (0.03, timeout, timeout), State.WEAK),
            (State.ONLINE, (timeout, timeout, timeout), State.WEAK),
            (State.UNKNOWN, (timeout, timeout, timeout), State.UNKNOWN),
            (State.ONLINE, (0.6, 0.65, 0.7), State.WEAK),
            (State.ONLINE, (0.2, 0.8, 0.2), State.ONLINE),
            (State.UNKNOWN, (None, None), State.UNKNOWN),
            (State.UNKNOWN, (0.2,), State.ONLINE),
            (State.PORTAL, (0.2,), State.PORTAL),
            (State.OFFLINE, (0.2,), State.OFFLINE),
        ]:
            with self.subTest(system=system, samples=samples):
                self.assertIs(voice_network._network_decision(system, samples), expected)

    def test_network_switch_and_resume_discard_probe_results(self):
        monitor = voice_network.VoiceNetworkMonitor()
        with mock.patch.object(voice_network.time, "monotonic", return_value=100.0) as clock:
            monitor._publish(State.ONLINE, ("first",))
            monitor._probe_at = 100.0
            timeout = voice_network._ProbeFailure.TRANSPORT
            monitor._samples.extend([timeout, timeout, 0.1])
            self.assertIs(monitor.current(), State.WEAK)
            old_generation = monitor._generation
            with mock.patch.object(voice_network.threading, "Thread") as worker:
                monitor._publish(State.ONLINE, ("second",))
                worker.return_value.start.assert_called_once()
            self.assertGreater(monitor._generation, old_generation)
            self.assertIs(monitor.current(), State.ONLINE)
            with mock.patch.object(voice_network, "_probe_latency", return_value=0.7):
                monitor._probe(old_generation)
            self.assertEqual(list(monitor._samples), [])
            clock.return_value = 103.0
            self.assertIs(monitor.current(), State.UNKNOWN)

    def test_https_probe_sends_head_without_body_or_redirect(self):
        opener = mock.Mock()
        opener.open.side_effect = HTTPError("https://z.weixin.qq.com/", 405, "", {}, io.BytesIO())
        with mock.patch.object(voice_network, "build_opener", return_value=opener):
            self.assertIsInstance(voice_network._probe_latency(), float)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "HEAD")
        self.assertIsNone(request.data)
        self.assertEqual(request.header_items(), [])
        self.assertIsNone(voice_network._NoRedirect().redirect_request(
            request, None, 302, "", {}, "https://elsewhere.invalid/",
        ))

    def test_probe_distinguishes_timeout_from_web_or_proxy_refusal(self):
        reply = mock.Mock()
        with mock.patch.object(voice_network, "build_opener", return_value=reply):
            reply.open.side_effect = URLError(TimeoutError())
            self.assertIs(voice_network._probe_latency(), voice_network._ProbeFailure.TRANSPORT)
            reply.open.side_effect = URLError(OSError("proxy refused connection"))
            self.assertIsNone(voice_network._probe_latency())
            reply.open.side_effect = HTTPError("https://z.weixin.qq.com/", 403, "", {}, io.BytesIO())
            self.assertIsNone(voice_network._probe_latency())


class WeTypePreflightTests(wiring._AppWiringTestCase):
    def setUp(self):
        super().setUp()
        self.app._config = config.update_voice_key_config(
            self.app._config, 1, provider=config.VOICE_PROVIDER_WETYPE,
        )
        self.app._config["voice_hotkey_source"] = config.VOICE_HOTKEY_SOURCE_MANUAL
        self.app._voice_network_monitor = mock.Mock()
        self.app._voice_network_toast = mock.Mock()
        self.app._switch_voice_tsf_locked = mock.Mock()
        self.app._begin_ime_voice_delivery_locked = mock.Mock(return_value=True)
        self.monitor = self.app._voice_network_monitor
        self.timer_factory = self._patch(voice_network.threading, "Timer")
        self.down = self._patch(win32_input, "send_voice_key_combo_down")
        self.up = self._patch(win32_input, "send_voice_key_combo_up")

    def _patch(self, target, name):
        patcher = mock.patch.object(target, name)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _press_snapshot(self, *, classify=False):
        self.app._voice_mic_gesture_active = True
        self.app._voice_press_snapshot = voice_gesture.VoicePressSnapshot(
            down_at=self.app._voice_clock_now(),
            policy=voice_gesture.VoiceTapPolicy(classify, 0.2),
        )
        return self.app._voice_press_snapshot

    def test_offline_and_portal_do_not_route_open_or_activate(self):
        for state in (State.OFFLINE, State.PORTAL):
            with self.subTest(state=state):
                self.monitor.current.return_value = state
                press = self._press_snapshot()
                voice_setup_verification.observe_press(self.app, press)
                with mock.patch.object(self.app._voice_audio, "open") as audio_open:
                    self.assertFalse(self.app._handle_mic_button_pressed())
                audio_open.assert_not_called()
                self.app._switch_voice_tsf_locked.assert_not_called()
                self.down.assert_not_called()
                self.up.assert_not_called()
                self.assertEqual(self.app._ime_capture_events, [])
                self.assertEqual(self.app._ble_session.mic_open_calls, 0)
                self.assertEqual(self.app._runtime_voice_network_notice, state.value)
                evidence = voice_setup_verification.snapshot(self.app)
                self.assertEqual(evidence.stage, voice_setup_verification.NETWORK_BLOCKED)

    def test_offline_short_tap_cancels_classifier_without_showing_network_error(self):
        self.monitor.current.return_value = State.OFFLINE
        press = self._press_snapshot(classify=True)
        timers = []
        def timer(_delay, callback):
            instance = wiring._ManualTimer(callback)
            timers.append(instance)
            return instance
        self.app._voice_delayed_press_timer_factory = timer
        self.assertTrue(self.app._handle_mic_button_pressed())
        press.release(press.down_at + 0.05)
        self.assertTrue(self.app._release_voice_shortcut_edge_locked("physical release"))
        timers[0].fire()
        self.app._voice_network_toast.show.assert_not_called()
        self.down.assert_not_called()
        self.assertNotIn("switch", self.app._ime_capture_events)
        self.assertEqual(self.app._ble_session.mic_open_calls, 0)

    def test_network_becoming_offline_during_classification_never_activates(self):
        self.monitor.current.return_value = State.ONLINE
        press = self._press_snapshot(classify=True)
        voice_setup_verification.observe_press(self.app, press)
        timers = []
        def timer(_delay, callback):
            instance = wiring._ManualTimer(callback)
            timers.append(instance)
            return instance
        self.app._voice_delayed_press_timer_factory = timer
        self.assertTrue(self.app._handle_mic_button_pressed())
        self.monitor.current.return_value = State.OFFLINE
        self._voice_clock_offset += 0.3
        timers[0].fire()
        self.app._switch_voice_tsf_locked.assert_not_called()
        self.down.assert_not_called()
        self.assertFalse(self.app._voice_shortcut.controller.active)
        self.assertFalse(self.app._voice_pcm_forwarding_enabled)
        self.assertEqual(self.app._ime_capture_events, ["switch", "restore"])
        self.assertEqual(self.app._runtime_voice_network_notice, "offline")
        evidence = voice_setup_verification.snapshot(self.app)
        self.assertEqual(evidence.stage, voice_setup_verification.NETWORK_BLOCKED)

    def test_weak_notice_precedes_activation_even_if_mode_toasts_are_off(self):
        self.app._config["voice_cycle_toast_theme"] = "off"
        self.monitor.current.return_value = State.WEAK
        events = mock.Mock()
        events.attach_mock(self.app._voice_network_toast.show, "notice")
        events.attach_mock(self.app._switch_voice_tsf_locked, "activate")
        events.attach_mock(self.down, "down")
        self.assertTrue(self.app._handle_mic_button_pressed())
        self.assertEqual([call[0] for call in events.mock_calls], ["notice", "activate", "down"])
        self.assertEqual(self.app._runtime_voice_network_notice, "weak")

    def test_unknown_resumes_only_once_for_the_same_live_gesture(self):
        self.monitor.current.return_value = State.UNKNOWN
        press = self._press_snapshot()
        voice_setup_verification.observe_press(self.app, press)
        original = voice_setup_verification.snapshot(self.app)
        self.assertEqual(original.stage, voice_setup_verification.MIC_RECEIVED)
        self.assertTrue(self.app._handle_mic_button_pressed())
        pending = self.app._voice_network_wait
        self.assertAlmostEqual(self.timer_factory.call_args.args[0], 0.05)
        self.assertEqual(self.app._ime_capture_events, [])
        self.monitor.current.return_value = State.ONLINE
        self.app._resume_wetype_network_start(pending)
        self.app._resume_wetype_network_start(pending)
        self.down.assert_called_once()
        self.assertIsNone(self.app._voice_network_wait)
        self.assertEqual(self.app._ble_session.mic_open_calls, 1)
        self.assertEqual(voice_setup_verification.snapshot(self.app), original)

    def test_unknown_times_out_and_late_result_cannot_replay(self):
        self.monitor.current.return_value = State.UNKNOWN
        self._press_snapshot()
        self.assertTrue(self.app._handle_mic_button_pressed())
        pending = self.app._voice_network_wait
        with mock.patch.object(voice_network.time, "monotonic", return_value=pending.deadline + 0.05):
            self.app._resume_wetype_network_start(pending)
        self.assertEqual(self.app._runtime_voice_network_notice, "unknown")
        self.monitor.current.return_value = State.ONLINE
        self.app._resume_wetype_network_start(pending)
        self.down.assert_not_called()
        self.assertEqual(self.app._ime_capture_events, [])

    def test_release_config_change_and_reconnect_cancel_wait(self):
        for reason in ("release", "config", "reconnect"):
            with self.subTest(reason=reason):
                self.monitor.current.return_value = State.UNKNOWN
                press = self._press_snapshot()
                self.assertTrue(self.app._handle_mic_button_pressed())
                pending = self.app._voice_network_wait
                if reason == "release":
                    press.release(press.down_at + 0.1)
                elif reason == "config":
                    self.app._config = dict(self.app._config)
                else:
                    self.app._ble_callback_generation += 1
                self.monitor.current.return_value = State.ONLINE
                self.app._resume_wetype_network_start(pending)
                self.assertIsNone(self.app._voice_network_wait)
        self.down.assert_not_called()
        self.assertEqual(self.app._ime_capture_events, [])

    def test_audio_first_offline_closes_only_the_device_and_does_not_retry(self):
        self.monitor.current.return_value = State.OFFLINE
        self.app._on_control_event(AudioStarted(session_id=1))
        self.assertEqual(self.app._ble_session.mic_close_calls, 1)
        self.assertEqual(self.app._runtime_voice_network_notice, "offline")
        self.monitor.current.return_value = State.ONLINE
        self.app._on_control_event(AudioStarted(session_id=1))
        self.down.assert_not_called()
        self.app._on_control_event(AudioStopped())
        self.assertFalse(self.app._voice_pcm_forwarding_enabled)
        self.assertEqual(self.app._ime_capture_events, [])
        self.app._on_control_event(AudioStarted(session_id=2))
        self.down.assert_called_once()
        self.assertEqual(self.app._runtime_voice_network_notice, "")

    def test_old_key_up_and_restore_run_before_network_rejects_handoff(self):
        app = self.app
        self.monitor.current.return_value = State.OFFLINE
        action = app._voice_shortcut.controller.on_mic_button_pressed()
        app._voice_shortcut.pending_tokens = wiring.DEFAULT_VOICE_TOKENS
        app._ime_voice_handoff_pending = True
        app._ime_voice_pending_confirm_action = action
        app._ime_voice_pending_confirm_slot = 1
        app._ime_capture_snapshot = object()
        owner = object()
        app._ime_voice_flush_owner = owner
        app._ime_voice_flush_then_key_up(None, "network degraded after confirming the press", owner)
        self.up.assert_called_once()
        self.down.assert_not_called()
        app._switch_voice_tsf_locked.assert_not_called()
        self.assertIn("restore", app._ime_capture_events)
        self.assertNotIn("switch", app._ime_capture_events)
        self.assertIsNone(app._voice_shortcut.pending_tokens)
        self.assertEqual(app._runtime_voice_network_notice, "offline")

    def test_legacy_quick_setup_name_needs_matching_installed_wetype(self):
        self.app._config = config.update_voice_key_config(
            self.app._config, 1, name=config.WETYPE_VOICE_KEY_NAME, provider="",
        )
        with mock.patch("motedeck.quick_setup_windows.wetype_input_methods") as find:
            find.return_value = []
            self.assertIsNone(self.app._wetype_network_status_locked(1))
            self.app._config = dict(self.app._config)
            find.return_value = [{"id": "0804:wechat:profile"}]
            self.assertIsNotNone(self.app._wetype_network_status_locked(1))

    def test_atvv_only_denial_without_audio_still_recovers_on_a_new_press(self):
        self.monitor.current.return_value = State.OFFLINE
        self.app._on_control_event(MicButtonPressed())
        self.monitor.current.return_value = State.ONLINE
        self.app._on_control_event(MicButtonPressed())
        self.down.assert_not_called()
        self._voice_clock_offset += 0.6
        self.app._on_control_event(MicButtonPressed())
        self.down.assert_called_once()
        self.assertEqual(self.app._ble_session.mic_open_calls, 1)

    def test_late_audio_after_denied_atvv_press_is_closed_without_forwarding(self):
        self.monitor.current.return_value = State.OFFLINE
        self.app._on_control_event(MicButtonPressed())
        self.app._on_control_event(AudioStarted(session_id=1))
        self.app._on_control_event(AudioStarted(session_id=1))
        self.assertEqual(self.app._ble_session.mic_close_calls, 1)
        self.assertFalse(self.app._voice_pcm_forwarding_enabled)
        self.down.assert_not_called()

    def test_local_microphone_audio_stop_cannot_latch_a_denied_or_waiting_press(self):
        self.app._config = config.update_voice_key_config(
            self.app._config, 1, source=config.VOICE_INPUT_SOURCE_LOCAL,
        )
        for state in (State.OFFLINE, State.UNKNOWN):
            with self.subTest(state=state):
                self.monitor.current.return_value = state
                self.app._on_control_event(AudioStarted(session_id=1))
                pending = self.app._voice_network_wait
                self.app._on_control_event(AudioStopped())
                if pending is not None:
                    self.monitor.current.return_value = State.ONLINE
                    self.app._resume_wetype_network_start(pending)
                self.assertFalse(self.app._voice_gesture.latched)
                self.assertIsNone(self.app._voice_network_wait)
                self.assertFalse(self.app._voice_pcm_forwarding_enabled)
                self.monitor.current.return_value = State.OFFLINE
                self.app._on_control_event(MicButtonPressed())
                self.app._on_control_event(AudioStopped())
                self.assertEqual(self.app._ble_session.mic_open_calls, 0)
                self.app._switch_voice_tsf_locked.assert_not_called()
                self.down.assert_not_called()

    def test_recovered_network_cannot_replay_duplicate_audio_after_late_denial(self):
        self.monitor.current.return_value = State.ONLINE
        self._press_snapshot(classify=True)
        timers = []
        def timer(_delay, callback):
            instance = wiring._ManualTimer(callback)
            timers.append(instance)
            return instance
        self.app._voice_delayed_press_timer_factory = timer
        self.assertTrue(self.app._handle_mic_button_pressed())
        self.app._on_control_event(AudioStarted(session_id=1))
        self.monitor.current.return_value = State.OFFLINE
        self._voice_clock_offset += 0.3
        timers[0].fire()
        self.assertEqual(self.app._runtime_voice_network_notice, "offline")
        self.monitor.current.return_value = State.ONLINE
        self.app._on_control_event(AudioStarted(session_id=1))
        self.app._on_control_event(MicButtonPressed())
        self.down.assert_not_called()
        self.app._on_control_event(AudioStopped())
        self.app._on_control_event(AudioStarted(session_id=2))
        self.down.assert_called_once()

    def test_rebinding_during_extra_key_wait_clears_only_its_reservation(self):
        self.monitor.current.return_value = State.UNKNOWN
        self.app._voice_shortcut_physical_sources_down.update(("power", "other"))
        gesture = voice_gesture.VoiceGestureLatch()
        self.app._extra_voice_gestures[1] = gesture
        self.assertTrue(self.app._handle_mic_button_pressed(voice_slot=1, extra_button="power"))
        pending = self.app._voice_network_wait
        self.app._extra_voice_slot_active = 1
        gesture.on_press()
        self.app._config = dict(self.app._config)
        self.monitor.current.return_value = State.ONLINE
        self.app._resume_wetype_network_start(pending)
        self.assertIsNone(self.app._extra_voice_slot_active)
        self.assertEqual(self.app._voice_shortcut_physical_sources_down, {"other"})
        self.assertIs(gesture.state, voice_gesture.VoiceGestureState.IDLE)
        self.down.assert_not_called()

    def test_untyped_hotkey_alone_does_not_use_wetype_preflight(self):
        self.app._config = config.update_voice_key_config(self.app._config, 1, provider="")
        self.monitor.current.return_value = State.OFFLINE
        self.assertTrue(self.app._handle_mic_button_pressed())
        self.monitor.current.assert_not_called()
        self.down.assert_called_once()
        self.app._voice_network_toast.show.assert_not_called()

    def test_profile_round_trip_keeps_wetype_identity_but_other_tsf_takes_precedence(self):
        entries = app_profiles.validate_voice_keys(config.voice_key_configs(self.app._config))
        self.assertEqual(entries[0]["provider"], config.VOICE_PROVIDER_WETYPE)
        with mock.patch("motedeck.quick_setup_windows.wetype_input_methods",
                        return_value=[{"id": "0804:wechat:profile"}]):
            self.app._config = config.update_voice_key_config(
                self.app._config, 1, tsf_switch=True, tsf_profile="0804:other:profile",
            )
            self.assertIsNone(self.app._wetype_network_status_locked(1))
            self.app._config = config.update_voice_key_config(
                self.app._config, 1, tsf_switch=True, tsf_profile="0804:wechat:profile", provider="",
            )
            self.assertIsNotNone(self.app._wetype_network_status_locked(1))
