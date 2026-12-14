"""Real application teardown must revoke old voice handoff intentions.

Audio/native endpoints are fake. The flush thread and application cleanup are
real; these tests do not establish physical Windows/audio acceptance.
"""
import threading
from types import MethodType, SimpleNamespace
from unittest import mock

from . import test_app_wiring as wiring


class InterutteranceCleanupTests(wiring._AppWiringTestCase):
    def _arm_old_session(self):
        app = self.app
        owner = object()
        app._ime_voice_flush_owner = owner
        app._ime_voice_pending_short_tap_cycle = True
        app._ime_voice_pending_short_tap_action = wiring.key_mapping.ButtonAction(
            wiring.key_mapping.ActionKind.COPY
        )
        app._voice_mic_last_hid_release_monotonic = 123.0
        app._voice_mic_last_hid_release_source = "hid"
        app._ime_voice_deferred_repress = object()
        return owner

    def _assert_old_intents_revoked(self):
        app = self.app
        self.assertIsNone(app._ime_voice_flush_owner)
        self.assertFalse(app._ime_voice_pending_short_tap_cycle)
        self.assertIsNone(app._ime_voice_pending_short_tap_action)
        self.assertIsNone(app._voice_mic_last_hid_release_monotonic)
        self.assertIsNone(app._voice_mic_last_hid_release_source)
        self.assertIsNone(app._ime_voice_deferred_repress)

    def test_cleanup_revokes_queued_tap_and_hid_bounce_identity(self):
        self._arm_old_session()
        wiring._run(self.app._cleanup_once())
        self._assert_old_intents_revoked()

    def test_input_shutdown_revokes_queued_tap_and_hid_bounce_identity(self):
        self._arm_old_session()
        self.app._stop_input_channels()
        self._assert_old_intents_revoked()

    def test_cleanup_while_flush_is_blocked_cannot_act_after_reconnect(self):
        app = self.app
        owner = self._arm_old_session()
        entered, release = threading.Event(), threading.Event()
        errors, events = [], []

        def flush(reason):
            if reason == "ime output complete":
                entered.set()
                if not release.wait(2.0):
                    raise AssertionError("test did not release the flush barrier")
            return SimpleNamespace(completed=True)

        def target():
            try:
                app._ime_voice_flush_then_key_up(None, "old session", owner)
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(app._voice_audio, "flush", side_effect=flush), \
                mock.patch.object(app, "_apply_ime_voice_key_up_locked",
                                  side_effect=lambda _reason: events.append("OLD_UP") or True), \
                mock.patch.object(app, "_apply_or_run_voice_short_tap_action_locked",
                                  side_effect=lambda *_args: events.append("OLD_TAP")), \
                mock.patch.object(app, "_maybe_start_ime_voice_handoff_delivery_locked",
                                  side_effect=lambda: events.append("OLD_HANDOFF")):
            worker = threading.Thread(target=target, name="test-old-ime-flush")
            app._ime_voice_flush_thread = worker
            worker.start()
            try:
                self.assertTrue(entered.wait(1.0))
                wiring._run(app._cleanup_once())
                # Revoking intent must not hide a resource which is still live.
                self.assertIs(app._ime_voice_flush_thread, worker)
                self.assertTrue(worker.is_alive())
                app._accept_ble_events = True
                app._ime_voice_handoff_pending = True
            finally:
                release.set()
                worker.join(2.0)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(events, [])
            self._assert_old_intents_revoked()


