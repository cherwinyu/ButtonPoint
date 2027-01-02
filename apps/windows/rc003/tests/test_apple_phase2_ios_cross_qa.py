"""Phase 2 iOS + macOS cross-platform cloud QA verification suite.

Verifies end-to-end alignment across:
1. ``mobile-controller/ios/Sources/ButtonPointProtocol/PairingStateMachine.swift``
   vs ``skin-spec/ios-appicon-and-a11y-spec-v1.json`` and
   ``apps/macos/src/buttonpoint_macos/lan_tls_receiver.py`` (QR payload & TLS pin).
2. ``mobile-controller/ios/Sources/ButtonPointProtocol/VoiceStreamerV2.swift``
   vs ``apps/macos/src/buttonpoint_macos/audio_route.py`` (fixed 16 kHz mono PCM16 LE
   320-sample framing, partial tail frame, SHA-256 ledger, and voice_cancel).
3. ``skin-spec/ios-appicon-and-a11y-spec-v1.json`` vs real 1024x1024 sRGB no-alpha
   AppIcon PNGs + ``Contents.json``, all 14 VoiceOver identifiers in ``ButtonPointApp``,
   and Dynamic Type ``>=110pt`` Touchpad bottom clearance across all tiers.
4. ``skin-spec/skin-builder.py export-ios`` real CLI artifact verification for both
   the bundled Android template and complete dual-theme fixture (``--skin-id eva08``),
   plus ``SkinBundleLoader.swift`` contract check.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Tuple

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[3]
for _p in (THIS_DIR, REPO_ROOT / "apps" / "windows" / "rc003" / "src", REPO_ROOT / "apps" / "macos" / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from buttonpoint_macos.audio_route import BlackHoleAudioRouteBackend  # noqa: E402
from buttonpoint_macos.lan_tls_receiver import InvitationState  # noqa: E402
from test_apple_cloud_qa_gates import (  # noqa: E402
    StreamingV2Ledger,
    TLS_FINGERPRINT_RE,
    generate_fixed_pcm16_fixture,
    scan_log_text_for_leaks,
)

IOS_PROTO_DIR = REPO_ROOT / "mobile-controller" / "ios" / "Sources" / "ButtonPointProtocol"
IOS_APP_DIR = REPO_ROOT / "mobile-controller" / "ios" / "Sources" / "ButtonPointApp"
SKIN_SPEC_DIR = REPO_ROOT / "skin-spec"


def _read_png_ihdr(png_path: Path) -> Tuple[int, int, int, int]:
    """Return (width, height, bit_depth, color_type) from a PNG IHDR chunk."""
    raw = png_path.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a PNG file: {png_path}")
    if raw[12:16] != b"IHDR":
        raise ValueError(f"missing IHDR chunk: {png_path}")
    width, height, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
    return width, height, bit_depth, color_type


class Phase2IOSCrossPlatformQATest(unittest.TestCase):
    def test_cross_platform_pairing_state_machine_and_qr_contract(self) -> None:
        spec = json.loads((SKIN_SPEC_DIR / "ios-appicon-and-a11y-spec-v1.json").read_text(encoding="utf-8"))
        psm_spec = spec["pairingStateMachine"]
        swift_src = (IOS_PROTO_DIR / "PairingStateMachine.swift").read_text(encoding="utf-8")

        # Every spec state (13) must exist in Swift PairingState enum with exact raw value
        declared_states = set(re.findall(r'case\s+\w+\s*=\s*"([A-Za-z0-9_]+)"', swift_src))
        for state_name in psm_spec["states"]:
            self.assertIn(state_name, declared_states, f"Missing PairingState raw value: {state_name}")

        # Every spec transition event (17 transitions) must exist in Swift PairingEvent enum
        spec_events = {t["event"] for t in psm_spec["transitions"]}
        for event_name in spec_events:
            self.assertIn(event_name, declared_states, f"Missing PairingEvent raw value: {event_name}")

        # Cross-platform QR payload contract: macOS InvitationState.qr_payload() -> iOS InvitationQRPayload
        host_pin = "tls-sha256:" + ("a5" * 32)
        inv = InvitationState(
            pairing_code="482910",
            nonce="0123456789abcdef0123456789abcdef",
            host_pin=host_pin,
            expires_at=1060.0,
            host="192.168.1.42",
            port=49152,
        )
        qr_json = inv.qr_payload()
        qr_obj = json.loads(qr_json)
        expected_keys = {"v", "transport", "host", "port", "host_cert_sha256", "nonce"}
        self.assertEqual(set(qr_obj.keys()), expected_keys)
        for key in expected_keys:
            self.assertRegex(
                swift_src,
                rf"public\s+let\s+{re.escape(key)}\s*:",
                f"InvitationQRPayload missing field {key}",
            )
        self.assertEqual(qr_obj["v"], 1)
        self.assertEqual(qr_obj["transport"], "lan_tls")
        self.assertTrue(1 <= qr_obj["port"] <= 65535)
        self.assertRegex(qr_obj["host_cert_sha256"], TLS_FINGERPRINT_RE)
        self.assertNotIn(inv.pairing_code, qr_json)
        self.assertEqual(scan_log_text_for_leaks(qr_json), [])

    def test_cross_platform_voice_streaming_v2_ledger_alignment(self) -> None:
        swift_src = (IOS_PROTO_DIR / "VoiceStreamerV2.swift").read_text(encoding="utf-8")

        # Verify iOS VoiceStreamerV2 wire fields and 640-byte (320-sample) standard frame constant
        self.assertIn("standardFrameBytes: Int = 640", swift_src)
        self.assertIn('mode: String = "streaming_v2"', swift_src)
        for field_name in (
            "frame_seq",
            "sample_offset",
            "sample_count",
            "pcm",
            "frame_count",
            "total_samples",
            "source_cutoff_samples",
            "pcm_sha256",
        ):
            self.assertIn(f"public let {field_name}:", swift_src)
        for msg_type in ('"voice_start"', '"voice_data"', '"voice_end"', '"voice_cancel"'):
            self.assertIn(msg_type, swift_src)

        # Simulate iOS VoiceStreamerV2.streamFixedPCM (including partial tail frame: 1000 samples = 3*320 + 40)
        # and feed directly into BOTH StreamingV2Ledger and real macOS BlackHoleAudioRouteBackend
        fixture = generate_fixed_pcm16_fixture(1000, freq_hz=440.0)
        expected_sha = hashlib.sha256(fixture).hexdigest()
        frame_bytes = 640

        ledger = StreamingV2Ledger()
        written = []
        mac_route = BlackHoleAudioRouteBackend(
            device_lister=lambda: ["Built-in Output", "BlackHole 2ch"],
            sink_writer=written.append,
        )

        req_id = "ios-mac-voice-01"
        ledger.start(req_id)
        mac_route.open_session(req_id, sample_rate=16000, channels=1)

        frame_seq = 0
        sample_offset = 0
        for byte_off in range(0, len(fixture), frame_bytes):
            chunk = fixture[byte_off : byte_off + frame_bytes]
            sample_count = len(chunk) // 2
            pcm_b64 = base64.b64encode(chunk).decode("ascii")
            ledger.accept_data(req_id, frame_seq, sample_offset, sample_count, pcm_b64)
            self.assertEqual(mac_route.write_pcm(req_id, chunk), sample_count)
            frame_seq += 1
            sample_offset += sample_count

        ledger.finish(req_id, frame_seq, sample_offset, sample_offset, expected_sha)
        mac_summary = mac_route.finish_session(req_id, expected_sha256=expected_sha)
        self.assertEqual(mac_summary.frame_count, 4)
        self.assertEqual(mac_summary.total_samples, 1000)
        self.assertEqual(mac_summary.pcm_sha256, expected_sha)
        self.assertEqual(b"".join(written), fixture)

    def test_ios_appicon_a11y_spec_and_swiftui_identifiers_gate(self) -> None:
        spec = json.loads((SKIN_SPEC_DIR / "ios-appicon-and-a11y-spec-v1.json").read_text(encoding="utf-8"))
        appicon_spec = spec["appIcon"]
        expected_w, expected_h = appicon_spec["sizePx"]
        self.assertEqual((expected_w, expected_h), (1024, 1024))
        self.assertFalse(appicon_spec["allowAlpha"])

        icon_dir = SKIN_SPEC_DIR / "apple-assets" / "ios-appicon"
        contents = json.loads((icon_dir / "Contents.json").read_text(encoding="utf-8"))
        listed_files = {img.get("filename") for img in contents.get("images", [])}

        for variant in appicon_spec["variants"]:
            fname = variant["filename"]
            self.assertIn(fname, listed_files, f"Contents.json missing AppIcon variant {fname}")
            png_path = icon_dir / fname
            self.assertTrue(png_path.is_file(), f"Missing AppIcon PNG: {png_path}")
            w, h, bit_depth, color_type = _read_png_ihdr(png_path)
            self.assertEqual((w, h), (1024, 1024), f"Unexpected AppIcon size for {fname}")
            self.assertEqual(bit_depth, 8)
            self.assertEqual(color_type, 2, f"AppIcon {fname} must be RGB without alpha (color_type=2)")

        # Dynamic Type hard floor: Touchpad bottom clearance >= 110pt across every tier
        tiers = spec["dynamicType"]["tiers"]
        self.assertGreaterEqual(len(tiers), 3)
        for tier in tiers:
            self.assertGreaterEqual(tier["minTouchpadBottomClearancePt"], 110)

        # Verify all 14 required VoiceOver identifiers are wired in ButtonPointApp SwiftUI views
        swift_texts = "\n".join(
            p.read_text(encoding="utf-8") for p in sorted(IOS_APP_DIR.glob("*.swift"))
        )
        has_dynamic_dock = 'bp.dock.\\(rawValue)' in swift_texts
        for rid in spec["voiceOver"]["requiredIdentifiers"]:
            if rid.startswith("bp.dock.") and has_dynamic_dock:
                tab_name = rid.split(".")[-1]
                self.assertIn(f"case {tab_name}", swift_texts, f"Missing dock tab case for {rid}")
            else:
                self.assertIn(rid, swift_texts, f"Missing VoiceOver accessibilityIdentifier in ButtonPointApp: {rid}")

    def test_skin_builder_export_ios_artifacts_and_layout_tokens(self) -> None:
        builder = SKIN_SPEC_DIR / "skin-builder.py"
        expected_ios_tokens = json.loads(
            (SKIN_SPEC_DIR / "apple-layout-tokens-v1.json").read_text(encoding="utf-8")
        )["ios"]

        targets = [
            (SKIN_SPEC_DIR / "bundled" / "ButtonPoint-Skin-Template-Android.zip", "default-template", False),
            (SKIN_SPEC_DIR / "fixtures" / "v1-complete-dual.zip", "eva08", True),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            for archive, skin_id, require_palettes in targets:
                self.assertTrue(archive.is_file(), f"Missing skin archive: {archive}")
                out_dir = Path(tmp) / f"out-{skin_id}"
                proc = subprocess.run(
                    [sys.executable, str(builder), "export-ios", str(archive), str(out_dir), "--skin-id", skin_id],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                cli_summary = json.loads(proc.stdout)
                self.assertEqual(cli_summary["skinId"], skin_id)

                manifest_path = out_dir / "ios-skin-bundle.json"
                self.assertTrue(manifest_path.is_file())
                bundle = json.loads(manifest_path.read_text(encoding="utf-8"))
                self.assertEqual(bundle["format"], "buttonpoint-ios-skin-bundle")
                self.assertEqual(bundle["formatVersion"], 1)
                self.assertEqual(bundle["inheritsContract"], "android")
                self.assertEqual(bundle["skinId"], skin_id)
                self.assertRegex(bundle["visualFingerprint"], r"^[0-9a-f]{64}$")
                self.assertEqual(bundle["layoutTokens"], expected_ios_tokens)

                for theme in ("light", "dark"):
                    t_entry = bundle["themes"][theme]
                    self.assertIn("palette", t_entry)
                    self.assertIn("effectiveAssets", t_entry)
                    self.assertIn("fallbackCount", t_entry)
                    if require_palettes:
                        self.assertGreaterEqual(len(t_entry["palette"]), 16)
                        self.assertEqual(t_entry["fallbackCount"], 0)
                    for rel_asset in t_entry["effectiveAssets"].values():
                        asset_file = out_dir / rel_asset
                        self.assertTrue(asset_file.is_file(), f"Missing exported PNG: {rel_asset}")
                        w, h, _, _ = _read_png_ihdr(asset_file)
                        self.assertGreater(w, 0)
                        self.assertGreater(h, 0)

        # Verify SkinBundleLoader.swift decodes nested themes.{light,dark}.{palette,fallbackCount} (fixed in 2ed4a25)
        loader_src = (IOS_PROTO_DIR / "SkinBundleLoader.swift").read_text(encoding="utf-8")
        for token in (
            "struct IOSSkinTheme",
            "struct IOSSkinThemes",
            "struct IOSSkinBundle",
            "public let skinId: String",
            "public let visualFingerprint: String",
            "public let themes: IOSSkinThemes",
            "public let light: IOSSkinTheme",
            "public let dark: IOSSkinTheme",
            "public let palette: [String: String]",
            "public let fallbackCount: Int",
        ):
            self.assertIn(token, loader_src, f"SkinBundleLoader.swift missing nested export-ios token: {token}")
        loader_tests = (
            REPO_ROOT / "mobile-controller" / "ios" / "Tests" / "ButtonPointProtocolTests" / "SkinBundleLoaderTests.swift"
        ).read_text(encoding="utf-8")
        self.assertIn("testLoadRealSkinBuilderExportIOSNestedThemesJSON", loader_tests)


if __name__ == "__main__":
    unittest.main()
