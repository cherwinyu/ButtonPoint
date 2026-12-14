"""Control-handoff state machine for one simulated pair of ends.

A phone and a computer each have at most one active partner. Online standby
links stay up across a handoff. Time is injected by the caller.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional
import uuid


CONFIRM_TIMEOUT_S = 20.0
HANDOFF_TIMEOUT_S = 3.0
MAX_ONLINE_PEERS = 8
TERMINAL_MEMORY = 64

_TERMINAL = frozenset({"committed", "rejected", "cancelled", "expired", "failed", "superseded"})


class RequestState(Enum):
    AWAITING = "awaiting_confirm"
    BARRIER = "awaiting_barrier"
    REVOKING = "revoking"
    COMMITTING = "committing"
    COMMITTED = "committed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    FAILED = "failed"
    SUPERSEDED = "superseded"


@dataclass
class Endpoint:
    device_id: str
    online: dict[str, bool] = field(default_factory=dict)
    active_peer: Optional[str] = None
    control_epoch: int = 0
    last_epoch: int = 0
    admission: str = "accepting"
    admission_version: int = 1
    voice: bool = False
    recording_cancelled: bool = False
    protocol: str = "v2"
    connection_id: str = ""
    transaction: Optional[str] = None


@dataclass
class Request:
    request_id: str
    initiator: str
    phone_id: str
    computer_id: str
    state: RequestState
    deadline: float
    replaced_phone: Optional[str]
    replaced_computer: Optional[str]
    observed_admission_version: int
    commit_deadline: Optional[float] = None
    old_links: list[tuple[str, str, int]] = field(default_factory=list)
    # Protocol and connection captured when this link was revoked. Later handshakes
    # must not rewrite the ownership that the revoke already dropped.
    revoked_facts: dict[tuple[str, str, int], tuple[str, str]] = field(default_factory=dict)
    acked: set[tuple[str, str, int]] = field(default_factory=set)
    new_epoch: int = 0
    phone_ready: bool = False
    computer_ready: bool = False
    code: Optional[str] = None
    ime_pending: set[str] = field(default_factory=set)


@dataclass
class VoiceHold:
    """Unconfirmed external dictation. It outlives the switch request that noticed it."""

    recording_id: str
    phone_id: str
    computer_id: str
    epoch: int
    connection_id: str
    local_settled: bool = False
    ime_settled: bool = False


class HandoffBook:
    """In-memory phones, computers, and one transaction per involved device."""

    def __init__(self, ids: Optional[Callable[[], str]] = None) -> None:
        self.phones: dict[str, Endpoint] = {}
        self.computers: dict[str, Endpoint] = {}
        self.requests: dict[str, Request] = {}
        self.voice_holds: dict[str, VoiceHold] = {}
        self._active: list[str] = []
        self._terminal: list[str] = []
        self._ids = ids or (lambda: str(uuid.uuid4()))

    def add_phone(self, device_id: str) -> Optional[str]:
        return self._add(self.phones, device_id)

    def add_computer(self, device_id: str) -> Optional[str]:
        return self._add(self.computers, device_id)

    def connect(self, phone_id: str, computer_id: str) -> Optional[str]:
        phone = self.phones[phone_id]
        computer = self.computers[computer_id]
        if computer_id in phone.online:
            return None
        if len(phone.online) >= MAX_ONLINE_PEERS or len(computer.online) >= MAX_ONLINE_PEERS:
            return "capacity_exceeded"
        phone.online[computer_id] = True
        computer.online[phone_id] = True
        return None

    def set_admission(self, computer_id: str, admission: str) -> list:
        computer = self.computers[computer_id]
        computer.admission = admission
        computer.admission_version += 1
        finished = []
        if admission == "accepting":
            return finished
        for request in list(self.requests.values()):
            if request.computer_id != computer_id or request.state.value in _TERMINAL:
                continue
            finished.append(self._finish(request, RequestState.FAILED, "admission_paused"))
        return finished

    def establish(
        self,
        phone_id: str,
        computer_id: str,
        *,
        protocol: str = "v2",
        connection_id: str = "c0",
    ) -> int:
        """Test setup for a relationship that already exists. Not a user request."""
        phone = self.phones[phone_id]
        computer = self.computers[computer_id]
        if phone_id not in computer.online or computer_id not in phone.online:
            raise ValueError("offline")
        if phone.active_peer is not None or computer.active_peer is not None:
            raise ValueError("busy")
        epoch = computer.last_epoch + 1
        computer.last_epoch = epoch
        computer.control_epoch = epoch
        computer.active_peer = phone_id
        computer.connection_id = connection_id
        phone.control_epoch = epoch
        phone.active_peer = computer_id
        phone.connection_id = connection_id
        phone.protocol = protocol
        return epoch

    def handshake(self, phone_id: str, computer_id: str, protocol: str) -> dict:
        """Online and ready is not control. A second entry does not add an owner."""
        error = self.connect(phone_id, computer_id)
        phone = self.phones[phone_id]
        computer = self.computers[computer_id]
        if phone.active_peer is None:
            phone.protocol = protocol
        active = computer.active_peer == phone_id and phone.active_peer == computer_id
        code = None
        if error:
            code = error
        elif not active and computer.active_peer is not None and protocol == "v1":
            code = "upgrade_required"
        return {
            "ready": error is None,
            "active": active,
            "controlEpoch": phone.control_epoch if active else 0,
            "code": code,
        }

    def claim_legacy(self, phone_id: str, computer_id: str) -> dict:
        """v1 may own the single slot only while nobody else already does."""
        computer = self.computers[computer_id]
        if computer.admission != "accepting":
            return {"active": False, "code": "admission_paused", "controlEpoch": 0}
        if computer.active_peer is not None:
            owner = self.phones[computer.active_peer]
            code = "upgrade_required" if owner.protocol == "v2" else "busy"
            return {"active": False, "code": code, "controlEpoch": 0}
        if self.connect(phone_id, computer_id) == "capacity_exceeded":
            return {"active": False, "code": "capacity_exceeded", "controlEpoch": 0}
        epoch = self.establish(phone_id, computer_id, protocol="v1", connection_id="v1")
        return {"active": True, "code": None, "controlEpoch": epoch, "protocol": "v1"}

    def request_from_phone(
        self, phone_id: str, computer_id: str, now: float, request_id: Optional[str] = None
    ) -> dict:
        return self._request("phone", phone_id, computer_id, now, request_id)

    def request_from_computer(
        self, computer_id: str, phone_id: str, now: float, request_id: Optional[str] = None,
        *, wait_for_phone: bool = False,
    ) -> dict:
        return self._request("computer", phone_id, computer_id, now, request_id, wait_for_phone=wait_for_phone)

    def disconnect(self, phone_id: str, computer_id: str, connection_id: str) -> bool:
        """Drop this standby link. Release control only when the id is the active one."""

        phone = self.phones.get(phone_id)
        computer = self.computers.get(computer_id)
        if phone is None or computer is None:
            return False
        phone.online.pop(computer_id, None)
        computer.online.pop(phone_id, None)
        if phone.connection_id != connection_id or computer.connection_id != connection_id:
            return False
        if phone.active_peer != computer_id or computer.active_peer != phone_id:
            return False
        return self.release_generation(phone_id, computer_id, phone.control_epoch, connection_id)

    def begin_recording(self, phone_id: str) -> str:
        """Start a recording on the phone's current control link."""

        phone = self.phones[phone_id]
        if phone.active_peer is None:
            raise ValueError("no_control")
        if self._open_holds(phone_id):
            raise ValueError("voice_unsettled")
        phone.voice = True
        phone.recording_cancelled = False
        return self._capture_hold(phone_id)

    def decide(self, request_id: str, decision: str, now: float) -> dict:
        request = self.requests.get(request_id)
        if request is None:
            return {"result": "unknown", "requestId": request_id}
        if request.state.value in _TERMINAL:
            return self._view(request)
        due = self._expire_if_due(request, now)
        if due is not None:
            return due
        if decision == "cancel":
            if request.state in (RequestState.AWAITING, RequestState.BARRIER):
                return self._finish(request, RequestState.CANCELLED)
            if request.state is RequestState.COMMITTED:
                return self._view(request)
            return self._finish(request, RequestState.FAILED, "handoff_failed")
        if decision == "reject":
            if request.state is not RequestState.AWAITING:
                return self._view(request)
            return self._finish(request, RequestState.REJECTED)
        if decision != "accept":
            return self._finish(request, RequestState.FAILED, "state_changed")
        if request.state is not RequestState.AWAITING:
            return self._view(request)
        return self._start_formal(request, now)

    def settle_voice(self, phone_id: str, now: float, recording_id: Optional[str] = None) -> list[dict]:
        """Local capture ended. This does not prove the external IME has finished."""

        phone = self.phones[phone_id]
        if phone.voice or self._open_holds(phone_id):
            phone.recording_cancelled = True
        phone.voice = False
        for hold in self.voice_holds.values():
            if hold.phone_id != phone_id:
                continue
            if recording_id is not None and hold.recording_id != recording_id:
                continue
            if hold.local_settled and hold.ime_settled:
                continue
            hold.local_settled = True
        return self._advance_barriers(now)

    def confirm_ime(
        self,
        phone_id: str,
        now: float,
        *,
        recording_id: str,
        epoch: int,
        connection_id: str,
    ) -> list[dict]:
        """Clear one matching recording. A different epoch, connection, or id stays blocked."""

        hold = self.voice_holds.get(recording_id)
        if (
            hold is not None
            and hold.phone_id == phone_id
            and hold.epoch == epoch
            and hold.connection_id == connection_id
            and not hold.ime_settled
        ):
            hold.ime_settled = True
        return self._advance_barriers(now)

    def resume_recording(self, phone_id: str) -> bool:
        phone = self.phones[phone_id]
        if phone.recording_cancelled or phone.active_peer is None:
            return False
        phone.voice = True
        return True

    def release_generation(self, phone_id: str, computer_id: str, epoch: int, connection_id: str) -> bool:
        """Drop input only for this owner, epoch, and connection. A newer link stays."""
        phone = self.phones[phone_id]
        computer = self.computers[computer_id]
        if not (
            phone.active_peer == computer_id
            and computer.active_peer == phone_id
            and phone.control_epoch == epoch
            and computer.control_epoch == epoch
            and phone.connection_id == connection_id
            and computer.connection_id == connection_id
        ):
            return False
        self._drop_link(phone_id, computer_id, epoch)
        return True

    def ack_revoke(self, request_id: str, phone_id: str, computer_id: str, epoch: int, *, invalidated: bool, now: float) -> dict:
        request = self.requests.get(request_id)
        if request is None:
            return {"result": "unknown", "requestId": request_id}
        due = self._expire_if_due(request, now)
        if due is not None:
            return due
        if request.state is not RequestState.REVOKING:
            return self._view(request)
        link = (phone_id, computer_id, epoch)
        if link not in request.old_links:
            return self._view(request)
        if not invalidated:
            return self._finish(request, RequestState.FAILED, "handoff_failed")
        request.acked.add(link)
        if request.acked == set(request.old_links):
            return self._open_commit(request, now)
        return self._view(request)

    def mark_ready(self, request_id: str, side: str, now: float) -> dict:
        request = self.requests.get(request_id)
        if request is None:
            return {"result": "unknown", "requestId": request_id}
        due = self._expire_if_due(request, now)
        if due is not None:
            return due
        if request.state is not RequestState.COMMITTING:
            return self._view(request)
        if side == "phone":
            request.phone_ready = True
        elif side == "computer":
            request.computer_ready = True
        else:
            return self._finish(request, RequestState.FAILED, "state_changed")
        if request.phone_ready and request.computer_ready:
            return self._activate(request)
        return self._view(request)

    def tick(self, now: float) -> list[dict]:
        finished = []
        for request in list(self.requests.values()):
            if request.state is RequestState.AWAITING and now >= request.deadline:
                finished.append(self._finish(request, RequestState.EXPIRED))
            elif request.state in (RequestState.BARRIER, RequestState.REVOKING, RequestState.COMMITTING):
                if request.commit_deadline is not None and now >= request.commit_deadline:
                    code = "voice_barrier_unconfirmed" if request.state is RequestState.BARRIER else "handoff_failed"
                    finished.append(self._finish(request, RequestState.FAILED, code))
        return finished

    def accepts_input(self, phone_id: str, computer_id: str, epoch: int) -> bool:
        phone = self.phones[phone_id]
        computer = self.computers[computer_id]
        return (
            epoch > 0
            and phone.active_peer == computer_id
            and computer.active_peer == phone_id
            and phone.control_epoch == epoch
            and computer.control_epoch == epoch
        )

    def _add(self, table: dict[str, Endpoint], device_id: str) -> Optional[str]:
        if device_id in table:
            return None
        table[device_id] = Endpoint(device_id)
        return None

    def _request(
        self,
        initiator: str,
        phone_id: str,
        computer_id: str,
        now: float,
        request_id: Optional[str] = None,
        *,
        wait_for_phone: bool = False,
    ) -> dict:
        phone = self.phones[phone_id]
        computer = self.computers[computer_id]
        if computer_id not in phone.online or phone_id not in computer.online:
            return {"result": "failed", "code": "peer_unreachable"}
        if request_id is not None:
            prior = self.requests.get(request_id)
            if prior is not None:
                if prior.phone_id == phone_id and prior.computer_id == computer_id:
                    return self._view(prior)
                return {"result": "failed", "code": "state_changed", "requestId": request_id}
        existing = self._initiator_request(initiator, phone_id, computer_id)
        if existing is not None:
            due = self._expire_if_due(existing, now)
            if due is not None and not (
                existing.phone_id == phone_id and existing.computer_id == computer_id
            ):
                existing = None
            elif due is not None:
                return due
            elif existing.phone_id == phone_id and existing.computer_id == computer_id:
                return self._view(existing)
            elif existing.state in (RequestState.AWAITING, RequestState.BARRIER):
                self._finish(existing, RequestState.SUPERSEDED)
            else:
                return {"result": "failed", "code": "transaction_busy", "requestId": existing.request_id}
        if phone.active_peer == computer_id and computer.active_peer == phone_id:
            return {
                "result": "committed",
                "requestId": None,
                "controlEpoch": phone.control_epoch,
                "active": True,
                "idempotent": True,
            }
        if computer.admission != "accepting":
            return {"result": "failed", "code": "admission_paused", "kept": self._pair(phone_id)}
        replaced_phone = computer.active_peer if computer.active_peer not in (None, phone_id) else None
        replaced_computer = phone.active_peer if phone.active_peer not in (None, computer_id) else None
        request = Request(
            request_id=request_id or self._ids(),
            initiator=initiator,
            phone_id=phone_id,
            computer_id=computer_id,
            state=RequestState.AWAITING,
            deadline=now + CONFIRM_TIMEOUT_S,
            replaced_phone=replaced_phone,
            replaced_computer=replaced_computer,
            observed_admission_version=computer.admission_version,
        )
        locked = self._lock(request)
        if locked is not None:
            return {"result": "failed", "code": locked, "kept": self._pair(phone_id)}
        self.requests[request.request_id] = request
        self._active.append(request.request_id)
        target_busy = replaced_phone is not None if initiator == "phone" else replaced_computer is not None
        if not target_busy and not wait_for_phone:
            return self._start_formal(request, now)
        return self._view(request)

    def _initiator_request(self, initiator: str, phone_id: str, computer_id: str) -> Optional[Request]:
        endpoint = self.phones[phone_id] if initiator == "phone" else self.computers[computer_id]
        if endpoint.transaction is None:
            return None
        current = self.requests.get(endpoint.transaction)
        if current is None or current.initiator != initiator:
            return None
        return current

    def _lock(self, request: Request) -> Optional[str]:
        participants = self._participants(request)
        for endpoint in participants:
            if endpoint.transaction not in (None, request.request_id):
                return "transaction_busy"
        for endpoint in participants:
            endpoint.transaction = request.request_id
        return None

    def _participants(self, request: Request) -> list[Endpoint]:
        found = [self.phones[request.phone_id], self.computers[request.computer_id]]
        if request.replaced_phone:
            found.append(self.phones[request.replaced_phone])
        if request.replaced_computer:
            found.append(self.computers[request.replaced_computer])
        unique: list[Endpoint] = []
        seen: set[int] = set()
        for endpoint in found:
            if id(endpoint) not in seen:
                seen.add(id(endpoint))
                unique.append(endpoint)
        return unique

    def _expire_if_due(self, request: Request, now: float) -> Optional[dict]:
        if request.state.value in _TERMINAL:
            return None
        if request.state is RequestState.AWAITING and now >= request.deadline:
            return self._finish(request, RequestState.EXPIRED)
        if (
            request.state in (RequestState.BARRIER, RequestState.REVOKING, RequestState.COMMITTING)
            and request.commit_deadline is not None
            and now >= request.commit_deadline
        ):
            code = "voice_barrier_unconfirmed" if request.state is RequestState.BARRIER else "handoff_failed"
            return self._finish(request, RequestState.FAILED, code)
        return None

    def _open_holds(self, phone_id: str) -> list[VoiceHold]:
        """A recording stays open until both the local end and the IME end match it."""

        return [
            hold for hold in self.voice_holds.values()
            if hold.phone_id == phone_id and not (hold.local_settled and hold.ime_settled)
        ]

    def _capture_hold(self, phone_id: str) -> str:
        phone = self.phones[phone_id]
        open_holds = self._open_holds(phone_id)
        if open_holds:
            return open_holds[0].recording_id
        if phone.active_peer is None:
            raise ValueError("no_control")
        recording_id = self._ids()
        self.voice_holds[recording_id] = VoiceHold(
            recording_id=recording_id,
            phone_id=phone_id,
            computer_id=phone.active_peer,
            epoch=phone.control_epoch,
            connection_id=phone.connection_id,
        )
        return recording_id

    def _blocked_by_voice(self, request: Request) -> bool:
        self._capture_hold_if_recording(request.phone_id)
        if request.replaced_phone:
            self._capture_hold_if_recording(request.replaced_phone)
        if self._open_holds(request.phone_id):
            return True
        if request.replaced_phone and self._open_holds(request.replaced_phone):
            return True
        return self._voice_blocking(request)

    def _capture_hold_if_recording(self, phone_id: str) -> None:
        phone = self.phones[phone_id]
        if phone.voice and phone.active_peer is not None and not self._open_holds(phone_id):
            self._capture_hold(phone_id)

    def _start_formal(self, request: Request, now: float) -> dict:
        due = self._expire_if_due(request, now)
        if due is not None:
            return due
        if not self._still_matches(request):
            code = "admission_paused" if self.computers[request.computer_id].admission != "accepting" else "state_changed"
            return self._finish(request, RequestState.FAILED, code)
        request.commit_deadline = now + HANDOFF_TIMEOUT_S
        if self._blocked_by_voice(request):
            request.state = RequestState.BARRIER
            return self._view(request)
        return self._revoke(request, now)

    def _advance_barriers(self, now: float) -> list[dict]:
        views = []
        for request in list(self.requests.values()):
            if request.state is not RequestState.BARRIER:
                continue
            due = self._expire_if_due(request, now)
            if due is not None:
                views.append(due)
                continue
            if not self._blocked_by_voice(request):
                views.append(self._revoke(request, now))
        return views

    def _still_matches(self, request: Request) -> bool:
        phone = self.phones[request.phone_id]
        computer = self.computers[request.computer_id]
        if computer.admission != "accepting" or computer.admission_version != request.observed_admission_version:
            return False
        if computer_id_active(computer, request) != request.replaced_phone:
            return False
        if phone_id_active(phone, request) != request.replaced_computer:
            return False
        return True

    def _voice_blocking(self, request: Request) -> bool:
        if self.phones[request.phone_id].voice:
            return True
        if request.replaced_phone and self.phones[request.replaced_phone].voice:
            return True
        return False

    def _revoke(self, request: Request, now: float) -> dict:
        phone = self.phones[request.phone_id]
        computer = self.computers[request.computer_id]
        if request.replaced_computer and phone.active_peer == request.replaced_computer:
            old = self.computers[request.replaced_computer]
            self._remember_drop(request, phone.device_id, old.device_id, old.control_epoch)
        if request.replaced_phone and computer.active_peer == request.replaced_phone:
            self._remember_drop(request, request.replaced_phone, computer.device_id, computer.control_epoch)
        if not request.old_links:
            return self._open_commit(request, now)
        request.state = RequestState.REVOKING
        return self._view(request)

    def _remember_drop(self, request: Request, phone_id: str, computer_id: str, epoch: int) -> None:
        link = (phone_id, computer_id, epoch)
        phone = self.phones[phone_id]
        if link not in request.revoked_facts:
            request.revoked_facts[link] = (phone.protocol, phone.connection_id)
        if link not in request.old_links:
            request.old_links.append(link)
        self._drop_link(phone_id, computer_id, epoch)

    def _drop_link(self, phone_id: str, computer_id: str, epoch: int) -> None:
        phone = self.phones[phone_id]
        computer = self.computers[computer_id]
        if phone.active_peer == computer_id and phone.control_epoch == epoch:
            if phone.voice:
                phone.recording_cancelled = True
            phone.active_peer = None
            phone.control_epoch = 0
            phone.voice = False
            phone.connection_id = ""
        if computer.active_peer == phone_id and computer.control_epoch == epoch:
            computer.active_peer = None
            computer.control_epoch = 0
            computer.connection_id = ""

    def _admission_changed(self, request: Request) -> bool:
        computer = self.computers[request.computer_id]
        return (
            computer.admission != "accepting"
            or computer.admission_version != request.observed_admission_version
        )

    def _open_commit(self, request: Request, now: float) -> dict:
        due = self._expire_if_due(request, now)
        if due is not None:
            return due
        computer = self.computers[request.computer_id]
        phone = self.phones[request.phone_id]
        if self._admission_changed(request):
            return self._finish(request, RequestState.FAILED, "admission_paused")
        if phone.active_peer is not None or computer.active_peer is not None:
            return self._finish(request, RequestState.FAILED, "state_changed")
        request.new_epoch = computer.last_epoch + 1
        computer.last_epoch = request.new_epoch
        request.state = RequestState.COMMITTING
        return self._view(request)

    def _activate(self, request: Request) -> dict:
        phone = self.phones[request.phone_id]
        computer = self.computers[request.computer_id]
        if self._admission_changed(request):
            return self._finish(request, RequestState.FAILED, "admission_paused")
        if phone.active_peer is not None or computer.active_peer is not None:
            return self._finish(request, RequestState.FAILED, "state_changed")
        connection_id = f"gen-{request.new_epoch}"
        phone.active_peer = computer.device_id
        computer.active_peer = phone.device_id
        phone.control_epoch = request.new_epoch
        computer.control_epoch = request.new_epoch
        phone.connection_id = connection_id
        computer.connection_id = connection_id
        phone.protocol = "v2"
        return self._finish(request, RequestState.COMMITTED)

    def _finish(self, request: Request, state: RequestState, code: Optional[str] = None) -> dict:
        request.state = state
        request.code = code
        for endpoint in self._participants(request):
            if endpoint.transaction == request.request_id:
                endpoint.transaction = None
        if request.request_id not in self._terminal:
            if request.request_id in self._active:
                self._active.remove(request.request_id)
            self._terminal.append(request.request_id)
            self._trim_terminal()
        return self._view(request)

    def _trim_terminal(self) -> None:
        while len(self._terminal) > TERMINAL_MEMORY:
            oldest = self._terminal.pop(0)
            request = self.requests.get(oldest)
            if request is not None and request.state.value in _TERMINAL:
                self.requests.pop(oldest, None)

    def _pair(self, phone_id: str) -> Optional[str]:
        return self.phones[phone_id].active_peer

    def _view(self, request: Request) -> dict:
        active = request.state is RequestState.COMMITTED
        return {
            "result": request.state.value,
            "requestId": request.request_id,
            "controlEpoch": request.new_epoch if active else 0,
            "active": active,
            "code": request.code,
            "phone": request.phone_id,
            "computer": request.computer_id,
            "replacedPhone": request.replaced_phone,
            "replacedComputer": request.replaced_computer,
        }


def computer_id_active(computer: Endpoint, request: Request) -> Optional[str]:
    if computer.active_peer in (None, request.phone_id):
        return None
    return computer.active_peer


def phone_id_active(phone: Endpoint, request: Request) -> Optional[str]:
    if phone.active_peer in (None, request.computer_id):
        return None
    return phone.active_peer
