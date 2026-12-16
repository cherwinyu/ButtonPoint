"""Production-entry tests for TV / task-switcher attribution diagnostics.

These call the real routing, hook, and IME entry points with mocks. They do
not install a low-level hook, send keys, or start the ButtonPoint application.
Module-API tests in test_task_switcher_diagnostics.py are not a substitute
for this wiring.
"""

from __future__ import annotations

import json
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from motedeck import app_voice_capture, button_gesture, key_mapping, win32_input
from motedeck import task_switcher_diagnostics as tsd
from motedeck import voice_key_physicalizer_windows as physicalizer
from motedeck.diagnostic_trace import DiagnosticTrace

if __package__:
    from . import test_app_wiring as _app_wiring
    from .test_task_switcher_diagnostics import _switcher
else:
    import test_app_wiring as _app_wiring
    from test_task_switcher_diagnostics import _switcher


def _read_closed(trace: DiagnosticTrace):
    trace.close()
    if not trace.path.is_file():
        return []
    return [json.loads(line) for line in trace.path.read_text(encoding="utf-8").splitlines()]


class ProductionRoutingEntryTests(_app_wiring._AppWiringTestCase):
    def setUp(self):
        super().setUp()
        self.app._diagnostic_trace.set_enabled(True)
        timers = []

        def timer_factory(delay, callback):
            timer = _app_wiring._ManualTimer(callback)
            timer.delay = delay
            timers.append(timer)
            return timer

        self._gesture_timers = timers
        self.app._button_gestures._timer_factory = timer_factory
        self.app._button_gestures._hold_timer_factory = (
            lambda _delay, callback: _app_wiring._ManualTimer(callback)
        )
        self.addCleanup(self.app._button_gestures.reset)
        bindings = dict(self.app._bindings)
        primary = dict(bindings.get("bindings") or {})
        primary["tv"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.APP_SWITCHER
        ).to_dict()
        bindings["bindings"] = primary
        self.app._bindings = bindings

    def tearDown(self):
        try:
            self.app._diagnostic_trace.close()
        except Exception:
            pass
        tsd.unbind()
        super().tearDown()

    def test_serialized_and_trigger_fields_use_hid_report_context(self):
        send_patcher = mock.patch.object(win32_input, "send_app_switcher")
        send = send_patcher.start()
        self.addCleanup(send_patcher.stop)

        with self.app._diagnostic_trace.hid_report_context("tap:149"):
            self.app._on_button_event_serialized(
                "tv", True, event_source="hid_tap", hid_usage=0x35
            )
        with self.app._diagnostic_trace.hid_report_context("tap:150"):
            self.app._on_button_event_serialized(
                "tv", False, event_source="hid_tap", hid_usage=0x35
            )
        self.assertTrue(self._gesture_timers)
        self._gesture_timers[-1].fire()
        send.assert_called_once()

        records = _read_closed(self.app._diagnostic_trace)
        source_edges = [
            item for item in records
            if item.get("event") == tsd.EVENT_NAME and item.get("kind") == tsd.KIND_SOURCE_EDGE
        ]
        button_edges = [item for item in records if item.get("event") == "button_edge"]
        mapping = [
            item for item in records
            if item.get("event") == tsd.EVENT_NAME and item.get("kind") == tsd.KIND_MAPPING_DECISION
        ]
        self.assertEqual([item.get("hid_report_id") for item in source_edges], ["tap:149", "tap:150"])
        self.assertEqual([item.get("edge") for item in source_edges], ["down", "up"])
        self.assertTrue(all(item.get("source") == "hid_tap" for item in source_edges))
        self.assertTrue(all(item.get("usage") == 0x35 for item in source_edges))
        self.assertTrue(all(item.get("duplicate") == tsd.DUPLICATE_UNKNOWN for item in source_edges))
        self.assertTrue(all(item.get("gesture_id") for item in source_edges))
        self.assertEqual(source_edges[0]["gesture_id"], source_edges[1]["gesture_id"])

        tv_button_edges = [item for item in button_edges if item.get("button_id") == "tv"]
        self.assertGreaterEqual(len(tv_button_edges), 2)
        by_report = {item.get("hid_report_id"): item for item in tv_button_edges}
        self.assertIn("tap:149", by_report)
        self.assertIn("tap:150", by_report)
        self.assertIs(by_report["tap:149"]["duplicate"], False)
        self.assertIs(by_report["tap:150"]["duplicate"], False)
        self.assertEqual(by_report["tap:149"]["gesture_id"], source_edges[0]["gesture_id"])
        self.assertEqual(by_report["tap:150"]["gesture_id"], source_edges[1]["gesture_id"])

        self.assertTrue(mapping)
        decision = mapping[-1]
        self.assertEqual(decision.get("button_id"), "tv")
        self.assertEqual(decision.get("trigger"), button_gesture.ButtonTrigger.SINGLE_CLICK.value)
        self.assertEqual(decision.get("action"), "app_switcher")
        self.assertEqual(decision.get("gesture_id"), source_edges[0]["gesture_id"])
        self.assertFalse(decision.get("suppressed", False))

    def test_production_source_edge_leaves_duplicate_unknown_and_correlates_button_edge(self):
        with self.app._diagnostic_trace.hid_report_context("tap:201"):
            self.app._on_button_event_serialized(
                "tv", True, event_source="hid_tap", hid_usage=0x35
            )
        with self.app._diagnostic_trace.hid_report_context("tap:202"):
            self.app._on_button_event_serialized(
                "tv", True, event_source="hid_tap", hid_usage=0x35
            )
        records = _read_closed(self.app._diagnostic_trace)
        source_edges = [
            item for item in records
            if item.get("event") == tsd.EVENT_NAME
            and item.get("kind") == tsd.KIND_SOURCE_EDGE
        ]
        button_edges = [
            item for item in records
            if item.get("event") == "button_edge" and item.get("button_id") == "tv"
        ]
        self.assertEqual(len(source_edges), 2)
        self.assertTrue(all(item["duplicate"] == tsd.DUPLICATE_UNKNOWN for item in source_edges))
        by_report = {item.get("hid_report_id"): item for item in button_edges}
        self.assertIs(by_report["tap:201"]["duplicate"], False)
        self.assertIs(by_report["tap:202"]["duplicate"], True)
        self.assertEqual(by_report["tap:201"]["gesture_id"], source_edges[0]["gesture_id"])
        self.assertEqual(by_report["tap:202"]["gesture_id"], source_edges[1]["gesture_id"])
        self.assertEqual(source_edges[0]["hid_report_id"], "tap:201")
        self.assertEqual(source_edges[1]["hid_report_id"], "tap:202")

    def test_apply_button_action_locked_restores_prior_tls_context(self):
        trace = self.app._diagnostic_trace
        trace.set_current_gesture("outer-gesture")
        trace.set_current_action("outer-action")
        self.app._apply_button_action_locked(
            key_mapping.ButtonAction(key_mapping.ActionKind.DISABLED)
        )
        context = trace.current_context()
        self.assertEqual(context.get("gesture_id"), "outer-gesture")
        self.assertEqual(context.get("action"), "outer-action")

        with mock.patch.object(
            win32_input, "send_app_switcher", side_effect=OSError("delivery failed")
        ):
            self.app._apply_button_action_locked(
                key_mapping.ButtonAction(key_mapping.ActionKind.APP_SWITCHER)
            )
        context = trace.current_context()
        self.assertEqual(context.get("gesture_id"), "outer-gesture")
        self.assertEqual(context.get("action"), "outer-action")


