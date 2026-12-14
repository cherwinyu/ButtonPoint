"""Exercise the actual shortcut owner with simulated Windows input and timers."""
import unittest
from unittest.mock import Mock, patch

from motedeck import win32_input
from motedeck.app_voice_capture import VoiceCaptureMixin
from motedeck.voice_controller import VoiceHostAction as Action
from tests.test_voice_shortcut_session import make_session


class TrackerEvidenceTests(unittest.TestCase):
    def test_requires_free_unambiguous_owner_and_stable_epoch(self):
        raw = win32_input.raw_input_windows
        hooks = win32_input.voice_key_physicalizer_windows
        guard = hooks.PhysicalReleaseGuard(7, 8, 9)
        with (patch.object(raw, "physical_key_release_token", return_value=(1, (0,))) as token,
              patch.object(raw, "physical_key_has_ambiguous_owners", return_value=False) as ambiguous,
              patch.object(hooks, "snapshot_physical_release_guard", return_value=guard) as snapshot,
              patch.object(win32_input, "_physical_key_is_down", return_value=False) as physical):
            self.assertEqual(win32_input._right_ctrl_owner(), ((1, (0,)), (7, 8)))
            token.assert_called_once_with(0xA3)
            snapshot.assert_called_once_with(0xA3)
            physical.return_value = True
            self.assertIsNone(win32_input._right_ctrl_owner())
            physical.return_value = False
            ambiguous.return_value = True
            self.assertEqual(win32_input._right_ctrl_owner(), (None, (7, 8)))
            ambiguous.return_value = False
            token.return_value = snapshot.return_value = None
            self.assertIsNone(win32_input._right_ctrl_owner())


