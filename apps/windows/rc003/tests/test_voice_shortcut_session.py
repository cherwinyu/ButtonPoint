import unittest
from unittest import mock

from motedeck import (
    injection_backend,
    voice_controller,
    voice_shortcut_session as shortcut,
    win32_input,
)


class _ManualTimer:
    def __init__(self, delay, callback):
        self.delay = delay
        self.callback = callback
        self.daemon = False
        self.started = False
        self.cancelled = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if self.started and not self.cancelled:
            self.callback()


def make_session(hotkey_text="ctrl+win", backend=shortcut._VOICE_HOTKEY_BACKEND_MARKED):
    services = mock.Mock()
    services.configured_backend.return_value = backend
    # No playback mute guard unless a test arms one explicitly: the guard
    # polls its own timer and would reorder session.timers.
    services.prepare_mute_guard.return_value = None
    trace = mock.Mock()
    trace.current_context.return_value = {}
    session = shortcut.VoiceShortcutSession(
        hotkey_text=hotkey_text, logger=mock.Mock(), trace=trace, services=services)
    session.timers = []

    def timer_factory(delay, callback):
        timer = _ManualTimer(delay, callback)
        session.timers.append(timer)
        return timer

    # Never leave a real timer running in a unit test: the repeat tick would
    # inject a real key-down 0.55 s after a synthetic KEY_DOWN.
    session.timer_factory = timer_factory
    return session, services


class RecordedTokensTests(unittest.TestCase):
    def test_recorded_tokens_combine_modifiers_and_key(self):
        session, _ = make_session("ctrl+win")
        self.assertEqual(session.recorded_tokens(), ("ctrl", "win"))

    def test_recorded_tokens_are_empty_without_a_recorded_shortcut(self):
        for text in ("", "   "):
            with self.subTest(text=text):
                session, _ = make_session(text)
                self.assertIsNone(session.hotkey)
                self.assertEqual(session.recorded_tokens(), ())