class ProductionHookEntryTests(unittest.TestCase):
    def setUp(self):
        tsd.unbind()
        physicalizer._set_physical_tracker_active(True, _query=lambda _vk: False)
        self._tmp = tempfile.TemporaryDirectory()
        self.trace = DiagnosticTrace(Path(self._tmp.name), enabled=True)
        physicalizer.set_diagnostic_trace(self.trace)
        tsd.bind(self.trace, app_version="0.2.8-test")
        self.gate = physicalizer.VoiceKeyPhysicalizer()
        self.user32 = mock.Mock()
        self.user32.CallNextHookEx.return_value = 0

    def tearDown(self):
        try:
            self.trace.close()
        except Exception:
            pass
        physicalizer.set_diagnostic_trace(None)
        physicalizer._set_physical_tracker_active(False)
        tsd.unbind()
        self._tmp.cleanup()

    def _event(self, vk, flags, extra, scan=0):
        return physicalizer.KBDLLHOOKSTRUCT(
            vkCode=vk,
            scanCode=scan,
            flags=flags,
            time=0,
            dwExtraInfo=extra,
        )

    def _invoke(self, event, message=None):
        if message is None:
            message = physicalizer.WM_KEYDOWN
        with mock.patch.object(
            physicalizer.ctypes,
            "windll",
            types.SimpleNamespace(user32=self.user32),
            create=True,
        ):
            return self.gate._hookproc(
                0,
                message,
                physicalizer.ctypes.addressof(event),
            )

    def test_hookproc_passes_original_flags_and_does_not_change_decisions(self):
        flags = physicalizer.LLKHF_INJECTED | 0x01
        extra = 0xA7111111
        seen = []
        real_observe = tsd.observe_hook

        def capture(**kwargs):
            seen.append(dict(kwargs))
            return real_observe(**kwargs)

        alt = self._event(0x12, 0, 0)
        tab = self._event(0x09, flags, extra, scan=0x0F)
        with mock.patch.object(tsd, "observe_hook", side_effect=capture):
            self.assertEqual(self._invoke(alt), 0)
            self.assertEqual(self._invoke(tab), 0)
        self.user32.CallNextHookEx.assert_called()
        tab_obs = [item for item in seen if item.get("vk") == 0x09]
        self.assertTrue(tab_obs)
        self.assertEqual(tab_obs[0]["flags"], flags)
        self.assertEqual(tab_obs[0]["extra_info"], extra)
        self.assertEqual(tab_obs[0]["decision"], "pass")
        self.assertEqual(tab.flags, flags)
        self.assertEqual(tab.dwExtraInfo, extra)

        records = _switcher(_read_closed(self.trace))
        chords = [item for item in records if item.get("kind") == tsd.KIND_OBSERVED_CHORD]
        self.assertTrue(chords)
        self.assertEqual(chords[-1]["flags"], flags)
        self.assertEqual(chords[-1]["decision"], "pass")

        # Diagnostic exceptions must not change consume or physicalize.
        # Recreate a writer because the assertion above already closed the trace.
        self.trace = DiagnosticTrace(Path(self._tmp.name) / "hook-exc", enabled=True)
        physicalizer.set_diagnostic_trace(self.trace)
        tsd.bind(self.trace, app_version="0.2.8-test")

        consume_event = self._event(0x09, flags, extra)
        with mock.patch.object(
            self.gate, "consume_rc003_direction_event", return_value=True
        ), mock.patch.object(tsd, "observe_hook", side_effect=RuntimeError("diag")):
            self.user32.CallNextHookEx.reset_mock()
            self.assertEqual(self._invoke(consume_event), 1)
            self.user32.CallNextHookEx.assert_not_called()

        physical_event = self._event(0x09, flags, extra)
        confirmation = object()
        self.user32.CallNextHookEx.reset_mock()
        self.user32.CallNextHookEx.return_value = 7
        with mock.patch.object(
            self.gate, "consume_rc003_direction_event", return_value=False
        ), mock.patch.object(
            physicalizer, "physicalize_injected_event", return_value=confirmation
        ), mock.patch.object(tsd, "observe_hook", side_effect=RuntimeError("diag")):
            self.assertEqual(self._invoke(physical_event), 7)
            self.user32.CallNextHookEx.assert_called_once()
        self.assertEqual(physical_event.flags, flags)
        self.assertEqual(physical_event.dwExtraInfo, extra)