class QueuedTapActionTests(wiring.unittest.TestCase):
    def _queue_copy_tap(self):
        from . import ptt_policy_harness as h
        app = h.fixture(enabled=True, tap="copy")
        app._flush_pending_short_tap_cycle_locked = MethodType(
            wiring.app_module.RC003App._flush_pending_short_tap_cycle_locked, app
        )
        app._ime_voice_capture_frames = []
        app._ime_voice_capture_samples = 0
        app._ime_voice_release_tail_timer = object()
        app._voice_press_snapshot.release(app.clock() + 0.05)
        action = app._voice_press_snapshot.policy.action
        app._handle_rc003_voice_short_tap_locked("tap A")
        self.assertTrue(app._ime_voice_pending_short_tap_cycle)
        return app, action

    def test_queued_action_keeps_tap_policy_when_a_new_press_takes_the_snapshot(self):
        from . import ptt_policy_harness as h
        app, action = self._queue_copy_tap()
        replacement = h.key_mapping.ButtonAction(h.key_mapping.ActionKind.PASTE)
        app._voice_press_snapshot = h.voice_gesture.VoicePressSnapshot(
            h.voice_gesture.VoiceTapPolicy(True, 0.25, replacement), app.clock()
        )
        actions = []
        app._apply_or_run_voice_short_tap_action_locked = lambda value, _reason: actions.append(value)
        app._flush_pending_short_tap_cycle_locked()
        app._flush_pending_short_tap_cycle_locked()
        self.assertEqual(actions, [action])

    def test_queued_action_does_not_reload_changed_bindings_after_snapshot_retirement(self):
        app, action = self._queue_copy_tap()
        app._voice_press_snapshot = None
        app._bindings["bindings"]["mic"] = {"kind": "paste", "keys": []}
        actions = []
        app._apply_or_run_voice_short_tap_action_locked = lambda value, _reason: actions.append(value)
        app._flush_pending_short_tap_cycle_locked()
        self.assertEqual(actions, [action])


