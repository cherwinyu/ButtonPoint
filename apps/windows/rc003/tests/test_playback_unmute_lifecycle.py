"""Closed-fake regressions for P12-B1 and P13-M1 on the motedeck path.

These tests mock catalogs, sinks, capture routing and press-path helpers.
They do not install hooks, send real keystrokes, start RC003App, or touch
real audio devices.
"""
from __future__ import annotations

import threading
import unittest
from types import MethodType, SimpleNamespace
from unittest import mock

from motedeck import playback_unmute_guard as unmute
from motedeck.app_voice_capture import VoiceCaptureMixin
from motedeck.app_voice_config import VoiceConfigMixin


def _observation(muted, *, key="endpoint|session"):
    return SimpleNamespace(
        key=key,
        pid=123,
        image="qqmusic.exe",
        state=1,
        muted=muted,
        volume=0.5,
        system_sounds=False,
        flow="Render",
        disconnected=False,
    )


def _arm_async_guard(*, generation=7, pending=True, muted_now=True):
    subject = unmute.PlaybackUnmuteGuard.__new__(unmute.PlaybackUnmuteGuard)
    subject._synchronous = False
    subject._lock = threading.Lock()
    subject._shutdown = False
    subject._commands = []
    subject._running = True
    subject._wake = SimpleNamespace(wake=lambda: None, wait=lambda timeout=None: None)
    subject._active = generation
    subject._subscribed_gen = generation
    subject._ended = set()
    subject._gate_open = True
    subject._restored = set()
    subject._rechecks = {}
    subject._last_muted = {"endpoint|session": False}
    subject._allowlist = {"qqmusic.exe"}
    subject._switch_at_write_fn = lambda: True
    subject._allowlist_at_write_fn = None
    subject._logger = SimpleNamespace(
        info=lambda *a, **k: None,
        exception=lambda *a, **k: None,
    )
    subject.decisions = []
    subject.writes = []
    now = _observation(muted_now)
    subject._eligible = [_observation(False)]
    writes = []

    def restore(key):
        writes.append(
            {
                "key": key,
                "end_already_queued": bool(subject._commands),
                "gate": subject._gate_open,
                "ended": generation in subject._ended,
                "shutdown": subject._shutdown,
            }
        )
        return True

    subject._catalog = SimpleNamespace(
        read=lambda key: now,
        unmute=restore,
        close=lambda: True,
        unregister=lambda *a, **k: None,
    )
    flags = [True] if pending else []
    subject._sink = SimpleNamespace(
        count=1,
        take_dead=lambda i: False,
        take_pending=lambda i: flags.pop() if flags else False,
        clear_generation=lambda i: None,
        destroy=lambda: 0,
        set_generation=lambda i, g: None,
    )
    return subject, writes


class StopDrainsBeforeEndTests(unittest.TestCase):
    def test_stop_during_idle_wait_does_not_restore_before_end(self):
        subject, writes = _arm_async_guard(generation=7, pending=True)
        stop_state = {}

        def fake_wait(timeout=None):
            self.assertIsNone(timeout)
            self.assertEqual(subject._commands, [])
            subject.stop(7)
            stop_state.update(
                queued=list(subject._commands),
                gate=subject._gate_open,
                ended=7 in subject._ended,
            )
            return None

        subject._wake.wait = fake_wait
        subject._loop()
        self.assertEqual(stop_state["queued"], [("end", 7, "key_up")])
        self.assertTrue(stop_state["ended"])
        self.assertFalse(stop_state["gate"])
        self.assertEqual(writes, [])
        self.assertFalse(subject._gate_open)
        self.assertIn(7, subject._ended)
        self.assertNotIn("restored", subject.decisions)
        self.assertFalse(subject._running)

    def test_cancel_during_idle_wait_does_not_restore_before_end(self):
        subject, writes = _arm_async_guard(generation=7, pending=True)
        cancel_state = {}

        def fake_wait(timeout=None):
            self.assertIsNone(timeout)
            subject.cancel(7)
            cancel_state.update(
                queued=list(subject._commands),
                gate=subject._gate_open,
                ended=7 in subject._ended,
            )
            return None

        subject._wake.wait = fake_wait
        subject._loop()
        self.assertEqual(cancel_state["queued"], [("end", 7, "cancelled")])
        self.assertTrue(cancel_state["ended"])
        self.assertFalse(cancel_state["gate"])
        self.assertEqual(writes, [])
        self.assertNotIn("restored", subject.decisions)

    def test_idle_mute_without_stop_still_restores(self):
        subject, writes = _arm_async_guard(generation=7, pending=True)
        subject._drain_mutes()
        self.assertEqual(len(writes), 1)
        self.assertIn("restored", subject.decisions)
        self.assertFalse(writes[0]["end_already_queued"])
        self.assertFalse(writes[0]["ended"])
        self.assertTrue(writes[0]["gate"])

    def test_drain_and_restore_reject_ended_generation(self):
        subject, writes = _arm_async_guard(generation=7, pending=True)
        subject._ended.add(7)
        subject._drain_mutes()
        self.assertEqual(writes, [])
        subject._maybe_restore(0, subject._eligible[0])
        self.assertEqual(writes, [])
        self.assertNotIn("restored", subject.decisions)

    def test_drain_and_restore_reject_shutdown(self):
        subject, writes = _arm_async_guard(generation=7, pending=True)
        subject._shutdown = True
        subject._drain_mutes()
        self.assertEqual(writes, [])
        subject._maybe_restore(0, subject._eligible[0])
        self.assertEqual(writes, [])
        self.assertNotIn("restored", subject.decisions)


