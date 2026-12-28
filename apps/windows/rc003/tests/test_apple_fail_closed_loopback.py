"""Cloud Fail-closed loopback tests for LAN TLS (TLS-01..06), 1.65s receive lease
(WIRE-03/04), resume_token invalidation (RSM-01..05), and dirty shutdown recovery
(DRT-01..03).

Automatically binds to ``motedeck.platform_contracts`` when present on PYTHONPATH
(after feat/apple-clients-p0-core merges) and falls back to an API-compatible
in-memory transport/input shim so standalone branch CI stays self-contained.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Optional

try:
    from motedeck.platform_contracts import (  # type: ignore[import-not-found]
        ContractError,
        InputCapabilities,
        MockAudioRouteBackend,
        MockInputBackend,
        MockTransportPeer,
        PermissionStatus,
        create_mock_transport_pair,
        validate_peer_identity,
    )
    USING_REAL_PLATFORM_CONTRACTS = True
except Exception:
    USING_REAL_PLATFORM_CONTRACTS = False
    _TLS_PIN_RE = re.compile(r"^tls-sha256:[0-9a-f]{64}$")

    class ContractError(RuntimeError):
        def __init__(self, code: str, detail: str = "") -> None:
            self.code = code
            self.detail = detail
            super().__init__(f"{code}: {detail}" if detail else code)

    def validate_peer_identity(peer_identity: str, transport_kind: str) -> str:
        if transport_kind == "lan_tls" and not _TLS_PIN_RE.match(peer_identity or ""):
            raise ContractError("invalid_tls_pin", "expected tls-sha256:<64-lower-hex>")
        return peer_identity

    class PermissionStatus:
        def __init__(self, accessibility_override: bool = True, **kwargs: bool) -> None:
            self.accessibility_override = accessibility_override

    class InputCapabilities:
        def __init__(self, pointer: bool = True, keyboard: bool = True, scroll: bool = True, drag: bool = False) -> None:
            self.pointer = pointer
            self.keyboard = keyboard
            self.scroll = scroll
            self.drag = drag

    class MockTransportPeer:
        def __init__(self, peer_identity: str, transport_kind: str = "lan_tls", *, max_recv_chunk: Optional[int] = None) -> None:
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
            limit = min(bufsize, self._max_recv_chunk) if self._max_recv_chunk else bufsize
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
    ):
        c = MockTransportPeer(host_identity, transport_kind, max_recv_chunk=max_recv_chunk)
        h = MockTransportPeer(client_identity, transport_kind, max_recv_chunk=max_recv_chunk)
        c._link(h)
        h._link(c)
        return c, h

    class MockInputBackend:
        def __init__(self, *, permissions: Optional[PermissionStatus] = None, caps: Optional[InputCapabilities] = None) -> None:
            self._permissions = permissions or PermissionStatus(accessibility_override=True)
            self._caps = caps or InputCapabilities()
            self.events: list = []
            self.drag_active = False

        def move_pointer(self, dx: int, dy: int) -> None:
            if not self._permissions.accessibility_override:
                raise ContractError("permission_denied")
            if abs(dx) > 128 or abs(dy) > 128:
                raise ContractError("invalid_delta")
            self.events.append(("move", (dx, dy)))

        def set_drag(self, enabled: bool) -> None:
            if not self._caps.drag:
                raise ContractError("drag_disabled")
            self.drag_active = bool(enabled)
            self.events.append(("drag", self.drag_active))

        def release_all(self) -> None:
            self.drag_active = False
            self.events.append(("release_all", None))


def _pack_frame(obj: dict) -> bytes:
    raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    return struct.pack(">I", len(raw)) + raw


def _read_exact(peer: MockTransportPeer, size: int, deadline: float) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        rem = deadline - time.monotonic()
        if rem <= 0:
            raise TimeoutError("receive lease expired")
        peer.settimeout(rem)
        chunk = peer.recv(size - len(buf))
        if not chunk:
            raise EOFError("peer disconnected")
        buf.extend(chunk)
    return bytes(buf)


def _recv_frame(peer: MockTransportPeer, lease_seconds: float) -> dict:
    deadline = time.monotonic() + lease_seconds
    header = _read_exact(peer, 4, deadline)
    (length,) = struct.unpack(">I", header)
    if length < 2 or length > 8192:
        raise ValueError("invalid frame length")
    body = _read_exact(peer, length, deadline)
    obj = json.loads(body.decode("utf-8"))
    if not isinstance(obj, dict) or obj.get("v") != 1 or isinstance(obj.get("v"), bool):
        raise ValueError("invalid v1 payload")
    return obj


class LanTlsReceiverHarness:
    """Reference fail-closed receiver state machine exercising platform_contracts."""

    def __init__(self, state_dir: Path, input_backend: MockInputBackend, *, lease_seconds: float = 1.65) -> None:
        self.state_dir = state_dir
        self.dirty_marker = state_dir / "receiver.dirty"
        self.settings_file = state_dir / "settings.json"
        self.backup_file = state_dir / "settings.backup.json"
        self.input_backend = input_backend
        self.lease_seconds = lease_seconds

        self.enabled: bool = False  # TLS-01: always starts disabled
        self.invite_code: Optional[str] = None
        self.invite_expires_at: float = 0.0
        self.approved_pins: dict[str, int] = {}
        self.recovery_gen: int = 1
        self.active_session: Optional[str] = None
        self.active_peer_id: Optional[str] = None
        self.resume_tokens: dict[str, tuple[str, int, int]] = {}  # token -> (pin, auth_gen, rec_gen)
        self._session_counter: int = 0

        self._boot_check()

    def _boot_check(self) -> None:
        if self.dirty_marker.exists():
            # DRT-02: dirty shutdown forces receiver disabled and invalidates resume tokens
            self.enabled = False
            self.recovery_gen += 1
            self.resume_tokens.clear()

    def enable(self) -> None:
        self.dirty_marker.write_text("dirty\n", encoding="utf-8")
        self.enabled = True

    def clean_shutdown(self) -> None:
        self.input_backend.release_all()
        self.active_session = None
        self.active_peer_id = None
        self.enabled = False
        if self.dirty_marker.exists():
            self.dirty_marker.unlink()

    def open_invitation(self, pairing_code: str, ttl_seconds: float = 60.0) -> None:
        self.invite_code = pairing_code
        self.invite_expires_at = time.monotonic() + ttl_seconds

    def revoke_peer(self, pin: str) -> None:
        self.approved_pins.pop(pin, None)
        self.invalidate_recovery()

    def invalidate_recovery(self) -> None:
        self.recovery_gen += 1
        self.resume_tokens.clear()
        self.input_backend.release_all()
        self.active_session = None
        self.active_peer_id = None

    def emergency_stop(self) -> None:
        self.invalidate_recovery()

    def save_settings_with_backup(self, schema_version: int, data: dict) -> None:
        if self.settings_file.exists():
            self.backup_file.write_text(self.settings_file.read_text(encoding="utf-8"), encoding="utf-8")
        payload = {"schema": schema_version, "enabled": self.enabled, **data}
        self.settings_file.write_text(json.dumps(payload), encoding="utf-8")

    def rollback_settings(self) -> dict:
        if not self.backup_file.exists():
            raise FileNotFoundError("missing pre-upgrade backup")
        restored = json.loads(self.backup_file.read_text(encoding="utf-8"))
        # DRT-03: keep receiver disabled during rollback and require local reauthorization
        restored["enabled"] = False
        self.enabled = False
        self.approved_pins.clear()
        self.invalidate_recovery()
        self.settings_file.write_text(json.dumps(restored), encoding="utf-8")
        return restored

    def _issue_resume_token(self, pin: str, auth_gen: int) -> str:
        raw = f"{pin}:{auth_gen}:{self.recovery_gen}:{self._session_counter}".encode("utf-8")
        token = hashlib.sha256(raw).hexdigest()
        self.resume_tokens[token] = (pin, auth_gen, self.recovery_gen)
        return token

    def serve_single_connection(self, host_peer: MockTransportPeer) -> str:
        """Handle one authenticated TransportPeer until disconnect or fail-closed."""
        try:
            if not self.enabled:
                host_peer.sendall(_pack_frame({"v": 1, "type": "denied", "reason": "receiver_disabled"}))
                return "denied_disabled"

            if self.active_session is not None:
                host_peer.sendall(_pack_frame({"v": 1, "type": "denied", "reason": "busy"}))
                return "denied_busy"

            hello = _recv_frame(host_peer, self.lease_seconds)
            if hello.get("type") != "hello":
                host_peer.sendall(_pack_frame({"v": 1, "type": "denied", "reason": "expected_hello"}))
                return "denied_protocol"

            # Peer identity comes strictly from authenticated transport, never from message claims
            peer_pin = validate_peer_identity(host_peer.peer_identity, host_peer.transport_kind)

            resume_token = hello.get("resume_token")
            if resume_token is not None:
                if not isinstance(resume_token, str) or not re.match(r"^[0-9a-f]{64}$", resume_token):
                    host_peer.sendall(_pack_frame({"v": 1, "type": "denied", "reason": "invalid_resume_token"}))
                    return "denied_resume"
                record = self.resume_tokens.get(resume_token)
                if (
                    record is None
                    or record[0] != peer_pin
                    or self.approved_pins.get(peer_pin) != record[1]
                    or record[2] != self.recovery_gen
                ):
                    host_peer.sendall(_pack_frame({"v": 1, "type": "denied", "reason": "stale_resume_token"}))
                    return "denied_resume"
            elif peer_pin not in self.approved_pins:
                # Must be inside active 60s invitation window with matching pairing_code
                now = time.monotonic()
                code = hello.get("pairing_code")
                if (
                    self.invite_code is None
                    or now > self.invite_expires_at
                    or code != self.invite_code
                ):
                    host_peer.sendall(_pack_frame({"v": 1, "type": "denied", "reason": "unauthorized"}))
                    return "denied_unauthorized"
                self.approved_pins[peer_pin] = self.approved_pins.get(peer_pin, 0) + 1

            self._session_counter += 1
            session_id = f"sess-{self._session_counter}"
            self.active_session = session_id
            self.active_peer_id = peer_pin
            token = self._issue_resume_token(peer_pin, self.approved_pins[peer_pin])
            host_peer.sendall(
                _pack_frame(
                    {
                        "v": 1,
                        "type": "ready",
                        "session": session_id,
                        "resume_token": token,
                        "capabilities": {"drag": self.input_backend._caps.drag},
                    }
                )
            )

            expected_seq = 1
            while True:
                pkt = _recv_frame(host_peer, self.lease_seconds)
                if pkt.get("session") != session_id or pkt.get("seq") != expected_seq:
                    return "fail_closed_seq"
                expected_seq += 1
                ptype = pkt.get("type")
                if ptype == "ping":
                    host_peer.sendall(_pack_frame({"v": 1, "type": "pong"}))
                elif ptype == "move":
                    self.input_backend.move_pointer(pkt["dx"], pkt["dy"])
                elif ptype == "drag":
                    self.input_backend.set_drag(pkt["enabled"])
                else:
                    return "fail_closed_unknown"
        except TimeoutError:
            self.input_backend.release_all()
            return "lease_timeout"
        except (EOFError, BrokenPipeError):
            self.input_backend.release_all()
            return "disconnected"
        except (ValueError, KeyError, ContractError):
            self.input_backend.release_all()
            return "fail_closed_error"
        finally:
            if self.active_peer_id == getattr(host_peer, "peer_identity", None):
                self.active_session = None
                self.active_peer_id = None
            host_peer.close()


class TestAppleFailClosedLoopback(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tls_01_02_03_04_05_06_pairing_and_identity_binding(self) -> None:
        pin_a = "tls-sha256:" + "a" * 64
        pin_b = "tls-sha256:" + "b" * 64
        backend = MockInputBackend()
        receiver = LanTlsReceiverHarness(self.state_dir, backend, lease_seconds=0.3)

        # TLS-01: starts disabled
        self.assertFalse(receiver.enabled)
        c1, h1 = create_mock_transport_pair(client_identity=pin_a)
        outcome = receiver.serve_single_connection(h1)
        self.assertEqual(outcome, "denied_disabled")
        self.assertEqual(_recv_frame(c1, 0.5)["type"], "denied")
        c1.close()

        # TLS-02: outside 60s invitation window -> denied
        receiver.enable()
        c2, h2 = create_mock_transport_pair(client_identity=pin_a)
        c2.sendall(_pack_frame({"v": 1, "type": "hello", "pairing_code": "123456"}))
        self.assertEqual(receiver.serve_single_connection(h2), "denied_unauthorized")
        self.assertEqual(_recv_frame(c2, 0.5)["type"], "denied")
        c2.close()

        # TLS-03: wrong pairing code inside window -> denied, no pin persisted
        receiver.open_invitation("654321", ttl_seconds=60.0)
        c3, h3 = create_mock_transport_pair(client_identity=pin_a)
        c3.sendall(_pack_frame({"v": 1, "type": "hello", "pairing_code": "000000"}))
        self.assertEqual(receiver.serve_single_connection(h3), "denied_unauthorized")
        self.assertNotIn(pin_a, receiver.approved_pins)
        c3.close()

        # TLS-04: invalid TLS pin format rejected fail-closed
        with self.assertRaises(ContractError):
            validate_peer_identity("self-claimed-phone-id", "lan_tls")

        # Valid pairing succeeds and binds authenticated transport pin (ignoring claimed peer_id)
        c4, h4 = create_mock_transport_pair(client_identity=pin_a)
        c4.sendall(_pack_frame({"v": 1, "type": "hello", "pairing_code": "654321", "peer_id": pin_b}))
        t = threading.Thread(target=receiver.serve_single_connection, args=(h4,))
        t.start()
        ready = _recv_frame(c4, 0.5)
        self.assertEqual(ready["type"], "ready")
        self.assertIn(pin_a, receiver.approved_pins)
        self.assertNotIn(pin_b, receiver.approved_pins)
        token_a = ready["resume_token"]

        # TLS-06: second concurrent device denied while session active
        c_busy, h_busy = create_mock_transport_pair(client_identity=pin_b)
        self.assertEqual(receiver.serve_single_connection(h_busy), "denied_busy")
        self.assertEqual(_recv_frame(c_busy, 0.5)["reason"], "busy")
        c_busy.close()

        c4.close()
        t.join(timeout=2.0)

        # TLS-05: revoke peer invalidates certificate & old resume_token
        receiver.revoke_peer(pin_a)
        c5, h5 = create_mock_transport_pair(client_identity=pin_a)
        c5.sendall(_pack_frame({"v": 1, "type": "hello", "resume_token": token_a}))
        self.assertEqual(receiver.serve_single_connection(h5), "denied_resume")
        c5.close()
        receiver.clean_shutdown()

    def test_wire_03_04_receive_lease_idle_and_incomplete_frame_fail_closed(self) -> None:
        pin_a = "tls-sha256:" + "c" * 64
        backend = MockInputBackend(caps=InputCapabilities(drag=True))
        # Use short lease (0.12s) in unit test to verify 1.65s lease mechanism deterministically
        receiver = LanTlsReceiverHarness(self.state_dir, backend, lease_seconds=0.12)
        receiver.enable()
        receiver.open_invitation("111222", ttl_seconds=60.0)

        # WIRE-03: idle timeout releases held drag state
        c1, h1 = create_mock_transport_pair(client_identity=pin_a)
        results: list[str] = []
        t1 = threading.Thread(target=lambda: results.append(receiver.serve_single_connection(h1)))
        t1.start()
        c1.sendall(_pack_frame({"v": 1, "type": "hello", "pairing_code": "111222"}))
        ready = _recv_frame(c1, 0.5)
        c1.sendall(_pack_frame({"v": 1, "type": "drag", "session": ready["session"], "seq": 1, "enabled": True}))
        t1.join(timeout=2.0)
        self.assertEqual(results, ["lease_timeout"])
        self.assertFalse(backend.drag_active)
        self.assertIn(("release_all", None), backend.events)
        c1.close()

        # WIRE-04: incomplete frame (partial header + partial body) hits lease timeout
        c2, h2 = create_mock_transport_pair(client_identity=pin_a)
        results2: list[str] = []
        t2 = threading.Thread(target=lambda: results2.append(receiver.serve_single_connection(h2)))
        t2.start()
        c2.sendall(_pack_frame({"v": 1, "type": "hello"}))
        _recv_frame(c2, 0.5)
        # Send 4-byte length header claiming 40 bytes, but only 5 bytes of body
        c2.sendall(struct.pack(">I", 40) + b'{"v":')
        t2.join(timeout=2.0)
        self.assertEqual(results2, ["lease_timeout"])
        c2.close()
        receiver.clean_shutdown()

    def test_rsm_02_03_04_emergency_stop_invalidates_resume_token_no_replay(self) -> None:
        pin_a = "tls-sha256:" + "d" * 64
        backend = MockInputBackend(caps=InputCapabilities(drag=True))
        receiver = LanTlsReceiverHarness(self.state_dir, backend, lease_seconds=0.3)
        receiver.enable()
        receiver.open_invitation("999888", ttl_seconds=60.0)

        c1, h1 = create_mock_transport_pair(client_identity=pin_a)
        t1 = threading.Thread(target=receiver.serve_single_connection, args=(h1,))
        t1.start()
        c1.sendall(_pack_frame({"v": 1, "type": "hello", "pairing_code": "999888"}))
        ready1 = _recv_frame(c1, 0.5)
        token1 = ready1["resume_token"]
        c1.sendall(_pack_frame({"v": 1, "type": "drag", "session": ready1["session"], "seq": 1, "enabled": True}))
        c1.close()
        t1.join(timeout=2.0)

        # Valid resume gets fresh session and seq=1 without replaying prior drag
        c2, h2 = create_mock_transport_pair(client_identity=pin_a)
        t2 = threading.Thread(target=receiver.serve_single_connection, args=(h2,))
        t2.start()
        c2.sendall(_pack_frame({"v": 1, "type": "hello", "resume_token": token1}))
        ready2 = _recv_frame(c2, 0.5)
        self.assertEqual(ready2["type"], "ready")
        self.assertNotEqual(ready2["session"], ready1["session"])
        self.assertFalse(backend.drag_active)
        token2 = ready2["resume_token"]
        c2.close()
        t2.join(timeout=2.0)

        # Emergency stop invalidates resume_token immediately
        receiver.emergency_stop()
        c3, h3 = create_mock_transport_pair(client_identity=pin_a)
        c3.sendall(_pack_frame({"v": 1, "type": "hello", "resume_token": token2}))
        self.assertEqual(receiver.serve_single_connection(h3), "denied_resume")
        c3.close()
        receiver.clean_shutdown()

    def test_drt_01_02_03_dirty_shutdown_and_settings_rollback(self) -> None:
        pin_a = "tls-sha256:" + "e" * 64
        backend = MockInputBackend()
        r1 = LanTlsReceiverHarness(self.state_dir, backend, lease_seconds=0.3)
        r1.save_settings_with_backup(1, {"mode": "v1"})
        r1.enable()
        self.assertTrue(r1.dirty_marker.exists())

        # DRT-01: clean shutdown removes dirty marker
        r1.clean_shutdown()
        self.assertFalse(r1.dirty_marker.exists())

        # DRT-02: crash without clean_shutdown leaves dirty marker -> reboot forces disabled
        r2 = LanTlsReceiverHarness(self.state_dir, backend, lease_seconds=0.3)
        r2.enable()
        r2.save_settings_with_backup(2, {"mode": "v2"})
        # Simulate abrupt crash (no clean_shutdown)
        r3 = LanTlsReceiverHarness(self.state_dir, backend, lease_seconds=0.3)
        self.assertFalse(r3.enabled)
        c, h = create_mock_transport_pair(client_identity=pin_a)
        self.assertEqual(r3.serve_single_connection(h), "denied_disabled")
        c.close()

        # DRT-03: rollback restores pre-upgrade backup with receiver disabled & cleared auth
        restored = r3.rollback_settings()
        self.assertEqual(restored["schema"], 1)
        self.assertFalse(restored["enabled"])
        self.assertFalse(r3.enabled)
        self.assertEqual(r3.approved_pins, {})


if __name__ == "__main__":
    unittest.main()
