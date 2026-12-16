"""Hermetic tests for four-layer component health observation.

These tests never open Bluetooth, IME, audio devices, native UI, or real
processes, and they do not drive recovery or termination.
"""

from __future__ import annotations

import logging
import unittest
from io import StringIO

from motedeck.component_health import (
    COMPONENT_SPECS,
    COMPONENT_BY_KEY,
    DEFAULT_POLICY,
    HealthPolicy,
    HealthReport,
    KIND_EXTERNAL_DEPENDENCY,
    KIND_SHORT_LIVED_LAUNCHER,
    KIND_SYSTEM_SHARED,
    LAYER_IDENTITY,
    LAYER_PROGRESS,
    LAYER_READINESS,
    LAYER_SEMANTIC,
    OWNERSHIP_EXTERNAL_UNMANAGED,
    OWNERSHIP_SYSTEM_SHARED,
    RESULT_FAILED,
    RESULT_IDLE,
    RESULT_NOT_APPLICABLE,
    RESULT_OK,
    RESULT_UNKNOWN,
    RuntimeHealthSnapshot,
    emit_report,
    evaluate,
    may_terminate,
    recommended_actions,
)


def _report(**changes) -> HealthReport:
    data = dict(
        trigger="heartbeat",
        app_pid=14568,
        app_path=r"C:\AI\ButtonPoint\motedeck.exe",
        expected_app_path=r"C:\AI\ButtonPoint\motedeck.exe",
        session_id=1,
        expected_session_id=1,
        runtime_generation=7,
        wrapper_alive=False,
        app_alive=True,
        mousemaster_expected=True,
        mousemaster_job_owned=True,
        connection_state="connected",
        hid_state="ready",
        raw_input_state="ready",
        mouse_owner_registered=True,
        mouse_ticket_active=True,
        mouse_engine_active=True,
        work_loop_alive=True,
        voice_physical_down=False,
        voice_should_capture=False,
        voice_frames_received=False,
        voice_output_pending=False,
        voice_output_advancing=False,
        voice_generation="g1",
        voice_released=False,
        voice_legal_tail_complete=False,
        voice_hotkey_held=False,
    )
    data.update(changes)
    return evaluate(RuntimeHealthSnapshot(**data), now=1000.0)


def _finding(report: HealthReport, layer: str, component: str, stage: str = ""):
    rows = [
        item
        for item in report.findings_for(layer=layer, component=component)
        if not stage or item.stage == stage
    ]
    if not rows:
        raise AssertionError(f"no finding layer={layer} component={component} stage={stage}")
    return rows[0]


class ComponentCensusTests(unittest.TestCase):
    def test_census_does_not_treat_every_descendant_as_resident(self):
        resident = {spec.key for spec in COMPONENT_SPECS if spec.resident}
        self.assertIn("buttonpoint_app", resident)
        self.assertIn("mousemaster", resident)
        self.assertNotIn("buttonpoint_wrapper", resident)
        self.assertNotIn("wetype", resident)
        self.assertNotIn("frida_gadget", resident)
        self.assertNotIn("windows_bluetooth_audio", resident)
        self.assertEqual(COMPONENT_BY_KEY["buttonpoint_wrapper"].kind, KIND_SHORT_LIVED_LAUNCHER)

    def test_external_and_system_components_cannot_be_terminated(self):
        for key in ("wetype", "windows_bluetooth_audio", "mousemaster", "buttonpoint_app"):
            self.assertFalse(may_terminate(key), key)
        self.assertEqual(COMPONENT_BY_KEY["wetype"].kind, KIND_EXTERNAL_DEPENDENCY)
        self.assertEqual(COMPONENT_BY_KEY["wetype"].ownership, OWNERSHIP_EXTERNAL_UNMANAGED)
        self.assertEqual(COMPONENT_BY_KEY["windows_bluetooth_audio"].kind, KIND_SYSTEM_SHARED)
        self.assertEqual(
            COMPONENT_BY_KEY["windows_bluetooth_audio"].ownership,
            OWNERSHIP_SYSTEM_SHARED,
        )


