"""Mocked bounds for the voice-gesture diagnostic samples."""

from __future__ import annotations

import gc
import logging
import threading
import time
import unittest
import weakref
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from motedeck import config, voice_controller, voice_gesture_diag, voice_shortcut_session


class _Trace:
    def __init__(self):
        self.enabled = True
        self.events = []

    def current_context(self):
        return {"gesture_id": "gesture", "attempt_id": "attempt", "action": "key_down"}

    def emit(self, event, **fields):
        self.events.append((event, fields))
        return True


class _Hook:
    def __init__(self):
        self.unhooked = False

    def unhook(self):
        self.unhooked = True


class _Starter:
    def __init__(self):
        self.calls = []
        self.ready = threading.Condition()

    def wait_for_call(self, index):
        with self.ready:
            return self.ready.wait_for(lambda: len(self.calls) > index, timeout=1)

    def __call__(self, stop, dispatch, processes):
        hook = _Hook()
        record = {
            "stop": stop,
            "dispatch": dispatch,
            "processes": processes,
            "hook": hook,
        }
        with self.ready:
            self.calls.append(record)
            self.ready.notify_all()
        stop.wait()
        return [hook]


def _diag(trace, starter, *, key_state=None, focus=None, enabled=None):
    return voice_gesture_diag.VoiceGestureDiag(
        trace,
        enabled=enabled or (lambda: True),
        key_state=key_state or (lambda: {"rctrl": False, "lctrl": False}),
        focus=focus or (lambda: {
            "foreground_pid": 35512,
            "foreground_class": "Chrome_WidgetWin_1",
            "foreground_hkl": 0x08040804,
        }),
        processes=lambda: [(82456, "wetype_server.exe"), (1, "notepad.exe")],
        observer_starter=starter,
    )


