"""Tests for bounded TV / task-switcher attribution diagnostics."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from motedeck import task_switcher_diagnostics as tsd
from motedeck.diagnostic_trace import DiagnosticTrace
from motedeck import win32_input


def _records(root: Path):
    path = root / "logs" / "diagnostic-trace.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _switcher(records):
    return [item for item in records if item.get("event") in {tsd.EVENT_NAME, tsd.SESSION_EVENT_NAME}]


class _CollectingLogger:
    def __init__(self):
        self.messages = []

    def info(self, fmt, *args):
        self.messages.append(fmt % args if args else fmt)


class TaskSwitcherDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tsd.unbind()
        tsd.set_modifier_reader(lambda: {name: "up" for name, _vk in tsd._MODIFIER_SNAPSHOT_KEYS})
        tsd.register_sendinput_marker(0xA7111111)
        tsd.register_voice_marker_predicate(lambda value: (int(value) & 0xFFFFFFFF00000000) == 0x524D494300000000)

    def tearDown(self):
        tsd.unbind()
        tsd.set_modifier_reader(None)
        tsd.register_sendinput_marker(0)
        tsd.register_voice_marker_predicate(None)

    def _bind(self, root: Path, enabled=True):
        trace = DiagnosticTrace(root, enabled=enabled)
        logger = _CollectingLogger()
        tsd.bind(trace, logger=logger, app_version="0.2.8-test")
        return trace, logger

    def test_tv_down_up_delayed_single_app_switcher_keeps_gesture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, logger = self._bind(root)
            gesture_id = "gid-tv-1"
            tsd.notify_source_edge(
                button_id="tv",
                edge="down",
                source="hid_tap",
                usage=53,
                origin="gadget",
                gesture_id=gesture_id,
                hid_report_id="tap:149",
            )
            tsd.notify_source_edge(
                button_id="tv",
                edge="up",
                source="hid_tap",
                usage=53,
                origin="gadget",
                gesture_id=gesture_id,
                hid_report_id="tap:150",
            )
            tsd.notify_mapping_decision(
                button_id="tv",
                trigger="single_click",
                action="app_switcher",
                gesture_id=gesture_id,
            )
            trace.set_current_gesture(gesture_id)
            tsd.notify_injection(
                phase="attempt",
                gesture_id=gesture_id,
                modifiers_before={"lctrl": "up", "lalt": "up", "tab": "up"},
            )
            tsd.notify_injection(
                phase="result",
                gesture_id=gesture_id,
                success=True,
                modifiers_after={"lctrl": "up", "lalt": "up", "tab": "up"},
            )
            trace.close()
            events = _switcher(_records(root))
            kinds = [item["kind"] for item in events if item["event"] == tsd.EVENT_NAME]
            self.assertEqual(
                kinds,
                [
                    tsd.KIND_SOURCE_EDGE,
                    tsd.KIND_SOURCE_EDGE,
                    tsd.KIND_MAPPING_DECISION,
                    tsd.KIND_INJECTION_ATTEMPT,
                    tsd.KIND_INJECTION_RESULT,
                ],
            )
            self.assertTrue(all(item.get("app_version") == "0.2.8-test" for item in events))
            edges = [item for item in events if item.get("kind") == tsd.KIND_SOURCE_EDGE]
            self.assertTrue(edges)
            self.assertTrue(all(item.get("duplicate") == tsd.DUPLICATE_UNKNOWN for item in edges))
            result = next(item for item in events if item.get("kind") == tsd.KIND_INJECTION_RESULT)
            self.assertEqual(result["attribution"], tsd.ATTR_ATTRIBUTED_MAPPING)
            self.assertEqual(result["gesture_id"], gesture_id)
            self.assertEqual(result["keys"], "ctrl+alt+tab")
            self.assertEqual(result["source_call"], "win32_input.send_app_switcher")
            self.assertTrue(result["success"])
            self.assertIn("task_switcher_trace:", "\n".join(logger.messages))
            self.assertEqual(result["physical_finger"], "not_recorded")
            self.assertEqual(result["os_ui_source"], "not_guaranteed")

    def test_duplicate_tv_report_is_flagged_and_ok_is_ignored(self):
        # Module-API contract only: an explicit boolean is stored when a
        # caller already has a determined value. Production routing does not
        # pass this field; see test_task_switcher_diagnostics_entry.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            tsd.notify_source_edge(
                button_id="tv",
                edge="down",
                source="hid_tap",
                duplicate=True,
                usage=53,
                gesture_id="g-dup",
            )
            tsd.notify_source_edge(
                button_id="ok",
                edge="down",
                source="hid_tap",
                gesture_id="g-ok",
            )
            trace.close()
            events = [item for item in _switcher(_records(root)) if item["event"] == tsd.EVENT_NAME]
            self.assertEqual(len(events), 1)
            self.assertTrue(events[0]["duplicate"])
            self.assertEqual(events[0]["button_id"], "tv")

    def test_source_edge_default_duplicate_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            tsd.notify_source_edge(
                button_id="tv",
                edge="down",
                source="hid_tap",
                gesture_id="g-unknown",
                hid_report_id="tap:1",
            )
            tsd.notify_source_edge(
                button_id="tv",
                edge="up",
                source="hid_tap",
                duplicate="unknown",
                gesture_id="g-unknown",
                hid_report_id="tap:2",
            )
            trace.close()
            events = [item for item in _switcher(_records(root)) if item.get("kind") == tsd.KIND_SOURCE_EDGE]
            self.assertEqual(len(events), 2)
            self.assertTrue(all(item["duplicate"] == tsd.DUPLICATE_UNKNOWN for item in events))

    def test_double_click_or_suppressed_mapping_is_not_attributed_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            tsd.notify_mapping_decision(
                button_id="tv",
                trigger="double_click",
                action="paste",
                gesture_id="g-dbl",
            )
            tsd.notify_mapping_decision(
                button_id="tv",
                trigger="single_click",
                action="app_switcher",
                suppressed=True,
                suppress_reason="pointer_consumes_single",
                gesture_id="g-sup",
            )
            trace.close()
            events = [item for item in _switcher(_records(root)) if item.get("kind") == tsd.KIND_MAPPING_DECISION]
            self.assertEqual(len(events), 2)
            self.assertEqual(events[0]["attribution"], tsd.ATTR_NOT_APPLICABLE)
            self.assertEqual(events[0]["action"], "paste")
            self.assertTrue(events[1]["suppressed"])
            self.assertEqual(events[1]["attribution"], tsd.ATTR_NOT_APPLICABLE)
            self.assertFalse(any(item.get("kind") == tsd.KIND_INJECTION_RESULT for item in _switcher(_records(root))))

    def test_unattributed_observed_chord_is_not_mapped_to_app_switcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            tsd.observe_hook(vk=0xA4, key_up=False, flags=0, extra_info=0, injected=False)
            tsd.observe_hook(vk=0x09, key_up=False, flags=0, extra_info=0, injected=False)
            trace.close()
            events = [item for item in _switcher(_records(root)) if item.get("kind") == tsd.KIND_OBSERVED_CHORD]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["attribution"], tsd.ATTR_OBSERVED_UNATTRIBUTED)
            self.assertEqual(events[0]["marker_class"], tsd.MARKER_NONE)
            self.assertEqual(events[0]["keys"], "alt+tab")
            self.assertNotEqual(events[0]["attribution"], tsd.ATTR_ATTRIBUTED_MAPPING)

    def test_voice_marker_after_ime_tail_is_observed_not_attributed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            tsd.notify_ime_tail(phase="finished", reason="physical mic release")
            tsd.observe_hook(vk=0xA4, key_up=False, flags=0x10, extra_info=0x524D494300000001, injected=True)
            tsd.observe_hook(vk=0x09, key_up=False, flags=0x10, extra_info=0x524D494300000001, injected=True)
            trace.close()
            events = [item for item in _switcher(_records(root)) if item["event"] == tsd.EVENT_NAME]
            tail = next(item for item in events if item["kind"] == tsd.KIND_IME_TAIL)
            chord = next(item for item in events if item["kind"] == tsd.KIND_OBSERVED_CHORD)
            self.assertEqual(tail["phase"], "finished")
            self.assertEqual(tail["reason"], "physical mic release")
            self.assertEqual(chord["attribution"], tsd.ATTR_OBSERVED_VOICE_MARKER)
            self.assertEqual(chord["marker_class"], tsd.MARKER_VOICE_PHYSICALIZER)
            self.assertIn("related_ime_tail_age_ms", chord)
            self.assertLessEqual(chord["related_ime_tail_age_ms"], 2000)
            self.assertNotEqual(chord["attribution"], tsd.ATTR_ATTRIBUTED_MAPPING)

    def test_sendinput_marker_during_inflight_injection_is_attributed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            tsd.notify_injection(phase="attempt", gesture_id="g-send")
            tsd.observe_hook(vk=0xA4, key_up=False, flags=0x10, extra_info=0xA7111111, injected=True)
            tsd.observe_hook(vk=0x09, key_up=False, flags=0x10, extra_info=0xA7111111, injected=True)
            trace.close()
            chord = next(item for item in _switcher(_records(root)) if item.get("kind") == tsd.KIND_OBSERVED_CHORD)
            self.assertEqual(chord["attribution"], tsd.ATTR_ATTRIBUTED_MAPPING)
            self.assertEqual(chord["gesture_id"], "g-send")
            self.assertEqual(chord["marker_class"], tsd.MARKER_SENDINPUT_APP)

    def test_diagnostic_failure_does_not_block_send_app_switcher(self):
        class BoomTrace:
            enabled = True
            session_id = "boom"

            def emit(self, *args, **kwargs):
                raise RuntimeError("trace-down")

            def current_context(self):
                raise RuntimeError("ctx-down")

        tsd.bind(BoomTrace(), logger=_CollectingLogger(), app_version="x")
        with mock.patch.object(win32_input, "_send_semantic_tap") as sender:
            win32_input.send_app_switcher()
            sender.assert_called_once()

    def test_send_app_switcher_propagates_error_after_logging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)

            def boom(*args, **kwargs):
                raise win32_input.PhysicalKeyInUseError("ctrl")

            with mock.patch.object(win32_input, "_send_semantic_tap", side_effect=boom):
                with self.assertRaises(win32_input.PhysicalKeyInUseError):
                    win32_input.send_app_switcher()
            trace.close()
            results = [item for item in _switcher(_records(root)) if item.get("kind") == tsd.KIND_INJECTION_RESULT]
            self.assertEqual(len(results), 1)
            self.assertFalse(results[0]["success"])
            self.assertEqual(results[0]["error_type"], "PhysicalKeyInUseError")

    def test_unbound_or_disabled_emits_nothing_and_win_tab_is_watched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = DiagnosticTrace(root, enabled=True)
            tsd.observe_hook(vk=0x5B, key_up=False, extra_info=0)
            tsd.observe_hook(vk=0x09, key_up=False, extra_info=0)
            tsd.notify_ime_tail(phase="finished", reason="should-not-log")
            tsd.bind(trace, logger=_CollectingLogger(), app_version="v")
            tsd.observe_hook(vk=0x5B, key_up=False, extra_info=1)
            tsd.observe_hook(vk=0x09, key_up=False, extra_info=1)
            trace.close()
            events = [item for item in _switcher(_records(root)) if item.get("kind") == tsd.KIND_OBSERVED_CHORD]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["keys"], "win+tab")
            self.assertEqual(events[0]["attribution"], tsd.ATTR_OBSERVED_UNATTRIBUTED)

    def test_rate_limit_keeps_first_chords_and_emits_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            for _ in range(20):
                tsd.observe_hook(vk=0xA4, key_up=False, extra_info=2)
                tsd.observe_hook(vk=0x09, key_up=False, extra_info=2)
                tsd.observe_hook(vk=0x09, key_up=True, extra_info=2)
                tsd.observe_hook(vk=0xA4, key_up=True, extra_info=2)
            trace.close()
            records = _switcher(_records(root))
            chords = [item for item in records if item.get("kind") == tsd.KIND_OBSERVED_CHORD]
            limited = [item for item in records if item.get("kind") == tsd.KIND_RATE_LIMITED]
            self.assertLessEqual(len(chords), tsd._OBSERVED_CHORD_MAX_PER_SECOND)
            self.assertGreaterEqual(len(chords), 1)
            self.assertGreaterEqual(len(limited), 1)
            self.assertIn("dropped", limited[0])

    def test_concurrent_notifies_and_unbind_release_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            errors = []

            def worker(index):
                try:
                    tsd.notify_source_edge(button_id="tv", edge="down", source="hid_tap", gesture_id=str(index))
                    tsd.observe_hook(vk=0xA5, key_up=False, extra_info=index)
                    tsd.observe_hook(vk=0x09, key_up=False, extra_info=index)
                    tsd.notify_ime_tail(phase="finished", reason="t")
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            tsd.unbind()
            tsd.notify_source_edge(button_id="tv", edge="up", source="hid_tap")
            trace.close()
            # Unbind must not raise and later notifies must stay silent.

    def test_privacy_fields_are_dropped_and_no_titles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            tsd._emit({"kind": "source_edge", "text": "secret", "title": "chat", "window_title": "doc", "transcript": "hi", "button_id": "tv"})
            trace.close()
            events = [item for item in _switcher(_records(root)) if item.get("kind") == "source_edge"]
            self.assertTrue(events)
            for key in ("text", "title", "window_title", "transcript"):
                self.assertNotIn(key, events[-1])

    def test_send_app_switcher_records_attempt_and_success_without_real_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace, _logger = self._bind(root)
            win32_input.set_diagnostic_trace(trace)
            try:
                with mock.patch.object(win32_input, "_send_semantic_tap") as sender:
                    win32_input.send_app_switcher()
                    sender.assert_called_once()
            finally:
                win32_input.set_diagnostic_trace(None)
                trace.close()
            kinds = [item["kind"] for item in _switcher(_records(root)) if item["event"] == tsd.EVENT_NAME]
            self.assertIn(tsd.KIND_INJECTION_ATTEMPT, kinds)
            self.assertIn(tsd.KIND_INJECTION_RESULT, kinds)
            result = next(item for item in _switcher(_records(root)) if item.get("kind") == tsd.KIND_INJECTION_RESULT)
            self.assertTrue(result["success"])
            self.assertEqual(result["source_call"], "win32_input.send_app_switcher")
            self.assertIn("modifiers_before", result)
            self.assertIn("modifiers_after", result)
