"""Four-layer component health observation, without a second recovery loop.

Process liveness is not product health. This module records identity, readiness,
progress, and semantic findings separately, and never collapses them into one
"ok" flag that hides a failed layer.

This phase is observation only: it does not start, stop, or terminate processes,
and it does not compete with the existing ConnectionSupervisor, mouse owner /
ticket recovery, or voice-session cleanup. Periods in HealthPolicy are
provisional observation budgets, not formal production timeouts.

The component census lives here so launchers, internal tasks, loaded modules,
and external dependencies are not all treated as resident children of the app.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Tuple

LAYER_IDENTITY = "identity"
LAYER_READINESS = "readiness"
LAYER_PROGRESS = "progress"
LAYER_SEMANTIC = "semantic"
LAYERS = (LAYER_IDENTITY, LAYER_READINESS, LAYER_PROGRESS, LAYER_SEMANTIC)

RESULT_OK = "ok"
RESULT_IDLE = "idle"
RESULT_DEGRADED = "degraded"
RESULT_FAILED = "failed"
RESULT_UNKNOWN = "unknown"
RESULT_NOT_APPLICABLE = "not_applicable"

# Kind and ownership labels for the census. These are documentation for
# observers; they are not a process-tree walk.
KIND_RESIDENT_PROCESS = "resident_process"
KIND_SHORT_LIVED_LAUNCHER = "short_lived_launcher"
KIND_INTERNAL_TASK = "internal_task"
KIND_LOADED_MODULE = "loaded_module"
KIND_EXTERNAL_DEPENDENCY = "external_dependency"
KIND_SYSTEM_SHARED = "system_shared"

OWNERSHIP_INSTANCE = "instance"
OWNERSHIP_INSTANCE_JOB = "instance_job"
OWNERSHIP_APP_INTERNAL = "app_internal"
OWNERSHIP_HOST_PROCESS = "host_process"
OWNERSHIP_EXTERNAL_UNMANAGED = "external_unmanaged"
OWNERSHIP_SYSTEM_SHARED = "system_shared"


@dataclass(frozen=True)
class ComponentSpec:
    key: str
    name: str
    kind: str
    ownership: str
    expected_count: str
    resident: bool
    may_terminate: bool
    check_focus: str


# Historical PIDs are not part of this table. Counts are qualitative.
COMPONENT_SPECS: Tuple[ComponentSpec, ...] = (
    ComponentSpec(
        key="buttonpoint_wrapper",
        name="ButtonPoint launcher",
        kind=KIND_SHORT_LIVED_LAUNCHER,
        ownership=OWNERSHIP_INSTANCE,
        expected_count="ephemeral",
        resident=False,
        may_terminate=False,
        check_focus="correct install directory and app version; wrapper liveness is not app health",
    ),
    ComponentSpec(
        key="buttonpoint_app",
        name="ButtonPoint app",
        kind=KIND_RESIDENT_PROCESS,
        ownership=OWNERSHIP_INSTANCE,
        expected_count="exactly_1",
        resident=True,
        may_terminate=False,
        check_focus="pid, path, session, runtime generation, and duplicate instances",
    ),
    ComponentSpec(
        key="mousemaster",
        name="Mousemaster engine",
        kind=KIND_RESIDENT_PROCESS,
        ownership=OWNERSHIP_INSTANCE_JOB,
        expected_count="0_or_1",
        resident=True,
        may_terminate=False,
        check_focus="owned job members, engine_active, owner ticket; a UIAccess parent exit may be normal",
    ),
    ComponentSpec(
        key="hid_helper",
        name="HID input helper",
        kind=KIND_INTERNAL_TASK,
        ownership=OWNERSHIP_INSTANCE,
        expected_count="mode_dependent",
        resident=False,
        may_terminate=False,
        check_focus="belongs to this instance and is ready; input forwarding still advances",
    ),
    ComponentSpec(
        key="remote_bridge",
        name="Remote bridge",
        kind=KIND_INTERNAL_TASK,
        ownership=OWNERSHIP_APP_INTERNAL,
        expected_count="internal",
        resident=True,
        may_terminate=False,
        check_focus="work loop, connection state, task exit, and reconnect handoff",
    ),
    ComponentSpec(
        key="voice_pipeline",
        name="Voice capture and output",
        kind=KIND_INTERNAL_TASK,
        ownership=OWNERSHIP_APP_INTERNAL,
        expected_count="internal",
        resident=True,
        may_terminate=False,
        check_focus="audio frames, buffer ownership, output drain, and release completion",
    ),
    ComponentSpec(
        key="ime_hotkey_delivery",
        name="IME hotkey delivery",
        kind=KIND_INTERNAL_TASK,
        ownership=OWNERSHIP_APP_INTERNAL,
        expected_count="internal",
        resident=True,
        may_terminate=False,
        check_focus="DOWN/UP receipts, physical owner, generation, and leftover hotkey debt",
    ),
    ComponentSpec(
        key="diagnostics",
        name="Diagnostics and UIA queries",
        kind=KIND_INTERNAL_TASK,
        ownership=OWNERSHIP_APP_INTERNAL,
        expected_count="on_demand",
        resident=False,
        may_terminate=False,
        check_focus="bounded queries, stale results rejected, threads exit",
    ),
    ComponentSpec(
        key="frida_gadget",
        name="Frida Gadget",
        kind=KIND_LOADED_MODULE,
        ownership=OWNERSHIP_HOST_PROCESS,
        expected_count="not_a_process",
        resident=False,
        may_terminate=False,
        check_focus="host identity, session, and channel validity; a DLL file is not enough",
    ),
    ComponentSpec(
        key="wetype",
        name="WeType IME",
        kind=KIND_EXTERNAL_DEPENDENCY,
        ownership=OWNERSHIP_EXTERNAL_UNMANAGED,
        expected_count="external_unbounded",
        resident=False,
        may_terminate=False,
        check_focus="target discovery and observation completeness; never restart WeType here",
    ),
    ComponentSpec(
        key="windows_bluetooth_audio",
        name="Windows Bluetooth, drivers, and audio services",
        kind=KIND_SYSTEM_SHARED,
        ownership=OWNERSHIP_SYSTEM_SHARED,
        expected_count="system_shared",
        resident=False,
        may_terminate=False,
        check_focus="read-only device and session observation; not an owned child to terminate",
    ),
)

COMPONENT_BY_KEY = {spec.key: spec for spec in COMPONENT_SPECS}


@dataclass(frozen=True)
class HealthPolicy:
    """Provisional observation budgets. Do not treat these as formal SLOs."""

    observation_only: bool = True
    heartbeat_seconds: float = 5.0


DEFAULT_POLICY = HealthPolicy()


@dataclass(frozen=True)
class LayerFinding:
    layer: str
    component: str
    result: str
    reason: str
    stage: str = ""
    generation: Optional[object] = None
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RuntimeHealthSnapshot:
    trigger: str = "heartbeat"
    shutting_down: bool = False
    # Identity
    app_pid: Optional[int] = None
    app_path: Optional[str] = None
    expected_app_path: Optional[str] = None
    session_id: Optional[int] = None
    expected_session_id: Optional[int] = None
    runtime_generation: Optional[object] = None
    wrapper_alive: Optional[bool] = None
    app_alive: Optional[bool] = None
    mouse_backend: str = "mousemaster"
    mousemaster_expected: bool = False
    mousemaster_job_owned: Optional[bool] = None
    mousemaster_external_suspect: bool = False
    frida_dll_present: Optional[bool] = None
    frida_host_valid: Optional[bool] = None
    wetype_discovered: Optional[bool] = None
    wetype_process_count: Optional[int] = None
    # Readiness
    connection_state: str = "unknown"
    hid_state: str = "unknown"
    raw_input_state: str = "unknown"
    mouse_owner_registered: Optional[bool] = None
    mouse_ticket_active: Optional[bool] = None
    mouse_engine_active: Optional[bool] = None
    work_loop_alive: Optional[bool] = None
    # Progress
    voice_physical_down: Optional[bool] = None
    voice_should_capture: Optional[bool] = None
    voice_frames_received: Optional[bool] = None
    voice_output_pending: Optional[bool] = None
    voice_output_advancing: Optional[bool] = None
    # Semantic
    voice_generation: Optional[object] = None
    callback_generation: Optional[object] = None
    voice_released: Optional[bool] = None
    voice_legal_tail_complete: Optional[bool] = None
    voice_hotkey_held: Optional[bool] = None
    recognition_observed: str = RESULT_UNKNOWN
    insertion_observed: str = RESULT_UNKNOWN


@dataclass(frozen=True)
class HealthReport:
    observed_at: float
    trigger: str
    connection_state: str
    findings: Tuple[LayerFinding, ...]
    policy: HealthPolicy = DEFAULT_POLICY

    def findings_for(self, *, layer: Optional[str] = None, component: Optional[str] = None) -> Tuple[LayerFinding, ...]:
        rows = self.findings
        if layer is not None:
            rows = tuple(item for item in rows if item.layer == layer)
        if component is not None:
            rows = tuple(item for item in rows if item.component == component)
        return rows

    def results_by_layer(self) -> Mapping[str, Tuple[str, ...]]:
        return {
            layer: tuple(item.result for item in self.findings if item.layer == layer)
            for layer in LAYERS
        }

    def failed_findings(self) -> Tuple[LayerFinding, ...]:
        return tuple(item for item in self.findings if item.result == RESULT_FAILED)

    def layer_failed(self, layer: str) -> bool:
        return any(item.result == RESULT_FAILED for item in self.findings if item.layer == layer)

    def connected_is_complete(self) -> bool:
        """A connected bridge is not enough for mouse or voice health."""

        if _connected(self.connection_state) and self.failed_findings():
            return False
        return _connected(self.connection_state) and not self.failed_findings()


def component_spec(key: str) -> ComponentSpec:
    return COMPONENT_BY_KEY[key]


def may_terminate(key: str) -> bool:
    return bool(COMPONENT_BY_KEY[key].may_terminate)


def recommended_actions(report: HealthReport) -> Tuple[str, ...]:
    """This phase records failures only. Automatic recovery stays disabled."""

    if report.policy.observation_only:
        return ()
    return ()


def evaluate(
    snapshot: RuntimeHealthSnapshot,
    *,
    now: float,
    policy: Optional[HealthPolicy] = None,
) -> HealthReport:
    policy = policy or DEFAULT_POLICY
    findings = []
    findings.extend(_evaluate_identity(snapshot))
    findings.extend(_evaluate_readiness(snapshot))
    findings.extend(_evaluate_progress(snapshot))
    findings.extend(_evaluate_semantic(snapshot))
    return HealthReport(
        observed_at=now,
        trigger=snapshot.trigger,
        connection_state=snapshot.connection_state,
        findings=tuple(findings),
        policy=policy,
    )


def signature(report: HealthReport) -> Tuple[Any, ...]:
    return tuple(
        (item.layer, item.component, item.result, item.reason, item.stage, item.generation)
        for item in report.findings
    )


def emit_report(report: HealthReport, logger, *, previous: Optional[HealthReport] = None) -> None:
    """Log failed stages, or any change from the previous observation."""

    if previous is not None and signature(previous) == signature(report):
        if not report.failed_findings():
            return
        # Repeated failures stay visible at info, not a new error each heartbeat.
        logger.info(
            "component health unchanged with failures: trigger=%s failed=%s",
            report.trigger,
            _failed_summary(report),
        )
        return
    if report.failed_findings():
        logger.warning(
            "component health failed: trigger=%s connection=%s failed=%s",
            report.trigger,
            report.connection_state,
            _failed_summary(report),
        )
        return
    logger.info(
        "component health observed: trigger=%s connection=%s findings=%s",
        report.trigger,
        report.connection_state,
        _all_summary(report),
    )


def _failed_summary(report: HealthReport) -> str:
    parts = [
        f"{item.component}/{item.layer}:{item.stage or item.reason}"
        for item in report.failed_findings()
    ]
    return ",".join(parts) or "none"


def _all_summary(report: HealthReport) -> str:
    parts = [
        f"{item.component}/{item.layer}={item.result}"
        for item in report.findings
    ]
    return ",".join(parts)


def _connected(state: str) -> bool:
    return str(state).lower() == "connected"


def _finding(
    layer: str,
    component: str,
    result: str,
    reason: str,
    *,
    stage: str = "",
    generation: Optional[object] = None,
    **details: Any,
) -> LayerFinding:
    return LayerFinding(
        layer=layer,
        component=component,
        result=result,
        reason=reason,
        stage=stage,
        generation=generation,
        details=details,
    )


def _evaluate_identity(snapshot: RuntimeHealthSnapshot) -> Tuple[LayerFinding, ...]:
    findings = []
    if snapshot.shutting_down:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_app",
                RESULT_NOT_APPLICABLE,
                "shutting_down",
                stage="shutdown",
            )
        )
        return tuple(findings)

    if snapshot.app_alive is False or snapshot.app_pid is None:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_app",
                RESULT_FAILED,
                "app_not_running",
                stage="app_process",
            )
        )
    elif (
        snapshot.expected_app_path
        and snapshot.app_path
        and _norm(snapshot.app_path) != _norm(snapshot.expected_app_path)
    ):
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_app",
                RESULT_FAILED,
                "app_path_mismatch",
                stage="app_path",
                expected=snapshot.expected_app_path,
                actual=snapshot.app_path,
            )
        )
    elif (
        snapshot.expected_session_id is not None
        and snapshot.session_id is not None
        and snapshot.session_id != snapshot.expected_session_id
    ):
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_app",
                RESULT_FAILED,
                "session_mismatch",
                stage="session",
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_app",
                RESULT_OK,
                "app_identity_matches",
                stage="app_process",
                generation=snapshot.runtime_generation,
            )
        )

    if snapshot.wrapper_alive and snapshot.app_alive is False:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_wrapper",
                RESULT_FAILED,
                "wrapper_alive_app_missing",
                stage="wrapper_is_not_app",
            )
        )
    elif snapshot.wrapper_alive is False and snapshot.app_alive:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_wrapper",
                RESULT_OK,
                "launcher_exit_is_normal",
                stage="short_lived_launcher",
            )
        )
    elif snapshot.wrapper_alive is None:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_wrapper",
                RESULT_UNKNOWN,
                "wrapper_not_observed",
                stage="short_lived_launcher",
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "buttonpoint_wrapper",
                RESULT_OK,
                "wrapper_observed",
                stage="short_lived_launcher",
            )
        )

    if snapshot.mouse_backend == "uinput":
        findings.append(_finding(
            LAYER_IDENTITY, "mousemaster", RESULT_NOT_APPLICABLE,
            "native_in_process_backend", stage="ownership"))
    elif not snapshot.mousemaster_expected:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "mousemaster",
                RESULT_NOT_APPLICABLE,
                "mouse_not_expected",
                stage="ownership",
            )
        )
    elif snapshot.mousemaster_external_suspect:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "mousemaster",
                RESULT_FAILED,
                "external_mousemaster_suspect",
                stage="ownership",
            )
        )
    elif snapshot.mousemaster_job_owned is False:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "mousemaster",
                RESULT_FAILED,
                "mousemaster_not_in_owned_job",
                stage="ownership",
            )
        )
    elif snapshot.mousemaster_job_owned is None:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "mousemaster",
                RESULT_UNKNOWN,
                "mousemaster_job_unobserved",
                stage="ownership",
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "mousemaster",
                RESULT_OK,
                "mousemaster_job_owned",
                stage="ownership",
            )
        )

    if snapshot.frida_dll_present and snapshot.frida_host_valid is not True:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "frida_gadget",
                RESULT_UNKNOWN if snapshot.frida_host_valid is None else RESULT_FAILED,
                "dll_is_not_host_identity",
                stage="loaded_module",
            )
        )
    elif snapshot.frida_host_valid is True:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "frida_gadget",
                RESULT_OK,
                "frida_host_valid",
                stage="loaded_module",
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "frida_gadget",
                RESULT_NOT_APPLICABLE,
                "frida_not_in_use",
                stage="loaded_module",
            )
        )

    if snapshot.wetype_discovered is False:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "wetype",
                RESULT_UNKNOWN,
                "wetype_not_discovered",
                stage="external_unmanaged",
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_IDENTITY,
                "wetype",
                RESULT_OK if snapshot.wetype_discovered else RESULT_UNKNOWN,
                "wetype_observed_only",
                stage="external_unmanaged",
                process_count=snapshot.wetype_process_count,
            )
        )
    findings.append(
        _finding(
            LAYER_IDENTITY,
            "windows_bluetooth_audio",
            RESULT_NOT_APPLICABLE,
            "system_shared_not_owned",
            stage="system_shared",
        )
    )
    return tuple(findings)


def _evaluate_readiness(snapshot: RuntimeHealthSnapshot) -> Tuple[LayerFinding, ...]:
    findings = []
    state = str(snapshot.connection_state).lower()
    if snapshot.shutting_down:
        findings.append(
            _finding(
                LAYER_READINESS,
                "remote_bridge",
                RESULT_NOT_APPLICABLE,
                "shutting_down",
                stage="shutdown",
            )
        )
        return tuple(findings)

    if state == "connected":
        findings.append(
            _finding(
                LAYER_READINESS,
                "remote_bridge",
                RESULT_OK,
                "bridge_connected",
                stage="connection",
            )
        )
    elif state in {"connecting", "retry_wait", "waiting_for_device"}:
        findings.append(
            _finding(
                LAYER_READINESS,
                "remote_bridge",
                RESULT_IDLE if state == "waiting_for_device" else RESULT_UNKNOWN,
                "bridge_not_connected",
                stage="connection",
                connection_state=snapshot.connection_state,
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_READINESS,
                "remote_bridge",
                RESULT_UNKNOWN,
                "bridge_state_unobserved",
                stage="connection",
                connection_state=snapshot.connection_state,
            )
        )

    findings.append(_channel_finding("hid_helper", snapshot.hid_state, state, stage="hid"))
    findings.append(_channel_finding("hid_helper", snapshot.raw_input_state, state, stage="raw_input"))

    if not snapshot.mousemaster_expected:
        findings.append(
            _finding(
                LAYER_READINESS,
                "mousemaster",
                RESULT_NOT_APPLICABLE,
                "mouse_not_expected",
                stage="mouse_engine",
            )
        )
    elif not _connected(state):
        findings.append(
            _finding(
                LAYER_READINESS,
                "mousemaster",
                RESULT_NOT_APPLICABLE,
                "mouse_not_required_until_connected",
                stage="mouse_engine",
            )
        )
    elif snapshot.mouse_ticket_active is False:
        findings.append(
            _finding(
                LAYER_READINESS,
                "mousemaster",
                RESULT_FAILED,
                "mouse_ticket_inactive_after_connect",
                stage="mouse_ticket",
            )
        )
    elif snapshot.mouse_engine_active is False:
        findings.append(
            _finding(
                LAYER_READINESS,
                "mousemaster",
                RESULT_FAILED,
                "mouse_engine_inactive_after_connect",
                stage="mouse_engine",
            )
        )
    elif snapshot.mouse_ticket_active is None or snapshot.mouse_engine_active is None:
        findings.append(
            _finding(
                LAYER_READINESS,
                "mousemaster",
                RESULT_UNKNOWN,
                "mouse_readiness_unobserved",
                stage="mouse_engine",
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_READINESS,
                "mousemaster",
                RESULT_OK,
                "mouse_ticket_and_engine_active",
                stage="mouse_engine",
                owner_registered=snapshot.mouse_owner_registered,
            )
        )
    return tuple(findings)


def _channel_finding(component: str, channel_state: str, connection_state: str, *, stage: str) -> LayerFinding:
    state = str(channel_state or "unknown").lower()
    if not _connected(connection_state):
        return _finding(
            LAYER_READINESS,
            component,
            RESULT_NOT_APPLICABLE,
            "channel_not_required_until_connected",
            stage=stage,
        )
    if state in {"ready", "native_ready", "native_grabbed", "running", "ok", "active"}:
        return _finding(LAYER_READINESS, component, RESULT_OK, "channel_ready", stage=stage)
    if state in {"failed", "error", "dead"}:
        return _finding(LAYER_READINESS, component, RESULT_FAILED, "channel_failed", stage=stage)
    return _finding(LAYER_READINESS, component, RESULT_UNKNOWN, "channel_unobserved", stage=stage)


def _evaluate_progress(snapshot: RuntimeHealthSnapshot) -> Tuple[LayerFinding, ...]:
    findings = []
    if snapshot.shutting_down:
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "remote_bridge",
                RESULT_NOT_APPLICABLE,
                "shutting_down",
                stage="shutdown",
            )
        )
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "voice_pipeline",
                RESULT_NOT_APPLICABLE,
                "shutting_down",
                stage="shutdown",
            )
        )
        return tuple(findings)

    if _connected(snapshot.connection_state) and snapshot.work_loop_alive is False:
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "remote_bridge",
                RESULT_FAILED,
                "work_loop_not_alive",
                stage="work_loop",
            )
        )
    elif snapshot.work_loop_alive is True:
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "remote_bridge",
                RESULT_OK,
                "work_loop_alive",
                stage="work_loop",
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "remote_bridge",
                RESULT_UNKNOWN if snapshot.work_loop_alive is None else RESULT_IDLE,
                "work_loop_unobserved",
                stage="work_loop",
            )
        )

    if snapshot.voice_output_pending and snapshot.voice_output_advancing is False:
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "voice_pipeline",
                RESULT_FAILED,
                "voice_output_stalled",
                stage="output_drain",
                generation=snapshot.voice_generation,
            )
        )
    elif (
        snapshot.voice_physical_down
        and snapshot.voice_should_capture
        and snapshot.voice_frames_received is False
    ):
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "voice_pipeline",
                RESULT_FAILED,
                "voice_frames_missing_while_held",
                stage="capture",
                generation=snapshot.voice_generation,
            )
        )
    elif (
        not snapshot.voice_physical_down
        and not snapshot.voice_output_pending
        and not snapshot.voice_should_capture
    ):
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "voice_pipeline",
                RESULT_IDLE,
                "idle_without_audio_is_not_a_fault",
                stage="idle",
            )
        )
    elif snapshot.voice_frames_received or snapshot.voice_output_advancing:
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "voice_pipeline",
                RESULT_OK,
                "voice_pipeline_advancing",
                stage="capture" if snapshot.voice_physical_down else "output_drain",
                generation=snapshot.voice_generation,
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_PROGRESS,
                "voice_pipeline",
                RESULT_UNKNOWN,
                "voice_progress_unobserved",
                stage="capture",
            )
        )
    return tuple(findings)


def _evaluate_semantic(snapshot: RuntimeHealthSnapshot) -> Tuple[LayerFinding, ...]:
    findings = []
    if snapshot.shutting_down:
        findings.append(
            _finding(
                LAYER_SEMANTIC,
                "ime_hotkey_delivery",
                RESULT_NOT_APPLICABLE,
                "shutting_down",
                stage="shutdown",
            )
        )
        return tuple(findings)

    stale = (
        snapshot.callback_generation is not None
        and snapshot.voice_generation is not None
        and snapshot.callback_generation != snapshot.voice_generation
    )
    if stale:
        findings.append(
            _finding(
                LAYER_SEMANTIC,
                "ime_hotkey_delivery",
                RESULT_OK,
                "stale_callback_ignored",
                stage="generation_guard",
                generation=snapshot.voice_generation,
                stale_generation=snapshot.callback_generation,
            )
        )
    elif (
        snapshot.voice_released
        and snapshot.voice_legal_tail_complete
        and snapshot.voice_hotkey_held
        and not snapshot.voice_physical_down
    ):
        findings.append(
            _finding(
                LAYER_SEMANTIC,
                "ime_hotkey_delivery",
                RESULT_FAILED,
                "released_utterance_still_holds_hotkey",
                stage="unfinished_release",
                generation=snapshot.voice_generation,
            )
        )
    elif snapshot.voice_released and snapshot.voice_hotkey_held and snapshot.voice_legal_tail_complete is False:
        findings.append(
            _finding(
                LAYER_SEMANTIC,
                "ime_hotkey_delivery",
                RESULT_OK,
                "legal_tail_still_flushing",
                stage="flush_then_key_up",
                generation=snapshot.voice_generation,
            )
        )
    elif snapshot.voice_physical_down:
        findings.append(
            _finding(
                LAYER_SEMANTIC,
                "ime_hotkey_delivery",
                RESULT_OK,
                "current_press_is_not_stuck_old_session",
                stage="active_press",
                generation=snapshot.voice_generation,
            )
        )
    elif snapshot.voice_released is False or snapshot.voice_hotkey_held is False:
        findings.append(
            _finding(
                LAYER_SEMANTIC,
                "ime_hotkey_delivery",
                RESULT_OK,
                "no_release_debt",
                stage="idle",
                generation=snapshot.voice_generation,
            )
        )
    else:
        findings.append(
            _finding(
                LAYER_SEMANTIC,
                "ime_hotkey_delivery",
                RESULT_UNKNOWN,
                "release_state_unobserved",
                stage="unfinished_release",
            )
        )

    recognition = snapshot.recognition_observed or RESULT_UNKNOWN
    insertion = snapshot.insertion_observed or RESULT_UNKNOWN
    if recognition not in {RESULT_OK, RESULT_FAILED}:
        recognition = RESULT_UNKNOWN
    if insertion not in {RESULT_OK, RESULT_FAILED}:
        insertion = RESULT_UNKNOWN
    findings.append(
        _finding(
            LAYER_SEMANTIC,
            "voice_pipeline",
            recognition,
            "recognition_requires_evidence",
            stage="recognition",
            generation=snapshot.voice_generation,
        )
    )
    findings.append(
        _finding(
            LAYER_SEMANTIC,
            "voice_pipeline",
            insertion,
            "insertion_requires_evidence",
            stage="insertion",
            generation=snapshot.voice_generation,
        )
    )
    return tuple(findings)


def _norm(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").lower()