class VoiceGestureDiagTests(unittest.TestCase):
    def test_samples_bracket_one_gesture_and_do_not_claim_acceptance(self):
        trace = _Trace()
        starter = _Starter()
        diag = _diag(trace, starter)
        self.addCleanup(diag.close)
        generation = diag.note_before_press({"gesture_id": "g1", "attempt_id": "a1"})
        self.assertTrue(starter.wait_for_call(0))
        starter.calls[0]["dispatch"]({
            "event": "show",
            "pid": 82456,
            "image": "wetype_server.exe",
            "class_name": "some.unverified.window",
            "title": "must-not-be-stored",
        })
        diag.note_after_native_down(native_call_returned=True)
        diag.note_after_native_up(native_call_returned=True)
        phases = [fields["phase"] for event, fields in trace.events if event == "voice_gesture_diag"]
        self.assertEqual(phases, ["before_press", "after_native_down", "after_native_up"])
        for event, fields in trace.events:
            if event == "voice_gesture_diag":
                self.assertEqual(fields["target_response"], "unknown")
                self.assertNotIn("target_accepted", fields)
            self.assertEqual(fields["voice_ui"], "unknown")
            self.assertNotIn("title", fields)
            self.assertNotIn("text", fields)
            self.assertEqual(fields["generation"], generation)
        windows = [fields for event, fields in trace.events if event == "voice_gesture_window"]
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0]["image"], "wetype_server.exe")
        self.assertEqual(windows[0]["window_change"], "show")
        self.assertEqual(windows[0]["voice_ui_basis"], "no_verified_signature")
        self.assertTrue(diag.close())
        self.assertTrue(starter.calls[0]["hook"].unhooked)

    def test_missing_window_event_stays_unknown(self):
        trace = _Trace()
        diag = _diag(trace, _Starter())
        self.addCleanup(diag.close)
        diag.note_before_press({})
        diag.note_after_native_down(native_call_returned=True)
        diag.note_after_native_up(native_call_returned=True)
        self.assertFalse(any(event == "voice_gesture_window" for event, _fields in trace.events))
        self.assertTrue(all(fields["voice_ui"] == "unknown" for _event, fields in trace.events))

    def test_unrelated_process_and_failed_sample_do_not_block(self):
        trace = _Trace()
        starter = _Starter()

        def boom():
            raise RuntimeError("sampler failed")

        diag = _diag(trace, starter, key_state=boom, focus=boom)
        self.addCleanup(diag.close)
        generation = diag.note_before_press({})
        self.assertIsNotNone(generation)
        self.assertTrue(starter.wait_for_call(0))
        starter.calls[0]["dispatch"]({
            "event": "show",
            "pid": 1,
            "image": "notepad.exe",
            "class_name": "Notepad",
        })
        diag.note_after_native_down(native_call_returned=True)
        self.assertFalse(any(event == "voice_gesture_window" for event, _fields in trace.events))
        down = [fields for event, fields in trace.events if fields.get("phase") == "after_native_down"]
        self.assertEqual(down[0]["native_call_returned"], True)
        self.assertEqual(down[0]["system_key_down"]["rctrl"], False)
        self.assertEqual(down[0]["ime_activation"], "unknown")

    def test_repeat_gesture_and_late_event_stay_on_their_generation(self):
        trace = _Trace()
        starter = _Starter()
        diag = _diag(trace, starter)
        self.addCleanup(diag.close)
        first = diag.note_before_press({"gesture_id": "g1"})
        self.assertTrue(starter.wait_for_call(0))
        first_dispatch = starter.calls[0]["dispatch"]
        second = diag.note_before_press({"gesture_id": "g2"})
        self.assertTrue(starter.wait_for_call(1))
        first_dispatch({
            "event": "hide",
            "pid": 82456,
            "image": "wetype_server.exe",
            "class_name": "late",
        })
        starter.calls[1]["dispatch"]({
            "event": "show",
            "pid": 82456,
            "image": "wetype_server.exe",
            "class_name": "current",
        })
        windows = [fields for event, fields in trace.events if event == "voice_gesture_window"]
        self.assertEqual([item["generation"] for item in windows], [second])
        self.assertNotEqual(first, second)
        self.assertTrue(starter.calls[0]["stop"].is_set())

    def test_close_unhooks_and_drops_a_late_callback(self):
        trace = _Trace()
        starter = _Starter()
        diag = _diag(trace, starter)
        diag.note_before_press({})
        self.assertTrue(starter.wait_for_call(0))
        dispatch = starter.calls[0]["dispatch"]
        diag.close()
        dispatch({
            "event": "show",
            "pid": 82456,
            "image": "wetype_server.exe",
            "class_name": "after-close",
        })
        self.assertTrue(starter.calls[0]["hook"].unhooked)
        self.assertFalse(any(event == "voice_gesture_window" for event, _fields in trace.events))

    def test_sampler_failure_does_not_stop_the_shortcut_send(self):
        trace = _Trace()
        starter = _Starter()

        def boom():
            raise RuntimeError("down state unavailable")

        diag = _diag(trace, starter, key_state=boom)
        sent = []

        def send_action(self, action, tokens, inject_mode, require_tracked_hold=True):
            sent.append((action, tokens))

        session = voice_shortcut_session.VoiceShortcutSession(
            hotkey_text="rctrl",
            logger=logging.getLogger("voice-gesture-diag-test"),
            trace=trace,
            services=voice_shortcut_session.ShortcutServices(
                configured_backend=lambda: "marked_keybd_event",
                resume_tracking=lambda: None,
                set_result=lambda *args, **kwargs: None,
                current_state=lambda: None,
                request_cleanup=lambda: None,
                prepare_mute_guard=lambda: None,
            ),
        )
        session.gesture_diag = diag
        session.send_action = send_action.__get__(session, voice_shortcut_session.VoiceShortcutSession)
        self.addCleanup(diag.close)
        self.assertTrue(session.apply(
            voice_controller.VoiceHostAction.KEY_DOWN,
            tokens_override=("rctrl",),
        ))
        self.assertEqual(sent, [(voice_controller.VoiceHostAction.KEY_DOWN, ("rctrl",))])
        phases = [fields["phase"] for event, fields in trace.events if event == "voice_gesture_diag"]
        self.assertEqual(phases, ["before_press", "after_native_down"])
        self.assertTrue(session.apply(
            voice_controller.VoiceHostAction.KEY_UP,
            tokens_override=("rctrl",),
        ))
        phases = [fields["phase"] for event, fields in trace.events if event == "voice_gesture_diag"]
        self.assertEqual(phases, ["before_press", "after_native_down", "after_native_up"])

    def test_failed_send_is_not_reported_as_returned(self):
        trace = _Trace()
        diag = _diag(trace, _Starter())
        session = voice_shortcut_session.VoiceShortcutSession(
            hotkey_text="rctrl",
            logger=logging.getLogger("voice-gesture-diag-test"),
            trace=trace,
            services=voice_shortcut_session.ShortcutServices(
                configured_backend=lambda: "marked_keybd_event",
                resume_tracking=lambda: None,
                set_result=lambda *args, **kwargs: None,
                current_state=lambda: None,
                request_cleanup=lambda: None,
                prepare_mute_guard=lambda: None,
            ),
        )
        session.gesture_diag = diag

        def send_action(self, action, tokens, inject_mode, require_tracked_hold=True):
            raise OSError("backend rejected the call")

        session.send_action = send_action.__get__(session, voice_shortcut_session.VoiceShortcutSession)
        self.addCleanup(diag.close)
        self.assertFalse(session.apply(
            voice_controller.VoiceHostAction.KEY_DOWN,
            tokens_override=("rctrl",),
        ))
        down = [fields for event, fields in trace.events if fields.get("phase") == "after_native_down"]
        self.assertEqual(down[0]["native_call_returned"], False)
        self.assertEqual(down[0]["target_response"], "unknown")

    def test_disabled_flag_skips_sampling(self):
        trace = _Trace()
        starter = _Starter()
        diag = _diag(trace, starter, enabled=lambda: False)
        self.assertIsNone(diag.note_before_press({}))
        self.assertEqual(starter.calls, [])
        self.assertEqual(trace.events, [])

    def test_bounds_do_not_poll_windows_or_record_keys(self):
        source_path = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "voice_gesture_diag.py"
        source = source_path.read_text(encoding="utf-8")
        self.assertNotIn("EnumWindows", source)
        self.assertNotIn("WH_KEYBOARD", source)
        self.assertNotIn("0xFFFFFFFF", source)
        self.assertEqual(
            voice_gesture_diag.WINDOW_OBSERVER_LIMIT_SECONDS, 30.0
        )
        self.assertIn("MsgWaitForMultipleObjects", source)
        self.assertIn("GetAsyncKeyState", source)
        self.assertIn("GetKeyboardLayout", source)
        trace = _Trace()
        starter = _Starter()
        diag = _diag(trace, starter)
        self.addCleanup(diag.close)
        diag.note_before_press({})
        self.assertTrue(starter.wait_for_call(0))
        diag.note_after_native_down(native_call_returned=True)
        diag.note_after_native_up(native_call_returned=True)
        self.assertEqual(len(starter.calls), 1)
        self.assertEqual(
            starter.calls[0]["processes"],
            [(82456, "wetype_server.exe")],
        )