class ApplyTests(unittest.TestCase):
    def test_key_down_sends_the_recorded_tokens_and_tracks_pending_state(self):
        session, services = make_session()
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down") as down:
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        down.assert_called_once_with(("ctrl", "win"))
        self.assertEqual(session.pending_tokens, ("ctrl", "win"))
        self.assertEqual(session.pending_backend, shortcut._VOICE_HOTKEY_BACKEND_MARKED)
        self.assertEqual(session.active_backend, shortcut._VOICE_HOTKEY_BACKEND_MARKED)
        services.configured_backend.assert_called_once_with()

    def test_key_up_releases_clears_state_and_resumes_tracking(self):
        session, services = make_session()
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down"), \
                mock.patch.object(shortcut.win32_input, "send_voice_key_combo_up") as up:
            session.apply(voice_controller.VoiceHostAction.KEY_DOWN)
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_UP))
        up.assert_called_once_with(("ctrl", "win"))
        self.assertIsNone(session.pending_tokens)
        self.assertIsNone(session.pending_backend)
        self.assertIsNone(session.pending_inject_mode)
        self.assertIsNone(session.active_backend)
        services.resume_tracking.assert_called_once_with()

    def test_key_up_reuses_the_press_injection_mode(self):
        session, _ = make_session()
        backend = mock.Mock()
        with mock.patch.object(
            shortcut.injection_backend, "backend_for", return_value=backend
        ) as backend_for:
            session.apply(
                voice_controller.VoiceHostAction.KEY_DOWN,
                inject_mode=injection_backend.INJECT_MODE_WINUHID,
            )
            self.assertEqual(
                session.pending_inject_mode, injection_backend.INJECT_MODE_WINUHID
            )
            session.apply(voice_controller.VoiceHostAction.KEY_UP)
        backend_for.assert_any_call(injection_backend.INJECT_MODE_WINUHID)
        backend.key_down.assert_called_once_with(("ctrl", "win"))
        backend.key_up.assert_called_once_with(("ctrl", "win"))

    def test_overrides_replace_the_configured_backend_and_tokens(self):
        session, services = make_session()
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down") as down:
            session.apply(
                voice_controller.VoiceHostAction.KEY_DOWN,
                backend_override="override_backend",
                tokens_override=("ralt",),
                voice_slot=2,
            )
        down.assert_called_once_with(("ralt",))
        self.assertEqual(session.pending_backend, "override_backend")
        self.assertEqual(session.active_backend, "override_backend")
        services.configured_backend.assert_not_called()

    def test_unavailable_backend_clears_pending_state_and_reports_failure(self):
        session, _ = make_session()
        with mock.patch.object(
            shortcut.win32_input,
            "send_voice_key_combo_down",
            side_effect=win32_input.Win32InputUnavailableError("no backend"),
        ):
            self.assertFalse(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        self.assertIsNone(session.pending_tokens)
        self.assertIsNone(session.active_backend)

    def test_os_error_clears_pending_state_and_reports_failure(self):
        session, _ = make_session()
        with mock.patch.object(
            shortcut.win32_input,
            "send_voice_key_combo_down",
            side_effect=OSError("boom"),
        ):
            self.assertFalse(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        self.assertIsNone(session.pending_tokens)
        self.assertIsNone(session.active_backend)

    def test_incomplete_cleanup_keeps_the_release_pending_and_schedules_retry(self):
        session, _ = make_session()
        timer = mock.Mock()
        created = []

        def factory(delay, callback):
            created.append((delay, callback))
            return timer

        session.timer_factory = factory
        with mock.patch.object(
            shortcut.win32_input,
            "send_voice_key_combo_up",
            side_effect=win32_input.InputCleanupIncompleteError("stuck"),
        ):
            self.assertFalse(
                session.apply(
                    voice_controller.VoiceHostAction.KEY_UP,
                    tokens_override=("ctrl", "win"),
                )
            )
        self.assertEqual(session.pending_tokens, ("ctrl", "win"))
        self.assertEqual(len(created), 1)
        self.assertEqual(
            created[0][0], shortcut._VOICE_HOTKEY_RELEASE_RETRY_INITIAL_SECONDS
        )
        timer.start.assert_called_once_with()


class ReleasePendingTests(unittest.TestCase):
    def test_release_pending_without_pending_tokens_is_a_noop(self):
        session, services = make_session()
        self.assertTrue(session.release_pending())
        services.resume_tracking.assert_not_called()

    def test_release_pending_sends_key_up_and_resumes_tracking(self):
        session, services = make_session()
        session.pending_tokens = ("ctrl", "win")
        session.pending_backend = "backend"
        session.active_backend = "backend"
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_up") as up:
            self.assertTrue(session.release_pending())
        up.assert_called_once_with(("ctrl", "win"))
        self.assertIsNone(session.pending_tokens)
        self.assertIsNone(session.pending_backend)
        self.assertIsNone(session.active_backend)
        services.resume_tracking.assert_called_once_with()

    def test_release_pending_failure_reschedules_the_retry(self):
        session, services = make_session()
        session.pending_tokens = ("ctrl", "win")
        timer = mock.Mock()
        session.timer_factory = lambda delay, callback: timer
        with mock.patch.object(
            shortcut.win32_input,
            "send_voice_key_combo_up",
            side_effect=OSError("boom"),
        ):
            self.assertFalse(session.release_pending())
        self.assertEqual(session.pending_tokens, ("ctrl", "win"))
        timer.start.assert_called_once_with()
        services.resume_tracking.assert_not_called()


class ReleaseRetryTests(unittest.TestCase):
    def test_schedule_release_retry_is_skipped_without_pending_tokens(self):
        session, _ = make_session()
        session.schedule_release_retry()
        self.assertIsNone(session.retry_timer)

    def test_schedule_release_retry_is_skipped_while_stopping(self):
        session, _ = make_session()
        session.pending_tokens = ("ctrl",)
        session.retry_stopping = True
        session.schedule_release_retry()
        self.assertIsNone(session.retry_timer)

    def test_retry_release_ignores_a_stale_token(self):
        session, _ = make_session()
        session.pending_tokens = ("ctrl",)
        session.retry_token = object()
        with mock.patch.object(
            shortcut.VoiceShortcutSession, "release_pending"
        ) as release:
            session._retry_release(object())
        release.assert_not_called()

    def test_retry_release_doubles_the_delay_and_releases(self):
        session, _ = make_session()
        session.pending_tokens = ("ctrl",)
        token = object()
        session.retry_token = token
        session.retry_timer = mock.Mock()
        with mock.patch.object(
            shortcut.VoiceShortcutSession, "release_pending"
        ) as release:
            session._retry_release(token)
        release.assert_called_once_with()
        self.assertEqual(
            session.retry_delay,
            shortcut._VOICE_HOTKEY_RELEASE_RETRY_INITIAL_SECONDS * 2.0,
        )
        self.assertIsNone(session.retry_token)
        self.assertIsNone(session.retry_timer)

    def test_cancel_release_retry_cancels_the_timer_and_resets_state(self):
        session, _ = make_session()
        timer = mock.Mock()
        session.retry_timer = timer
        session.retry_token = object()
        session.retry_delay = 1.0
        session.cancel_release_retry()
        timer.cancel.assert_called_once_with()
        self.assertIsNone(session.retry_timer)
        self.assertIsNone(session.retry_token)
        self.assertEqual(
            session.retry_delay, shortcut._VOICE_HOTKEY_RELEASE_RETRY_INITIAL_SECONDS
        )


class HoldRepeatTests(unittest.TestCase):
    def _press(self, session):
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down"):
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))

    def test_key_down_does_not_start_typematic_repeat_for_hold_to_talk(self):
        session, _ = make_session()
        self._press(session)
        self.assertIsNone(session.repeat_timer)
        self.assertTrue(session.repeat_stopping)
        self.assertEqual(session.timers, [])

    def test_hold_to_talk_does_not_resend_the_recorded_key(self):
        session, _ = make_session()
        self._press(session)
        backend = mock.Mock()
        with mock.patch.object(
            shortcut.injection_backend, "backend_for", return_value=backend
        ) as backend_for:
            session._repeat_tick(object())
        backend_for.assert_not_called()
        backend.key_repeat.assert_not_called()

    def test_key_up_leaves_repeat_idle(self):
        session, _ = make_session()
        self._press(session)
        with mock.patch.object(
            shortcut.win32_input, "send_voice_key_combo_up"
        ), mock.patch.object(
            shortcut.injection_backend, "backend_for"
        ) as backend_for:
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_UP))
        backend_for.reset_mock()
        self.assertIsNone(session.repeat_timer)
        self.assertTrue(session.repeat_stopping)

    def test_stale_repeat_tick_is_ignored(self):
        session, _ = make_session()
        self._press(session)
        with mock.patch.object(
            shortcut.injection_backend, "backend_for"
        ) as backend_for:
            session._repeat_tick(object())
        backend_for.assert_not_called()