class ComponentHealthEvaluationTests(unittest.TestCase):
    def test_idle_voice_is_not_a_fault(self):
        report = _report()
        progress = _finding(report, LAYER_PROGRESS, "voice_pipeline")
        self.assertEqual(progress.result, RESULT_IDLE)
        self.assertEqual(progress.reason, "idle_without_audio_is_not_a_fault")
        self.assertFalse(report.layer_failed(LAYER_PROGRESS))

    def test_connected_bridge_is_not_complete_when_mouse_engine_is_down(self):
        report = _report(mouse_engine_active=False, mouse_ticket_active=True)
        mouse = _finding(report, LAYER_READINESS, "mousemaster")
        self.assertEqual(mouse.result, RESULT_FAILED)
        self.assertEqual(mouse.stage, "mouse_engine")
        bridge = _finding(report, LAYER_READINESS, "remote_bridge")
        self.assertEqual(bridge.result, RESULT_OK)
        self.assertTrue(_connected_incomplete(report))
        self.assertFalse(report.connected_is_complete())
        self.assertTrue(report.layer_failed(LAYER_READINESS))

    def test_connected_bridge_is_not_complete_when_mouse_ticket_is_inactive(self):
        report = _report(mouse_ticket_active=False)
        mouse = _finding(report, LAYER_READINESS, "mousemaster")
        self.assertEqual(mouse.result, RESULT_FAILED)
        self.assertEqual(mouse.stage, "mouse_ticket")
        self.assertFalse(report.connected_is_complete())

    def test_released_utterance_that_still_holds_hotkey_is_semantic_failure(self):
        report = _report(
            voice_released=True,
            voice_legal_tail_complete=True,
            voice_hotkey_held=True,
            voice_physical_down=False,
            voice_generation="g2",
        )
        semantic = _finding(report, LAYER_SEMANTIC, "ime_hotkey_delivery")
        self.assertEqual(semantic.result, RESULT_FAILED)
        self.assertEqual(semantic.stage, "unfinished_release")
        self.assertEqual(semantic.generation, "g2")
        self.assertFalse(report.connected_is_complete())

    def test_legal_tail_still_flushing_is_not_unfinished_release(self):
        report = _report(
            voice_released=True,
            voice_legal_tail_complete=False,
            voice_hotkey_held=True,
            voice_output_pending=True,
            voice_output_advancing=True,
        )
        semantic = _finding(report, LAYER_SEMANTIC, "ime_hotkey_delivery")
        self.assertEqual(semantic.result, RESULT_OK)
        self.assertEqual(semantic.stage, "flush_then_key_up")
        self.assertFalse(report.layer_failed(LAYER_SEMANTIC))

    def test_current_press_is_not_treated_as_stuck_old_session(self):
        report = _report(
            voice_physical_down=True,
            voice_should_capture=True,
            voice_frames_received=True,
            voice_generation="new",
            callback_generation="old",
            voice_released=True,
            voice_legal_tail_complete=True,
            voice_hotkey_held=True,
        )
        semantic = _finding(report, LAYER_SEMANTIC, "ime_hotkey_delivery")
        self.assertEqual(semantic.result, RESULT_OK)
        self.assertEqual(semantic.stage, "generation_guard")
        self.assertEqual(semantic.details.get("stale_generation"), "old")

    def test_recognition_and_insertion_stay_unknown_without_evidence(self):
        report = _report()
        recognition = _finding(report, LAYER_SEMANTIC, "voice_pipeline", stage="recognition")
        insertion = _finding(report, LAYER_SEMANTIC, "voice_pipeline", stage="insertion")
        self.assertEqual(recognition.result, RESULT_UNKNOWN)
        self.assertEqual(insertion.result, RESULT_UNKNOWN)

    def test_wrapper_alive_is_not_app_health(self):
        report = _report(wrapper_alive=True, app_alive=False, app_pid=None)
        wrapper = _finding(report, LAYER_IDENTITY, "buttonpoint_wrapper")
        app = _finding(report, LAYER_IDENTITY, "buttonpoint_app")
        self.assertEqual(wrapper.result, RESULT_FAILED)
        self.assertEqual(wrapper.stage, "wrapper_is_not_app")
        self.assertEqual(app.result, RESULT_FAILED)

    def test_launcher_exit_with_running_app_is_normal(self):
        report = _report(wrapper_alive=False, app_alive=True)
        wrapper = _finding(report, LAYER_IDENTITY, "buttonpoint_wrapper")
        self.assertEqual(wrapper.result, RESULT_OK)
        self.assertEqual(wrapper.reason, "launcher_exit_is_normal")

    def test_external_mousemaster_is_identity_failure_but_not_terminable(self):
        report = _report(mousemaster_external_suspect=True)
        identity = _finding(report, LAYER_IDENTITY, "mousemaster")
        self.assertEqual(identity.result, RESULT_FAILED)
        self.assertEqual(identity.stage, "ownership")
        self.assertFalse(may_terminate("mousemaster"))

    def test_work_loop_dead_after_connect_is_progress_failure(self):
        report = _report(work_loop_alive=False)
        progress = _finding(report, LAYER_PROGRESS, "remote_bridge")
        self.assertEqual(progress.result, RESULT_FAILED)
        self.assertEqual(progress.stage, "work_loop")

    def test_held_capture_without_frames_is_progress_failure(self):
        report = _report(
            voice_physical_down=True,
            voice_should_capture=True,
            voice_frames_received=False,
        )
        progress = _finding(report, LAYER_PROGRESS, "voice_pipeline")
        self.assertEqual(progress.result, RESULT_FAILED)
        self.assertEqual(progress.stage, "capture")

    def test_shutdown_does_not_ask_for_revival(self):
        report = _report(shutting_down=True)
        for item in report.findings:
            self.assertEqual(item.result, RESULT_NOT_APPLICABLE, item)
            self.assertEqual(item.reason, "shutting_down")
        self.assertEqual(recommended_actions(report), ())

    def test_observation_only_policy_recommends_no_recovery(self):
        report = _report(mouse_engine_active=False)
        self.assertTrue(report.failed_findings())
        self.assertTrue(report.policy.observation_only)
        self.assertEqual(recommended_actions(report), ())
        self.assertTrue(HealthPolicy(observation_only=True).observation_only)
        self.assertIs(report.policy, DEFAULT_POLICY)

    def test_dll_presence_is_not_frida_host_identity(self):
        report = _report(frida_dll_present=True, frida_host_valid=None)
        frida = _finding(report, LAYER_IDENTITY, "frida_gadget")
        self.assertEqual(frida.result, RESULT_UNKNOWN)
        self.assertEqual(frida.reason, "dll_is_not_host_identity")