class BoundedWindowObserverTests(unittest.TestCase):
    def _run(self, pids, install, wait, stop=None, after_install=None, clock=None):
        unhooked = []
        holder_seen = []

        def unhook(handle):
            holder_seen.append(handle)
            unhooked.append(handle)
            return True

        reason = voice_gesture_diag.run_bounded_window_observer(
            pids,
            install,
            unhook,
            wait,
            stop or threading.Event(),
            clock=clock or (lambda: 0.0),
            after_install=after_install,
        )
        return reason, unhooked, holder_seen

    def test_deadline_exits_without_release_in_one_wait(self):
        calls = []
        created = []

        def install(pid):
            created.append(pid)
            return pid

        def wait(timeout_ms):
            calls.append(timeout_ms)
            return "timeout"

        reason, unhooked, _seen = self._run([79400, 82456], install, wait)
        self.assertEqual(reason, "deadline")
        self.assertEqual(calls, [30000])
        self.assertEqual(unhooked, [79400, 82456])
        self.assertEqual(created, [79400, 82456])

    def test_nth_hook_startup_and_pump_failures_release_existing_hooks(self):
        def install_nth(pid):
            if pid == 2:
                raise OSError("nth hook")
            return pid

        with self.assertRaises(OSError):
            self._run([1, 2, 3], install_nth, lambda timeout_ms: "timeout")
        _reason, unhooked, _seen = self._run(
            [1], lambda pid: pid, lambda timeout_ms: "timeout"
        )
        # Recreate the nth case and keep its unhook list.
        unhooked = []

        def unhook(handle):
            unhooked.append(handle)
            return True

        with self.assertRaises(OSError):
            voice_gesture_diag.run_bounded_window_observer(
                [1, 2, 3], install_nth, unhook, lambda timeout_ms: "timeout",
                threading.Event(), clock=lambda: 0.0,
            )
        self.assertEqual(unhooked, [1])

        unhooked.clear()

        def install_ok(pid):
            return pid

        with self.assertRaises(OSError):
            voice_gesture_diag.run_bounded_window_observer(
                [7, 8], install_ok, unhook, lambda timeout_ms: "timeout",
                threading.Event(), clock=lambda: 0.0,
                after_install=lambda: (_ for _ in ()).throw(OSError("startup")),
            )
        self.assertEqual(unhooked, [7, 8])

        unhooked.clear()

        def pump(_timeout_ms):
            raise OSError("pump")

        with self.assertRaises(OSError):
            voice_gesture_diag.run_bounded_window_observer(
                [4, 5], install_ok, unhook, pump, threading.Event(),
                clock=lambda: 0.0,
            )
        self.assertEqual(unhooked, [4, 5])

    def test_unhook_happens_before_the_callback_holder_is_dropped(self):
        holder = ["callback"]
        seen = []

        def unhook(handle):
            seen.append((handle, list(holder)))
            return True

        voice_gesture_diag.release_observer_hooks(unhook, [11, 12], holder)
        self.assertEqual(seen, [(11, ["callback"]), (12, ["callback"])])
        self.assertEqual(holder, [])

    def test_message_wake_uses_remaining_time_not_a_poll_interval(self):
        now = [0.0]
        calls = []

        def clock():
            return now[0]

        def wait(timeout_ms):
            calls.append(timeout_ms)
            if len(calls) == 1:
                now[0] = 10.0
                return "message"
            return "timeout"

        reason = voice_gesture_diag.await_window_observer(
            threading.Event(), wait, 30.0, clock
        )
        self.assertEqual(reason, "deadline")
        self.assertEqual(calls, [30000, 20000])
        self.assertNotIn(100, calls)

    def test_repeat_close_and_late_callback_do_not_keep_hooks(self):
        trace = _Trace()
        starter = _Starter()
        diag = _diag(trace, starter)
        first = diag.note_before_press({"gesture_id": "g1"})
        self.assertTrue(starter.wait_for_call(0))
        second = diag.note_before_press({"gesture_id": "g2"})
        self.assertTrue(starter.wait_for_call(1))
        diag.close()
        starter.calls[0]["dispatch"]({
            "event": "show", "pid": 82456, "image": "wetype_server.exe",
            "class_name": "late",
        })
        starter.calls[1]["dispatch"]({
            "event": "show", "pid": 82456, "image": "wetype_server.exe",
            "class_name": "late",
        })
        self.assertNotEqual(first, second)
        self.assertTrue(all(call["hook"].unhooked for call in starter.calls))
        self.assertFalse(any(
            event == "voice_gesture_window" for event, _fields in trace.events
        ))

    def test_close_drains_retired_observers_from_replacement_and_release(self):
        for retire in ("replacement", "release"):
            with self.subTest(retire=retire):
                trace = _Trace()
                entered = [threading.Event(), threading.Event()]
                first_can_exit = threading.Event()
                hooks = [_Hook(), _Hook()]
                calls = []

                def starter(stop, dispatch, _processes):
                    index = len(calls)
                    calls.append(dispatch)
                    entered[index].set()
                    stop.wait(2)
                    if index == 0:
                        first_can_exit.wait(2)
                    return [hooks[index]]

                diag = _diag(trace, starter)
                original_join = voice_gesture_diag._Observer.join

                def joined(observer, timeout):
                    if observer.generation == first:
                        first_can_exit.set()
                    return original_join(observer, timeout)

                try:
                    first = diag.note_before_press({"gesture_id": "old"})
                    self.assertTrue(entered[0].wait(1))
                    if retire == "release":
                        diag.note_after_native_up(native_call_returned=True)
                    diag.note_before_press({"gesture_id": "new"})
                    self.assertTrue(entered[1].wait(1))
                    self.assertFalse(hooks[0].unhooked)
                    with patch.object(voice_gesture_diag._Observer, "join", joined):
                        complete = diag.close()
                    self.assertTrue(all(hook.unhooked for hook in hooks))
                    self.assertTrue(complete)
                    self.assertIsNone(diag.note_before_press({"gesture_id": "too-late"}))
                    for dispatch in calls:
                        dispatch({"event": "show", "image": "wetype_server.exe"})
                    self.assertFalse(any(event == "voice_gesture_window" for event, _ in trace.events))
                finally:
                    first_can_exit.set()
                    diag.close()

    def test_close_has_one_budget_and_keeps_pending_workers_for_retry(self):
        entered = [threading.Event(), threading.Event()]
        can_finish = threading.Event()
        hooks = [_Hook(), _Hook()]
        calls = []

        def starter(stop, _dispatch, _processes):
            index = len(calls)
            calls.append(stop)
            entered[index].set()
            stop.wait(2)
            can_finish.wait(2)
            return [hooks[index]]

        diag = _diag(_Trace(), starter)
        try:
            for ready in entered:
                diag.note_before_press()
                self.assertTrue(ready.wait(1))
            budgets = []

            def record_join(_observer, timeout):
                budgets.append(timeout)

            clock = iter([100.0, 100.05, 100.25])
            with patch.object(voice_gesture_diag, "time", SimpleNamespace(monotonic=lambda: next(clock))):
                with patch.object(voice_gesture_diag._Observer, "join", record_join):
                    self.assertFalse(diag.close())
            self.assertAlmostEqual(budgets[0], 0.15)
            self.assertEqual(budgets[1:], [0.0])
            self.assertTrue(all(stop.is_set() for stop in calls))
            self.assertFalse(any(hook.unhooked for hook in hooks))
        finally:
            can_finish.set()
            complete = diag.close()
        self.assertTrue(complete)
        self.assertTrue(all(hook.unhooked for hook in hooks))
        self.assertTrue(diag.close())

    def test_sample_in_progress_when_close_returns_is_discarded(self):
        trace = _Trace()
        sampled = threading.Event()
        resume = threading.Event()

        def key_state():
            sampled.set()
            resume.wait(2)
            return {"rctrl": True}

        diag = _diag(trace, _Starter(), key_state=key_state)
        press = threading.Thread(target=diag.note_before_press)
        press.start()
        try:
            self.assertTrue(sampled.wait(1))
            self.assertTrue(diag.close())
        finally:
            resume.set()
            press.join(2)
            diag.close()
        self.assertFalse(press.is_alive())
        self.assertEqual(trace.events, [])

    def test_stop_during_install_skips_remaining_pids(self):
        stop = threading.Event()
        handles = []
        unhooked = []

        def install(pid):
            handles.append(pid)
            stop.set()
            return pid

        def unhook(handle):
            unhooked.append(handle)
            return True

        reason = voice_gesture_diag.run_bounded_window_observer(
            [1, 2], install, unhook, lambda _: self.fail("wait after stop"), stop,
        )
        self.assertEqual(reason, "stop")
        self.assertEqual(handles, [1])
        self.assertEqual(unhooked, [1])


