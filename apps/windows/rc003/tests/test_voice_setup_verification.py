import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from motedeck import bridge_runtime_status as runtime
from motedeck import voice_setup_verification as verification


class VoiceSetupVerificationTests(unittest.TestCase):
    @staticmethod
    def bridge(slot=2, *, local_microphone=False, endpoint="CABLE Input (VB-Audio Virtual Cable)"):
        return SimpleNamespace(
            _remote_profile=runtime.RC003_PROFILE,
            _active_rc003_voice_slot=lambda: slot,
            _voice_slot_uses_local_microphone=lambda _slot: local_microphone,
            _voice_audio=SimpleNamespace(sink=SimpleNamespace(endpoint_name=endpoint)),
            _ble_callback_generation=1,
        )

    def test_transport_requires_same_fresh_slot_and_user_confirmation(self):
        check = verification.Verification()
        check.begin(2, 121, 100.0)
        check.update(verification.Observation(99.0, 2, verification.AUDIO_DELIVERED), 121, 101)
        check.confirm()
        self.assertEqual(check.state, verification.WAITING)
        check.update(verification.Observation(102.0, 1, verification.AUDIO_DELIVERED), 121, 103)
        check.confirm()
        self.assertEqual(check.state, verification.WRONG_SLOT)
        check.update(verification.Observation(104.0, 2, verification.AUDIO_DELIVERED), 121, 111)
        self.assertEqual(check.state, verification.AUDIO_DELIVERED)
        check.confirm()
        self.assertEqual(check.state, verification.CONFIRMED)

    def test_new_press_invalidates_pending_confirmation_and_late_results_recover(self):
        check = verification.Verification()
        check.begin(2, 121, 100.0)
        prior = verification.Observation(101.0, 2, verification.AUDIO_DELIVERED)
        latest = verification.Observation(103.0, 2, verification.HOTKEY_SENT)
        check.update(prior, 121, 102.0)
        check.update(latest, 121, 104.0)
        check.update(prior, 121, 105.0)
        check.confirm()
        self.assertEqual(check.state, verification.HOTKEY_SENT)
        check.update(latest, 121, 121.0)
        self.assertEqual(check.state, verification.AUDIO_UNCONFIRMED)
        check.update(verification.Observation(103.0, 2, verification.AUDIO_DELIVERED), 121, 122.0)
        self.assertEqual(check.state, verification.AUDIO_DELIVERED)
        check.update(verification.Observation(123.0, 2, verification.HOTKEY_SENT), 121, 124.0)
        check.confirm()
        self.assertEqual(check.state, verification.AUDIO_UNCONFIRMED)

    def test_no_mic_retry_cancellation_and_replaced_service(self):
        check = verification.Verification()
        check.begin(2, 121, 100.0)
        check.update(None, 121, 120.0)
        self.assertEqual(check.state, verification.NO_MIC)
        check.begin(2, 122, 121.0)
        check.update(None, 121, 122.0)
        self.assertEqual(check.state, verification.BRIDGE_UNAVAILABLE)
        check.cancel()
        check.update(verification.Observation(123.0, 2, verification.AUDIO_DELIVERED), 122, 124)
        self.assertEqual(check.state, verification.IDLE)

    def test_previous_output_cannot_complete_current_press(self):
        bridge = self.bridge()
        first = SimpleNamespace(down_at=101.0, up_at=102.0)
        second = SimpleNamespace(down_at=103.0, up_at=None)
        first_output, second_output = object(), object()
        verification.observe_press(bridge, first)
        verification.bind_output(bridge, first, 2, first_output)
        verification.observe_press(bridge, second)
        verification.bind_output(bridge, second, 2, second_output)
        verification.mark_output(bridge, first_output, written=True, released=True)
        self.assertEqual(verification.snapshot(bridge).stage, verification.HOTKEY_SENT)
        verification.mark_output(bridge, second_output, written=True, released=True)
        self.assertEqual(verification.snapshot(bridge).stage, verification.HOTKEY_SENT)
        second.up_at = 106.0
        verification.mark_output(bridge, second_output, written=True, released=True)
        self.assertEqual(verification.snapshot(bridge).stage, verification.AUDIO_DELIVERED)

    def test_atvv_trigger_and_matching_stop_can_verify_without_hid(self):
        bridge = self.bridge()
        press, other = (SimpleNamespace(down_at=101.0, up_at=None) for _ in range(2))
        generation = object()
        verification.observe_press(bridge, press, source="audio_started")
        verification.bind_output(bridge, press, 2, generation)
        verification.mark_output(bridge, generation, written=True, released=True)
        self.assertEqual(verification.snapshot(bridge).stage, verification.MIC_UNCONFIRMED)
        verification.observe_press(bridge, press, source="atvv")
        verification.bind_output(bridge, press, 2, generation)
        verification.mark_device_release(bridge, other, short=False)
        verification.mark_output(bridge, generation, written=True, released=True)
        self.assertEqual(verification.snapshot(bridge).stage, verification.HOTKEY_SENT)
        verification.mark_device_release(bridge, press, short=False)
        verification.mark_output(bridge, generation, written=True, released=True)
        self.assertEqual(verification.snapshot(bridge).stage, verification.AUDIO_DELIVERED)

    def test_extra_shortcut_cannot_bind_to_a_previous_physical_press(self):
        bridge = self.bridge()
        press = SimpleNamespace(down_at=101.0, up_at=102.0)
        generation = object()
        verification.observe_press(bridge, press)
        verification.skip_non_mic_shortcut(bridge)
        verification.bind_output(bridge, press, 2, generation)
        verification.mark_output(bridge, generation, written=True, released=True)
        self.assertIsNone(verification.snapshot(bridge))

    def test_failed_flush_and_failed_release_are_separate(self):
        bridge = self.bridge(slot=1)
        press = SimpleNamespace(down_at=100.0, up_at=102.0)
        generation = object()
        verification.observe_press(bridge, press)
        verification.bind_output(bridge, press, 1, generation)
        verification.mark_output(bridge, generation, written=False, released=True)
        self.assertEqual(verification.snapshot(bridge).stage, verification.AUDIO_FAILED)
        verification.mark_output(bridge, generation, written=True, released=True)
        self.assertEqual(verification.snapshot(bridge).stage, verification.AUDIO_FAILED)
        second = SimpleNamespace(down_at=103.0, up_at=105.0)
        generation = object()
        verification.observe_press(bridge, second)
        verification.bind_output(bridge, second, 1, generation)
        verification.mark_output(bridge, generation, written=True, released=False)
        self.assertEqual(verification.snapshot(bridge).stage, verification.RELEASE_FAILED)

    def test_same_process_reconnect_and_disappearing_evidence_revoke_confirmation(self):
        observation = verification.Observation(101.0, 2, verification.AUDIO_DELIVERED)
        check = verification.Verification()
        for replacement, connection in ((observation, 10), (None, 9)):
            check.begin(2, 121, 100.0, connection=9)
            check.update(observation, 121, 102.0, connection=9)
            self.assertEqual(check.state, verification.AUDIO_DELIVERED)
            check.update(replacement, 121, 103.0, connection=connection)
            check.confirm()
            self.assertEqual(check.state, verification.BRIDGE_UNAVAILABLE)

    def test_late_physical_timestamp_excludes_an_already_started_press(self):
        bridge = self.bridge()
        press = SimpleNamespace(down_at=106.0, up_at=108.0)
        generation = object()
        verification.observe_press(bridge, press, source="atvv")
        verification.bind_output(bridge, press, 2, generation)
        verification.mark_output(bridge, generation, written=True, released=True)
        initial = verification.snapshot(bridge)

        press.down_at = 103.0
        verification.observe_press(bridge, press, source="physical")
        corrected = verification.snapshot(bridge)
        self.assertEqual(corrected.started_at, initial.started_at)
        self.assertEqual(corrected.pressed_at, 103.0)

        for user_confirmed_before_correction in (False, True):
            check = verification.Verification()
            check.begin(2, 121, 105.0)
            check.update(initial, 121, 109.0)
            self.assertEqual(check.state, verification.AUDIO_DELIVERED)
            if user_confirmed_before_correction:
                check.confirm()
            check.update(corrected, 121, 110.0)
            check.confirm()
            self.assertNotEqual(check.state, verification.CONFIRMED)

    def test_remote_cable_route_is_required_by_the_running_bridge(self):
        for bridge in (self.bridge(local_microphone=True), self.bridge(endpoint="Speakers")):
            press = SimpleNamespace(down_at=101.0, up_at=102.0)
            generation = object()
            verification.observe_press(bridge, press)
            verification.bind_output(bridge, press, 2, generation)
            verification.mark_output(bridge, generation, written=True, released=True)
            self.assertEqual(verification.snapshot(bridge).stage, verification.ROUTE_UNAVAILABLE)

    def test_scoped_status_round_trip_and_legacy_field_omission(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = runtime.BridgeConnectionState.CONNECTED
            observation = verification.Observation(103.0, 2, verification.AUDIO_DELIVERED)
            runtime.publish_status(
                root, state, session_id=44, voice_setup_observation=observation,
                voice_setup_connection=17,
            )
            restored = runtime.read_status(root, session_id=44)
            self.assertEqual(restored.voice_setup_observation, observation)
            self.assertEqual(restored.voice_setup_connection, 17)
            runtime.publish_status(root, state, session_id=44)
            self.assertIsNone(runtime.read_status(root, session_id=44).voice_setup_observation)

    def test_summary_uses_only_fixed_labels_and_a_numeric_version(self):
        summary = verification.format_summary(
            version="0.4.6", remote_profile=runtime.RC003_PROFILE,
            mode_name="C:/private-name", plugin="hidden-address",
            has_mode=True, endpoint_type="private-endpoint",
            stage="unexpected/path", runtime_state="success",
        )
        self.assertEqual(summary.splitlines(), [
            "ButtonPoint 版本 0.4.6",
            "遥控器 小米遥控器 2 Pro（RC003）",
            "当前语音方案 自定义语音",
            "输出类型 未知",
            "最近一次语音 音频传输已结束，尚未确认出字",
        ])
        self.assertIsNone(verification.Observation.decode({
            "started_at": 10**1000, "stage": verification.AUDIO_DELIVERED, "slot": 1,
        }))
        self.assertIsNone(verification.Observation.decode({
            "started_at": 100.0, "stage": "raw error text", "slot": 1,
        }))


if __name__ == "__main__":
    unittest.main()
