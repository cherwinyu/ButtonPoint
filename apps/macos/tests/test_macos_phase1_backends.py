"""Cloud-first unit and real TLS 1.3 mTLS loopback tests for Phase 1 macOS backends."""

from __future__ import annotations

import hashlib
import json
import socket
import ssl
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[3]
for p in (REPO_ROOT / "apps/windows/rc003/src", REPO_ROOT / "apps/macos/src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from buttonpoint_macos import (  # noqa: E402
    BlackHoleAudioRouteBackend,
    LanTlsReceiver,
    MacOSInputBackend,
    compute_sas_code,
    generate_self_signed_cert,
)
from buttonpoint_macos.input_backend import FLAG_COMMAND, MAC_KEYCODES  # noqa: E402
from motedeck.mobile_controller.windows import protocol as wire  # noqa: E402
from motedeck.platform_contracts import (  # noqa: E402
    AudioRouteBackend,
    ContractError,
    InputBackend,
    TransportPeer,
)


class _FakeBonjour:
    def __init__(self) -> None:
        self.started: List[Tuple[str, int, Dict[str, str]]] = []
        self.stopped: int = 0

    def start(self, service_name: str, port: int, txt_records: Dict[str, str]) -> None:
        self.started.append((service_name, port, txt_records))

    def stop(self) -> None:
        self.stopped += 1


class _FakeQuartzBridge:
    def __init__(self, *, trusted: bool = True, monitoring: bool = True) -> None:
        self.trusted = trusted
        self.monitoring = monitoring
        self.focus: Optional[str] = "ax-field-1"
        self.ops: List[Tuple[str, object]] = []

    def is_accessibility_trusted(self) -> bool:
        return self.trusted

    def is_input_monitoring_granted(self) -> bool:
        return self.monitoring

    def post_key_tap(self, keycode: int, flags: int) -> None:
        self.ops.append(("key_tap", (keycode, flags)))

    def post_mouse_move(self, dx: int, dy: int) -> None:
        self.ops.append(("mouse_move", (dx, dy)))

    def post_mouse_click(self, button: str) -> None:
        self.ops.append(("mouse_click", button))

    def post_scroll(self, dx: int, dy: int) -> None:
        self.ops.append(("scroll", (dx, dy)))

    def set_left_button_down(self, down: bool) -> None:
        self.ops.append(("left_down", down))

    def focused_element_token(self) -> Optional[str]:
        return self.focus