class ObserverSafetyTests(unittest.TestCase):
    def test_failed_unhook_keeps_the_callback_and_is_not_retried(self):
        before = voice_gesture_diag.window_hook_failure_state()["count"]
        holder = ["thunk"]
        calls = []

        def unhook(handle):
            calls.append(handle)
            return False

        self.assertFalse(voice_gesture_diag.release_observer_hooks(
            unhook, [1], holder
        ))
        self.assertEqual(calls, [1])
        self.assertEqual(holder, [])
        state = voice_gesture_diag.window_hook_failure_state()
        self.assertEqual(state["count"], before + 1)
        self.assertEqual(state["note"], "false")
        self.assertGreaterEqual(state["retained"], 1)

        def explode(_handle):
            raise OSError("unhook")

        raised = ["still-here"]
        self.assertFalse(voice_gesture_diag.release_observer_hooks(
            explode, [2], raised
        ))
        self.assertEqual(raised, [])
        self.assertEqual(
            voice_gesture_diag.window_hook_failure_state()["note"], "error"
        )
        self.assertEqual(
            voice_gesture_diag.window_hook_failure_state()["count"], before + 2
        )

    def test_message_flood_stops_at_the_deadline(self):
        now = [0.0]
        pulled = []

        def clock():
            return now[0]

        def pull():
            pulled.append(now[0])
            if len(pulled) == 3:
                now[0] = 30.0
            return "msg"

        reason = voice_gesture_diag.drain_ready_messages(
            pull, threading.Event(), 30.0, clock
        )
        self.assertEqual(reason, "deadline")
        self.assertEqual(len(pulled), 3)

        stop = threading.Event()
        stop.set()
        self.assertEqual(
            voice_gesture_diag.drain_ready_messages(
                lambda: "msg", stop, 30.0, lambda: 0.0
            ),
            "stop",
        )

    def test_stop_thread_cannot_signal_a_closed_handle(self):
        order = []
        entered = threading.Event()
        release = threading.Event()

        def signal(_handle):
            entered.set()
            release.wait(1)
            order.append("signal")

        def close(_handle):
            order.append("close")

        owned = voice_gesture_diag.OwnedEvent(lambda: 99, signal, close)
        worker = threading.Thread(target=owned.set)
        worker.start()
        self.assertTrue(entered.wait(1))
        finished = []

        def _close():
            owned.close()
            finished.append(True)

        closer = threading.Thread(target=_close)
        closer.start()
        time.sleep(0.05)
        self.assertEqual(finished, [])
        self.assertEqual(order, [])
        release.set()
        worker.join(1)
        closer.join(1)
        self.assertEqual(order, ["signal", "close"])
        self.assertFalse(owned.set())
        self.assertEqual(order, ["signal", "close"])


