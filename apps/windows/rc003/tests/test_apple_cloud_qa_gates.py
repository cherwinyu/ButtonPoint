"""Cloud QA gate checks for ButtonPoint macOS/iOS v1 + LAN TLS + streaming_v2 contracts.

Stdlib-only, headless-safe, and cross-platform (Windows, Linux, macOS).
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import struct
import unittest
from pathlib import Path

MAX_WIRE_PAYLOAD_BYTES = 8192
MIN_WIRE_PAYLOAD_BYTES = 2
MAX_MOVE_DELTA = 128
MAX_SCROLL_DELTA = 8
MAX_VOICE_SECONDS = 60
VOICE_SAMPLE_RATE = 16000
MAX_VOICE_SAMPLES = MAX_VOICE_SECONDS * VOICE_SAMPLE_RATE
STANDARD_FRAME_SAMPLES = 320

RESUME_TOKEN_RE = re.compile(r"^[0-9a-f]{64}$")
TLS_FINGERPRINT_RE = re.compile(r"^tls-sha256:[0-9a-f]{64}$")

LEAK_PATTERNS = {
    "pem_private_key": re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    "resume_token_field": re.compile(r'["\']?resume_token["\']?\s*[:=]\s*["\']?[0-9a-f]{64}["\']?', re.IGNORECASE),
    "raw_pcm_field": re.compile(r'["\']pcm["\']\s*:\s*["\'][A-Za-z0-9+/=]{16,}["\']'),
    "bluetooth_mac": re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b"),
    "pairing_code_field": re.compile(r'["\']?pairing_code["\']?\s*[:=]\s*["\']?\d{4,8}["\']?', re.IGNORECASE),
}


def scan_log_text_for_leaks(text: str) -> list[str]:
    """Return sorted list of leak categories detected in log/report text."""
    found = [name for name, pat in LEAK_PATTERNS.items() if pat.search(text)]
    return sorted(found)


def encode_wire_frame(payload: dict) -> bytes:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if not (MIN_WIRE_PAYLOAD_BYTES <= len(raw) <= MAX_WIRE_PAYLOAD_BYTES):
        raise ValueError(f"payload length out of range: {len(raw)}")
    return struct.pack(">I", len(raw)) + raw


def decode_wire_frame(frame: bytes) -> dict:
    if len(frame) < 4:
        raise ValueError("incomplete frame header")
    (length,) = struct.unpack(">I", frame[:4])
    if not (MIN_WIRE_PAYLOAD_BYTES <= length <= MAX_WIRE_PAYLOAD_BYTES):
        raise ValueError("invalid payload length")
    body = frame[4:]
    if len(body) != length:
        raise ValueError("incomplete frame body")
    obj = json.loads(body.decode("utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("payload must be a JSON object")
    if obj.get("v") != 1 or isinstance(obj.get("v"), bool):
        raise ValueError("unsupported protocol version")
    return obj


def validate_motion_packet(packet: dict) -> None:
    ptype = packet.get("type")
    dx = packet.get("dx")
    dy = packet.get("dy")
    if isinstance(dx, bool) or isinstance(dy, bool) or not isinstance(dx, int) or not isinstance(dy, int):
        raise ValueError("dx/dy must be integers")
    limit = MAX_MOVE_DELTA if ptype == "move" else MAX_SCROLL_DELTA
    if abs(dx) > limit or abs(dy) > limit:
        raise ValueError(f"{ptype} delta exceeds limit {limit}")


def generate_fixed_pcm16_fixture(total_samples: int, freq_hz: float = 440.0) -> bytes:
    """Generate deterministic 16kHz mono PCM16 LE sine wave bytes."""
    if total_samples <= 0 or total_samples > MAX_VOICE_SAMPLES:
        raise ValueError("invalid sample count")
    out = bytearray(total_samples * 2)
    for i in range(total_samples):
        sample = int(12000.0 * math.sin(2.0 * math.pi * freq_hz * i / VOICE_SAMPLE_RATE))
        struct.pack_into("<h", out, i * 2, sample)
    return bytes(out)


class StreamingV2Ledger:
    """Independent receiver-side ledger for streaming_v2 voice QA verification."""

    def __init__(self) -> None:
        self.used_requests: set[str] = set()
        self.active_request: str | None = None
        self.ended: bool = False
        self.frame_count: int = 0
        self.total_samples: int = 0
        self._hasher = hashlib.sha256()

    def start(self, request_id: str) -> None:
        if request_id in self.used_requests:
            raise ValueError("voice_request_reused")
        self.used_requests.add(request_id)
        self.active_request = request_id
        self.ended = False
        self.frame_count = 0
        self.total_samples = 0
        self._hasher = hashlib.sha256()

    def accept_data(self, request_id: str, frame_seq: int, sample_offset: int, sample_count: int, pcm_b64: str) -> None:
        if self.ended:
            raise ValueError("voice_data_after_end")
        if request_id != self.active_request:
            raise ValueError("voice_sample_metadata")
        if any(isinstance(x, bool) or not isinstance(x, int) or x < 0 for x in (frame_seq, sample_offset, sample_count)):
            raise ValueError("voice_sample_metadata")
        if sample_count == 0:
            raise ValueError("voice_sample_metadata")
        raw = base64.b64decode(pcm_b64.encode("ascii"), validate=True)
        if len(raw) % 2 != 0 or sample_count * 2 != len(raw):
            raise ValueError("voice_sample_metadata")
        if frame_seq != self.frame_count or sample_offset != self.total_samples:
            raise ValueError("voice_sample_sequence")
        if self.total_samples + sample_count > MAX_VOICE_SAMPLES:
            raise ValueError("voice_limit")
        self._hasher.update(raw)
        self.frame_count += 1
        self.total_samples += sample_count

    def finish(self, request_id: str, frame_count: int, total_samples: int, source_cutoff_samples: int, pcm_sha256: str) -> dict:
        if self.ended:
            raise ValueError("voice_duplicate_end")
        if request_id != self.active_request:
            raise ValueError("voice_source_end_missing")
        if source_cutoff_samples != total_samples:
            raise ValueError("voice_sample_mismatch")
        digest = self._hasher.hexdigest()
        if (
            frame_count != self.frame_count
            or total_samples != self.total_samples
            or pcm_sha256 != digest
        ):
            raise ValueError("voice_sample_mismatch")
        self.ended = True
        return {
            "source_verified": True,
            "frame_count": self.frame_count,
            "total_samples": self.total_samples,
            "pcm_sha256": digest,
        }


class TestAppleCloudQAGates(unittest.TestCase):
    def test_log_redaction_scanner_catches_sensitive_data(self) -> None:
        token = "a" * 64
        dirty = "\n".join([
            f'hello resume_token="{token}"',
            '{"pcm":"QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo="}',
            "peer=" + ":".join(f"{b:02X}" for b in (0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF)),
            "-----BEGIN EC PRIVATE KEY-----",
            "pairing_code=482910",
        ])
        leaks = scan_log_text_for_leaks(dirty)
        self.assertEqual(
            leaks,
            [
                "bluetooth_mac",
                "pairing_code_field",
                "pem_private_key",
                "raw_pcm_field",
                "resume_token_field",
            ],
        )

    def test_log_redaction_scanner_allows_clean_qa_summary(self) -> None:
        clean = (
            "mode=streaming_v2 cancelled=false source_verified=true "
            "frame_count=10 total_samples=3050 attempt=1"
        )
        self.assertEqual(scan_log_text_for_leaks(clean), [])

    def test_wire_frame_roundtrip_and_fail_closed_bounds(self) -> None:
        pkt = {"v": 1, "type": "hello"}
        frame = encode_wire_frame(pkt)
        self.assertEqual(decode_wire_frame(frame), pkt)

        with self.assertRaises(ValueError):
            decode_wire_frame(frame[:-1])
        with self.assertRaises(ValueError):
            decode_wire_frame(struct.pack(">I", 1) + b"{")
        with self.assertRaises(ValueError):
            decode_wire_frame(struct.pack(">I", MAX_WIRE_PAYLOAD_BYTES + 1) + b"{}")
        with self.assertRaises(ValueError):
            decode_wire_frame(encode_wire_frame({"v": 2, "type": "hello"}))
        with self.assertRaises(ValueError):
            decode_wire_frame(encode_wire_frame({"v": True, "type": "hello"}))

    def test_motion_scroll_and_identity_format_guards(self) -> None:
        validate_motion_packet({"type": "move", "dx": 128, "dy": -128})
        validate_motion_packet({"type": "scroll", "dx": 8, "dy": -8})
        with self.assertRaises(ValueError):
            validate_motion_packet({"type": "move", "dx": 129, "dy": 0})
        with self.assertRaises(ValueError):
            validate_motion_packet({"type": "scroll", "dx": 0, "dy": -9})
        with self.assertRaises(ValueError):
            validate_motion_packet({"type": "move", "dx": True, "dy": 0})

        self.assertRegex("0123456789abcdef" * 4, RESUME_TOKEN_RE)
        self.assertNotRegex("0123456789ABCDEF" * 4, RESUME_TOKEN_RE)
        self.assertRegex("tls-sha256:" + ("a" * 64), TLS_FINGERPRINT_RE)
        self.assertNotRegex("sha1:" + ("a" * 40), TLS_FINGERPRINT_RE)

    def test_streaming_v2_fixed_pcm_ledger_happy_path_with_partial_tail(self) -> None:
        total_samples = STANDARD_FRAME_SAMPLES * 3 + 100  # 1060 samples (valid partial tail)
        pcm = generate_fixed_pcm16_fixture(total_samples)
        expected_sha = hashlib.sha256(pcm).hexdigest()

        ledger = StreamingV2Ledger()
        ledger.start("req-1")
        offset = 0
        seq = 0
        while offset < total_samples:
            count = min(STANDARD_FRAME_SAMPLES, total_samples - offset)
            chunk = pcm[offset * 2 : (offset + count) * 2]
            ledger.accept_data("req-1", seq, offset, count, base64.b64encode(chunk).decode("ascii"))
            offset += count
            seq += 1

        summary = ledger.finish("req-1", seq, total_samples, total_samples, expected_sha)
        self.assertTrue(summary["source_verified"])
        self.assertEqual(summary["frame_count"], 4)
        self.assertEqual(summary["total_samples"], total_samples)
        self.assertEqual(summary["pcm_sha256"], expected_sha)

    def test_streaming_v2_ledger_fail_closed_error_codes(self) -> None:
        chunk = generate_fixed_pcm16_fixture(STANDARD_FRAME_SAMPLES)
        b64 = base64.b64encode(chunk).decode("ascii")
        sha = hashlib.sha256(chunk).hexdigest()

        ledger = StreamingV2Ledger()
        ledger.start("req-1")
        with self.assertRaisesRegex(ValueError, "voice_request_reused"):
            ledger.start("req-1")

        with self.assertRaisesRegex(ValueError, "voice_sample_sequence"):
            ledger.accept_data("req-1", 1, 0, STANDARD_FRAME_SAMPLES, b64)

        with self.assertRaisesRegex(ValueError, "voice_sample_metadata"):
            ledger.accept_data("req-1", 0, 0, STANDARD_FRAME_SAMPLES - 1, b64)

        ledger.accept_data("req-1", 0, 0, STANDARD_FRAME_SAMPLES, b64)

        with self.assertRaisesRegex(ValueError, "voice_sample_mismatch"):
            ledger.finish("req-1", 1, STANDARD_FRAME_SAMPLES, STANDARD_FRAME_SAMPLES - 1, sha)

        with self.assertRaisesRegex(ValueError, "voice_sample_mismatch"):
            ledger.finish("req-1", 1, STANDARD_FRAME_SAMPLES, STANDARD_FRAME_SAMPLES, "0" * 64)

        ledger.finish("req-1", 1, STANDARD_FRAME_SAMPLES, STANDARD_FRAME_SAMPLES, sha)

        with self.assertRaisesRegex(ValueError, "voice_duplicate_end"):
            ledger.finish("req-1", 1, STANDARD_FRAME_SAMPLES, STANDARD_FRAME_SAMPLES, sha)

        with self.assertRaisesRegex(ValueError, "voice_data_after_end"):
            ledger.accept_data("req-1", 1, STANDARD_FRAME_SAMPLES, STANDARD_FRAME_SAMPLES, b64)

    def test_qa_plan_doc_relative_links_exist_when_repo_present(self) -> None:
        parents = Path(__file__).resolve().parents
        if len(parents) <= 4:
            self.skipTest("Not inside repository layout")
        repo_root = parents[4]
        qa_plan = repo_root / "docs" / "development" / "apple-clients-cloud-qa-plan.md"
        if not qa_plan.exists():
            self.skipTest("QA plan document not present in this checkout")
        text = qa_plan.read_text(encoding="utf-8")
        links = re.findall(r"\[[^\]]+\]\(([^)]+)\)", text)
        for target in links:
            if target.startswith(("http://", "https://", "#")):
                continue
            rel_path = target.split("#", 1)[0]
            resolved = (qa_plan.parent / rel_path).resolve()
            self.assertTrue(resolved.exists(), f"Broken relative link in QA plan: {target}")


if __name__ == "__main__":
    unittest.main()