class ProductionImeTailEntryTests(unittest.TestCase):
    def setUp(self):
        tsd.unbind()
        self._tmp = tempfile.TemporaryDirectory()
        self.trace = DiagnosticTrace(Path(self._tmp.name), enabled=True)
        tsd.bind(self.trace, app_version="0.2.8-test")

    def tearDown(self):
        try:
            self.trace.close()
        except Exception:
            pass
        tsd.unbind()
        self._tmp.cleanup()

    def test_ime_arm_cancel_finish_write_ime_tail(self):
        # Call the real mixin methods so relative imports resolve in motedeck.
        # A manual timer plus stubbed flush avoids starting threads or sending keys.
        host = app_voice_capture.VoiceCaptureMixin()
        host.tail_timers = []
        host.events = []

        class _ManualTailTimer:
            def __init__(self, callback):
                self.callback = callback
            def start(self):
                return None
            def cancel(self):
                return None
            def fire(self):
                self.callback()

        def factory(_delay, callback):
            timer = _ManualTailTimer(callback)
            host.tail_timers.append(timer)
            return timer

        host._ime_voice_release_tail_timer_factory = factory
        host._ime_voice_release_tail_timer = None
        host._ime_voice_release_tail_token = None
        host._ime_voice_tail_already_waited = False
        host._voice_shortcut = types.SimpleNamespace(lock=threading.RLock())
        host._logger = mock.Mock()
        host._start_ime_voice_flush_thread_locked = lambda token, reason: host.events.append("START_FLUSH")

        host._arm_ime_voice_release_tail_locked(None, "physical mic release", 0.3)
        host._cancel_ime_voice_release_tail_locked()
        host._arm_ime_voice_release_tail_locked(None, "physical mic release", 0.3)
        self.assertTrue(host.tail_timers)
        host.tail_timers[-1].fire()
        self.assertEqual(host.events, ["START_FLUSH"])
        records = _switcher(_read_closed(self.trace))
        tails = [item for item in records if item.get("kind") == tsd.KIND_IME_TAIL]
        self.assertEqual([item.get("phase") for item in tails], ["armed", "cancelled", "armed", "finished"])
        self.assertEqual(tails[0]["reason"], "physical mic release")
        self.assertEqual(tails[1]["reason"], "cancelled")
        self.assertEqual(tails[-1]["reason"], "physical mic release")
        self.assertTrue(all(item.get("source_call") for item in tails))


if __name__ == "__main__":
    unittest.main()