class _Thunk:
    def __init__(self, target):
        self.target = target


def _facade(mode):
    state = {"callbacks": [], "unhooks": [], "bound": None}

    def bind_hook(target):
        thunk = _Thunk(target)
        state["bound"] = thunk
        return thunk

    def SetWinEventHook(*args):
        state["callbacks"].append(args[3])
        return len(state["callbacks"])

    def UnhookWinEvent(handle):
        state["unhooks"].append(handle)
        if mode == "raise":
            raise OSError("unhook")
        if mode == "false":
            return False
        if mode == "partial" and handle == 2:
            return False
        return True

    def CreateEventW(*_args):
        return 1

    def SetEvent(_handle):
        return True

    def CloseHandle(_handle):
        return True

    def MsgWaitForMultipleObjects(*_args):
        return 0x102

    def PeekMessageW(*_args):
        return False

    def TranslateMessage(*_args):
        return True

    def DispatchMessageW(*_args):
        return 0

    api = type("Win32", (), {})()
    for name, fn in {
        "bind_hook": bind_hook,
        "SetWinEventHook": SetWinEventHook,
        "UnhookWinEvent": UnhookWinEvent,
        "CreateEventW": CreateEventW,
        "SetEvent": SetEvent,
        "CloseHandle": CloseHandle,
        "MsgWaitForMultipleObjects": MsgWaitForMultipleObjects,
        "PeekMessageW": PeekMessageW,
        "TranslateMessage": TranslateMessage,
        "DispatchMessageW": DispatchMessageW,
        "GetWindowThreadProcessId": lambda *_args: 0,
        "GetClassNameW": lambda *_args: 0,
    }.items():
        setattr(api, name, fn)
    return api, state