class LanTlsReceiverTest(unittest.TestCase):
    def test_real_tls13_mtls_invitation_pinning_and_v1_loopback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            host_cert = tmp_path / "host.pem"
            host_key = tmp_path / "host.key"
            client_cert = tmp_path / "client.pem"
            client_key = tmp_path / "client.key"
            rogue_cert = tmp_path / "rogue.pem"
            rogue_key = tmp_path / "rogue.key"

            host_pin = generate_self_signed_cert(host_cert, host_key, common_name="Host")
            client_pin = generate_self_signed_cert(client_cert, client_key, common_name="iPhone")
            rogue_pin = generate_self_signed_cert(rogue_cert, rogue_key, common_name="Rogue")
            self.assertNotEqual(client_pin, rogue_pin)

            # Build a combined CA bundle containing both client and rogue self-signed certs
            # so TLS handshake completes and our explicit pin gate is exercised.
            ca_bundle = tmp_path / "clients.pem"
            ca_bundle.write_text(
                client_cert.read_text(encoding="utf-8") + rogue_cert.read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            bonjour = _FakeBonjour()
            now = [100.0]
            receiver = LanTlsReceiver(
                host_cert,
                host_key,
                host_pin=host_pin,
                advertiser=bonjour,
                clock=lambda: now[0],
            )
            receiver.start(trusted_client_ca=ca_bundle)
            try:
                self.assertEqual(len(bonjour.started), 1)
                inv = receiver.open_invitation(ttl_seconds=60.0)
                qr = json.loads(inv.qr_payload())
                self.assertEqual(qr["host_cert_sha256"], host_pin)
                self.assertEqual(len(compute_sas_code(host_pin, client_pin, inv.nonce)), 6)

                # Wrong pairing code rejected fail-closed
                with self.assertRaises(ContractError) as ctx:
                    receiver.approve_invited_peer(client_pin, "000000" if inv.pairing_code != "000000" else "999999")
                self.assertEqual(ctx.exception.code, "invalid_pairing_code")

                # Approve client_pin with correct pairing code
                approved = receiver.approve_invited_peer(client_pin, inv.pairing_code)
                self.assertEqual(approved, client_pin)
                self.assertTrue(receiver.is_pinned(client_pin))

                # Connect approved client over real TLS 1.3 and exchange v1 frame
                accepted: List[TransportPeer] = []
                errors: List[Exception] = []

                def _accept_one() -> None:
                    try:
                        accepted.append(receiver.accept(timeout=5.0))
                    except Exception as exc:  # pragma: no cover
                        errors.append(exc)

                t = threading.Thread(target=_accept_one, daemon=True)
                t.start()

                client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                client_ctx.minimum_version = ssl.TLSVersion.TLSv1_3
                client_ctx.load_verify_locations(cafile=str(host_cert))
                client_ctx.check_hostname = False
                client_ctx.load_cert_chain(certfile=str(client_cert), keyfile=str(client_key))

                with socket.create_connection(("127.0.0.1", receiver.local_port), timeout=5.0) as raw:
                    with client_ctx.wrap_socket(raw) as tls_client:
                        t.join(timeout=5.0)
                        self.assertFalse(errors, f"accept errors: {errors}")
                        self.assertEqual(len(accepted), 1)
                        server_peer = accepted[0]
                        self.assertIsInstance(server_peer, TransportPeer)
                        self.assertEqual(server_peer.peer_identity, client_pin)

                        hello = {"v": 1, "type": "hello"}
                        tls_client.sendall(wire.encode(hello))
                        decoded = wire.Decoder().receive(server_peer)
                        self.assertEqual(decoded, hello)

                # Unpinned rogue certificate must be rejected fail-closed
                rogue_errors: List[Exception] = []

                def _accept_rogue() -> None:
                    try:
                        receiver.accept(timeout=5.0)
                    except Exception as exc:
                        rogue_errors.append(exc)

                t2 = threading.Thread(target=_accept_rogue, daemon=True)
                t2.start()

                rogue_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                rogue_ctx.minimum_version = ssl.TLSVersion.TLSv1_3
                rogue_ctx.load_verify_locations(cafile=str(host_cert))
                rogue_ctx.check_hostname = False
                rogue_ctx.load_cert_chain(certfile=str(rogue_cert), keyfile=str(rogue_key))
                try:
                    with socket.create_connection(("127.0.0.1", receiver.local_port), timeout=5.0) as raw2:
                        with rogue_ctx.wrap_socket(raw2):
                            pass
                except OSError:
                    pass
                t2.join(timeout=5.0)
                self.assertEqual(len(rogue_errors), 1)
                self.assertIsInstance(rogue_errors[0], ContractError)
                self.assertEqual(rogue_errors[0].code, "unpinned_peer")

                # Revoke removes pin immediately
                receiver.revoke_peer(client_pin)
                self.assertFalse(receiver.is_pinned(client_pin))
            finally:
                receiver.close()
                self.assertGreaterEqual(bonjour.stopped, 1)


class MacOSInputBackendTest(unittest.TestCase):
    def test_permissions_keymap_bounds_and_release_all(self) -> None:
        denied_bridge = _FakeQuartzBridge(trusted=False, monitoring=True)
        denied = MacOSInputBackend(bridge=denied_bridge)
        self.assertIsInstance(denied, InputBackend)
        perms = denied.check_permissions()
        self.assertFalse(perms.accessibility_override)
        self.assertTrue(perms.input_monitoring)
        with self.assertRaises(ContractError) as ctx:
            denied.execute_action("keyboard.enter")
        self.assertEqual(ctx.exception.code, "permission_denied")

        bridge = _FakeQuartzBridge(trusted=True, monitoring=True)
        backend = MacOSInputBackend(bridge=bridge, allow_drag=False)
        backend.execute_action("keyboard.copy")
        backend.execute_action("pointer.click.left")
        backend.move_pointer(64, -32)
        backend.scroll(0, -4)
        self.assertEqual(bridge.ops[0], ("key_tap", (MAC_KEYCODES["c"], FLAG_COMMAND)))
        self.assertEqual(bridge.ops[1], ("mouse_click", "left"))
        self.assertEqual(bridge.ops[2], ("mouse_move", (64, -32)))
        self.assertEqual(bridge.ops[3], ("scroll", (0, -4)))

        with self.assertRaises(ContractError) as ctx:
            backend.move_pointer(129, 0)
        self.assertEqual(ctx.exception.code, "invalid_delta")
        with self.assertRaises(ContractError) as ctx:
            backend.scroll(9, 0)
        self.assertEqual(ctx.exception.code, "invalid_delta")
        with self.assertRaises(ContractError) as ctx:
            backend.set_drag(True)
        self.assertEqual(ctx.exception.code, "drag_disabled")

        self.assertEqual(backend.focused_element_token(), "ax-field-1")


class BlackHoleAudioRouteTest(unittest.TestCase):
    def test_availability_and_streaming_v2_ledger(self) -> None:
        missing = BlackHoleAudioRouteBackend(device_lister=lambda: ["MacBook Pro Speakers"])
        self.assertIsInstance(missing, AudioRouteBackend)
        self.assertFalse(missing.is_available())
        with self.assertRaises(ContractError) as ctx:
            missing.open_session("r1")
        self.assertEqual(ctx.exception.code, "voice_route_unavailable")

        written: List[bytes] = []
        route = BlackHoleAudioRouteBackend(
            device_lister=lambda: ["MacBook Pro Speakers", "BlackHole 2ch"],
            sink_writer=written.append,
        )
        self.assertTrue(route.is_available())
        self.assertEqual(route.route_name, "BlackHole 2ch")

        pcm = b"\x10\x20" * 320
        expected_sha = hashlib.sha256(pcm).hexdigest()
        route.open_session("r2")
        with self.assertRaises(ContractError) as ctx:
            route.open_session("r3")
        self.assertEqual(ctx.exception.code, "voice_busy")

        self.assertEqual(route.write_pcm("r2", pcm), 320)
        summary = route.finish_session("r2", expected_sha256=expected_sha)
        self.assertEqual(summary.total_samples, 320)
        self.assertEqual(summary.pcm_sha256, expected_sha)
        self.assertEqual(len(written), 1)


if __name__ == "__main__":
    unittest.main()