def _connected_incomplete(report: HealthReport) -> bool:
    return (not report.connected_is_complete()) and report.connection_state == "connected"


class ComponentHealthLoggingTests(unittest.TestCase):
    def test_emit_logs_failed_stage_and_stays_quiet_on_unchanged_ok(self):
        logger = logging.getLogger("component-health-test")
        logger.handlers[:] = []
        stream = StringIO()
        handler = logging.StreamHandler(stream)
        handler.setLevel(logging.INFO)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)

        failed = _report(mouse_engine_active=False)
        emit_report(failed, logger)
        text = stream.getvalue()
        self.assertIn("component health failed", text)
        self.assertIn("mousemaster/readiness:mouse_engine", text)

        stream.truncate(0)
        stream.seek(0)
        ok = _report()
        emit_report(ok, logger)
        first = stream.getvalue()
        self.assertIn("component health observed", first)
        stream.truncate(0)
        stream.seek(0)
        emit_report(ok, logger, previous=ok)
        self.assertEqual(stream.getvalue(), "")


class ComponentHealthHookTests(unittest.TestCase):
    def test_runtime_status_mixin_observes_without_recovering(self):
        from motedeck.app_runtime_status import RuntimeStatusMixin
        from motedeck.bridge_runtime_status import BridgeConnectionState

        class FakeApp(RuntimeStatusMixin):
            def __init__(self):
                self._logger = logging.getLogger("component-health-hook")
                self._logger.addHandler(logging.NullHandler())
                self._config_root = None
                self._runtime_status_lock = __import__("threading").Lock()
                self._runtime_connection_state = BridgeConnectionState.CONNECTED
                self._runtime_identity = None
                self._runtime_raw_input_state = "ready"
                self._runtime_hid_tap_state = "ready"
                self._runtime_voice_key_physicalizer_state = "ready"
                self._runtime_last_button_at = None
                self._runtime_last_button_source = ""
                self._runtime_voice_active = False
                self._runtime_voice_active_slot = -1
                self._runtime_voice_state = "not_tested"
                self._runtime_voice_provider = ""
                self._runtime_voice_updated_at = None
                self._runtime_voice_mic_blocked = ""
                self._runtime_battery_level = None
                self._runtime_remote_model = ""
                self._recover_calls = 0
                self._published = 0

            def _publish_runtime_status(self, state=None):  # noqa: ARG002
                self._published += 1

            def _recover_mouse(self):
                self._recover_calls += 1

            def _component_health_snapshot(self, trigger: str):
                return RuntimeHealthSnapshot(
                    trigger=trigger,
                    connection_state="connected",
                    app_pid=1,
                    app_alive=True,
                    mousemaster_expected=True,
                    mousemaster_job_owned=True,
                    mouse_ticket_active=False,
                    mouse_engine_active=False,
                    hid_state="ready",
                    raw_input_state="ready",
                    work_loop_alive=True,
                )

        app = FakeApp()
        report = app._observe_component_health(trigger="reconnect")
        self.assertIsInstance(report, HealthReport)
        self.assertTrue(report.layer_failed(LAYER_READINESS))
        self.assertEqual(recommended_actions(report), ())
        self.assertEqual(app._recover_calls, 0)


if __name__ == "__main__":
    unittest.main()