class MuteGuardTests(unittest.TestCase):
    def _press(self, session):
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down"):
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        return session.timers[-1]

    def test_key_down_arms_the_guard_before_injection_and_polls(self):
        session, services = make_session()
        guard = mock.Mock()
        guard.restore_if_muted.return_value = "waiting"
        services.prepare_mute_guard.return_value = guard
        poll = self._press(session)
        services.prepare_mute_guard.assert_called_once_with()
        self.assertEqual(poll.delay, shortcut._VOICE_MUTE_GUARD_POLL_SECONDS)
        timers_before = len(session.timers)
        poll.fire()
        guard.restore_if_muted.assert_called_once_with()
        self.assertEqual(len(session.timers), timers_before + 1)
        self.assertEqual(
            session.timers[-1].delay, shortcut._VOICE_MUTE_GUARD_POLL_SECONDS
        )

    def test_guard_is_ready_before_native_keydown_without_typematic(self):
        session, services = make_session()
        guard = mock.Mock()
        order = []
        services.prepare_mute_guard.side_effect = lambda: (order.append("guard") or guard)
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down",
                               side_effect=lambda *args, **kwargs: order.append("down")):
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        self.assertEqual(order, ["guard", "down"])
        self.assertIsNone(session.repeat_timer)
        self.assertEqual(len(session.timers), 1)

    def test_failed_keydown_discards_prepared_guard(self):
        session, services = make_session()
        services.prepare_mute_guard.return_value = mock.Mock()
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down",
                               side_effect=OSError("injection failed")):
            self.assertFalse(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        self.assertIsNone(session.mute_guard)
        self.assertTrue(session.mute_guard_stopping)
        self.assertEqual(session.timers, [])

    def test_external_mute_is_restored_and_logged(self):
        session, services = make_session()
        guard = mock.Mock()
        guard.restore_if_muted.return_value = "restored"
        services.prepare_mute_guard.return_value = guard
        poll = self._press(session)
        poll.fire()
        self.assertEqual(session.logger.warning.call_count, 1)

    def test_session_changed_rearms_with_a_fresh_guard(self):
        session, services = make_session()
        guard = mock.Mock()
        guard.restore_if_muted.return_value = "session_changed"
        fresh = mock.Mock()
        services.prepare_mute_guard.side_effect = [guard, fresh]
        poll = self._press(session)
        timers_before = len(session.timers)
        poll.fire()
        self.assertIs(session.mute_guard, fresh)
        self.assertEqual(len(session.timers), timers_before + 1)

    def test_session_changed_without_a_new_guard_stops_polling(self):
        session, services = make_session()
        guard = mock.Mock()
        guard.restore_if_muted.return_value = "session_changed"
        services.prepare_mute_guard.side_effect = [guard, None]
        poll = self._press(session)
        timers_before = len(session.timers)
        poll.fire()
        self.assertTrue(session.mute_guard_stopping)
        self.assertIsNone(session.mute_guard)
        self.assertEqual(len(session.timers), timers_before)

    def test_key_up_stops_the_polling_and_discards_the_guard(self):
        session, services = make_session()
        guard = mock.Mock()
        services.prepare_mute_guard.return_value = guard
        poll = self._press(session)
        with mock.patch.object(
            shortcut.win32_input, "send_voice_key_combo_up"
        ):
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_UP))
        self.assertTrue(poll.cancelled)
        self.assertIsNone(session.mute_guard)
        poll.fire()
        guard.restore_if_muted.assert_not_called()

    def test_failed_polling_stops_the_guard(self):
        session, services = make_session()
        guard = mock.Mock()
        guard.restore_if_muted.side_effect = OSError("audio gone")
        services.prepare_mute_guard.return_value = guard
        poll = self._press(session)
        poll.fire()
        self.assertTrue(session.mute_guard_stopping)
        self.assertIsNone(session.mute_guard_timer)

    def test_prepare_failure_never_breaks_the_hotkey(self):
        session, services = make_session()
        services.prepare_mute_guard.side_effect = OSError("no audio endpoint")
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down") as send:
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        send.assert_called_once()
        # ButtonPoint intentionally never repeats hold-to-talk keydowns.
        self.assertEqual(session.timers, [])
        self.assertIsNone(session.mute_guard)