class KeyUpHandoffReceiptTests(wiring._AppWiringTestCase):
    def _old_release(self, *, new_press):
        from motedeck import voice_controller
        app = self.app
        app._accept_ble_events = True
        app._voice_shortcut.controller.on_mic_button_pressed()
        app._voice_shortcut.pending_tokens = ("ralt",)
        app._ime_voice_handoff_pending = new_press
        if new_press:
            app._ime_voice_pending_confirm_action = voice_controller.VoiceHostAction.KEY_DOWN
            app._ime_voice_pending_confirm_slot = 1
        app._ime_voice_pending_short_tap_cycle = True
        app._ime_voice_pending_short_tap_action = wiring.key_mapping.ButtonAction(
            wiring.key_mapping.ActionKind.COPY
        )
        owner = object()
        app._ime_voice_flush_owner = owner
        return owner

    def test_successful_flush_releases_key_before_deferred_route_restore(self):
        from motedeck.ime_capture_switch import CaptureSnapshot
        app = self.app
        owner = self._old_release(new_press=False)
        app._ime_voice_pending_short_tap_cycle = False
        app._ime_capture_snapshot = CaptureSnapshot(
            cable_endpoint="{cable}", restore_roles={17: {"console"}},
        )
        timers = []

        def make_timer(delay, callback):
            self.assertEqual(delay, 2.0)
            timer = wiring._ManualTimer(callback)
            timers.append(timer)
            return timer

        with mock.patch('motedeck.app_voice_config.threading.Timer', side_effect=make_timer), \
                mock.patch('motedeck.voice_setup_verification.output_written', return_value=True), \
                mock.patch.object(app._voice_shortcut, "apply", return_value=True) as key_up, \
                mock.patch.object(app, "_restore_ime_capture_switch_locked", return_value=True) as restore:
            app._ime_voice_flush_then_key_up(None, "physical release", owner)
            key_up.assert_called_once()
            restore.assert_not_called()
            self.assertIs(app._ime_capture_restore_timer, timers[0])
            self.assertFalse(app._ime_voice_should_release_tail_locked())
            timers[0].fire()
            restore.assert_called_once()
            self.assertIsNone(app._ime_capture_restore_timer)

    def test_new_press_and_cleanup_invalidate_old_restore_callback(self):
        from motedeck.app_voice_config import VoiceConfigMixin
        from motedeck.ime_capture_switch import CaptureSnapshot
        app = self.app
        original = CaptureSnapshot(cable_endpoint="{cable}", restore_roles={17: {"console"}})
        app._ime_capture_snapshot = original
        app._voice_attempt_id = "new_press"
        with mock.patch('motedeck.app_voice_config.threading.Timer',
                        side_effect=lambda _delay, cb: wiring._ManualTimer(cb)), \
                mock.patch.object(app, "_ime_capture_switch_enabled", return_value=True), \
                mock.patch.object(app, "_restore_ime_capture_switch_locked") as restore:
            self.assertTrue(app._defer_ime_capture_restore_locked())
            earlier = app._ime_capture_restore_timer
            self.assertTrue(VoiceConfigMixin._apply_ime_capture_switch_locked(app))
            self.assertTrue(earlier.cancelled)
            self.assertIs(original, app._ime_capture_snapshot)
            self.assertEqual("new_press", app._ime_capture_trace_owner)
            earlier.callback()
            self.assertTrue(app._defer_ime_capture_restore_locked())
            cleanup_timer = app._ime_capture_restore_timer
            app._invalidate_ime_voice_release_intents_locked()
            cleanup_timer.callback()
            restore.assert_not_called()
            self.assertIs(original, app._ime_capture_snapshot)

    def test_failed_old_key_up_never_starts_next_handoff_or_tap(self):
        for new_press in (False, True):
            with self.subTest(new_press=new_press):
                owner = self._old_release(new_press=new_press)
                with mock.patch.object(self.app._voice_shortcut, "release_pending", return_value=False), \
                        mock.patch.object(self.app._voice_shortcut, "apply", return_value=False), \
                        mock.patch.object(self.app._supervisor, "request_reconnect") as reconnect, \
                        mock.patch.object(self.app, "_maybe_start_ime_voice_handoff_delivery_locked") as handoff, \
                        mock.patch.object(self.app, "_apply_or_run_voice_short_tap_action_locked") as tap:
                    self.app._ime_voice_flush_then_key_up(None, "release failure", owner)
                    self.assertFalse(self.app._accept_ble_events)
                    # No later physical/native press may clear the old key debt
                    # while the reconnect cleanup is still pending.
                    self.assertFalse(self.app._handle_mic_button_pressed(voice_slot=1))
                handoff.assert_not_called()
                tap.assert_not_called()
                reconnect.assert_called_once_with()
                self.assertEqual(self.app._voice_shortcut.pending_tokens, ("ralt",))
                self.assertTrue(self.app._voice_shortcut.controller.active)

    def test_real_restore_failure_retains_debt_and_blocks_new_handoff(self):
        from motedeck.app_voice_config import VoiceConfigMixin
        from motedeck.ime_capture_switch import CaptureSnapshot, ProcessCapture, ProcessSwitchResult
        app = self.app
        for new_press in (False, True):
            for failure in ('exception', 'partial', 'skipped'):
                with self.subTest(new_press=new_press, failure=failure):
                    owner = self._old_release(new_press=new_press)
                    snapshot = CaptureSnapshot(processes=[ProcessCapture(17, 'wetype.exe')], restore_roles=None)
                    app._ime_capture_snapshot = snapshot
                    app._restore_ime_capture_switch_locked = MethodType(
                        VoiceConfigMixin._restore_ime_capture_switch_locked, app)
                    outcome = ([17], [], [ProcessSwitchResult(17, 'wetype.exe', True, 'accepted',
                        (('console', 'ok'), ('multimedia', 'denied'), ('communications', 'ok')))])
                    kw = {'return_value': outcome if failure == 'partial' else ([], [17], [])}
                    if failure == 'exception':
                        kw = {'side_effect': OSError('restore denied')}
                    with mock.patch('motedeck.app_voice_config.ime_capture_switch.restore_ime_capture', **kw), \
                            mock.patch.object(app._voice_shortcut, 'release_pending', return_value=True), \
                            mock.patch.object(app._voice_shortcut, 'apply', return_value=True), \
                            mock.patch.object(app._supervisor, 'request_reconnect') as reconnect, \
                            mock.patch.object(app, '_maybe_start_ime_voice_handoff_delivery_locked') as handoff, \
                            mock.patch.object(app, '_apply_or_run_voice_short_tap_action_locked') as tap:
                        app._ime_voice_flush_then_key_up(None, 'restore failure', owner)
                        self.assertIs(app._ime_capture_snapshot, snapshot)
                        self.assertFalse(app._accept_ble_events)
                        self.assertFalse(app._handle_mic_button_pressed(voice_slot=1))
                    handoff.assert_not_called()
                    tap.assert_not_called()
                    reconnect.assert_called_once_with()

    def test_old_release_and_restoration_precede_new_guard_capture_and_key_down(self):
        from contextlib import ExitStack
        app = self.app
        owner = self._old_release(new_press=True)
        app._ime_voice_pending_short_tap_cycle = False
        events = []
        with ExitStack() as stack:
            def patch(target, name, result):
                stack.enter_context(mock.patch.object(target, name, side_effect=result))
            patch(app._voice_shortcut, "release_pending", lambda: events.append("OLD_UP") or True)
            patch(app, "_stop_committed_playback_unmute_locked", lambda: events.append("OLD_GUARD_STOP"))
            patch(app, "_restore_ime_capture_switch_locked", lambda: events.append("OLD_CAPTURE_RESTORE") or True)
            patch(app, "_begin_playback_unmute_locked", lambda: events.append("NEW_GUARD"))
            patch(app, "_apply_ime_capture_switch_locked", lambda: events.append("NEW_CAPTURE") or True)
            patch(app, "_switch_voice_tsf_locked", lambda _slot: None)
            patch(app, "_deliver_playback_unmute_hotkey_locked", lambda deliver: deliver())
            patch(app._voice_shortcut, "apply", lambda *_args, **_kw: events.append("NEW_DOWN") or True)
            patch(app, "_physical_voice_button_is_down_locked", lambda: True)
            def begin_delivery(slot, *, confirm_release):
                self.assertEqual(slot, 1)
                # This new press is still physically held; preserve the PR17
                # confirmation contract without bypassing the ordering check.
                self.assertFalse(confirm_release)
                events.append("NEW_DELIVERY")
                return True
            patch(app, "_begin_ime_voice_delivery_locked", begin_delivery)
            app._ime_voice_flush_then_key_up(None, "success", owner)
        self.assertEqual(events, ["OLD_UP", "OLD_GUARD_STOP", "OLD_CAPTURE_RESTORE",
                                  "NEW_GUARD", "NEW_CAPTURE", "NEW_DOWN", "NEW_DELIVERY"])