class RightCtrlReleaseTests(unittest.TestCase):
    def setUp(self):
        self.session, self.services = make_session("rctrl")
        self.session.gesture_diag = Mock()
        self.owner = self.enterContext(patch.object(
            win32_input, "_right_ctrl_owner", return_value=((1, (0,)), "hook")))
        self.read = self.enterContext(patch.object(
            win32_input, "_real_async_key_state_observation", return_value=False))
        self.down = self.enterContext(patch.object(win32_input, "send_voice_key_combo_down"))
        self.up = self.enterContext(patch.object(win32_input, "send_voice_key_combo_up"))

    def press(self):
        self.assertTrue(self.session.apply(Action.KEY_DOWN))

    def test_clean_safety_release_records_diagnostics_without_extra_up(self):
        self.press()
        self.assertTrue(self.session.release_pending())
        self.session.gesture_diag.note_after_native_up.assert_called_once_with(native_call_returned=True)
        self.assertTrue(self.session.apply(Action.KEY_UP))
        self.up.assert_called_once_with(("rctrl",))
        self.read.assert_called_once_with(0xA3)
        self.assertFalse(self.session.timers)

    def test_controller_cleanup_after_timer_does_not_release_the_default_key(self):
        session, _ = make_session("ralt")
        controller = session.controller
        self.assertTrue(session.apply(controller.on_mic_button_pressed(), tokens_override=("rctrl",)))
        self.read.side_effect = [True, False]
        action = controller.on_mic_button_released()
        self.assertFalse(session.apply(action))
        controller.restore_pending(action)
        session.timers[0].fire()
        self.assertTrue(session.apply(controller.reset()))
        self.up.assert_called_once_with(("rctrl",))
        self.assertTrue(session.apply(controller.on_mic_button_pressed()))
        self.assertTrue(session.apply(controller.reset()))
        self.up.assert_called_with(("ralt",))

    def test_plugin_cleanup_uses_pending_owner_and_never_duplicates_a_settled_up(self):
        self.press()
        host = Mock(_voice_shortcut=self.session, _plugin_voice_injected_tokens=("rctrl",))
        VoiceCaptureMixin._force_release_plugin_voice_tokens_locked(host, "missing controller edge")
        self.assertIsNone(self.session.pending_tokens)
        self.assertIsNone(host._plugin_voice_injected_tokens)
        self.up.assert_called_once_with(("rctrl",))
        self.press()
        host._plugin_voice_injected_tokens = ("rctrl",)
        self.assertTrue(self.session.release_pending())
        VoiceCaptureMixin._force_release_plugin_voice_tokens_locked(host, "already released")
        self.assertEqual(self.up.call_count, 2)
        self.assertEqual(self.read.call_count, 2)

    def test_stuck_normal_up_rechecks_before_sending_one_owned_retry(self):
        self.press()
        self.read.side_effect = [True, True, False]
        self.assertFalse(self.session.apply(Action.KEY_UP))
        self.assertEqual(self.session.pending_tokens, ("rctrl",))
        self.assertFalse(self.session.apply(Action.KEY_DOWN))
        self.session.timers[0].fire()
        self.assertEqual(self.up.call_count, 2)
        self.assertIsNone(self.session.pending_tokens)
        self.services.resume_tracking.assert_called_once()
        self.press()
        self.session.timers[0].callback()
        self.assertEqual(self.up.call_count, 2)
        self.assertEqual(self.session.pending_tokens, ("rctrl",))

    def test_failed_native_call_is_observed_before_retrying(self):
        self.press()
        self.up.side_effect = OSError("native failure")
        self.assertFalse(self.session.apply(Action.KEY_UP))
        self.session.timers[0].fire()
        self.assertIsNone(self.session.pending_tokens)
        self.up.assert_called_once()

    def test_ambiguous_free_key_gets_one_up_and_bounded_observation(self):
        self.owner.return_value = None
        with (patch.object(win32_input.raw_input_windows, "physical_keyboard_tracking_available",
                           return_value=True),
              patch.object(win32_input, "_physical_key_is_down", return_value=False)):
            self.press()
            self.read.return_value = True
            self.assertFalse(self.session.release_pending())
            for index in range(3):
                self.session.timers[index].fire()
            self.assertIsNone(self.session.retry_timer)
            self.read.return_value = False
            self.assertTrue(self.session.release_pending())
        self.down.assert_called_once()
        self.up.assert_called_once()
        self.assertIsNone(self.session.pending_tokens)

    def test_hook_tracking_with_an_active_owner_rejects_before_injection(self):
        self.owner.return_value = None
        with (patch.object(win32_input.raw_input_windows, "physical_keyboard_tracking_available",
                           return_value=False),
              patch.object(win32_input.voice_key_physicalizer_windows, "physical_key_tracking_available",
                           return_value=True),
              patch.object(win32_input, "_physical_key_is_down", return_value=True)):
            self.assertFalse(self.session.apply(Action.KEY_DOWN))
        self.down.assert_not_called()
        self.assertIsNone(self.session.pending_tokens)
        self.assertFalse(self.session.timers)

    def test_linux_owner_never_uses_windows_guard_or_recovery(self):
        with patch.object(win32_input, "_linux_native_owner", object()):
            self.press()
            self.assertTrue(self.session.release_pending())
        self.owner.assert_not_called()
        self.read.assert_not_called()
        self.up.assert_called_once()

    def test_physical_owner_preflight_rejects_without_cleanup(self):
        self.down.side_effect = win32_input.PhysicalKeyInUseError("physical")
        self.assertFalse(self.session.apply(Action.KEY_DOWN))
        self.assertTrue(self.session.release_pending())
        self.up.assert_not_called()
        self.assertIsNone(self.session.pending_tokens)

    def test_key_pressed_by_user_or_tracker_changed_does_not_get_released(self):
        self.press()
        self.read.return_value = True
        self.assertFalse(self.session.release_pending())
        self.owner.return_value = None
        self.session.timers[0].fire()
        self.owner.return_value = ((1, (2,)), "hook")
        self.session.timers[1].fire()
        self.up.assert_called_once()
        self.read.return_value = False
        self.session.timers[2].fire()
        self.assertIsNone(self.session.pending_tokens)
        self.up.assert_called_once()

    def test_missing_context_rechecks_but_never_resends_blindly(self):
        self.press()
        self.read.side_effect = OSError("context unavailable")
        self.assertFalse(self.session.release_pending())
        for index in range(3):
            self.session.timers[index].fire()
        self.up.assert_called_once()
        self.assertIsNone(self.session.retry_timer)
        self.assertEqual(self.session.pending_tokens, ("rctrl",))
        self.read.side_effect = None
        self.assertTrue(self.session.release_pending())
        self.up.assert_called_once()

    def test_physical_intervention_before_first_up_blocks_synthetic_release(self):
        self.press()
        self.owner.return_value = None
        self.read.return_value = True
        self.assertFalse(self.session.release_pending())
        self.up.assert_not_called()
        self.owner.return_value = ((1, (2,)), "hook")
        self.read.return_value = False
        self.session.timers[0].fire()
        self.up.assert_not_called()
        self.assertIsNone(self.session.pending_tokens)

    def test_tracker_replacement_during_observation_cannot_authorize_extra_up(self):
        self.press()
        self.read.return_value = True
        self.assertFalse(self.session.release_pending())
        self.owner.side_effect = [((1, (0,)), "hook"), ((2, (0,)), "hook")]
        self.session.timers[0].fire()
        self.up.assert_called_once()
        self.assertEqual(self.session.pending_tokens, ("rctrl",))

    def test_no_raw_history_prevents_speculative_second_up(self):
        self.owner.return_value = (None, "hook")
        self.press()
        self.read.return_value = True
        self.assertFalse(self.session.release_pending())
        self.session.timers[0].fire()
        self.up.assert_called_once()

    def test_repeated_down_result_limits_compensation_and_timers(self):
        self.press()
        self.read.return_value = True
        self.assertFalse(self.session.release_pending())
        for index in range(3):
            self.session.timers[index].fire()
        self.assertFalse(self.session.release_pending())
        self.assertEqual(self.up.call_count, 3)
        self.assertIsNone(self.session.retry_timer)
        self.assertEqual(self.session.pending_tokens, ("rctrl",))

    def test_timer_cancelled_on_shutdown_cannot_inject(self):
        self.press()
        self.read.return_value = True
        self.assertFalse(self.session.release_pending())
        self.session.retry_stopping = True
        self.session.cancel_release_retry()
        self.session.timers[0].callback()
        self.up.assert_called_once()

    def test_next_press_preserves_unresolved_right_ctrl_and_cancels_new_arm(self):
        self.press()
        self.read.return_value = None
        self.assertFalse(self.session.release_pending())
        host = Mock(_voice_shortcut=self.session, _voice_network_monitor=None,
                    _ime_capture_restore_timer=None, _ime_voice_flush_thread=None,
                    _ime_voice_delivery_token=None, _ime_voice_key_up_after_preroll=False,
                    _ime_voice_handoff_pending=False)
        host._try_begin_realtime_rc003_locked.return_value = None
        host._defer_ime_voice_press_if_releasing_locked.return_value = False
        host._ime_prefix_delivery_incomplete_locked.return_value = False
        with patch("motedeck.app_voice_capture.vokie_bridge.active_bridge", return_value=None):
            for plugin in (True, False):
                host._voice_slot_is_plugin.return_value = plugin
                self.assertFalse(VoiceCaptureMixin._handle_mic_button_pressed(host, voice_slot=2))
                self.assertEqual(self.session.pending_tokens, ("rctrl",))
        self.assertEqual(host._wetype_auto.cancel_arm.call_count, 2)
        host._voice_audio.open.assert_not_called()
        self.up.assert_called_once()
        self.assertTrue(self.session.retry_timer.started)