class IntervalWakeTests(unittest.TestCase):
    def test_one_hold_reuses_the_waiter_and_cancel_drops_the_callback(self):
        spawned = []

        def spawn(target):
            spawned.append(target)

            class Handle:
                pass

            return Handle()

        wake = shortcut.IntervalWake(spawn=spawn)
        calls = []
        wake.schedule(0.05, lambda: calls.append("first"))
        wake.schedule(0.05, lambda: calls.append("second"))
        self.assertEqual(wake.starts, 1)
        self.assertEqual(len(spawned), 1)
        with wake._lock:
            callback = wake._callback
            wake._callback = None
        callback()
        self.assertEqual(calls, ["second"])
        wake.schedule(0.05, lambda: calls.append("third"))
        self.assertEqual(wake.starts, 1)
        wake.cancel()
        with wake._lock:
            self.assertIsNone(wake._callback)

    def test_production_mute_poll_uses_one_wake(self):
        session, services = make_session()
        session.timer_factory = shortcut.threading.Timer
        spawned = []

        def spawn(target):
            spawned.append(target)

            class Handle:
                pass

            return Handle()

        session.wake_factory = lambda: shortcut.IntervalWake(spawn=spawn)
        guard = mock.Mock()
        guard.restore_if_muted.return_value = "waiting"
        services.prepare_mute_guard.return_value = guard
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down"):
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        self.assertEqual(session.mute_wake.starts, 1)
        with session.mute_wake._lock:
            callback = session.mute_wake._callback
            session.mute_wake._callback = None
        callback()
        guard.restore_if_muted.assert_called_once_with()
        self.assertEqual(session.mute_wake.starts, 1)
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_up"):
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_UP))
        self.assertIsNone(session.mute_guard)
        self.assertIsNone(session.mute_wake)
        self.assertEqual(len(spawned), 1)

    def test_wake_start_failure_keeps_the_hotkey_and_stops_the_guard(self):
        session, services = make_session()
        session.timer_factory = shortcut.threading.Timer

        def spawn(_target):
            raise RuntimeError("can't start new thread")

        session.wake_factory = lambda: shortcut.IntervalWake(spawn=spawn)
        guard = mock.Mock()
        services.prepare_mute_guard.return_value = guard
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_down") as down:
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_DOWN))
        down.assert_called_once()
        self.assertEqual(session.pending_tokens, ("ctrl", "win"))
        self.assertTrue(session.mute_guard_stopping)
        self.assertIsNone(session.mute_guard)
        self.assertIsNone(session.mute_guard_timer)
        self.assertIsNone(session.mute_wake)
        session.logger.exception.assert_called()
        with mock.patch.object(shortcut.win32_input, "send_voice_key_combo_up") as up:
            self.assertTrue(session.apply(voice_controller.VoiceHostAction.KEY_UP))
        up.assert_called_once()
        self.assertIsNone(session.pending_tokens)

    def test_loop_reuses_one_waiter_and_cancel_exits_without_a_late_poll(self):
        spawned = []

        def spawn(target):
            spawned.append(target)

            class Handle:
                pass

            return Handle()

        wake = shortcut.IntervalWake(spawn=spawn)
        waits = []

        def wait(delay, _event):
            waits.append(delay)
            if len(waits) == 1:
                return False
            wake.cancel()
            return True

        wake._wait = wait
        calls = []

        def tick():
            calls.append(wake.starts)
            wake.schedule(0.05, tick)

        wake.schedule(0.05, tick)
        spawned[0]()
        self.assertEqual(wake.starts, 1)
        self.assertEqual(calls, [1])
        self.assertTrue(wake._stopped)
        self.assertEqual(waits, [0.05, 0.05])

        missed = []
        cancelled = shortcut.IntervalWake(spawn=spawn)

        def cancel_during_wait(_delay, _event):
            cancelled.cancel()
            return True

        cancelled._wait = cancel_during_wait
        cancelled.schedule(0.05, lambda: missed.append("late"))
        spawned[-1]()
        self.assertEqual(missed, [])
        self.assertTrue(cancelled._stopped)


class VoiceControllerTests(unittest.TestCase):
    def test_press_marks_the_session_active_until_reset(self):
        session, _ = make_session()
        self.assertFalse(session.controller.active)
        action = session.controller.on_mic_button_pressed()
        self.assertEqual(action, voice_controller.VoiceHostAction.KEY_DOWN)
        self.assertTrue(session.controller.active)
        self.assertEqual(
            session.controller.reset(), voice_controller.VoiceHostAction.KEY_UP
        )
        self.assertFalse(session.controller.active)
        self.assertIsNone(session.controller.reset())

    def test_cancel_pending_clears_the_session_without_a_host_action(self):
        session, _ = make_session()
        session.controller.on_mic_button_pressed()
        self.assertTrue(session.controller.active)
        session.controller.cancel_pending()
        self.assertFalse(session.controller.active)
        self.assertIsNone(session.controller.reset())


if __name__ == "__main__":
    unittest.main()