class DecoupledThresholdBoundaryTests(wiring.unittest.TestCase):
    def test_saved_native_thresholds_preserve_plugin_floor_and_physical_boundaries(self):
        from . import ptt_policy_harness as h
        with mock.patch.object(h.config, '_known_interval_button_ids',
                               lambda: set(h.key_mapping.default_button_actions())):
            for milliseconds in (100, 120, 179, 180, 250):
                for offset in (-.001, 0, .001):
                    with self.subTest(milliseconds=milliseconds, offset=offset):
                        app = h.fixture(enabled=True, threshold=milliseconds)
                        app._config['double_click_interval_ms'] = 400
                        self.assertEqual(app._voice_press_snapshot.policy.threshold_seconds,
                                         milliseconds / 1000)
                        self.assertEqual(wiring.app_module.RC003App._voice_tap_max_seconds(app),
                                         max(.18, milliseconds / 1000))
                        self.assertTrue(app._handle_mic_button_pressed())
                        h.release(app, elapsed=milliseconds / 1000 + offset)
                        app._handle_rc003_voice_short_tap_locked('physical boundary')
                        # Deliberately deliver the timer late, even if cancelled.
                        app.clock.advance(2)
                        for timer in app.timers[:]:
                            timer.fire()
                        self.assertEqual(app.events.count('KEY_DOWN'), int(offset >= 0))
                        self.assertEqual(app.events.count('KEY_UP'), int(offset >= 0))
                        self.assertEqual(app.events.count('CYCLE'), int(offset < 0))