class ProductionHookWiringTests(unittest.TestCase):
    def _run(self, mode, processes=None):
        api, state = _facade(mode)
        voice_gesture_diag.start_window_observer(
            threading.Event(),
            lambda _payload: None,
            processes or [(82456, "wetype_server.exe"), (79400, "wetype_update.exe")],
            user32=api,
            kernel32=api,
        )
        thunk = state["bound"]
        ref = weakref.ref(thunk)
        target_ref = weakref.ref(thunk.target)
        state["bound"] = None
        state["callbacks"].clear()
        del thunk
        gc.collect()
        return ref, target_ref, list(state["unhooks"])

    def test_false_and_raise_keep_the_real_callback_alive(self):
        for mode in ("false", "raise", "partial"):
            with self.subTest(mode=mode):
                ref, target_ref, unhooks = self._run(mode)
                self.assertIsNotNone(ref())
                self.assertIsNotNone(target_ref())
                self.assertGreaterEqual(len(unhooks), 1)
                self.assertTrue(any(item is ref() for item in voice_gesture_diag._retained_callbacks))

    def test_successful_unhook_lets_the_real_callback_be_collected(self):
        ref, target_ref, unhooks = self._run("true")
        self.assertEqual(unhooks, [1, 2])
        self.assertIsNone(ref())
        self.assertIsNone(target_ref())


class VoiceGestureDiagConfigTests(unittest.TestCase):
    def test_missing_value_stays_on_and_only_false_turns_it_off(self):
        self.assertIs(config.default_config()["voice_gesture_diag_enabled"], True)
        self.assertTrue(config.voice_gesture_diag_enabled(None))
        self.assertTrue(config.voice_gesture_diag_enabled({}))
        self.assertFalse(config.voice_gesture_diag_enabled({
            "voice_gesture_diag_enabled": False,
        }))
        loaded = config._normalize_loaded_config({
            "schema_version": config.SCHEMA_VERSION,
        })
        self.assertIs(loaded["voice_gesture_diag_enabled"], True)
        loaded = config._normalize_loaded_config({
            "schema_version": config.SCHEMA_VERSION,
            "voice_gesture_diag_enabled": False,
        })
        self.assertIs(loaded["voice_gesture_diag_enabled"], False)