class CaptureSwitchUnmuteTests(unittest.TestCase):
    def _apply_subject(self, *, enabled=True, snapshot=None):
        subject = SimpleNamespace(
            _ime_capture_snapshot=snapshot,
            _logger=SimpleNamespace(info=lambda *a, **k: None),
        )
        subject._ime_capture_switch_enabled = lambda: enabled
        subject._cancel_deferred_ime_capture_restore_locked = MethodType(
            VoiceConfigMixin._cancel_deferred_ime_capture_restore_locked,
            subject,
        )
        subject._apply_ime_capture_switch_locked = MethodType(
            VoiceConfigMixin._apply_ime_capture_switch_locked,
            subject,
        )
        return subject

    def test_apply_swallowed_exception_returns_false_without_snapshot(self):
        subject = self._apply_subject()
        with mock.patch(
            "motedeck.app_voice_config.ime_capture_switch.set_ime_capture_to_cable",
            side_effect=RuntimeError("boom"),
        ):
            result = subject._apply_ime_capture_switch_locked()
        self.assertIs(result, False)
        self.assertIsNone(subject._ime_capture_snapshot)

    def test_apply_success_returns_true_and_stores_snapshot(self):
        subject = self._apply_subject()
        snapshot = object()
        with mock.patch(
            "motedeck.app_voice_config.ime_capture_switch.set_ime_capture_to_cable",
            return_value=(snapshot, [11], [22]),
        ):
            result = subject._apply_ime_capture_switch_locked()
        self.assertIs(result, True)
        self.assertIs(subject._ime_capture_snapshot, snapshot)

    def test_apply_disabled_or_existing_snapshot_returns_true_without_set(self):
        held = object()
        with mock.patch(
            "motedeck.app_voice_config.ime_capture_switch.set_ime_capture_to_cable",
        ) as mocked:
            disabled = self._apply_subject(enabled=False)
            self.assertIs(disabled._apply_ime_capture_switch_locked(), True)
            held_subject = self._apply_subject(snapshot=held)
            self.assertIs(held_subject._apply_ime_capture_switch_locked(), True)
            self.assertIs(held_subject._ime_capture_snapshot, held)
        mocked.assert_not_called()

    def _press_subject(self, *, apply_result, already_committed=False):
        events = []

        class Guard:
            def __init__(self):
                self.cancelled = []
                self.started = []

            def start(self, generation):
                self.started.append(generation)
                events.append(("start", generation))

            def cancel(self, generation):
                self.cancelled.append(generation)
                events.append(("cancel", generation))

        guard = Guard()
        ble = SimpleNamespace(send_mic_open_threadsafe=lambda: events.append("mic_open"))
        subject = SimpleNamespace(
            _playback_unmute_generation=0,
            _playback_unmute_hotkey_generation=1 if already_committed else None,
            _accept_input_events=True,
            _accept_ble_events=True,
            _ble_session=ble,
            _voice_shortcut=SimpleNamespace(
                pending_tokens=None,
                controller=SimpleNamespace(
                    on_mic_button_pressed=lambda: "press-action",
                    cancel_pending=lambda: events.append("controller_cancel"),
                ),
                apply=lambda *a, **k: events.append("hotkey_apply") or True,
            ),
            _voice_pcm_forwarding_enabled=False,
            _plugin_voice_press_token=None,
            _plugin_voice_capture_pending=False,
            _plugin_voice_audio_active=False,
            _plugin_voice_injected_tokens=None,
            _plugin_voice_started_this_press=False,
            _voice_audio=SimpleNamespace(open=lambda: events.append("output_open") or True),
            _ime_voice_capture_pending=False,
            _voice_delayed_press_token=None,
            _voice_press_snapshot=None,
            _logger=SimpleNamespace(
                info=lambda *a, **k: None,
                warning=lambda *a, **k: None,
            ),
            _playback_unmute_guard=guard,
            _diagnostic_trace=SimpleNamespace(
                emit=lambda *a, **k: events.append(("trace", a[0] if a else k)),
                current_context=lambda: {},
            ),
        )
        subject._voice_slot_is_plugin = lambda slot: False
        subject._force_release_plugin_voice_tokens_locked = lambda reason: events.append(
            ("clear_plugin", reason)
        )
        subject._defer_ime_voice_press_if_releasing_locked = lambda *a: False
        subject._drop_voice_delayed_press_locked = lambda: events.append("drop_previous")
        subject._ensure_voice_diagnostic_attempt = lambda: None
        subject._playback_unmute_enabled = lambda: True
        subject._ensure_playback_unmute_guard = lambda: guard
        subject._apply_ime_capture_switch_locked = lambda: events.append("apply") or apply_result
        subject._arm_ime_voice_capture_locked = lambda slot: events.append(("arm_capture", slot))
        subject._capture_voice_focus_before = lambda: events.append("focus")
        subject._voice_shortcut_press_delay_enabled = lambda slot: False
        subject._ime_voice_session_needs_handoff_locked = lambda: False
        subject._switch_voice_tsf_locked = lambda slot: events.append(("tsf", slot))
        subject._voice_slot_inject_mode = lambda slot: "test"
        subject._set_runtime_voice_result = lambda value: events.append(("runtime", value))
        subject._set_runtime_voice_active = lambda value: events.append(("active", value))
        subject._arm_voice_hold_watchdog_locked = lambda: True
        subject._uses_local_voice_microphone = lambda: False
        subject._cancel_ime_voice_capture_locked = lambda reason: events.append(("cancel_ime", reason))
        subject._restore_ime_capture_switch_locked = lambda: events.append("restore") or True
        subject._finish_voice_diagnostic_attempt = lambda *a, **k: events.append(
            ("diagnostic", k.get("reason") or (a[0] if a else None))
        )
        for name in (
            "_playback_authority",
            "_playback_owner_locked",
            "_revoke_physical_playback_locked",
            "_begin_playback_unmute_locked",
        ):
            setattr(subject, name, MethodType(getattr(VoiceCaptureMixin, name), subject))
        subject._cancel_uncommitted_playback_unmute_locked = MethodType(
            VoiceCaptureMixin._cancel_uncommitted_playback_unmute_locked, subject
        )

        def deliver(deliver_fn):
            events.append("deliver")
            delivered = bool(deliver_fn())
            if delivered:
                subject._playback_unmute_hotkey_generation = subject._playback_unmute_generation
                events.append(("committed", subject._playback_unmute_hotkey_generation))
            return delivered

        subject._deliver_playback_unmute_hotkey_locked = deliver
        return subject, guard, events

    def test_capture_switch_failure_cancels_uncommitted_unmute_but_continues_press(self):
        subject, guard, events = self._press_subject(apply_result=False)
        with mock.patch(
            "motedeck.app_voice_capture.vokie_bridge.active_bridge",
            return_value=None,
        ):
            result = VoiceCaptureMixin._handle_mic_button_pressed(subject, voice_slot=1)
        self.assertIs(result, True)
        self.assertEqual(guard.started, [1])
        self.assertEqual(guard.cancelled, [1])
        self.assertIn("output_open", events)
        self.assertIn("deliver", events)
        self.assertIn(("committed", 1), events)
        self.assertIn("mic_open", events)
        start_at = events.index(("start", 1))
        apply_at = events.index("apply")
        cancel_at = events.index(("cancel", 1))
        open_at = events.index("output_open")
        deliver_at = events.index("deliver")
        self.assertLess(start_at, apply_at)
        self.assertLess(apply_at, cancel_at)
        self.assertLess(cancel_at, open_at)
        self.assertLess(open_at, deliver_at)
        self.assertNotIn(("diagnostic", "capture_recovery_pending"), events)

    def test_capture_switch_success_does_not_cancel_unmute(self):
        subject, guard, events = self._press_subject(apply_result=True)
        with mock.patch(
            "motedeck.app_voice_capture.vokie_bridge.active_bridge",
            return_value=None,
        ):
            result = VoiceCaptureMixin._handle_mic_button_pressed(subject, voice_slot=1)
        self.assertIs(result, True)
        self.assertEqual(guard.started, [1])
        self.assertEqual(guard.cancelled, [])
        self.assertIn(("committed", 1), events)

    def test_committed_hotkey_generation_is_not_cancelled(self):
        subject, guard, events = self._press_subject(apply_result=False, already_committed=True)
        # The current generation will be incremented to 1 on start, matching
        # an already committed hotkey generation. Cancel must refuse.
        subject._playback_unmute_generation = 0
        subject._playback_unmute_hotkey_generation = 1
        with mock.patch(
            "motedeck.app_voice_capture.vokie_bridge.active_bridge",
            return_value=None,
        ):
            result = VoiceCaptureMixin._handle_mic_button_pressed(subject, voice_slot=1)
        self.assertIs(result, True)
        self.assertEqual(guard.started, [1])
        self.assertEqual(guard.cancelled, [])
        subject._cancel_uncommitted_playback_unmute_locked()
        self.assertEqual(guard.cancelled, [])
        self.assertNotIn(("cancel", 1), events)


if __name__ == "__main__":
    unittest.main()
