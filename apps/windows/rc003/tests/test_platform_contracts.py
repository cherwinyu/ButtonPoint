"""Cloud-first unit tests for Phase 0 platform contracts."""

from __future__ import annotations

import hashlib
import unittest

from motedeck.mobile_controller.windows import protocol as wire
from motedeck.platform_contracts import (
    AudioRouteBackend,
    ContractError,
    InputBackend,
    InputCapabilities,
    MockAudioRouteBackend,
    MockInputBackend,
    PermissionStatus,
    TransportPeer,
    create_mock_transport_pair,
    validate_peer_identity,
)


class PlatformContractsTest(unittest.TestCase):
    def test_peer_identity_validation(self) -> None:
        valid_tls = "tls-sha256:" + "0123456789abcdef" * 4
        self.assertEqual(validate_peer_identity(valid_tls, "lan_tls"), valid_tls)
        self.assertEqual(
            validate_peer_identity("rfcomm:AA:BB:CC:DD:EE:FF", "rfcomm"),
            "rfcomm:AA:BB:CC:DD:EE:FF",
        )
        with self.assertRaises(ContractError) as ctx:
            validate_peer_identity("tls-sha256:not-hex", "lan_tls")
        self.assertEqual(ctx.exception.code, "invalid_tls_pin")

    def test_mock_transport_loopback_with_v1_decoder_partial_reads(self) -> None:
        client, host = create_mock_transport_pair(max_recv_chunk=5)
        self.assertIsInstance(client, TransportPeer)
        self.assertIsInstance(host, TransportPeer)

        hello = {"v": 1, "type": "hello"}
        client.sendall(wire.encode(hello))
        decoder = wire.Decoder()
        received = decoder.receive(host)
        self.assertEqual(received, hello)

        client.close()
        host.close()

    def test_mock_input_backend_fail_closed_bounds_and_permissions(self) -> None:
        denied = MockInputBackend(
            permissions=PermissionStatus(accessibility_override=False)
        )
        self.assertIsInstance(denied, InputBackend)
        with self.assertRaises(ContractError) as ctx:
            denied.move_pointer(1, 1)
        self.assertEqual(ctx.exception.code, "permission_denied")

        backend = MockInputBackend(caps=InputCapabilities(drag=False))
        backend.move_pointer(128, -128)
        backend.scroll(8, -8)
        backend.execute_action("keyboard.enter")
        with self.assertRaises(ContractError) as ctx:
            backend.move_pointer(129, 0)
        self.assertEqual(ctx.exception.code, "invalid_delta")
        with self.assertRaises(ContractError) as ctx:
            backend.scroll(0, -9)
        self.assertEqual(ctx.exception.code, "invalid_delta")
        with self.assertRaises(ContractError) as ctx:
            backend.set_drag(True)
        self.assertEqual(ctx.exception.code, "drag_disabled")

        backend.release_all()
        self.assertEqual(backend.events[-1], ("release_all", None))

    def test_mock_audio_route_streaming_v2_sha256_ledger(self) -> None:
        audio = MockAudioRouteBackend()
        self.assertIsInstance(audio, AudioRouteBackend)
        self.assertTrue(audio.is_available())

        frame_a = b"\x01\x02" * 320  # 640 bytes = 320 samples (20 ms @ 16 kHz)
        frame_b = b"\x03\x04" * 160  # 320 bytes = 160 samples (10 ms)
        expected_sha = hashlib.sha256(frame_a + frame_b).hexdigest()

        audio.open_session("req-1")
        self.assertEqual(audio.write_pcm("req-1", frame_a), 320)
        self.assertEqual(audio.write_pcm("req-1", frame_b), 160)
        summary = audio.finish_session("req-1", expected_sha256=expected_sha)
        self.assertEqual(summary.frame_count, 2)
        self.assertEqual(summary.total_samples, 480)
        self.assertEqual(summary.pcm_sha256, expected_sha)
        self.assertFalse(summary.cancelled)

        # Mismatched digest must fail closed
        audio.open_session("req-2")
        audio.write_pcm("req-2", frame_a)
        with self.assertRaises(ContractError) as ctx:
            audio.finish_session("req-2", expected_sha256="0" * 64)
        self.assertEqual(ctx.exception.code, "voice_sample_mismatch")

        # Cancel cleans up active ownership immediately
        audio.open_session("req-3")
        audio.write_pcm("req-3", frame_a)
        cancelled = audio.cancel_session("req-3")
        self.assertTrue(cancelled.cancelled)
        audio.open_session("req-4")
        audio.cancel_session("req-4")


if __name__ == "__main__":
    unittest.main()
