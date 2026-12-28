"""Platform-neutral mockable contracts for cloud-first cross-platform development.

This module defines the three Phase 0 abstraction boundaries agreed for
Windows, Linux, macOS, and iOS/mobile protocol testing:

1. ``TransportPeer`` / ``TransportListener`` (RFCOMM, LAN TLS+Bonjour, BLE, Mock)
2. ``InputBackend`` (SendInput/WinUHid, evdev/uinput, macOS CGEvent, Mock)
3. ``AudioRouteBackend`` (VB-CABLE, PipeWire, macOS BlackHole, Mock)

All interfaces are pure standard-library Python so they run identically in
headless cloud CI (Linux, Windows, macOS) without OS drivers or hardware.
"""

from __future__ import annotations

import collections
import hashlib
import re
import threading
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Protocol, Tuple, runtime_checkable

MAX_MOVE_DELTA = 128
MAX_SCROLL_DELTA = 8
MAX_PCM_FRAME_BYTES = 1920  # 60 ms of 16 kHz mono PCM16 LE
_TLS_PIN_RE = re.compile(r"^tls-sha256:[0-9a-f]{64}$")
_RFCOMM_ID_RE = re.compile(r"^rfcomm:[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")


class ContractError(RuntimeError):
    """Stable machine-readable error code for platform contract violations."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def validate_peer_identity(peer_identity: str, transport_kind: str) -> str:
    """Validate canonical peer identity format for the declared transport."""
    if not isinstance(peer_identity, str) or not peer_identity:
        raise ContractError("invalid_peer_identity", "empty identity")
    if transport_kind == "lan_tls":
        if not _TLS_PIN_RE.match(peer_identity):
            raise ContractError("invalid_tls_pin", "expected tls-sha256:<64-lower-hex>")
    elif transport_kind == "rfcomm":
        if not _RFCOMM_ID_RE.match(peer_identity):
            raise ContractError("invalid_rfcomm_id", "expected rfcomm:<BT-MAC>")
    elif transport_kind not in {"ble_l2cap", "mock"}:
        raise ContractError("unsupported_transport", transport_kind)
    return peer_identity


# ---------------------------------------------------------------------------
# 1. Transport layer
# ---------------------------------------------------------------------------


@runtime_checkable
class TransportPeer(Protocol):
    """Stream-oriented authenticated peer socket compatible with v1 Decoder."""

    @property
    def peer_identity(self) -> str: ...

    @property
    def transport_kind(self) -> str: ...

    def recv(self, bufsize: int) -> bytes: ...

    def sendall(self, data: bytes) -> None: ...

    def settimeout(self, timeout: Optional[float]) -> None: ...

    def close(self) -> None: ...


@runtime_checkable
class TransportListener(Protocol):
    """Listener producing authenticated ``TransportPeer`` connections."""

    @property
    def transport_kind(self) -> str: ...

    @property
    def local_endpoint(self) -> str: ...

    def accept(self, timeout: Optional[float] = None) -> TransportPeer: ...

    def close(self) -> None: ...


class MockTransportPeer:
    """Thread-safe in-memory loopback peer with optional chunk-size limits."""

    def __init__(
        self,
        peer_identity: str,
        transport_kind: str = "lan_tls",
        *,
        max_recv_chunk: Optional[int] = None,
    ) -> None:
        self._peer_identity = validate_peer_identity(peer_identity, transport_kind)
        self._transport_kind = transport_kind
        self._max_recv_chunk = max_recv_chunk
        self._rx = bytearray()
        self._cond = threading.Condition()
        self._closed = False
        self._timeout: Optional[float] = None
        self._remote: Optional["MockTransportPeer"] = None

    @property
    def peer_identity(self) -> str:
        return self._peer_identity

    @property
    def transport_kind(self) -> str:
        return self._transport_kind

    def _link(self, remote: "MockTransportPeer") -> None:
        self._remote = remote

    def _deliver(self, data: bytes) -> None:
        with self._cond:
            if self._closed:
                raise BrokenPipeError("peer closed")
            self._rx.extend(data)
            self._cond.notify_all()

    def settimeout(self, timeout: Optional[float]) -> None:
        self._timeout = timeout

    def sendall(self, data: bytes) -> None:
        if self._closed or self._remote is None:
            raise BrokenPipeError("transport closed")
        self._remote._deliver(bytes(data))

    def recv(self, bufsize: int) -> bytes:
        if bufsize <= 0:
            return b""
        limit = bufsize
        if self._max_recv_chunk is not None:
            limit = min(limit, self._max_recv_chunk)
        with self._cond:
            if not self._rx and not self._closed:
                self._cond.wait(timeout=self._timeout)
            if self._rx:
                chunk = bytes(self._rx[:limit])
                del self._rx[:limit]
                return chunk
            if self._closed:
                return b""
            raise TimeoutError("mock transport recv timed out")

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        if self._remote is not None:
            with self._remote._cond:
                self._remote._closed = True
                self._remote._cond.notify_all()


def create_mock_transport_pair(
    client_identity: str = "tls-sha256:" + "a" * 64,
    host_identity: str = "tls-sha256:" + "b" * 64,
    transport_kind: str = "lan_tls",
    *,
    max_recv_chunk: Optional[int] = None,
) -> Tuple[MockTransportPeer, MockTransportPeer]:
    """Return ``(client_peer, host_peer)`` wired together in memory."""
    client_peer = MockTransportPeer(
        host_identity, transport_kind, max_recv_chunk=max_recv_chunk
    )
    host_peer = MockTransportPeer(
        client_identity, transport_kind, max_recv_chunk=max_recv_chunk
    )
    client_peer._link(host_peer)
    host_peer._link(client_peer)
    return client_peer, host_peer


# ---------------------------------------------------------------------------
# 2. Input injection & permission layer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PermissionStatus:
    """Normalized permission snapshot (includes macOS 27.3 TCC split)."""

    accessibility_override: bool = False
    input_monitoring: bool = False
    bluetooth: bool = False
    microphone: bool = False
    local_network: bool = False


@dataclass(frozen=True)
class InputCapabilities:
    pointer: bool = True
    keyboard: bool = True
    scroll: bool = True
    drag: bool = False


@runtime_checkable
class InputBackend(Protocol):
    @property
    def backend_name(self) -> str: ...

    def capabilities(self) -> InputCapabilities: ...

    def check_permissions(self) -> PermissionStatus: ...

    def execute_action(self, action_id: str) -> None: ...

    def move_pointer(self, dx: int, dy: int) -> None: ...

    def scroll(self, dx: int, dy: int) -> None: ...

    def set_drag(self, enabled: bool) -> None: ...

    def release_all(self) -> None: ...


class MockInputBackend:
    """Deterministic headless input backend enforcing v1 bounds fail-closed."""

    def __init__(
        self,
        *,
        permissions: Optional[PermissionStatus] = None,
        caps: Optional[InputCapabilities] = None,
    ) -> None:
        self._permissions = permissions or PermissionStatus(
            accessibility_override=True,
            input_monitoring=True,
            bluetooth=True,
            microphone=True,
            local_network=True,
        )
        self._caps = caps or InputCapabilities()
        self.events: List[Tuple[str, object]] = []
        self.drag_active: bool = False

    @property
    def backend_name(self) -> str:
        return "mock"

    def capabilities(self) -> InputCapabilities:
        return self._caps

    def check_permissions(self) -> PermissionStatus:
        return self._permissions

    def _require_control_permission(self) -> None:
        if not self._permissions.accessibility_override:
            raise ContractError("permission_denied", "accessibility_override not granted")

    def execute_action(self, action_id: str) -> None:
        self._require_control_permission()
        if not isinstance(action_id, str) or not action_id:
            raise ContractError("invalid_action", "empty action_id")
        self.events.append(("action", action_id))

    def move_pointer(self, dx: int, dy: int) -> None:
        self._require_control_permission()
        if type(dx) is not int or type(dy) is not int:
            raise ContractError("invalid_delta", "non-integer move delta")
        if abs(dx) > MAX_MOVE_DELTA or abs(dy) > MAX_MOVE_DELTA:
            raise ContractError("invalid_delta", "move delta exceeds 128")
        self.events.append(("move", (dx, dy)))

    def scroll(self, dx: int, dy: int) -> None:
        self._require_control_permission()
        if type(dx) is not int or type(dy) is not int:
            raise ContractError("invalid_delta", "non-integer scroll delta")
        if abs(dx) > MAX_SCROLL_DELTA or abs(dy) > MAX_SCROLL_DELTA:
            raise ContractError("invalid_delta", "scroll delta exceeds 8")
        self.events.append(("scroll", (dx, dy)))

    def set_drag(self, enabled: bool) -> None:
        self._require_control_permission()
        if not self._caps.drag:
            raise ContractError("drag_disabled", "host drag capability disabled")
        self.drag_active = bool(enabled)
        self.events.append(("drag", self.drag_active))

    def release_all(self) -> None:
        self.drag_active = False
        self.events.append(("release_all", None))


# ---------------------------------------------------------------------------
# 3. Audio / virtual microphone route layer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AudioSessionSummary:
    request_id: str
    frame_count: int
    total_samples: int
    pcm_sha256: str
    cancelled: bool = False


@runtime_checkable
class AudioRouteBackend(Protocol):
    @property
    def route_name(self) -> str: ...

    def is_available(self) -> bool: ...

    def open_session(
        self, request_id: str, *, sample_rate: int = 16000, channels: int = 1
    ) -> None: ...

    def write_pcm(self, request_id: str, pcm16_le: bytes) -> int: ...

    def finish_session(
        self, request_id: str, *, expected_sha256: Optional[str] = None
    ) -> AudioSessionSummary: ...

    def cancel_session(self, request_id: str) -> AudioSessionSummary: ...


@dataclass
class _MockAudioState:
    hasher: "hashlib._Hash" = field(default_factory=hashlib.sha256)
    frame_count: int = 0
    total_samples: int = 0


class MockAudioRouteBackend:
    """In-memory PCM16 LE audio route supporting streaming_v2 SHA-256 ledgers."""

    def __init__(self, *, available: bool = True) -> None:
        self._available = available
        self._active_id: Optional[str] = None
        self._state: Optional[_MockAudioState] = None
        self.completed: Deque[AudioSessionSummary] = collections.deque(maxlen=32)

    @property
    def route_name(self) -> str:
        return "mock_virtual_mic"

    def is_available(self) -> bool:
        return self._available

    def open_session(
        self, request_id: str, *, sample_rate: int = 16000, channels: int = 1
    ) -> None:
        if not self._available:
            raise ContractError("voice_route_unavailable", "audio route unavailable")
        if self._active_id is not None:
            raise ContractError("voice_busy", "another voice session is active")
        if sample_rate != 16000 or channels != 1:
            raise ContractError("voice_mode_unsupported", "expected 16kHz mono PCM16 LE")
        if not isinstance(request_id, str) or not request_id:
            raise ContractError("invalid_request", "empty request_id")
        self._active_id = request_id
        self._state = _MockAudioState()

    def write_pcm(self, request_id: str, pcm16_le: bytes) -> int:
        if self._active_id != request_id or self._state is None:
            raise ContractError("voice_request_unknown", "no matching active session")
        if not isinstance(pcm16_le, (bytes, bytearray)):
            raise ContractError("voice_sample_metadata", "pcm must be bytes")
        n = len(pcm16_le)
        if n < 2 or n > MAX_PCM_FRAME_BYTES or (n % 2) != 0:
            raise ContractError("voice_sample_metadata", f"invalid pcm byte length {n}")
        self._state.hasher.update(pcm16_le)
        self._state.frame_count += 1
        samples = n // 2
        self._state.total_samples += samples
        return samples

    def finish_session(
        self, request_id: str, *, expected_sha256: Optional[str] = None
    ) -> AudioSessionSummary:
        if self._active_id != request_id or self._state is None:
            raise ContractError("voice_request_unknown", "no matching active session")
        digest = self._state.hasher.hexdigest()
        summary = AudioSessionSummary(
            request_id=request_id,
            frame_count=self._state.frame_count,
            total_samples=self._state.total_samples,
            pcm_sha256=digest,
            cancelled=False,
        )
        self._active_id = None
        self._state = None
        if expected_sha256 is not None and digest != expected_sha256.lower():
            raise ContractError("voice_sample_mismatch", "sha256 ledger mismatch")
        self.completed.append(summary)
        return summary

    def cancel_session(self, request_id: str) -> AudioSessionSummary:
        if self._active_id != request_id or self._state is None:
            raise ContractError("voice_request_unknown", "no matching active session")
        summary = AudioSessionSummary(
            request_id=request_id,
            frame_count=self._state.frame_count,
            total_samples=self._state.total_samples,
            pcm_sha256=self._state.hasher.hexdigest(),
            cancelled=True,
        )
        self._active_id = None
        self._state = None
        self.completed.append(summary)
        return summary
