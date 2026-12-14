"""Voice-cycle ownership contracts, with no native shortcut or audio access."""
from unittest import mock

from motedeck import hotkey, key_mapping, voice_controller, vokie_bridge
from . import test_app_wiring as wiring


class VoiceSlotCycleOwnershipTests(wiring._AppWiringTestCase):
    def setUp(self):
        super().setUp()
        app = self.app
        # These tests own shortcut/slot state, not native presentation or
        # global window enumeration. Keep the real routing and cleanup.
        self._toast_show = mock.Mock(name="isolated_voice_mode_toast_show")
        self._toast_watch = mock.Mock(name="isolated_input_method_watch")
        for target, method, replacement in (
            (app._voice_mode_toast, "show", self._toast_show),
            (app._voice_mode_toast_watch, "watch", self._toast_watch),
        ):
            patcher = mock.patch.object(target, method, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        app._config["voice_cycle_short_press"] = True
        wiring._stamp_voice_key(app._config, 1, hotkey="rctrl")
        wiring._stamp_voice_key(app._config, 2, hotkey="lalt")
        app._voice_cycle_slot = 1
        app._voice_shortcut.hotkey = hotkey.HotkeySpec.parse("rctrl")

    def _cycle_by_mic(self):
        with self.app._voice_shortcut.lock:
            self.app._handle_voice_short_tap_locked("test microphone tap")

    def _mark_old_key_down(self):
        shortcut = self.app._voice_shortcut
        owner = shortcut.controller
        owner.on_mic_button_pressed()
        shortcut.pending_tokens = ("rctrl",)
        return owner

    def _assert_old_owner(self, owner):
        shortcut = self.app._voice_shortcut
        self.assertIs(shortcut.controller, owner)
        self.assertTrue(owner.holding)
        self.assertEqual(shortcut.recorded_tokens(), ("rctrl",))
        self.assertEqual(shortcut.pending_tokens, ("rctrl",))

    def test_offline_vokie_slots_are_skipped_and_return_in_place(self):
        app = self.app
        wiring._stamp_voice_key(app._config, 2)
        wiring._stamp_voice_key(app._config, 3, hotkey="ralt")
        wiring._stamp_voice_key(app._config, 4, hotkey="f8")
        for row in app._config["voice_key_configs"]:
            if row["id"] in (2, 3):
                row["plugin"] = "vokie"
        bridge = mock.Mock()
        with mock.patch.object(vokie_bridge, "active_bridge", return_value=bridge):
            bridge.connected.return_value = False
            self._cycle_by_mic()
            self.assertEqual(app._voice_cycle_slot, 4)
            app._voice_cycle_slot = 2
            self._cycle_by_mic()
            self.assertEqual(app._voice_cycle_slot, 4)
            self._cycle_by_mic()
            self.assertEqual(app._voice_cycle_slot, 1)
            bridge.connected.return_value = True
            self._cycle_by_mic()
            self.assertEqual(app._voice_cycle_slot, 2)

    def test_all_offline_vokie_slots_leave_no_short_tap_action(self):
        app = self.app
        for row in app._config["voice_key_configs"]:
            row["plugin"] = "vokie"
        with mock.patch.object(vokie_bridge, "active_bridge", return_value=None), \
             mock.patch.object(app, "_show_voice_mode_toast") as show, \
             mock.patch.object(app, "_apply_cycled_voice_slot_hotkey_locked") as send:
            self._cycle_by_mic()
        show.assert_not_called()
        send.assert_not_called()
        self.assertEqual(app._voice_cycle_slot, 1)

    def test_idle_mic_cycle_arms_target_under_shortcut_lock(self):
        app = self.app
        arm = app._apply_voice_settings_locked
        observed = []

        def record(*args, **kwargs):
            observed.append(app._voice_shortcut.lock.locked())
            return arm(*args, **kwargs)

        with mock.patch.object(app, "_apply_voice_settings_locked", side_effect=record):
            self._cycle_by_mic()
        self.assertEqual(observed, [True])
        self.assertEqual(app._voice_shortcut.recorded_tokens(), ("lalt",))
        self.assertEqual(app._voice_hotkey_text_for_slot(1), "rctrl")

    def test_live_owner_releases_old_key_then_next_physical_mic_arms_target(self):
        app = self.app
        owner = self._mark_old_key_down()
        self._cycle_by_mic()
        self.assertEqual(app._voice_cycle_slot, 2)
        self._assert_old_owner(owner)
        with mock.patch.object(app._voice_shortcut, "send_action") as send:
            with app._voice_shortcut.lock:
                self.assertTrue(app._apply_ime_voice_key_up_locked("old key"))
            send.assert_called_once()
            self.assertEqual(
                send.call_args.args[:2], (voice_controller.VoiceHostAction.KEY_UP, ("rctrl",))
            )
        self.assertIsNone(app._voice_shortcut.pending_tokens)

        # Drive the real HID mic routing and mapping selection. Intercept only
        # the downstream audio/start routine, not mapping preparation.
        app._ime_voice_release_debounce_until = 0.0
        with mock.patch.object(
            app, "_handle_mic_button_pressed", return_value=False
        ) as mic_start:
            app._on_button_event("mic", True, event_source="hid")
        mic_start.assert_called_once()
        self.assertEqual(app._voice_shortcut.recorded_tokens(), ("lalt",))

    def test_empty_slot_cannot_clear_outstanding_old_key(self):
        app = self.app
        owner = self._mark_old_key_down()
        wiring._stamp_voice_key(app._config, 2, hotkey="")
        # A plugin-only slot is a valid cycle destination without a host key.
        with mock.patch.object(app, "_voice_cycle_slots", return_value=[1, 2]):
            self._cycle_by_mic()
        self.assertEqual(app._voice_cycle_slot, 2)
        self._assert_old_owner(owner)

    def test_mic_short_cycle_arms_target_when_idle(self):
        app = self.app
        with app._voice_shortcut.lock:
            app._handle_voice_short_tap_locked("short tap")
        self.assertEqual(app._voice_cycle_slot, 2)
        self.assertEqual(app._voice_shortcut.recorded_tokens(), ("lalt",))

    def _queue_cycle_and_flush(self):
        app = self.app
        owner = object()
        app._ime_voice_flush_owner = owner
        app._ime_voice_pending_short_tap_cycle = True
        app._ime_voice_pending_short_tap_action = key_mapping.ButtonAction(
            key_mapping.ActionKind.VOICE_MODE_CYCLE
        )
        app._ime_voice_flush_then_key_up(None, "queued short tap", owner)

    def test_tail_short_cycle_arms_only_after_old_up_and_restore(self):
        app = self.app
        self._mark_old_key_down()
        arm = app._apply_voice_settings_locked
        events = []

        def record(*args, **kwargs):
            events.append("arm")
            return arm(*args, **kwargs)

        with mock.patch.object(
            app._voice_shortcut, "send_action", side_effect=lambda *_a, **_k: events.append("up")
        ), mock.patch.object(
            app, "_restore_ime_capture_switch_locked", side_effect=lambda: events.append("restore") or True
        ), mock.patch.object(app, "_apply_voice_settings_locked", side_effect=record):
            self._queue_cycle_and_flush()
        self.assertEqual(events, ["up", "restore", "arm"])
        self.assertEqual(app._voice_shortcut.recorded_tokens(), ("lalt",))

    def test_failed_restore_or_key_up_cannot_apply_queued_cycle(self):
        app = self.app
        for fail_up in (False, True):
            with self.subTest(fail_up=fail_up):
                old_owner = self._mark_old_key_down()
                app._accept_ble_events = True
                with mock.patch.object(
                    app._voice_shortcut, "apply", return_value=not fail_up
                ), mock.patch.object(
                    app, "_restore_ime_capture_switch_locked", return_value=fail_up
                ), mock.patch.object(app._supervisor, "request_reconnect") as reconnect:
                    self._queue_cycle_and_flush()
                reconnect.assert_called_once()
                self.assertIs(app._voice_shortcut.controller, old_owner)
                self.assertEqual(app._voice_shortcut.recorded_tokens(), ("rctrl",))
                self.assertEqual(app._voice_cycle_slot, 1)
                self.assertFalse(app._accept_ble_events)

    def test_busy_release_boundaries_do_not_rearm(self):
        app = self.app
        for field in (
            "_voice_delayed_press_token", "_ime_capture_snapshot",
            "_ime_voice_release_tail_timer",
        ):
            with self.subTest(field=field):
                app._voice_cycle_slot = 1
                with mock.patch.object(app, field, object()):
                    self._cycle_by_mic()
                self.assertEqual(app._voice_cycle_slot, 2)
                self.assertEqual(app._voice_shortcut.recorded_tokens(), ("rctrl",))
