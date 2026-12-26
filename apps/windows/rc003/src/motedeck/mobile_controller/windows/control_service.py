"""Production handoff for authenticated sockets.

Identity comes from the transport facts passed in by the caller. A message
field cannot replace it. ``HandoffBook.establish`` is the test setup and is
not used on this path. Sending revoke or commit does not mark the peer ready.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
import queue
import secrets
import threading
import time
from uuid import uuid4
from typing import Callable, Optional

from ..control.handoff import HANDOFF_TIMEOUT_S, HandoffBook, RequestState
from ..control.protocol_v2 import (
    INPUT_TYPES,
    ProtocolError,
    canonical_address,
    check_hello,
    check_input,
    check_session,
    control_epoch,
    encode,
    request_id,
)
from ..control.physical_picker import PhysicalPicker
from ..control.remote_confirm import TRUSTED_SOURCE, ConfirmEvent, RemoteConfirm
from .arbiter import InputArbiter
from .protocol import InvalidMessage
from .voice_ledger import VoiceLedger

LEASE_SECONDS = 1.65
QUEUE_LIMIT = 8
VOICE_REQUEST_LIMIT = 4096
CONTROL_REQUEST_LIMIT = 4096
_VOICE_ERROR_CODES = frozenset({
    "voice_busy", "voice_route_unavailable", "voice_focus_changed",
    "voice_profile_unavailable", "voice_cleanup_unconfirmed", "voice_limit",
    "voice_sample_metadata", "voice_sample_sequence", "voice_sample_mismatch",
    "voice_duplicate_end", "voice_data_after_end", "voice_cancelled",
    "voice_backpressure", "voice_drain_timeout", "voice_playback_backlog",
    "voice_playback_gap", "voice_source_end_missing", "voice_not_recording",
    "voice_drain_unconfirmed", "voice_unavailable_or_busy", "voice_not_current",
})
_TERMINAL = {"committed", "rejected", "cancelled", "expired", "failed", "superseded"}


@dataclass
class Surface:
    request_id: Optional[str] = None
    phase: str = "idle"
    active_phone: Optional[str] = None
    active_epoch: int = 0
    admission: str = "accepting"
    code: Optional[str] = None
    display_generation: int = 0
    headline_zh: str = "当前没有活动手机。"
    headline_en: str = "No phone is controlling this computer."
    success: bool = False
    kept_previous: bool = False
    fresh: bool = False
    confirm_code: Optional[str] = None


@dataclass
class Link:
    phone_id: str
    computer_id: str
    socket_id: str
    grant: Optional[int]
    session: Optional[str] = None
    inbound_seq: int = 0
    outbound_seq: int = 0
    closed: bool = False
    control_epoch: int = 0
    control_connection_id: str = ""
    lease_deadline: float = 0.0
    recording_id: Optional[str] = None
    voice_job: object = None
    voice_request: Optional[str] = None
    used_voice_requests: set[str] = field(default_factory=set)
    used_control_requests: set[str] = field(default_factory=set)
    voice_mode: Optional[str] = None
    voice_ledger: object = None
    voice_ledger_error: Optional[str] = None
    voice_ready_sent: bool = False
    voice_terminal_sent: bool = False
    sent_capabilities: Optional[dict] = None
    accepts_computer_requests: bool = False
    outbound: list = None
    revoked: set = None
    deliver: object = None

    def __post_init__(self) -> None:
        if self.outbound is None:
            self.outbound = []
        if self.revoked is None:
            self.revoked = set()
        self.write_lock = threading.Lock()
        self.wake = threading.Event()
        self.writer_active = False
        self.on_close = None


@dataclass
class ManualStop:
    request_id: str
    link: Link
    epoch: int
    connection_id: str
    deadline: float
    acknowledged: bool = False
    input_released: bool = False


@dataclass(frozen=True)
class PhysicalFacts:
    device_id: str
    generation: int
    can_consume: bool


@dataclass
class _VoiceBinding:
    phone_id: str
    recording_id: str
    epoch: int
    connection_id: str
    job: object
    original_editor: Optional[str] = None
    disconnected: bool = False


class ControlService:
    def __init__(
        self,
        devices,
        backend,
        computer_id: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        drag_available: Optional[bool] = None,
        voice=None,
        book: Optional[HandoffBook] = None,
        names: Optional[dict] = None,
        confirm_mode: str = "double",
        interval_seconds: float = 0.2,
        initial_admission: str = "accepting",
        save_admission: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.devices = devices
        self.backend = backend
        self.voice = voice
        self.computer_id = canonical_address(computer_id)
        self.clock = clock
        if drag_available is None:
            drag_available = getattr(backend, "drag_available", False) is True
        self.drag_available = bool(drag_available)
        self.book = book or HandoffBook()
        self.book.add_computer(self.computer_id)
        if initial_admission not in {"accepting", "paused"}:
            raise ValueError("invalid control admission")
        if initial_admission == "paused":
            self.book.set_admission(self.computer_id, initial_admission)
        self._save_admission = save_admission
        self.arbiter = InputArbiter(backend, voice)
        self.names = dict(names or {})
        self._voice_bindings: dict[str, _VoiceBinding] = {}
        self.confirm_mode = confirm_mode
        self.interval_seconds = float(interval_seconds)
        self.links: dict[str, Link] = {}
        self._lock = threading.RLock()
        self._staged: list[tuple[Link, dict]] = []
        self._captured: dict[str, list] = {}
        self._revoke_expected: dict[tuple, tuple] = {}
        self._announced: set = set()
        self._shown = False
        self._receipts: dict[str, int] = {}
        self._display_generation = 0
        self._physical: Optional[PhysicalFacts] = None
        self._picker = PhysicalPicker()
        self._held: set[str] = set()
        self._confirm: Optional[RemoteConfirm] = None
        self._socket_for: dict[str, str] = {}
        self._v1_phone: Optional[str] = None
        self._manual_stop: Optional[ManualStop] = None
        self.surface = Surface(admission=self.book.computers[self.computer_id].admission)
        self.interval_resolver: Optional[Callable[[], float]] = None

    def snapshot(self) -> Surface:
        with self._lock:
            return replace(self.surface)

    def accept_hello(self, phone_id: str, message: dict) -> Link:
        with self._lock:
            phone_id = canonical_address(phone_id)
            try:
                check_hello(message)
            except ProtocolError as exc:
                link = self._shell(phone_id, None)
                if exc.code == "capability_insufficient":
                    self._raw(link, {"v": 2, "type": "denied", "code": "capability_insufficient"})
                    link.closed = True
                    return link
                link.closed = True
                raise
            grant = self.devices.lease(phone_id)
            link = self._shell(phone_id, grant)
            if grant is None:
                # Only the transport peer can be offered for a live host invitation.
                # Approval applies to a new connection, never to this denied hello.
                observe = getattr(self.devices, "observe", None)
                if callable(observe):
                    observe(phone_id)
                self._raw(link, {"v": 2, "type": "denied", "code": "unauthorized"})
                link.closed = True
                return link
            self._replace_previous_socket(phone_id, keep=link.socket_id)
            self._release_v1_for_shared_slot()
            self.book.add_phone(phone_id)
            view = self.book.handshake(phone_id, self.computer_id, "v2")
            if not view["ready"]:
                self._raw(link, {"v": 2, "type": "denied", "code": view.get("code") or "capacity_exceeded"})
                link.closed = True
                return link
            # Only accepted sessions participate in shared flushing. The reader
            # owns a rejected hello until it has sent the terminal response.
            self.links[link.socket_id] = link
            link.session = secrets.token_hex(16)
            link.accepts_computer_requests = message["capabilities"].get("computer_initiated_control") is True
            link.lease_deadline = self.clock() + LEASE_SECONDS
            computer = self.book.computers[self.computer_id]
            # A new session does not resume active control.
            link.sent_capabilities = self._declared_capabilities()
            self._raw(link, {
                "v": 2,
                "type": "ready",
                "session": link.session,
                "computerId": self.computer_id,
                "displayName": self._name(self.computer_id),
                "controlEpoch": 0,
                "active": False,
                "admission": computer.admission,
                "admissionVersion": computer.admission_version,
                "profile": self._profile(phone_id),
                "capabilities": link.sent_capabilities,
            })
            self._publish_current()
            return link

    def receive(self, link: Link, message: dict) -> None:
        with self._lock:
            self._receive_locked(link, message)
        self.flush_all()

    def _receive_locked(self, link: Link, message: dict) -> None:
        if link.closed or link.session is None:
            raise ProtocolError("session_sequence")
        now = self.clock()
        if link.lease_deadline and now >= link.lease_deadline:
            self.close_link(link)
            raise ProtocolError("lease_expired")
        if self.devices.lease(link.phone_id) != link.grant:
            self.close_link(link)
            raise ProtocolError("unauthorized")
        try:
            link.inbound_seq = check_session(message, link.session, link.inbound_seq + 1)
        except ProtocolError:
            self.close_link(link)
            raise
        kind = message.get("type")
        try:
            if kind == "ping":
                self._send(link, "pong")
                capabilities = self._declared_capabilities()
                if capabilities != link.sent_capabilities:
                    self._send_snapshot(link, capabilities=capabilities)
            elif kind == "control_request":
                self._on_request(link, message)
            elif kind == "control_decision":
                self._on_decision(link, message)
            elif kind == "control_revoke":
                self._on_inbound_revoke(link, message)
            elif kind == "control_revoke_ack":
                self._on_revoke_ack(link, message)
            elif kind == "control_ready":
                self._on_ready(link, message)
            elif kind == "control_sync":
                self._send_snapshot(link, capabilities=self._declared_capabilities())
            elif kind in {"config_get", "config_update"}:
                self._on_profile(link, message)
            elif kind in INPUT_TYPES:
                self._on_input(link, message)
            else:
                self._send(link, "error", code="unknown_type")
        except ProtocolError as exc:
            if exc.code in {"session_sequence", "version", "lease_expired"}:
                self.close_link(link)
                raise
            self._send(link, "error", code=exc.code)
        if not link.closed:
            link.lease_deadline = self.clock() + LEASE_SECONDS
        self._expire_locked()

    def submit(self, link: Link, message: dict) -> Optional[str]:
        with self._lock:
            code = self.stage(link, message)
            if code:
                return code
            return self.perform()

    def stage(self, link: Link, message: dict) -> Optional[str]:
        with self._lock:
            code = self._inspect(link, message)
            if code:
                return code
            self._staged.append((link, message))
            return None

    def perform(self) -> Optional[str]:
        with self._lock:
            if not self._staged:
                return None
            link, message = self._staged.pop(0)
            code = self._inspect(link, message)
            if code:
                return code
            return self._execute(link, message)

    def _phone_request_link(self, phone_id: str) -> Optional[Link]:
        if self._manual_stop is not None:
            return None
        for link in self.links.values():
            if (
                link.phone_id == phone_id and not link.closed and link.session
                and link.accepts_computer_requests and self.devices.lease(phone_id) == link.grant
            ):
                return link
        return None

    def can_request_phone(self, phone_id: str) -> bool:
        with self._lock:
            computer = self.book.computers[self.computer_id]
            return (
                self._manual_stop is None and computer.admission == "accepting" and computer.active_peer != phone_id
                and self._phone_request_link(canonical_address(phone_id)) is not None
            )

    def request_phone(self, phone_id: str, request_id: str) -> Surface:
        with self._lock:
            phone_id = canonical_address(phone_id)
            link = self._phone_request_link(phone_id)
            if link is None:
                self._publish(phase="failed", code="peer_unreachable", kept=True)
            else:
                captured = self._capture(phone_id)
                pending_id = self.book.computers[self.computer_id].transaction
                view = self.book.request_from_computer(
                    self.computer_id, phone_id, self.clock(), request_id, wait_for_phone=True,
                )
                request = self.book.requests.get(view.get("requestId"))
                if request is not None and request.request_id == request_id and request.state is RequestState.AWAITING:
                    self._captured[request_id] = captured
                    self._socket_for[request_id] = link.socket_id
                    state, epoch = self._visible_state(link)
                    self._send(
                        link, "control_request", requestId=request_id, receiverState=state, controlEpoch=epoch,
                        admissionVersion=self.book.computers[self.computer_id].admission_version,
                    )
                    self._publish(phase="waiting_phone", request=request, kept=True)
                elif request is None:
                    self._project(view, captured)
                elif (
                    request.request_id == pending_id
                    and view.get("result") == request.state.value
                    and request.state.value in _TERMINAL
                ):
                    # The repeated selection can expire the pending offer before tick sees it.
                    self._project(view, self._captured.get(request.request_id, ()))
            surface = self.snapshot()
        self.flush_all()
        return surface

    def local_decision(
        self, request_id: str, decision: str, *, display_generation: Optional[int] = None
    ) -> Surface:
        with self._lock:
            surface = self._decide_after_checks(request_id, decision, display_generation, self.clock())
        self.flush_all()
        return surface

    def _decide_after_checks(self, request_id: str, decision: str, display_generation: Optional[int], now: float) -> Surface:
        request = self.book.requests.get(request_id)
        if request is None or request.request_id != request_id:
            return self.snapshot()
        if display_generation is not None and self._receipts.get(request_id) != display_generation:
            return self.snapshot()
        computer = self.book.computers.get(self.computer_id)
        due = request.state is RequestState.AWAITING and now >= request.deadline
        terminal = request.state.value in _TERMINAL
        if due or terminal:
            view = self.book.decide(request_id, decision, now)
            self._project(view, self._captured.get(request_id, ()), announce=not terminal)
            return self.snapshot()
        if computer is None or computer.admission != "accepting":
            return self.snapshot()
        if not self._decision_allowed(None, request, decision):
            return self.snapshot()
        live = self.book.requests.get(request_id)
        if (
            live is not request or live.state != request.state
            or (display_generation is not None and self._receipts.get(request_id) != display_generation)
        ):
            return self.snapshot()
        if decision == "accept" and getattr(request, "replaced_phone", None):
            try:
                self._quiesce_phone_job(request.replaced_phone)
            except RuntimeError:
                self._publish(
                    phase="failed", request=request, success=False,
                    kept=True, code="handoff_failed",
                )
                return self.snapshot()
        captured = self._captured.get(request_id) or self._capture(request.phone_id)
        view = self.book.decide(request_id, decision, now)
        self._project(view, captured)
        return self.snapshot()

    def tick(self) -> None:
        with self._lock:
            self._expire_locked()
        self.flush_all()

    def pump_deadlines(self) -> None:
        """Service loop: expire leases and handoff deadlines without reading a socket."""

        with self._lock:
            now = self.clock()
            for link in list(self.links.values()):
                if link.closed or link.session is None or not link.lease_deadline:
                    continue
                if now >= link.lease_deadline:
                    self.close_link(link)
            self._drop_unstarted_voice()
            self._pump_manual_stop()
            self._expire_locked()
            self._pump_voice_locked()
        self.flush_all()

    def sweep(self) -> None:
        self.pump_deadlines()

    def _expire_locked(self) -> None:
        for view in self.book.tick(self.clock()):
            self._project(view, self._captured.get(view.get("requestId"), ()))
        self._prune_retired()

    def _retire_link_if_ready(self, link: Link) -> None:
        # An unstarted capture still needs its cleanup callback. Ordinary
        # disconnects may have no subsequent timer tick to release the link.
        if link.closed and getattr(link.voice_job, "capture_started", None) is not False:
            self.links.pop(link.socket_id, None)

    def _prune_retired(self) -> None:
        for link in list(self.links.values()):
            self._retire_link_if_ready(link)
        for request in self._captured.keys() - self.book.requests.keys():
            self._captured.pop(request)
            self._socket_for.pop(request, None)
        self._announced = {key for key in self._announced if key[0] in self.book.requests}
        for key in list(self._revoke_expected):
            if key[0] not in self.book.requests:
                self._revoke_expected.pop(key)
        # Async v1 revoke can still use its most recent local/IME proof.
        bound = {item.recording_id for item in self._voice_bindings.values()}
        for recording, hold in list(self.book.voice_holds.items()):
            if hold.local_settled and hold.ime_settled and recording not in bound:
                self.book.voice_holds.pop(recording)

    def can_end_current_control(self) -> bool:
        with self._lock:
            computer = self.book.computers[self.computer_id]
            return (
                self._manual_stop is None and computer.transaction is None
                and computer.active_peer is not None and self._owner_link(computer.active_peer) is not None
            )

    def end_current_control(self) -> bool:
        """Close the current v2 input gate and retain the owner until cleanup settles."""
        with self._lock:
            if self._manual_stop is not None:
                return True
            computer = self.book.computers[self.computer_id]
            link = self._owner_link(computer.active_peer) if computer.active_peer else None
            if link is None or computer.transaction is not None:
                return False
            epoch, connection = link.control_epoch, link.control_connection_id
            stop = ManualStop(str(uuid4()), link, epoch, connection, self.clock() + HANDOFF_TIMEOUT_S)
            self._manual_stop = stop
            link.revoked.add((epoch, connection))
            self._cancel_voice(link)
            self._send(
                link, "control_revoke", requestId=stop.request_id, controlEpoch=epoch,
                connectionId=connection, computerId=self.computer_id, phoneId=link.phone_id,
            )
            self._publish(phase="stopping_control")
            self._pump_manual_stop()
        self.flush_all()
        return True

    def _pump_manual_stop(self) -> None:
        stop = self._manual_stop
        if stop is None:
            return
        link = stop.link
        if not stop.input_released:
            try:
                self.arbiter.cleanup(f"{link.phone_id}:control")
            except Exception:
                return
            stop.input_released = True
        if not stop.acknowledged and not link.closed:
            if self.clock() < stop.deadline:
                return
            self.close_link(link)
        if self._barrier_blocks(link.phone_id):
            return
        self.book.release_generation(link.phone_id, self.computer_id, stop.epoch, stop.connection_id)
        if link.control_epoch == stop.epoch and link.control_connection_id == stop.connection_id:
            link.control_epoch = 0
            link.control_connection_id = ""
        self._manual_stop = None
        self._publish_current()

    def set_admission(self, admission: str) -> None:
        if admission not in {"accepting", "paused"}:
            raise ValueError("invalid control admission")
        with self._lock:
            if self.book.computers[self.computer_id].admission == admission:
                return
            if self._save_admission is not None:
                self._save_admission(admission)
            for view in self.book.set_admission(self.computer_id, admission):
                self._project(view, self._captured.get(view.get("requestId"), ()))
            self._publish_current()
        self.flush_all()

    def close_link(self, link: Link) -> None:
        callback = None
        with self._lock:
            if link.closed:
                return
            link.closed = True
            # A replacement can arrive before the reader has attached its
            # writer. Never let the old socket announce a retired session.
            link.outbound.clear()
            self._cancel_voice(link)
            if (
                link.recording_id
                and self._job_finished(link.voice_job)
                and not self._barrier_blocks(link.phone_id)
            ):
                self.book.settle_voice(link.phone_id, self.clock(), link.recording_id)
            if link.control_connection_id:
                if not self._barrier_blocks(link.phone_id):
                    self.book.disconnect(link.phone_id, self.computer_id, link.control_connection_id)
                else:
                    binding = self._voice_bindings.get(link.phone_id)
                    if binding is not None and (binding.epoch, binding.connection_id) == (
                        link.control_epoch, link.control_connection_id,
                    ):
                        binding.disconnected = True
            elif not link.control_connection_id:
                phone = self.book.phones.get(link.phone_id)
                computer = self.book.computers.get(self.computer_id)
                if phone is not None and computer is not None:
                    phone.online.pop(self.computer_id, None)
                    computer.online.pop(link.phone_id, None)
            callback = link.on_close
            link.on_close = None
            self._retire_link_if_ready(link)
            self._publish_current()
        if callback is not None:
            callback()

    def attach_v1(self, phone_id: str) -> dict:
        with self._lock:
            phone_id = canonical_address(phone_id)
            if self.devices.lease(phone_id) is None:
                return {"active": False, "code": "unauthorized", "controlEpoch": 0}
            if self._manual_stop is not None:
                return {"active": False, "code": "transaction_busy", "controlEpoch": 0}
            self.book.add_phone(phone_id)
            if any(not item.closed for item in self.links.values()) or self._v2_owner():
                view = self.book.handshake(phone_id, self.computer_id, "v1")
                self._v1_phone = phone_id
                return view
            claimed = self.book.claim_legacy(phone_id, self.computer_id)
            self._v1_phone = phone_id
            self._publish_current()
            return claimed

    def allow_v1_execute(self, phone_id: str, kind: str) -> Optional[str]:
        with self._lock:
            phone_id = canonical_address(phone_id)
            if self.devices.lease(phone_id) is None:
                return "unauthorized"
            if kind in {"voice_end", "voice_cancel"} and self._voice_job_belongs_to(phone_id):
                return None
            if any(not item.closed for item in self.links.values()) or self._v2_owner():
                return "upgrade_required"
            if kind == "drag" and not self.drag_available:
                return "capability_insufficient"
            phone = self.book.phones.get(phone_id)
            computer = self.book.computers.get(self.computer_id)
            if (
                phone is None or computer is None
                or phone.protocol != "v1"
                or phone.active_peer != self.computer_id
                or computer.active_peer != phone_id
            ):
                return "stale_control"
            if kind == "voice_start" and self._barrier_blocks(phone_id) and not self._voice_job_belongs_to(phone_id):
                return "voice_barrier_unconfirmed"
            return None

    def _job_for(self, phone_id: str):
        job = getattr(self.voice, "_job", None)
        if job is not None and phone_id in str(getattr(job, "source", "")):
            return job
        return None

    def _live_job(self, phone_id: str) -> bool:
        job = self._job_for(phone_id)
        if job is None:
            return False
        if getattr(job, "capture_started", False):
            return True
        closed = getattr(job, "closed", None)
        return closed is not None and not closed.is_set()

    def _job_finished(self, job) -> bool:
        if job is None:
            return True
        closed = getattr(job, "closed", None)
        if closed is not None and not closed.is_set():
            return False
        return not bool(getattr(job, "cleanup_pending", False))

    def _barrier_blocks(self, phone_id: str) -> bool:
        return bool(self.book._open_holds(phone_id))

    def _closed_before_capture(self, job) -> bool:
        # An absent capture marker on a third-party job proves nothing.
        return (
            getattr(job, "closed", None) is not None
            and self._job_finished(job)
            and getattr(job, "capture_started", None) is False
        )

    def _voice_job_belongs_to(self, phone_id: str) -> bool:
        job = getattr(self.voice, "_job", None)
        if job is None or phone_id not in str(getattr(job, "source", "")):
            return False
        closed = getattr(job, "closed", None)
        return closed is None or not closed.is_set()

    def note_v1_capture(self, phone_id: str, job) -> Optional[str]:
        """Attach a live v1 recording to the shared handoff. No v2 link is required."""

        with self._lock:
            phone_id = canonical_address(phone_id)
            phone = self.book.phones.get(phone_id)
            computer = self.book.computers.get(self.computer_id)
            if (
                phone is None or computer is None
                or phone.active_peer != self.computer_id
                or computer.active_peer != phone_id
            ):
                return "stale_control"
            try:
                recording_id = self.book.begin_recording(phone_id)
            except Exception:
                return "voice_barrier_unconfirmed"
            hold = self.book.voice_holds[recording_id]
            self._bind_voice(phone_id, recording_id, hold.epoch, hold.connection_id, job)
            return None

    def _bind_voice(self, phone_id: str, recording_id: str, epoch: int, connection_id: str, job) -> None:
        binding = _VoiceBinding(phone_id, recording_id, epoch, connection_id, job)
        self._voice_bindings[phone_id] = binding
        threading.Thread(
            target=self._watch_voice, args=(binding,), name="buttonpoint-voice-end", daemon=True
        ).start()

    def _watch_voice(self, binding: _VoiceBinding) -> None:
        closed = getattr(binding.job, "closed", None)
        if closed is not None:
            closed.wait()
        with self._lock:
            self._note_local_end(binding)

    def _note_local_end(self, binding: _VoiceBinding) -> None:
        phone_id, recording_id = binding.phone_id, binding.recording_id
        epoch, connection_id = binding.epoch, binding.connection_id
        if self._voice_bindings.get(phone_id) is not binding or not self._job_finished(binding.job):
            return
        hold = self.book.voice_holds.get(recording_id)
        if (
            hold is None or hold.local_settled or hold.phone_id != phone_id
            or hold.epoch != epoch or hold.connection_id != connection_id
        ):
            return
        # A failed preparation can never have delivered audio. Retire only
        # this binding, after cleanup, without fabricating an IME receipt.
        unstarted = self._closed_before_capture(binding.job)
        if unstarted:
            link = self._link_for(phone_id)
            if link is not None and link.voice_job is binding.job and link.recording_id == recording_id:
                self._pump_link_voice(link)
            self.book.voice_holds.pop(recording_id)
        phone = self.book.phones.get(phone_id)
        if phone is not None and (
            phone.control_epoch != epoch or phone.connection_id != connection_id
        ):
            hold.local_settled = True
        else:
            views = self.book.settle_voice(phone_id, self.clock(), recording_id)
            for view in views:
                self._project(view, self._captured.get(view.get("requestId"), ()))
        self._maybe_complete_legacy_revoke(phone_id, epoch, connection_id)
        if unstarted:
            self._voice_bindings.pop(phone_id)
            self._release_disconnected_voice_generation(binding)
            return
        self._retire_disconnected_voice(binding)

    def _retire_disconnected_voice(self, binding: _VoiceBinding) -> None:
        hold = self.book.voice_holds.get(binding.recording_id)
        if hold is not None and hold.local_settled and hold.ime_settled:
            self._release_disconnected_voice_generation(binding)

    def _release_disconnected_voice_generation(self, binding: _VoiceBinding) -> None:
        if not binding.disconnected:
            return
        if self.book.release_generation(
            binding.phone_id, self.computer_id, binding.epoch, binding.connection_id,
        ):
            if self._link_for(binding.phone_id) is None:
                self.book.disconnect(binding.phone_id, self.computer_id, binding.connection_id)
            self._publish_current()

    def _maybe_complete_legacy_revoke(self, phone_id: str, epoch: int, connection_id: str) -> None:
        """v1 has no wire ACK. Finish revoke only after this job and its external output end."""

        binding = self._voice_bindings.get(phone_id)
        if (
            binding is None or binding.epoch != epoch or binding.connection_id != connection_id
            or not self._job_finished(binding.job)
        ):
            return
        hold = self.book.voice_holds.get(binding.recording_id)
        if hold is None:
            if not self._closed_before_capture(binding.job):
                return
        elif (
            hold.phone_id != phone_id or hold.epoch != epoch
            or hold.connection_id != connection_id or not (hold.local_settled and hold.ime_settled)
        ):
            return
        link = (phone_id, self.computer_id, epoch)
        for request in list(self.book.requests.values()):
            if request.state is not RequestState.REVOKING or link not in request.old_links:
                continue
            if request.replaced_phone not in (None, phone_id):
                continue
            owned = (phone_id, self.computer_id, epoch)
            if request.revoked_facts.get(owned) != ("v1", connection_id):
                continue
            view = self.book.ack_revoke(
                request.request_id, phone_id, self.computer_id, epoch,
                invalidated=True, now=self.clock(),
            )
            self._project(view, self._captured.get(request.request_id, ()))

    def _still_admitted(self, job) -> bool:
        if job is None:
            return False
        allowed = getattr(job, "allowed", None)
        if not callable(allowed):
            return not self._job_finished(job)
        try:
            return bool(allowed())
        except Exception:
            return False

    def _quiesce_phone_job(self, phone_id: str) -> None:
        binding = self._voice_bindings.get(phone_id)
        if binding is None:
            return
        self._issue_cancel(binding.job)
        if self._still_admitted(binding.job):
            raise RuntimeError("admitted_job")

    def _external_ime_binding(
        self, phone_id: str, recording_id: str, epoch: int, connection_id: str
    ) -> Optional[_VoiceBinding]:
        binding = self._voice_bindings.get(phone_id)
        hold = self.book.voice_holds.get(recording_id)
        phone = self.book.phones.get(phone_id)
        computer = self.book.computers[self.computer_id]
        if (
            binding is None or hold is None or phone is None or hold.ime_settled
            or (binding.recording_id, binding.epoch, binding.connection_id) != (recording_id, epoch, connection_id)
            or (hold.phone_id, hold.computer_id, hold.epoch, hold.connection_id)
            != (phone_id, self.computer_id, epoch, connection_id)
            or (phone.active_peer, phone.control_epoch, phone.connection_id) != (self.computer_id, epoch, connection_id)
            or (computer.active_peer, computer.control_epoch, computer.connection_id) != (phone_id, epoch, connection_id)
        ):
            return None
        return binding

    def arm_external_ime(
        self, phone_id: str, recording_id: str, epoch: int, connection_id: str, *, original_editor: str
    ) -> bool:
        """Bind the original editor observed by a trusted in-process host adapter.

        The adapter must identify the actual editor for this recording, rather
        than the window alone. Wire messages and local job events cannot arm
        this interface. An editor registered during capture cannot be replaced.
        """

        with self._lock:
            binding = self._external_ime_binding(phone_id, recording_id, epoch, connection_id)
            if (
                binding is None or binding.original_editor is not None
                or type(original_editor) is not str or not original_editor
                or binding.disconnected
                or not self._still_admitted(binding.job)
                or getattr(getattr(binding.job, "release", None), "is_set", lambda: False)()
                or self.book.voice_holds[recording_id].local_settled
            ):
                return False
            binding.original_editor = original_editor
            return True

    def confirm_external_ime(
        self, phone_id: str, recording_id: str, epoch: int, connection_id: str, *, observed_editor: str
    ) -> bool:
        """Consume one trusted observation of external completion for the original editor."""

        with self._lock:
            binding = self._external_ime_binding(phone_id, recording_id, epoch, connection_id)
            if (
                binding is None or binding.original_editor is None
                or type(observed_editor) is not str or observed_editor != binding.original_editor
            ):
                return False
            views = self.book.confirm_ime(
                phone_id, self.clock(),
                recording_id=recording_id, epoch=epoch, connection_id=connection_id,
            )
            for view in views:
                self._project(view, self._captured.get(view.get("requestId"), ()))
            self._maybe_complete_legacy_revoke(phone_id, epoch, connection_id)
            self._retire_disconnected_voice(binding)
            return True

    def note_shown(
        self, shown: bool, request_id: Optional[str] = None, display_generation: Optional[int] = None
    ) -> None:
        with self._lock:
            if display_generation is None:
                display_generation = self.surface.display_generation
            if request_id is None:
                request_id = self.surface.request_id
            if not shown:
                self._drop_shown_confirm(request_id, display_generation)
                return
            if (self._picker.blocks_confirmation or request_id != self.surface.request_id
                    or display_generation != self.surface.display_generation):
                return
            self._receipts[request_id] = display_generation
            self._shown = True
            self._try_arm()

    def note_physical_level(self, held: set[str]) -> None:
        with self._lock:
            self._held = {button for button in held if button in {"ok", "back"}}

    def release_owner(self, phone_id: str) -> bool:
        """Drop one old generation. New input can still be upgrade_required."""

        with self._lock:
            phone_id = canonical_address(phone_id)
            link = self._owner_link(phone_id)
            if link is not None:
                self._cancel_voice(link)
            phone = self.book.phones.get(phone_id)
            computer = self.book.computers.get(self.computer_id)
            if (
                phone is None or computer is None or computer.active_peer != phone_id
                or self.book._open_holds(phone_id)
            ):
                return False
            return self.book.release_generation(
                phone_id, self.computer_id, phone.control_epoch, phone.connection_id
            )

    def _physical_owner(self):
        facts = self._physical
        return (facts.device_id, facts.generation) if facts and facts.can_consume and facts.device_id else None

    def observe_physical(self, device_id: str, generation: int, can_consume: bool) -> None:
        with self._lock:
            previous = self._physical_owner()
            self._physical = PhysicalFacts(str(device_id), int(generation), bool(can_consume))
            current = self._physical_owner()
            if previous is not None and previous != current:
                self._drop_shown_confirm(self.surface.request_id, self.surface.display_generation)
            self._picker.reconcile(current, self.clock())
            self._try_arm()

    def open_physical_picker(self, device_id, generation, held):
        with self._lock:
            owner = self._physical_owner()
            if (owner != (device_id, generation) or self.surface.phase in {
                "awaiting_confirm", "waiting_phone", "revoking", "committing", "barrier", "stopping_control",
            } or (self._confirm is not None and self._held & {"ok", "back"})):
                return False
            return self._picker.open(owner, held, self.clock())

    def physical_confirmation_view(self):
        with self._lock:
            now = self.clock()
            owner = self._physical_owner()
            self._picker.reconcile(owner, now)
            if owner is None or self._picker.blocks_confirmation or self.surface.phase != "awaiting_confirm":
                return None
            request = self.book.requests.get(self.surface.request_id)
            if request is None or request.deadline <= now:
                return None
            interval = self.interval_resolver() if self.interval_resolver is not None else self.interval_seconds
            unavailable = self.confirm_mode == "double" and interval <= 0
            return self.snapshot(), self.confirm_mode, unavailable, math.ceil(request.deadline - now)

    def physical_picker_view(self):
        with self._lock:
            self._picker.reconcile(self._physical_owner(), self.clock())
            return self._picker.view()

    def set_physical_picker_rows(self, token, phone_ids):
        with self._lock:
            self._picker.reconcile(self._physical_owner(), self.clock())
            eligible = tuple(phone_id for phone_id in phone_ids if self.can_request_phone(phone_id))
            return self._picker.set_phones(token, eligible)

    def note_physical_picker_shown(self, token, revision, shown):
        with self._lock:
            now = self.clock()
            self._picker.reconcile(self._physical_owner(), now)
            self._picker.presented(token, revision, shown, now)

    def take_physical_picker_phone(self, token, desktop_available):
        with self._lock:
            now = self.clock()
            self._picker.reconcile(self._physical_owner(), now)
            phone = self._picker.take(token, desktop_available, now)
            if phone and self.surface.phase != "awaiting_confirm" and self.can_request_phone(phone):
                return phone
            return None

    def offer_consumed_hid(
        self, *, device_id: str, generation: int, button: str, pressed: bool, consumed: bool,
        desktop_available: Optional[bool] = None,
    ) -> bool:
        with self._lock:
            if not consumed or not device_id:
                return False
            owner = self._physical_owner()
            if owner is not None and owner != (device_id, int(generation)):
                return False
            if owner is None:
                self.observe_physical(device_id, generation, True)
            if self._picker.edge((device_id, generation), button, pressed, desktop_available is True, self.clock()):
                return True
            if desktop_available is False:
                self._drop_shown_confirm(self.surface.request_id, self.surface.display_generation)
            if self._confirm is None:
                return False
            if not self._confirm.armed and not self._confirm.closed:
                return False
            if device_id != self._confirm.device_id or int(generation) != self._confirm.generation:
                return False
            result = self._confirm.handle(ConfirmEvent(
                source=TRUSTED_SOURCE,
                device_id=device_id,
                generation=int(generation),
                button=button,
                phase="down" if pressed else "up",
                at=self.clock(),
            ))
            if result.decision:
                request = self._confirm.request_id
                self.local_decision(request, result.decision)
            return result.consumed

    def _shell(self, phone_id: str, grant: Optional[int]) -> Link:
        return Link(
            phone_id=phone_id,
            computer_id=self.computer_id,
            socket_id=secrets.token_hex(8),
            grant=grant,
        )

    def _raw(self, link: Link, body: dict) -> None:
        self._emit(link, encode(body))

    def _send(self, link: Optional[Link], kind: str, **fields) -> None:
        if link is None or link.closed or link.session is None:
            return
        link.outbound_seq += 1
        body = {"v": 2, "type": kind, "session": link.session, "seq": link.outbound_seq, **fields}
        if fields.get("code") is None and "code" in body and body["code"] is None:
            body.pop("code")
        self._emit(link, encode(body))

    def _disconnect_if_full(self, link: Link) -> bool:
        if len(link.outbound) < QUEUE_LIMIT:
            return False
        # A stalled writer must give up the control slot as well as the
        # socket. Setting closed directly bypasses disconnect bookkeeping.
        self.close_link(link)
        return True

    def _emit(self, link: Link, frame: bytes) -> None:
        if link.closed or self._disconnect_if_full(link):
            return
        link.outbound.append(frame)
        link.wake.set()

    def flush_all(self) -> None:
        """One sender per link. A busy writer keeps later frames behind the ones already taken."""

        with self._lock:
            links = list(self.links.values())
        for link in links:
            if link.writer_active:
                link.wake.set()
            else:
                self.flush_link(link)

    def flush_link(self, link: Link) -> None:
        if link.deliver is None:
            return
        link.wake.set()
        if not link.write_lock.acquire(blocking=False):
            return
        try:
            while link.wake.is_set():
                link.wake.clear()
                with self._lock:
                    frames = list(link.outbound)
                    link.outbound.clear()
                for frame in frames:
                    link.deliver(frame)
        finally:
            link.write_lock.release()
            if link.wake.is_set():
                self.flush_link(link)

    def _send_phone(self, phone_id: Optional[str], kind: str, **fields) -> None:
        if phone_id:
            self._send(self._link_for(phone_id), kind, **fields)

    def _link_for(self, phone_id: str) -> Optional[Link]:
        open_links = [
            link for link in self.links.values()
            if link.phone_id == phone_id and not link.closed and link.session
        ]
        owners = [link for link in open_links if link.control_epoch]
        if owners:
            return owners[-1]
        return open_links[-1] if open_links else None

    def _on_request(self, link: Link, message: dict) -> None:
        ident = request_id(message)
        if self._manual_stop is not None:
            self._request_failure(link, ident, "transaction_busy")
            return
        if message.get("receiverState") not in {"idle", "busy", "self"}:
            raise ProtocolError("state")
        observed_epoch = control_epoch(message)
        if type(message.get("admissionVersion")) is not int:
            raise ProtocolError("admission")
        state, epoch = self._visible_state(link)
        computer = self.book.computers[self.computer_id]
        if (
            message["receiverState"] != state
            or observed_epoch != epoch
            or message["admissionVersion"] != computer.admission_version
        ):
            self._request_failure(link, ident, "state_changed")
            return
        if ident in link.used_control_requests and ident not in self.book.requests:
            self._request_failure(link, ident, "request_expired")
            self._send_snapshot(link)
            return
        if ident not in link.used_control_requests and len(link.used_control_requests) >= CONTROL_REQUEST_LIMIT:
            self._request_failure(link, ident, "control_request_limit")
            return
        captured = self._capture(link)
        view = self.book.request_from_phone(link.phone_id, self.computer_id, self.clock(), ident)
        if view.get("idempotent"):
            phone = self.book.phones.get(link.phone_id)
            if phone is not None and phone.active_peer == self.computer_id:
                link.control_epoch = phone.control_epoch
                link.control_connection_id = phone.connection_id
                self._send(
                    link, "control_result",
                    requestId=ident, result="committed",
                    controlEpoch=phone.control_epoch, active=True,
                )
            self._publish_current()
            return
        if view.get("result") == "failed":
            self._request_failure(link, ident, view.get("code") or "peer_unreachable")
            return
        if view.get("requestId"):
            link.used_control_requests.add(view["requestId"])
            self._captured[view["requestId"]] = captured
            self._socket_for[view["requestId"]] = link.socket_id
        self._project(view, captured)

    def _request_failure(self, link: Link, ident: str, code: str) -> None:
        self._send(
            link, "control_result", requestId=ident, result="failed",
            controlEpoch=0, active=False, code=code,
        )

    def _visible_state(self, link: Link) -> tuple[str, int]:
        computer = self.book.computers[self.computer_id]
        if computer.active_peer == link.phone_id and link.control_epoch:
            return "self", link.control_epoch
        if computer.active_peer:
            return "busy", 0
        return "idle", 0

    def _on_decision(self, link: Link, message: dict) -> None:
        ident = request_id(message)
        decision = message.get("decision")
        if decision not in {"accept", "reject", "cancel"}:
            raise ProtocolError("decision")
        request = self.book.requests.get(ident)
        if request is None or self._socket_for.get(ident) not in (None, link.socket_id):
            self._send(link, "error", code="state_changed")
            return
        if not self._decision_allowed(link, request, decision):
            self._send(link, "error", code="state_changed")
            return
        captured = self._captured.get(ident) or self._capture(request.phone_id)
        view = self.book.decide(ident, decision, self.clock())
        self._project(view, captured)

    def _on_revoke_ack(self, link: Link, message: dict) -> None:
        ident = request_id(message)
        epoch = control_epoch(message)
        connection = message.get("connectionId")
        stop = self._manual_stop
        if stop is not None and stop.link is link and stop.request_id == ident:
            if (epoch, connection) != (stop.epoch, stop.connection_id):
                self._send(link, "error", code="state_changed")
                return
            if message.get("invalidated") is True:
                stop.acknowledged = True
            else:
                self.close_link(link)
            self._pump_manual_stop()
            return
        expected = self._revoke_expected.get((ident, link.socket_id))
        if expected is None:
            self._send(link, "error", code="state_changed")
            return
        proved = (
            message.get("invalidated") is True
            and expected is not None
            and expected == (epoch, connection)
            and (epoch, connection) in link.revoked
        )
        view = self.book.ack_revoke(
            ident, link.phone_id, self.computer_id, epoch,
            invalidated=proved, now=self.clock(),
        )
        self._project(view, self._captured.get(ident, ()))

    def _on_ready(self, link: Link, message: dict) -> None:
        ident = request_id(message)
        epoch = control_epoch(message)
        request = self.book.requests.get(ident)
        bound = self._socket_for.get(ident)
        if (
            request is None or request.phone_id != link.phone_id
            or bound != link.socket_id
            or request.new_epoch != epoch or request.state is not RequestState.COMMITTING
        ):
            self._send(link, "error", code="state_changed")
            return
        view = self.book.mark_ready(ident, "phone", self.clock())
        self._project(view, self._captured.get(ident, ()), from_ready=True)

    def _on_profile(self, link: Link, message: dict) -> None:
        read = getattr(self.devices, "profile", None)
        update = getattr(self.devices, "update_profile", None)
        if not callable(read) or not callable(update):
            self._send(link, "error", code="capability_insufficient")
            return
        editing = message["type"] == "config_update"
        revision, bindings = message.get("revision"), message.get("bindings")
        if editing and (type(revision) is not int or revision < 0 or type(bindings) is not dict):
            self._send(link, "error", code="invalid_profile")
            return

        def operation() -> tuple[dict, dict]:
            if not editing:
                return read(link.phone_id), {}
            try:
                profile = update(link.phone_id, revision, bindings)
            except ValueError as exc:
                if str(exc) != "profile_conflict":
                    raise
                return read(link.phone_id), {"updated": False, "code": "profile_conflict"}
            return profile, {"updated": True}

        execute = getattr(self.devices, "execute_input", None)
        try:
            if callable(execute):
                profile, fields = execute(link.phone_id, link.grant, operation)
            else:
                profile, fields = operation()
        except PermissionError:
            self._send(link, "error", code="unauthorized")
        except ValueError:
            self._send(link, "error", code="invalid_profile")
        except OSError:
            self._send(link, "error", code="profile_save_failed")
        else:
            self._send(link, "profile", profile=profile, **fields)

    def _on_input(self, link: Link, message: dict) -> None:
        code = self.submit(link, message)
        if code:
            fields = {"code": code}
            if str(message.get("type", "")).startswith("voice"):
                self._send(link, "voice_error", request=message.get("request"), **fields)
            else:
                self._send(link, "error", **fields)
            return
        if (
            message["type"] == "voice_start" and link.voice_mode != "streaming_v2"
            and getattr(link.voice_job, "events", None) is None
        ):
            # Only synchronous backends are ready when begin() returns.
            self._send(link, "voice_ready", request=message["request"])
            link.voice_ready_sent = True

    def _decision_allowed(self, link: Optional[Link], request, decision: str) -> bool:
        if decision == "cancel":
            if link is None:
                return request.initiator == "computer"
            return request.initiator == "phone" and link.phone_id == request.phone_id
        if decision not in {"accept", "reject"} or request.state is not RequestState.AWAITING:
            return False
        if request.initiator == "phone":
            return link is None
        return link is not None and link.phone_id == request.phone_id

    def _capture(self, source) -> list:
        phone_id = source.phone_id if isinstance(source, Link) else source
        rows = []
        phone = self.book.phones.get(phone_id)
        computer = self.book.computers.get(self.computer_id)
        if computer is not None and computer.active_peer not in (None, phone_id):
            owner = self._owner_link(computer.active_peer)
            rows.append((
                computer.active_peer, self.computer_id, computer.control_epoch,
                computer.connection_id, owner.socket_id if owner is not None else "",
            ))
        if phone is not None and phone.active_peer not in (None, self.computer_id):
            other = self.book.computers.get(phone.active_peer)
            if other is not None:
                owner = self._owner_link(phone_id)
                rows.append((
                    phone_id, other.device_id, phone.control_epoch, phone.connection_id,
                    owner.socket_id if owner is not None else "",
                ))
        return rows

    def _owner_link(self, phone_id: str) -> Optional[Link]:
        for link in self.links.values():
            if not link.closed and link.phone_id == phone_id and link.control_epoch:
                return link
        return None

    def _send_bound(self, request_id: Optional[str], phone_id: Optional[str], kind: str, **fields) -> None:
        socket_id = self._socket_for.get(request_id or "")
        link = self.links.get(socket_id) if socket_id else None
        if link is None or link.closed or link.phone_id != phone_id:
            return
        self._send(link, kind, **fields)

    def _project(self, view: dict, captured, *, announce: bool = True, from_ready: bool = False) -> None:
        if not view or view.get("result") == "unknown":
            return
        if view.get("idempotent"):
            self._publish_current()
            return
        request_id = view.get("requestId")
        request = self.book.requests.get(request_id) if request_id else None
        if request is not None and request.state is RequestState.REVOKING:
            self._emit_revoke(request, captured)
            self._publish(phase="revoking", request=request, success=False)
            return
        if request is not None and request.state is RequestState.COMMITTING and not from_ready:
            self._send_bound(request.request_id, request.phone_id, "control_pending", requestId=request.request_id, result="proceeding")
            self._send_bound(
                request.request_id, request.phone_id, "control_commit",
                requestId=request.request_id, controlEpoch=request.new_epoch,
                phoneId=request.phone_id, computerId=request.computer_id,
            )
            try:
                self._local_cleanup(request)
            except Exception:
                self._publish(phase="committing", request=request, success=False, code="handoff_failed")
                return
            ready = self.book.mark_ready(request.request_id, "computer", self.clock())
            self._send_bound(
                request.request_id, request.phone_id, "control_ready",
                requestId=request.request_id, controlEpoch=request.new_epoch,
            )
            self._project(ready, captured, from_ready=True)
            return
        if from_ready and request is not None and request.state is RequestState.COMMITTING:
            self._publish(phase="committing", request=request, success=False)
            return
        if request is not None and request.state is RequestState.BARRIER:
            self._publish(
                phase="barrier", request=request, success=False,
                code="voice_barrier_unconfirmed", kept=True,
            )
            return
        if view.get("result") == "awaiting_confirm":
            self._send_bound(request_id, view.get("phone"), "control_pending", requestId=request_id, result="awaiting_confirm")
            self._publish(phase="awaiting_confirm", request=request, success=False, kept=True)
            self._try_arm()
            return
        if announce:
            self._announce(view)

    def _emit_revoke(self, request, captured) -> None:
        for row in captured:
            phone_id, computer_id, epoch, connection_id = row[:4]
            socket_id = row[4] if len(row) > 4 else ""
            link = self.links.get(socket_id)
            if link is None or link.closed:
                continue
            link.revoked.add((epoch, connection_id))
            link.control_epoch = 0
            link.control_connection_id = ""
            self._revoke_expected[(request.request_id, link.socket_id)] = (epoch, connection_id)
            self._send(
                link, "control_revoke",
                requestId=request.request_id, controlEpoch=epoch,
                connectionId=connection_id, computerId=computer_id, phoneId=phone_id,
            )

    def _announce(self, view: dict) -> None:
        result = view.get("result")
        key = (view.get("requestId"), result)
        fresh = result == "committed" and key not in self._announced
        if view.get("requestId"):
            self._announced.add(key)
        if result == "committed":
            self._remember(view)
        kept = result in {"rejected", "cancelled", "expired"} and self.book.computers[self.computer_id].active_peer is not None
        code = view.get("code")
        phase = result if result in _TERMINAL else "idle"
        self._publish(phase=phase, request=self.book.requests.get(view.get("requestId")), success=fresh, kept=kept, code=code, fresh=fresh)
        epoch = self.book.computers[self.computer_id].control_epoch if result == "committed" else 0
        targets = {view.get("phone"), view.get("replacedPhone")}
        for phone_id in targets:
            if not phone_id:
                continue
            link = self.links.get(self._socket_for.get(view.get("requestId"), ""))
            if link is None or link.phone_id != phone_id:
                link = self._owner_link(phone_id)
            active = result == "committed" and phone_id == view.get("phone")
            self._send(
                link, "control_result",
                requestId=view.get("requestId"), result=result,
                controlEpoch=epoch if active else 0, active=active, code=code,
            )

    def _remember(self, view: dict) -> None:
        phone_id = view.get("phone")
        if not phone_id or phone_id not in self.book.phones:
            return
        phone = self.book.phones[phone_id]
        link = self.links.get(self._socket_for.get(view.get("requestId"), ""))
        if link is None or link.closed or link.phone_id != phone_id:
            return
        link.control_epoch = phone.control_epoch
        link.control_connection_id = phone.connection_id

    def _local_cleanup(self, request) -> None:
        for row in self._captured.get(request.request_id, ()):
            self._cancel_voice(self.links.get(row[4]) if len(row) > 4 else None)
            if row and row[0]:
                self._quiesce_phone_job(row[0])
            self.arbiter.cleanup(f"{row[0]}:control")
        if getattr(request, "replaced_phone", None):
            self._quiesce_phone_job(request.replaced_phone)

    def _inspect(self, link: Link, message: dict) -> Optional[str]:
        check_input(message)
        if link.closed or self.devices.lease(link.phone_id) != link.grant:
            return "unauthorized"
        epoch = message["controlEpoch"]
        if message["type"] == "drag" and not self.drag_available:
            return "capability_insufficient"
        if any(item[0] == epoch for item in link.revoked):
            return "stale_control"
        phone = self.book.phones.get(link.phone_id)
        computer = self.book.computers.get(self.computer_id)
        if phone is None or computer is None or not (
            epoch > 0
            and link.control_epoch == epoch
            and phone.control_epoch == epoch
            and computer.control_epoch == epoch
            and phone.active_peer == self.computer_id
            and computer.active_peer == link.phone_id
            and phone.connection_id
            and phone.connection_id == link.control_connection_id
            and computer.connection_id == link.control_connection_id
        ):
            return "stale_control"
        kind = message["type"]
        if kind == "voice_start":
            if message["request"] in link.used_voice_requests:
                return "voice_request_reused"
            if len(link.used_voice_requests) >= VOICE_REQUEST_LIMIT:
                return "voice_request_limit"
            if self.book._open_holds(link.phone_id):
                return "voice_barrier_unconfirmed"
        elif kind in {"voice_data", "voice_end", "voice_cancel"}:
            hold = self.book.voice_holds.get(link.recording_id)
            if (
                message["request"] != link.voice_request or link.voice_job is None
                or hold is None or hold.phone_id != link.phone_id
                or hold.epoch != epoch or hold.connection_id != link.control_connection_id
            ):
                return "voice_not_current"
        return None

    def _execute(self, link: Link, message: dict) -> Optional[str]:
        execute = getattr(self.devices, "execute_input", None)
        try:
            if callable(execute):
                return execute(link.phone_id, link.grant, lambda: self._execute_admitted(link, message))
            return self._execute_admitted(link, message)
        except PermissionError:
            return "unauthorized"

    def _execute_admitted(self, link: Link, message: dict) -> Optional[str]:
        source = f"{link.phone_id}:control"
        kind = message["type"]
        if kind == "action":
            return self._execute_action(link, source, message)
        elif kind == "move":
            self.arbiter.move(source, message["dx"], message["dy"])
        elif kind == "scroll":
            self.arbiter.scroll(source, message["dx"], message["dy"])
        elif kind == "drag":
            self.arbiter.drag(source, message["enabled"])
        elif kind == "voice_start":
            return self._start_voice_job(link, message)
        elif kind == "voice_data":
            return self._write_voice(link, message)
        elif kind in {"voice_end", "voice_cancel"}:
            return self._finish_voice(link, message, cancel=kind == "voice_cancel")
        return None

    def _execute_action(self, link: Link, source: str, message: dict) -> Optional[str]:
        original = message["id"]
        read = getattr(self.devices, "profile", None)
        mapped = read(link.phone_id)["bindings"].get(original, original) if callable(read) else original
        if "expected" in message and message["expected"] != mapped:
            return "action_mapping_changed"
        self.arbiter.action(source, mapped)
        return None

    def _publish(
        self, *, phase: str, request=None, success: bool = False, kept: bool = False,
        code: Optional[str] = None, fresh: Optional[bool] = None,
    ) -> None:
        if phase in _TERMINAL and self._confirm is not None:
            self._confirm.armed = False
            self._confirm.closed = True
            self._receipts.pop(self._confirm.request_id, None)
        computer = self.book.computers[self.computer_id]
        active = computer.active_peer
        surface = self.surface
        current_id = getattr(request, "request_id", None)
        if current_id and current_id != surface.request_id:
            self._display_generation += 1
            self._receipts.pop(surface.request_id, None)
            self._shown = False
            if self._confirm is not None and self._confirm.request_id != current_id:
                self._confirm.armed = False
        surface.phase = phase
        surface.request_id = current_id or surface.request_id
        surface.active_phone = active
        surface.active_epoch = computer.control_epoch
        surface.admission = computer.admission
        surface.code = code
        surface.success = bool(success)
        surface.kept_previous = bool(kept)
        surface.fresh = bool(success if fresh is None else fresh)
        surface.display_generation = self._display_generation
        surface.headline_zh, surface.headline_en = self._headline(phase, request, code, kept, active)
        self._send_snapshots()

    def _headline(self, phase, request, code, kept, active) -> tuple[str, str]:
        if phase == "committed" and active:
            name = self._name(active)
            return f"正在接收 {name} 的控制", f"Receiving control from {name}"
        if phase == "stopping_control":
            return "正在结束当前手机控制", "Ending current phone control"
        if phase == "waiting_phone" and request is not None:
            name = self._name(request.phone_id)
            return f"正在等待 {name} 响应", f"Waiting for {name} to respond"
        if phase == "awaiting_confirm" and request is not None:
            new_name = self._name(request.phone_id)
            if request.replaced_phone:
                old = self._name(request.replaced_phone)
                return (
                    f"{new_name} 申请控制本机。当前正在接收 {old}，是否结束原控制并切换？",
                    f"{new_name} asks to control this computer. Receiving {old}; end that control and switch?",
                )
            return f"{new_name} 申请控制本机。", f"{new_name} asks to control this computer."
        if kept and phase == "expired":
            return "申请已超时。原控制继续", "The request timed out. The previous control continues"
        if kept and phase == "rejected":
            return "已拒绝。原控制继续", "Rejected. The previous control continues"
        if kept and phase == "cancelled":
            return "申请已取消。原控制继续", "Cancelled. The previous control continues"
        if code == "voice_barrier_unconfirmed" and active:
            return "外部输入尚未结束。原控制继续", "External input has not finished. The previous control continues"
        if code == "voice_barrier_unconfirmed":
            return "正在同步。外部输入尚未结束", "Syncing. External input has not finished"
        if phase in {"failed", "revoking", "committing", "barrier"} or code in {"handoff_failed", "admission_paused"}:
            if active and kept:
                return "交接未完成。原控制继续", "The switch did not finish. The previous control continues"
            return "当前待机。正在同步", "Standing by. Syncing"
        if active:
            name = self._name(active)
            return f"正在接收 {name} 的控制", f"Receiving control from {name}"
        return "当前没有活动手机。", "No phone is controlling this computer."

    def _publish_current(self) -> None:
        computer = self.book.computers[self.computer_id]
        phase = "committed" if computer.active_peer else "idle"
        if self._manual_stop is not None:
            phase = "stopping_control"
        self._publish(phase=phase, success=False, fresh=False)

    def _send_snapshot(self, link: Link, *, capabilities: Optional[dict] = None) -> None:
        computer = self.book.computers[self.computer_id]
        if computer.active_peer == link.phone_id and link.control_epoch:
            state, active, epoch = "self", True, link.control_epoch
        elif computer.active_peer:
            state, active, epoch = "busy", False, 0
        else:
            state, active, epoch = "idle", False, 0
        updates = {}
        if capabilities is not None:
            link.sent_capabilities = capabilities
            updates["capabilities"] = capabilities
        self._send(
            link, "snapshot",
            admission=computer.admission, admissionVersion=computer.admission_version,
            receiverState=state, controlEpoch=epoch, active=active,
            connectionId=link.control_connection_id if active else "",
            **updates,
        )

    def _send_snapshots(self) -> None:
        targets = [link for link in self.links.values() if not link.closed and link.session]
        # Closing a saturated link republishes current ownership. Check all
        # recipients before queuing anything so the others get one snapshot.
        for link in targets:
            if self._disconnect_if_full(link):
                return
        for link in targets:
            self._send_snapshot(link)

    def _try_arm(self) -> None:
        if (self._picker.blocks_confirmation or self.surface.phase != "awaiting_confirm"
                or not self.surface.request_id):
            return
        facts = self._physical
        if facts is None or not facts.can_consume or not facts.device_id:
            self.surface.confirm_code = "confirm_unavailable"
            return
        interval = self.interval_resolver() if self.interval_resolver is not None else self.interval_seconds
        if self.confirm_mode == "double" and interval <= 0:
            self.surface.confirm_code = "double_window_zero"
            return
        if self._receipts.get(self.surface.request_id) != self.surface.display_generation:
            return
        if (
            self._confirm is not None
            and self._confirm.request_id == self.surface.request_id
            and self._confirm.armed
        ):
            return
        request = self.book.requests.get(self.surface.request_id)
        if request is None:
            return
        confirm = RemoteConfirm(
            request_id=request.request_id,
            device_id=facts.device_id,
            generation=facts.generation,
            deadline=request.deadline,
            mode=self.confirm_mode,
            interval_seconds=interval,
        )
        for button in self._held:
            confirm.note_already_down(button)
        confirm.arm(shown=True)
        confirm.display_generation = self.surface.display_generation
        self._confirm = confirm
        self.surface.confirm_code = None

    def _drop_shown_confirm(self, request_id: Optional[str], display_generation: Optional[int]) -> None:
        if request_id is None:
            self._receipts.clear()
        else:
            self._receipts.pop(request_id, None)
        self._shown = False
        confirm = self._confirm
        if confirm is None or request_id is None or confirm.request_id != request_id:
            return
        if getattr(confirm, "display_generation", None) != display_generation:
            return
        confirm.armed = False
        confirm.closed = True

    def _declared_capabilities(self) -> dict:
        """Same voice contract the v1 ready frame already publishes."""

        from motedeck.realtime_dictation import realtime_qa_enabled
        from .voice_ledger import STREAMING_CAPABILITY

        voice = self.voice
        voice_ok = voice is not None and getattr(voice, "available", True) is True
        return {
            "drag": self.drag_available,
            "multi_online": True,
            "control_handoff": True,
            "control_epoch": True,
            "config_profile": callable(getattr(self.devices, "update_profile", None))
            and callable(getattr(self.devices, "profile", None)),
            "voice": voice_ok,
            STREAMING_CAPABILITY: bool(realtime_qa_enabled() and voice is not None and voice_ok),
        }

    def _profile(self, phone_id: str) -> dict:
        profile = getattr(self.devices, "profile", None)
        if not callable(profile):
            return {"revision": 0, "bindings": {}}
        try:
            return profile(phone_id)
        except Exception:
            return {"revision": 0, "bindings": {}}

    def _name(self, device_id: Optional[str]) -> str:
        if not device_id:
            return ""
        return str(self.names.get(device_id, device_id))

    def _v2_owner(self) -> bool:
        computer = self.book.computers.get(self.computer_id)
        if computer is None or computer.active_peer is None:
            return False
        phone = self.book.phones.get(computer.active_peer)
        return phone is not None and phone.protocol == "v2"

    def _release_v1_for_shared_slot(self) -> None:
        computer = self.book.computers.get(self.computer_id)
        if computer is None or computer.active_peer is None:
            return
        phone = self.book.phones.get(computer.active_peer)
        if phone is None or phone.protocol != "v1":
            return
        if phone.voice or self.book._open_holds(phone.device_id) or self._live_job(phone.device_id):
            return
        self.book.release_generation(
            phone.device_id, self.computer_id, phone.control_epoch, phone.connection_id
        )

    def _replace_previous_socket(self, phone_id: str, *, keep: str) -> None:
        for old in list(self.links.values()):
            if old.closed or old.phone_id != phone_id or old.socket_id == keep:
                continue
            self._fail_socket(old.socket_id)
            self.close_link(old)

    def _fail_socket(self, socket_id: str) -> None:
        for request_id, bound in list(self._socket_for.items()):
            if bound != socket_id:
                continue
            request = self.book.requests.get(request_id)
            if request is None or request.state.value in _TERMINAL:
                continue
            view = self.book.decide(request_id, "cancel", self.clock())
            self._project(view, self._captured.get(request_id, ()))

    def _on_inbound_revoke(self, link: Link, message: dict) -> None:
        epoch = control_epoch(message)
        request = request_id(message)
        connection = message.get("connectionId")
        if type(connection) is not str or not 1 <= len(connection) <= 128:
            raise ProtocolError("connection")
        computer_id = message.get("computerId") or self.computer_id
        if computer_id != self.computer_id or link.control_epoch != epoch:
            self._send(link, "error", code="state_changed")
            return
        if link.control_connection_id != connection:
            self._send(
                link, "control_revoke_ack", requestId=request,
                controlEpoch=epoch, connectionId=connection, invalidated=False,
                computerId=self.computer_id, phoneId=link.phone_id,
            )
            return
        self._cancel_voice(link)
        job = self._job_for(link.phone_id)
        marker = getattr(job, "closed", None)
        if marker is not None and not marker.is_set():
            marker.wait(0.35)
        cleaned = self._job_finished(job)
        blocked = self._barrier_blocks(link.phone_id)
        released = False
        if cleaned and not blocked:
            released = self.book.release_generation(link.phone_id, self.computer_id, epoch, connection)
            if released:
                link.control_epoch = 0
                link.control_connection_id = ""
        self._send(
            link, "control_revoke_ack", requestId=request,
            controlEpoch=epoch, connectionId=connection, invalidated=bool(released),
            computerId=self.computer_id, phoneId=link.phone_id,
        )
        self._publish_current()

    def _drop_unstarted_voice(self) -> None:
        for link in list(self.links.values()):
            job = link.voice_job
            recording_id = link.recording_id
            if job is None or not recording_id:
                continue
            if not self._closed_before_capture(job):
                continue
            self._pump_link_voice(link)
            binding = self._voice_bindings.get(link.phone_id)
            if binding is not None and binding.recording_id == recording_id and binding.job is job:
                self._note_local_end(binding)
            link.recording_id = None
            link.voice_job = None
            link.voice_request = None

    def _issue_cancel(self, job) -> None:
        end = getattr(job, "end", None)
        if not callable(end):
            return
        try:
            end(cancel=True)
        except Exception:
            pass

    def _cancel_voice(self, link: Optional[Link]) -> None:
        if link is None or link.voice_job is None:
            return
        self._issue_cancel(link.voice_job)

    def _pump_voice_locked(self) -> None:
        """Report each job event for the request that started it.

        Both asynchronous modes must finish preparation before accepting PCM.
        A local done or error does not confirm the external IME.
        """

        for link in list(self.links.values()):
            self._pump_link_voice(link)

    def _pump_link_voice(self, link: Link) -> None:
        if link.closed or not link.voice_request or link.voice_job is None:
            return
        events = getattr(link.voice_job, "events", None)
        if events is None:
            return
        bound = link.voice_request
        job = link.voice_job
        for _ in range(8):
            if link.voice_request != bound or link.voice_job is not job:
                break
            try:
                kind, code = events.get_nowait()
            except queue.Empty:
                break
            if kind == "voice_ready":
                if link.voice_ready_sent:
                    continue
                link.voice_ready_sent = True
                cancelled = getattr(getattr(job, "cancelled", None), "is_set", lambda: False)()
                if not cancelled:
                    self._send(link, "voice_ready", **self._voice_fields(link, bound))
                continue
            if kind not in {"voice_done", "voice_error"} or link.voice_terminal_sent:
                continue
            if link.voice_ledger_error:
                kind, code = "voice_error", link.voice_ledger_error
            elif code is not None and code not in _VOICE_ERROR_CODES:
                code = "voice_unavailable_or_busy"
            fields = self._voice_fields(link, bound)
            if code is not None:
                fields["code"] = code
            self._send(link, kind, **fields)
            link.voice_terminal_sent = True
            if link.voice_request == bound:
                link.voice_request = None
            break

    def _voice_fields(self, link: Link, request: str) -> dict:
        fields = {"request": request}
        if link.voice_mode == "streaming_v2":
            fields["mode"] = "streaming_v2"
        return fields

    def _start_voice_job(self, link: Link, message: dict) -> Optional[str]:
        begin = getattr(self.voice, "begin", None)
        if not callable(begin):
            return "voice_unavailable"
        mode = message.get("mode")
        if mode not in (None, "streaming_v2"):
            return "voice_mode_unsupported"
        if mode == "streaming_v2" and not self._declared_capabilities()["voice_streaming_v2"]:
            return "voice_mode_unavailable"
        streaming = mode == "streaming_v2"
        self._pump_link_voice(link)

        def admitted() -> bool:
            return (not link.closed) and self.devices.lease(link.phone_id) == link.grant

        try:
            job = begin(
                f"{link.phone_id}:control", message.get("profile") or "current",
                admitted, streaming=streaming,
            )
        except Exception:
            return "voice_unavailable_or_busy"
        try:
            link.recording_id = self.book.begin_recording(link.phone_id)
        except Exception:
            end = getattr(job, "end", None)
            if callable(end):
                end(cancel=True)
            return "voice_barrier_unconfirmed"
        link.voice_job = job
        link.voice_request = message["request"]
        link.used_voice_requests.add(message["request"])
        link.voice_mode = "streaming_v2" if streaming else None
        link.voice_ledger = VoiceLedger() if streaming else None
        link.voice_ledger_error = None
        link.voice_ready_sent = False
        link.voice_terminal_sent = False
        hold = self.book.voice_holds.get(link.recording_id)
        if hold is not None:
            self._bind_voice(link.phone_id, link.recording_id, hold.epoch, hold.connection_id, job)
        return None

    def _write_voice(self, link: Link, message: dict) -> Optional[str]:
        job = link.voice_job
        write = getattr(job, "write", None)
        if not callable(write):
            return "voice_unavailable"
        import base64
        try:
            pcm = base64.b64decode(message.get("pcm") or "", validate=True)
        except Exception:
            return "voice_frame"
        if not 2 <= len(pcm) <= 1920 or len(pcm) % 2:
            return "voice_frame"
        ledger = link.voice_ledger
        if ledger is not None:
            try:
                ledger.accept(message, pcm)
            except InvalidMessage as exc:
                link.voice_ledger_error = str(exc)
                self._cancel_voice(link)
                return None
        try:
            write(pcm)
        except Exception:
            return "voice_not_current"
        return None

    def _finish_voice(self, link: Link, message: dict, *, cancel: bool) -> Optional[str]:
        job = link.voice_job
        if cancel:
            self._cancel_voice(link)
        elif job is not None:
            ledger = link.voice_ledger
            if ledger is not None:
                try:
                    ledger.finish(message)
                except InvalidMessage as exc:
                    link.voice_ledger_error = str(exc)
                    self._cancel_voice(link)
                    return None
                confirm = getattr(job, "confirm_phone_end", None)
                if callable(confirm):
                    confirm()
            end = getattr(job, "end", None)
            if callable(end):
                end(cancel=False)
        if not link.recording_id:
            return None
        if getattr(job, "closed", None) is None:
            views = self.book.settle_voice(link.phone_id, self.clock(), link.recording_id)
            for view in views:
                self._project(view, self._captured.get(view.get("requestId"), ()))
        return None
