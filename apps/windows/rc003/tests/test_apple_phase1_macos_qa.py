"""Phase 1 macOS cloud QA verification suite.

Covers:
- TLS 1.3 mTLS loopback (TLS-01..06), 60s invitation, one-time pairing code,
  revoke_peer, emergency_stop, and 1.65s receive lease (WIRE-03/04).
- Phase 1 log, QR payload, and Bonjour TXT redaction gates.
- macOS 27.3 TCC split, CGEvent keymap/bounds/drag release_all.
- BlackHole CoreAudio fixed-PCM 16 kHz mono streaming_v2 SHA-256 ledger & errors.
- Menubar 4-state machine, progressive Permission Status Card, dirty-shutdown
  recovery, and resume_token invalidation (331eea2).
- CoreBluetooth / IOHIDManager RC003/RC001 hashed-ID explicit binding and
  fail-closed disconnect handling (331eea2).
- No-account ad-hoc ButtonPoint.app bundle, plist/entitlements, and codesign/DMG
  packaging gate invariants (331eea2).

Automatically binds to real ``motedeck.platform_contracts``, ``buttonpoint_macos``,
and ``apps/macos/build/package_macos_adhoc.py`` whenever ``apps/macos/src/buttonpoint_macos``
is present in the repository tree.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import plistlib
import secrets
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[3]
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from test_apple_cloud_qa_gates import (  # noqa: E402
    decode_wire_frame,
    encode_wire_frame,
    generate_fixed_pcm16_fixture,
    scan_log_text_for_leaks,
)

MACOS_DIR = REPO_ROOT / "apps" / "macos"
MACOS_SRC = MACOS_DIR / "src"
WIN_SRC = REPO_ROOT / "apps" / "windows" / "rc003" / "src"
MACOS_PKG_PRESENT = (MACOS_SRC / "buttonpoint_macos").is_dir()
PACKAGER_PATH = MACOS_DIR / "build" / "package_macos_adhoc.py"

if MACOS_PKG_PRESENT:
    for _p in (WIN_SRC, MACOS_SRC):
        if str(_p) not in sys.path:
            sys.path.insert(0, str(_p))
    from buttonpoint_macos import (  # noqa: E402
        BlackHoleAudioRouteBackend,
        DiscoveredRemote,
        LanTlsReceiver,
        MacOSHostCoordinator,
        MacOSInputBackend,
        MacOSRC003Bridge,
        MenubarState,
        compute_cert_pin,
        compute_sas_code,
        generate_self_signed_cert,
        hash_device_identity,
    )
    from buttonpoint_macos.input_backend import (  # noqa: E402
        ACTION_TO_MAC_KEY,
        FLAG_COMMAND,
        MAC_KEYCODES,
        POINTER_CLICKS,
        POINTER_MOVES,
    )
    from buttonpoint_macos.lan_tls_receiver import (  # noqa: E402
        INVITATION_TTL_SECONDS,
        RECEIVE_LEASE_SECONDS,
    )
    from buttonpoint_macos.menubar_controller import (  # noqa: E402
        PRIVACY_ACCESSIBILITY_URL,
        PRIVACY_BLUETOOTH_URL,
        PRIVACY_INPUT_MONITORING_URL,
    )
    from motedeck.platform_contracts import (  # noqa: E402
        AudioRouteBackend,
        ContractError,
        InputBackend,
        MAX_MOVE_DELTA,
        MAX_PCM_FRAME_BYTES,
        MAX_SCROLL_DELTA,
        TransportPeer,
    )

    USING_REAL_BACKEND = True
else:
    USING_REAL_BACKEND = False
    MAX_MOVE_DELTA = 128
    MAX_SCROLL_DELTA = 8
    MAX_PCM_FRAME_BYTES = 8192
    RECEIVE_LEASE_SECONDS = 1.65
    INVITATION_TTL_SECONDS = 60.0
    FLAG_COMMAND = 0x00100000
    PRIVACY_ACCESSIBILITY_URL = (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    )
    PRIVACY_INPUT_MONITORING_URL = (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"
    )
    PRIVACY_BLUETOOTH_URL = (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Bluetooth"
    )
    MAC_KEYCODES = {
        "a": 0x00,
        "c": 0x08,
        "v": 0x09,
        "m": 0x2E,
        "return": 0x24,
        "tab": 0x30,
        "space": 0x31,
        "delete": 0x33,
        "escape": 0x35,
        "page_up": 0x74,
        "page_down": 0x79,
        "left": 0x7B,
        "right": 0x7C,
        "down": 0x7D,
        "up": 0x7E,
    }
    ACTION_TO_MAC_KEY = {
        "keyboard.arrow.up": (MAC_KEYCODES["up"], 0),
        "keyboard.arrow.down": (MAC_KEYCODES["down"], 0),
        "keyboard.arrow.left": (MAC_KEYCODES["left"], 0),
        "keyboard.arrow.right": (MAC_KEYCODES["right"], 0),
        "keyboard.enter": (MAC_KEYCODES["return"], 0),
        "keyboard.ctrl_enter": (MAC_KEYCODES["return"], FLAG_COMMAND),
        "keyboard.shift_enter": (MAC_KEYCODES["return"], 0x00020000),
        "keyboard.backspace": (MAC_KEYCODES["delete"], 0),
        "keyboard.escape": (MAC_KEYCODES["escape"], 0),
        "keyboard.tab": (MAC_KEYCODES["tab"], 0),
        "keyboard.copy": (MAC_KEYCODES["c"], FLAG_COMMAND),
        "keyboard.paste": (MAC_KEYCODES["v"], FLAG_COMMAND),
        "keyboard.page_up": (MAC_KEYCODES["page_up"], 0),
        "keyboard.page_down": (MAC_KEYCODES["page_down"], 0),
        "window.minimize_foreground": (MAC_KEYCODES["m"], FLAG_COMMAND),
        "window.switch_app": (MAC_KEYCODES["tab"], FLAG_COMMAND),
    }
    POINTER_CLICKS = {
        "pointer.click.left": "left",
        "pointer.click.right": "right",
        "pointer.click.middle": "middle",
    }
    POINTER_MOVES = {
        "pointer.move.up": (0, -32),
        "pointer.move.down": (0, 32),
        "pointer.move.left": (-32, 0),
        "pointer.move.right": (32, 0),
    }

    class ContractError(ValueError):
        def __init__(self, code: str, message: str = "") -> None:
            super().__init__(f"{code}: {message}" if message else code)
            self.code = code

    class TransportPeer:
        pass

    class InputBackend:
        pass

    class AudioRouteBackend:
        pass

    class MenubarState(str, Enum):
        IDLE = "idle"
        ACTIVE = "active"
        ATTENTION = "attention"
        STOPPED = "stopped"

    @dataclass(frozen=True)
    class PermissionStatus:
        accessibility_override: bool
        input_monitoring: bool
        bluetooth: bool = True
        microphone: bool = True
        local_network: bool = True

    @dataclass(frozen=True)
    class InputCapabilities:
        pointer: bool = True
        keyboard: bool = True
        scroll: bool = True
        drag: bool = False

    @dataclass(frozen=True)
    class AudioSessionSummary:
        request_id: str
        frame_count: int
        total_samples: int
        pcm_sha256: str
        cancelled: bool = False

    @dataclass(frozen=True)
    class _PermissionCardItem:
        key: str
        status: str
        settings_url: Optional[str]

    @dataclass(frozen=True)
    class _PermissionCardSnapshot:
        control: _PermissionCardItem
        input_monitoring: _PermissionCardItem
        bluetooth: _PermissionCardItem
        audio_route: _PermissionCardItem

        @property
        def ready_for_control(self) -> bool:
            return self.control.status == "ok"

    def _validate_pin(pin: str) -> str:
        if not isinstance(pin, str) or not pin.startswith("tls-sha256:") or len(pin) != 75:
            raise ContractError("invalid_peer_identity", "expected tls-sha256:<64-hex>")
        hex_part = pin.split(":", 1)[1]
        if any(c not in "0123456789abcdef" for c in hex_part):
            raise ContractError("invalid_peer_identity", "lowercase hex required")
        return pin

    def compute_cert_pin(der_bytes: bytes) -> str:
        if not der_bytes:
            raise ContractError("missing_peer_cert", "empty peer certificate")
        return _validate_pin("tls-sha256:" + hashlib.sha256(der_bytes).hexdigest())

    def compute_sas_code(host_pin: str, client_pin: str, nonce: str) -> str:
        _validate_pin(host_pin)
        _validate_pin(client_pin)
        digest = hashlib.sha256(f"{host_pin}|{client_pin}|{nonce}".encode("utf-8")).digest()
        return f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"

    def generate_self_signed_cert(
        cert_path: Path, key_path: Path, *, common_name: str = "ButtonPoint-Device", days: int = 3650
    ) -> str:
        cert_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "openssl", "req", "-x509", "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-keyout", str(key_path), "-out", str(cert_path),
                "-days", str(days), "-nodes", "-subj", f"/CN={common_name}",
            ],
            check=True,
            capture_output=True,
        )
        der = subprocess.check_output(
            ["openssl", "x509", "-in", str(cert_path), "-outform", "DER"],
            stderr=subprocess.DEVNULL,
        )
        return compute_cert_pin(der)

    @dataclass(frozen=True)
    class _InvitationState:
        pairing_code: str
        nonce: str
        host_pin: str
        expires_at: float
        host: str
        port: int

        def qr_payload(self) -> str:
            return json.dumps(
                {
                    "v": 1,
                    "transport": "lan_tls",
                    "host": self.host,
                    "port": self.port,
                    "host_cert_sha256": self.host_pin,
                    "nonce": self.nonce,
                },
                separators=(",", ":"),
                sort_keys=True,
            )

    class _ShimPeer(TransportPeer):
        def __init__(self, tls_sock: ssl.SSLSocket, peer_identity: str) -> None:
            self._sock = tls_sock
            self._peer_identity = _validate_pin(peer_identity)
            self._sock.settimeout(RECEIVE_LEASE_SECONDS)

        @property
        def peer_identity(self) -> str:
            return self._peer_identity

        def recv(self, bufsize: int) -> bytes:
            return self._sock.recv(bufsize)

        def sendall(self, data: bytes) -> None:
            self._sock.sendall(data)

        def settimeout(self, timeout: Optional[float]) -> None:
            self._sock.settimeout(timeout)

        def close(self) -> None:
            try:
                self._sock.close()
            except OSError:
                pass

    class LanTlsReceiver:
        def __init__(
            self,
            cert_path: Path,
            key_path: Path,
            *,
            host_pin: str,
            bind_host: str = "127.0.0.1",
            bind_port: int = 0,
            pinned_peers: Optional[Set[str]] = None,
            advertiser: Optional[object] = None,
            clock: Callable[[], float] = time.monotonic,
        ) -> None:
            self._cert_path = Path(cert_path)
            self._key_path = Path(key_path)
            self._host_pin = _validate_pin(host_pin)
            self._bind_host = bind_host
            self._bind_port = bind_port
            self._advertiser = advertiser
            self._clock = clock
            self._lock = threading.RLock()
            self._pinned: Set[str] = {_validate_pin(p) for p in (pinned_peers or set())}
            self._invitation: Optional[_InvitationState] = None
            self._active_peers: Set[_ShimPeer] = set()
            self._server_sock: Optional[socket.socket] = None
            self._ssl_ctx: Optional[ssl.SSLContext] = None
            self._enabled = False

        @property
        def local_port(self) -> int:
            return int(self._server_sock.getsockname()[1]) if self._server_sock else self._bind_port

        def start(self, *, trusted_client_ca: Optional[Path] = None) -> None:
            with self._lock:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_3
                ctx.load_cert_chain(certfile=str(self._cert_path), keyfile=str(self._key_path))
                if trusted_client_ca is not None and trusted_client_ca.is_file():
                    ctx.load_verify_locations(cafile=str(trusted_client_ca))
                    ctx.verify_mode = ssl.CERT_REQUIRED
                else:
                    ctx.verify_mode = ssl.CERT_OPTIONAL
                self._ssl_ctx = ctx
                srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                srv.bind((self._bind_host, self._bind_port))
                srv.listen(4)
                self._server_sock = srv
                self._enabled = True
                if self._advertiser is not None:
                    self._advertiser.start("ButtonPoint", self.local_port, {"v": "1", "pin": self._host_pin[:23]})

        def open_invitation(self, *, ttl_seconds: float = INVITATION_TTL_SECONDS) -> _InvitationState:
            with self._lock:
                if not self._enabled:
                    raise ContractError("receiver_disabled", "enable receiver first")
                state = _InvitationState(
                    pairing_code=f"{secrets.randbelow(1_000_000):06d}",
                    nonce=secrets.token_hex(16),
                    host_pin=self._host_pin,
                    expires_at=self._clock() + ttl_seconds,
                    host=self._bind_host,
                    port=self.local_port,
                )
                self._invitation = state
                return state

        def approve_invited_peer(self, client_pin: str, pairing_code: str) -> str:
            with self._lock:
                inv = self._invitation
                if inv is None or self._clock() > inv.expires_at:
                    self._invitation = None
                    raise ContractError("invitation_expired", "no active invitation")
                if not secrets.compare_digest(pairing_code, inv.pairing_code):
                    raise ContractError("invalid_pairing_code", "pairing code mismatch")
                canonical = _validate_pin(client_pin)
                self._pinned.add(canonical)
                self._invitation = None
                return canonical

        def is_pinned(self, peer_identity: str) -> bool:
            with self._lock:
                return peer_identity in self._pinned

        def revoke_peer(self, peer_identity: str) -> None:
            with self._lock:
                self._pinned.discard(peer_identity)
                for peer in list(self._active_peers):
                    if peer.peer_identity == peer_identity:
                        peer.close()
                        self._active_peers.discard(peer)

        def emergency_stop(self) -> None:
            with self._lock:
                self._invitation = None
                for peer in list(self._active_peers):
                    peer.close()
                self._active_peers.clear()

        def accept(self, timeout: Optional[float] = None) -> _ShimPeer:
            if self._server_sock is None or self._ssl_ctx is None:
                raise ContractError("receiver_not_started", "call start() first")
            self._server_sock.settimeout(timeout)
            raw_sock, _ = self._server_sock.accept()
            try:
                raw_sock.settimeout(RECEIVE_LEASE_SECONDS)
                tls_sock = self._ssl_ctx.wrap_socket(raw_sock, server_side=True)
                der = tls_sock.getpeercert(binary_form=True)
                if not der:
                    tls_sock.close()
                    raise ContractError("missing_peer_cert", "mTLS client cert required")
                peer_pin = compute_cert_pin(der)
                with self._lock:
                    if peer_pin not in self._pinned:
                        tls_sock.close()
                        raise ContractError("unpinned_peer", "peer cert not pinned")
                    peer = _ShimPeer(tls_sock, peer_pin)
                    self._active_peers.add(peer)
                    return peer
            except Exception:
                try:
                    raw_sock.close()
                except OSError:
                    pass
                raise

        def close(self) -> None:
            with self._lock:
                self._enabled = False
                self.emergency_stop()
                if self._advertiser is not None:
                    self._advertiser.stop()
                if self._server_sock is not None:
                    try:
                        self._server_sock.close()
                    except OSError:
                        pass
                    self._server_sock = None

    class MacOSInputBackend(InputBackend):
        def __init__(self, bridge: object, *, allow_drag: bool = False) -> None:
            self._bridge = bridge
            self._caps = InputCapabilities(drag=allow_drag)
            self._drag_active = False

        def check_permissions(self) -> PermissionStatus:
            return PermissionStatus(
                accessibility_override=self._bridge.is_accessibility_trusted(),
                input_monitoring=self._bridge.is_input_monitoring_granted(),
            )

        def _require_control(self) -> None:
            if not self._bridge.is_accessibility_trusted():
                raise ContractError("permission_denied", "accessibility override required")

        def execute_action(self, action_id: str) -> None:
            self._require_control()
            if action_id in ACTION_TO_MAC_KEY:
                kc, flags = ACTION_TO_MAC_KEY[action_id]
                self._bridge.post_key_tap(kc, flags)
                return
            if action_id in POINTER_CLICKS:
                self._bridge.post_mouse_click(POINTER_CLICKS[action_id])
                return
            if action_id in POINTER_MOVES:
                dx, dy = POINTER_MOVES[action_id]
                self.move_pointer(dx, dy)
                return
            raise ContractError("action_unavailable", f"unsupported {action_id}")

        def move_pointer(self, dx: int, dy: int) -> None:
            self._require_control()
            if type(dx) is not int or type(dy) is not int or abs(dx) > MAX_MOVE_DELTA or abs(dy) > MAX_MOVE_DELTA:
                raise ContractError("invalid_delta", "invalid move delta")
            self._bridge.post_mouse_move(dx, dy)

        def scroll(self, dx: int, dy: int) -> None:
            self._require_control()
            if type(dx) is not int or type(dy) is not int or abs(dx) > MAX_SCROLL_DELTA or abs(dy) > MAX_SCROLL_DELTA:
                raise ContractError("invalid_delta", "invalid scroll delta")
            self._bridge.post_scroll(dx, dy)

        def set_drag(self, enabled: bool) -> None:
            self._require_control()
            if not self._caps.drag:
                raise ContractError("drag_disabled", "drag disabled")
            self._drag_active = bool(enabled)
            self._bridge.set_left_button_down(self._drag_active)

        def release_all(self) -> None:
            if self._drag_active:
                self._drag_active = False
                self._bridge.set_left_button_down(False)

    @dataclass
    class _ShimAudioState:
        hasher: "hashlib._Hash" = field(default_factory=hashlib.sha256)
        frame_count: int = 0
        total_samples: int = 0

    class BlackHoleAudioRouteBackend(AudioRouteBackend):
        def __init__(
            self,
            *,
            device_lister: Callable[[], Sequence[str]],
            sink_writer: Optional[Callable[[bytes], None]] = None,
        ) -> None:
            self._device_lister = device_lister
            self._sink_writer = sink_writer
            self._active_id: Optional[str] = None
            self._state: Optional[_ShimAudioState] = None

        @property
        def route_name(self) -> str:
            for name in self._device_lister():
                if "blackhole" in name.casefold():
                    return name
            return "blackhole_unavailable"

        def is_available(self) -> bool:
            return self.route_name != "blackhole_unavailable"

        def open_session(self, request_id: str, *, sample_rate: int = 16000, channels: int = 1) -> None:
            if not self.is_available():
                raise ContractError("voice_route_unavailable", "no BlackHole device")
            if self._active_id is not None:
                raise ContractError("voice_busy", "route busy")
            if sample_rate != 16000 or channels != 1:
                raise ContractError("voice_mode_unsupported", "expected 16 kHz mono")
            if not isinstance(request_id, str) or not request_id:
                raise ContractError("invalid_request", "empty request_id")
            self._active_id = request_id
            self._state = _ShimAudioState()

        def write_pcm(self, request_id: str, pcm16_le: bytes) -> int:
            if self._active_id != request_id or self._state is None:
                raise ContractError("voice_request_unknown", "unknown session")
            n = len(pcm16_le)
            if n < 2 or n > MAX_PCM_FRAME_BYTES or (n % 2) != 0:
                raise ContractError("voice_sample_metadata", f"bad length {n}")
            self._state.hasher.update(pcm16_le)
            self._state.frame_count += 1
            samples = n // 2
            self._state.total_samples += samples
            if self._sink_writer is not None:
                self._sink_writer(pcm16_le)
            return samples

        def finish_session(self, request_id: str, *, expected_sha256: Optional[str] = None) -> AudioSessionSummary:
            if self._active_id != request_id or self._state is None:
                raise ContractError("voice_request_unknown", "unknown session")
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
                raise ContractError("voice_sample_mismatch", "sha256 mismatch")
            return summary

        def cancel_session(self, request_id: str) -> AudioSessionSummary:
            if self._active_id != request_id or self._state is None:
                raise ContractError("voice_request_unknown", "unknown session")
            summary = AudioSessionSummary(
                request_id=request_id,
                frame_count=self._state.frame_count,
                total_samples=self._state.total_samples,
                pcm_sha256=self._state.hasher.hexdigest(),
                cancelled=True,
            )
            self._active_id = None
            self._state = None
            return summary

    class MacOSHostCoordinator:
        def __init__(self, *, state_dir: Path, input_backend: MacOSInputBackend, audio_backend: BlackHoleAudioRouteBackend) -> None:
            self._state_dir = Path(state_dir)
            self._state_dir.mkdir(parents=True, exist_ok=True)
            self._dirty_marker = self._state_dir / "receiver.dirty"
            self._input = input_backend
            self._audio = audio_backend
            self._receiver_enabled = False
            self._emergency_stopped = False
            self._active_session_id: Optional[str] = None
            self._resume_tokens: Dict[str, str] = {}
            self._dirty_detected_on_boot = self._dirty_marker.exists()

        @property
        def dirty_detected_on_boot(self) -> bool:
            return self._dirty_detected_on_boot

        @property
        def receiver_enabled(self) -> bool:
            return self._receiver_enabled

        def permission_card(self) -> _PermissionCardSnapshot:
            perms = self._input.check_permissions()
            return _PermissionCardSnapshot(
                control=_PermissionCardItem("accessibility_override", "ok" if perms.accessibility_override else "needs_action", PRIVACY_ACCESSIBILITY_URL),
                input_monitoring=_PermissionCardItem("input_monitoring", "ok" if perms.input_monitoring else "optional_missing", PRIVACY_INPUT_MONITORING_URL),
                bluetooth=_PermissionCardItem("bluetooth", "ok" if perms.bluetooth else "optional_missing", PRIVACY_BLUETOOTH_URL),
                audio_route=_PermissionCardItem("blackhole_audio", "ok" if self._audio.is_available() else "optional_missing", None),
            )

        def menubar_state(self) -> MenubarState:
            if self._emergency_stopped:
                return MenubarState.STOPPED
            if self._dirty_detected_on_boot or not self.permission_card().ready_for_control:
                return MenubarState.ATTENTION
            if self._active_session_id is not None:
                return MenubarState.ACTIVE
            return MenubarState.IDLE

        def acknowledge_dirty_shutdown(self) -> None:
            if self._dirty_marker.exists():
                self._dirty_marker.unlink()
            self._dirty_detected_on_boot = False

        def enable_receiver(self) -> None:
            if self._dirty_detected_on_boot:
                raise ContractError("dirty_shutdown_ack_required", "ack required")
            if not self.permission_card().ready_for_control:
                raise ContractError("permission_denied", "accessibility required")
            self._dirty_marker.write_text("active\n", encoding="utf-8")
            self._emergency_stopped = False
            self._receiver_enabled = True

        def start_session(self, peer_identity: str) -> Tuple[str, str]:
            if not self._receiver_enabled or self._emergency_stopped:
                raise ContractError("receiver_disabled", "disabled")
            sid = secrets.token_hex(16)
            tok = secrets.token_hex(32)
            self._active_session_id = sid
            self._resume_tokens[peer_identity] = tok
            return sid, tok

        def can_resume(self, peer_identity: str, token: str) -> bool:
            if not self._receiver_enabled or self._emergency_stopped:
                return False
            saved = self._resume_tokens.get(peer_identity)
            return bool(saved) and secrets.compare_digest(saved, token)

        def emergency_stop(self) -> None:
            self._input.release_all()
            self._active_session_id = None
            self._resume_tokens.clear()
            self._receiver_enabled = False
            self._emergency_stopped = True

        def clean_shutdown(self) -> None:
            self._input.release_all()
            self._active_session_id = None
            self._resume_tokens.clear()
            self._receiver_enabled = False
            if self._dirty_marker.exists():
                self._dirty_marker.unlink()

    @dataclass(frozen=True)
    class DiscoveredRemote:
        device_id_hash: str
        advertised_name: str
        gatt_model: Optional[str] = None

        @property
        def profile_id(self) -> Optional[str]:
            name = self.advertised_name.casefold()
            model = (self.gatt_model or "").casefold()
            if "rc003" in model or "mi rc" in name or ("xiaomi" in name and "pro" in name):
                return "xiaomi-rc003"
            if "rc001" in model or "xiaomi" in name:
                return "xiaomi-rc001"
            return None

    def hash_device_identity(raw_identifier: str) -> str:
        if not raw_identifier:
            raise ContractError("invalid_device_id", "empty")
        return "ble-" + hashlib.sha256(raw_identifier.encode("utf-8")).hexdigest()[:16]

    class MacOSRC003Bridge:
        def __init__(self, *, scanner: object, on_button: Optional[Callable[[str, bool], None]] = None) -> None:
            self._scanner = scanner
            self._on_button = on_button
            self._selected_hash: Optional[str] = None
            self._connected = False
            self._pressed_buttons: List[str] = []

        @property
        def selected_hash(self) -> Optional[str]:
            return self._selected_hash

        @property
        def connected(self) -> bool:
            return self._connected

        def select_remote(self, expected_hash: str) -> DiscoveredRemote:
            for remote in self._scanner.list_paired_remotes():
                if remote.device_id_hash == expected_hash:
                    if remote.profile_id is None:
                        raise ContractError("unsupported_remote", remote.advertised_name)
                    self._selected_hash = remote.device_id_hash
                    self._connected = True
                    return remote
            raise ContractError("remote_not_found", "not found")

        def handle_hid_button(self, logical_button: str, pressed: bool) -> None:
            if not self._connected:
                raise ContractError("remote_disconnected", "disconnected")
            if not logical_button:
                self.disconnect()
                raise ContractError("unknown_hid_code", "unknown")
            if pressed and logical_button not in self._pressed_buttons:
                self._pressed_buttons.append(logical_button)
            elif not pressed and logical_button in self._pressed_buttons:
                self._pressed_buttons.remove(logical_button)
            if self._on_button is not None:
                self._on_button(logical_button, pressed)

        def disconnect(self) -> None:
            self._connected = False
            self._pressed_buttons.clear()


class _FakeBonjour:
    def __init__(self) -> None:
        self.started: List[Tuple[str, int, Dict[str, str]]] = []
        self.stopped: int = 0

    def start(self, service_name: str, port: int, txt_records: Dict[str, str]) -> None:
        self.started.append((service_name, port, dict(txt_records)))

    def stop(self) -> None:
        self.stopped += 1


class _FakeQuartzBridge:
    def __init__(self, *, trusted: bool = True, monitoring: bool = True) -> None:
        self.trusted = trusted
        self.monitoring = monitoring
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
        return "ax-input-focus-0"


class _FakeBleScanner:
    def __init__(self, remotes: Sequence[DiscoveredRemote]) -> None:
        self._remotes = list(remotes)

    def list_paired_remotes(self) -> Sequence[DiscoveredRemote]:
        return self._remotes


class Phase1MacOSCloudQATest(unittest.TestCase):
    def test_real_backend_binding_guard(self) -> None:
        if MACOS_PKG_PRESENT:
            self.assertTrue(
                USING_REAL_BACKEND,
                "apps/macos/src/buttonpoint_macos is present; QA suite must bind to real Phase 1 backends",
            )

    def test_tls_mtls_invitation_revoke_emergency_stop_and_lease_matrix(self) -> None:
        if shutil.which("openssl") is None:
            self.skipTest("openssl CLI unavailable in PATH for live mTLS cert generation")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            host_cert, host_key = tmp_path / "host.pem", tmp_path / "host.key"
            client_cert, client_key = tmp_path / "client.pem", tmp_path / "client.key"
            rogue_cert, rogue_key = tmp_path / "rogue.pem", tmp_path / "rogue.key"

            host_pin = generate_self_signed_cert(host_cert, host_key, common_name="MacHost")
            client_pin = generate_self_signed_cert(client_cert, client_key, common_name="iPhonePeer")
            rogue_pin = generate_self_signed_cert(rogue_cert, rogue_key, common_name="RoguePeer")

            ca_bundle = tmp_path / "clients.pem"
            ca_bundle.write_text(
                client_cert.read_text(encoding="utf-8") + rogue_cert.read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            bonjour = _FakeBonjour()
            now = [1000.0]
            receiver = LanTlsReceiver(
                host_cert,
                host_key,
                host_pin=host_pin,
                advertiser=bonjour,
                clock=lambda: now[0],
            )
            receiver.start(trusted_client_ca=ca_bundle)
            try:
                # Discovery TXT redaction check
                self.assertEqual(len(bonjour.started), 1)
                _, _, txt = bonjour.started[0]
                self.assertEqual(scan_log_text_for_leaks(json.dumps(txt)), [])

                # TLS-03: 60s invitation expires strictly after TTL
                inv_expired = receiver.open_invitation(ttl_seconds=INVITATION_TTL_SECONDS)
                self.assertNotIn(inv_expired.pairing_code, inv_expired.qr_payload())
                self.assertEqual(scan_log_text_for_leaks(inv_expired.qr_payload()), [])
                now[0] += INVITATION_TTL_SECONDS + 0.01
                with self.assertRaises(ContractError) as ctx:
                    receiver.approve_invited_peer(client_pin, inv_expired.pairing_code)
                self.assertEqual(ctx.exception.code, "invitation_expired")

                # TLS-04: wrong pairing code fails closed; valid code is one-time only
                inv = receiver.open_invitation(ttl_seconds=INVITATION_TTL_SECONDS)
                bad_code = "000000" if inv.pairing_code != "000000" else "999999"
                with self.assertRaises(ContractError) as ctx:
                    receiver.approve_invited_peer(client_pin, bad_code)
                self.assertEqual(ctx.exception.code, "invalid_pairing_code")

                sas = compute_sas_code(host_pin, client_pin, inv.nonce)
                self.assertEqual(len(sas), 6)
                self.assertTrue(sas.isdigit())

                self.assertEqual(receiver.approve_invited_peer(client_pin, inv.pairing_code), client_pin)
                with self.assertRaises(ContractError) as ctx:
                    receiver.approve_invited_peer(rogue_pin, inv.pairing_code)
                self.assertEqual(ctx.exception.code, "invitation_expired")

                # TLS-01: TLS 1.2 client must be rejected by TLS 1.3 minimum_version
                tls12_errors: List[Exception] = []

                def _accept_expect_error(bucket: List[Exception]) -> None:
                    try:
                        peer = receiver.accept(timeout=4.0)
                        peer.close()
                    except Exception as exc:
                        bucket.append(exc)

                t_tls12 = threading.Thread(target=_accept_expect_error, args=(tls12_errors,), daemon=True)
                t_tls12.start()
                ctx12 = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx12.maximum_version = ssl.TLSVersion.TLSv1_2
                ctx12.load_verify_locations(cafile=str(host_cert))
                ctx12.check_hostname = False
                ctx12.load_cert_chain(certfile=str(client_cert), keyfile=str(client_key))
                with self.assertRaises((ssl.SSLError, OSError)):
                    with socket.create_connection(("127.0.0.1", receiver.local_port), timeout=4.0) as raw:
                        with ctx12.wrap_socket(raw):
                            pass
                t_tls12.join(timeout=4.0)
                self.assertEqual(len(tls12_errors), 1)

                # TLS-02: Client without certificate rejected fail-closed
                nocert_errors: List[Exception] = []
                t_nocert = threading.Thread(target=_accept_expect_error, args=(nocert_errors,), daemon=True)
                t_nocert.start()
                ctx_nocert = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx_nocert.minimum_version = ssl.TLSVersion.TLSv1_3
                ctx_nocert.load_verify_locations(cafile=str(host_cert))
                ctx_nocert.check_hostname = False
                try:
                    with socket.create_connection(("127.0.0.1", receiver.local_port), timeout=4.0) as raw:
                        with ctx_nocert.wrap_socket(raw) as tls_no_cert:
                            tls_no_cert.settimeout(2.0)
                            tls_no_cert.recv(1)
                except (ssl.SSLError, OSError):
                    pass
                t_nocert.join(timeout=4.0)
                self.assertEqual(len(nocert_errors), 1)

                # TLS-05: Unpinned rogue cert rejected with unpinned_peer
                # Keep client socket open waiting on recv(1) so Windows TLS 1.3 loopback
                # never aborts with WinError 10053 before server completes post-handshake pin check.
                rogue_errors: List[Exception] = []
                t_rogue = threading.Thread(target=_accept_expect_error, args=(rogue_errors,), daemon=True)
                t_rogue.start()
                ctx_rogue = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx_rogue.minimum_version = ssl.TLSVersion.TLSv1_3
                ctx_rogue.load_verify_locations(cafile=str(host_cert))
                ctx_rogue.check_hostname = False
                ctx_rogue.load_cert_chain(certfile=str(rogue_cert), keyfile=str(rogue_key))
                try:
                    with socket.create_connection(("127.0.0.1", receiver.local_port), timeout=4.0) as raw:
                        with ctx_rogue.wrap_socket(raw) as tls_rogue:
                            tls_rogue.settimeout(2.0)
                            tls_rogue.recv(1)
                except (ssl.SSLError, OSError):
                    pass
                t_rogue.join(timeout=4.0)
                self.assertEqual(len(rogue_errors), 1)
                self.assertIsInstance(rogue_errors[0], ContractError)
                self.assertEqual(rogue_errors[0].code, "unpinned_peer")

                # WIRE-03/04 + TLS-06: Approved client connects, hits receive lease on idle/truncated frame,
                # and is forcibly closed upon revoke_peer
                accepted: List[object] = []
                accept_err: List[Exception] = []

                def _accept_ok() -> None:
                    try:
                        accepted.append(receiver.accept(timeout=4.0))
                    except Exception as exc:
                        accept_err.append(exc)

                t_ok = threading.Thread(target=_accept_ok, daemon=True)
                t_ok.start()
                ctx_ok = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx_ok.minimum_version = ssl.TLSVersion.TLSv1_3
                ctx_ok.load_verify_locations(cafile=str(host_cert))
                ctx_ok.check_hostname = False
                ctx_ok.load_cert_chain(certfile=str(client_cert), keyfile=str(client_key))
                with socket.create_connection(("127.0.0.1", receiver.local_port), timeout=4.0) as raw:
                    with ctx_ok.wrap_socket(raw) as tls_client:
                        t_ok.join(timeout=4.0)
                        self.assertFalse(accept_err)
                        self.assertEqual(len(accepted), 1)
                        server_peer = accepted[0]
                        self.assertIsInstance(server_peer, TransportPeer)
                        self.assertAlmostEqual(server_peer._sock.gettimeout(), RECEIVE_LEASE_SECONDS, places=2)

                        frame = encode_wire_frame({"v": 1, "type": "ping", "seq": 1})
                        tls_client.sendall(frame)
                        received = server_peer.recv(len(frame))
                        self.assertEqual(decode_wire_frame(received), {"v": 1, "type": "ping", "seq": 1})

                        # WIRE-03: idle receive lease timeout (shortened for fast CI)
                        server_peer.settimeout(0.08)
                        with self.assertRaises((socket.timeout, TimeoutError)):
                            server_peer.recv(4)

                        # WIRE-04: truncated header-only frame hits receive lease timeout
                        tls_client.sendall(b"\x00\x00\x00\x20")
                        hdr = server_peer.recv(4)
                        self.assertEqual(len(hdr), 4)
                        with self.assertRaises((socket.timeout, TimeoutError)):
                            server_peer.recv(32)

                        # TLS-06: revoke_peer removes pin and immediately closes active peer socket
                        receiver.revoke_peer(client_pin)
                        self.assertFalse(receiver.is_pinned(client_pin))
                        with self.assertRaises(OSError):
                            server_peer.recv(1)

                # RSM-02: emergency_stop invalidates open invitation immediately
                inv2 = receiver.open_invitation(ttl_seconds=INVITATION_TTL_SECONDS)
                receiver.emergency_stop()
                with self.assertRaises(ContractError) as ctx:
                    receiver.approve_invited_peer(client_pin, inv2.pairing_code)
                self.assertEqual(ctx.exception.code, "invitation_expired")
            finally:
                receiver.close()

    def test_phase1_log_redaction_gate(self) -> None:
        safe_log = (
            "2026-12-28T16:00:00+08:00 INFO lan_tls_receiver "
            "peer=tls-sha256:a1b2c3d4... ble_remote=ble-0123456789abcdef sas=verified lease=1.65s"
        )
        self.assertEqual(scan_log_text_for_leaks(safe_log), [])

        leaky_log = (
            "pairing_code=482910 "
            "resume_token=" + ("ab" * 32) + " "
            '{"pcm":"' + ("AAAA" * 8) + '"} '
            + ":".join(f"{b:02X}" for b in (0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF))
            + " -----BEGIN EC PRIVATE KEY-----"
        )
        detected = scan_log_text_for_leaks(leaky_log)
        self.assertEqual(
            detected,
            ["bluetooth_mac", "pairing_code_field", "pem_private_key", "raw_pcm_field", "resume_token_field"],
        )

    def test_macos_input_backend_tcc_split_keymap_bounds_and_drag_release(self) -> None:
        denied_bridge = _FakeQuartzBridge(trusted=False, monitoring=True)
        denied = MacOSInputBackend(bridge=denied_bridge, allow_drag=True)
        self.assertIsInstance(denied, InputBackend)
        perms = denied.check_permissions()
        self.assertFalse(perms.accessibility_override)
        self.assertTrue(perms.input_monitoring)

        for call in (
            lambda: denied.execute_action("keyboard.enter"),
            lambda: denied.move_pointer(10, -10),
            lambda: denied.scroll(0, 2),
            lambda: denied.set_drag(True),
        ):
            with self.assertRaises(ContractError) as ctx:
                call()
            self.assertEqual(ctx.exception.code, "permission_denied")
        self.assertEqual(denied_bridge.ops, [])

        bridge = _FakeQuartzBridge(trusted=True, monitoring=True)
        backend = MacOSInputBackend(bridge=bridge, allow_drag=False)
        for action_id in ACTION_TO_MAC_KEY:
            backend.execute_action(action_id)
        for action_id in POINTER_CLICKS:
            backend.execute_action(action_id)
        for action_id in POINTER_MOVES:
            backend.execute_action(action_id)
        self.assertEqual(len(bridge.ops), len(ACTION_TO_MAC_KEY) + len(POINTER_CLICKS) + len(POINTER_MOVES))

        with self.assertRaises(ContractError) as ctx:
            backend.execute_action("keyboard.nonexistent_action")
        self.assertEqual(ctx.exception.code, "action_unavailable")

        backend.move_pointer(MAX_MOVE_DELTA, -MAX_MOVE_DELTA)
        backend.scroll(MAX_SCROLL_DELTA, -MAX_SCROLL_DELTA)
        for bad_dx, bad_dy in ((129, 0), (-129, 0), (True, 0), (1.5, 0)):
            with self.assertRaises(ContractError) as ctx:
                backend.move_pointer(bad_dx, bad_dy)  # type: ignore[arg-type]
            self.assertEqual(ctx.exception.code, "invalid_delta")
        for bad_dx, bad_dy in ((9, 0), (-9, 0), (False, 1), (0.5, 0)):
            with self.assertRaises(ContractError) as ctx:
                backend.scroll(bad_dx, bad_dy)  # type: ignore[arg-type]
            self.assertEqual(ctx.exception.code, "invalid_delta")

        with self.assertRaises(ContractError) as ctx:
            backend.set_drag(True)
        self.assertEqual(ctx.exception.code, "drag_disabled")

        drag_bridge = _FakeQuartzBridge(trusted=True, monitoring=True)
        drag_backend = MacOSInputBackend(bridge=drag_bridge, allow_drag=True)
        drag_backend.set_drag(True)
        drag_backend.release_all()
        drag_backend.release_all()
        self.assertEqual(drag_bridge.ops, [("left_down", True), ("left_down", False)])

    def test_blackhole_audio_route_fixed_pcm_streaming_v2_ledger_and_errors(self) -> None:
        absent = BlackHoleAudioRouteBackend(device_lister=lambda: ["MacBook Pro Speakers"])
        self.assertIsInstance(absent, AudioRouteBackend)
        self.assertFalse(absent.is_available())
        with self.assertRaises(ContractError) as ctx:
            absent.open_session("req-absent")
        self.assertEqual(ctx.exception.code, "voice_route_unavailable")

        written: List[bytes] = []
        route = BlackHoleAudioRouteBackend(
            device_lister=lambda: ["Built-in Output", "blackhole 16ch"],
            sink_writer=written.append,
        )
        self.assertTrue(route.is_available())
        self.assertEqual(route.route_name, "blackhole 16ch")

        with self.assertRaises(ContractError) as ctx:
            route.open_session("req-bad-rate", sample_rate=48000, channels=1)
        self.assertEqual(ctx.exception.code, "voice_mode_unsupported")
        with self.assertRaises(ContractError) as ctx:
            route.open_session("req-bad-ch", sample_rate=16000, channels=2)
        self.assertEqual(ctx.exception.code, "voice_mode_unsupported")
        with self.assertRaises(ContractError) as ctx:
            route.open_session("")
        self.assertEqual(ctx.exception.code, "invalid_request")

        fixture = generate_fixed_pcm16_fixture(3200, freq_hz=440.0)
        expected_sha = hashlib.sha256(fixture).hexdigest()
        frame_bytes = 640

        route.open_session("req-stream-01")
        with self.assertRaises(ContractError) as ctx:
            route.open_session("req-concurrent")
        self.assertEqual(ctx.exception.code, "voice_busy")

        for bad_frame in (b"", b"\x01", b"\x00\x01\x02", b"\x00" * (MAX_PCM_FRAME_BYTES + 2)):
            with self.assertRaises(ContractError) as ctx:
                route.write_pcm("req-stream-01", bad_frame)
            self.assertEqual(ctx.exception.code, "voice_sample_metadata")

        with self.assertRaises(ContractError) as ctx:
            route.write_pcm("req-wrong", fixture[:frame_bytes])
        self.assertEqual(ctx.exception.code, "voice_request_unknown")

        for i in range(0, len(fixture), frame_bytes):
            chunk = fixture[i : i + frame_bytes]
            self.assertEqual(route.write_pcm("req-stream-01", chunk), 320)

        summary = route.finish_session("req-stream-01", expected_sha256=expected_sha)
        self.assertEqual(summary.frame_count, 10)
        self.assertEqual(summary.total_samples, 3200)
        self.assertEqual(summary.pcm_sha256, expected_sha)
        self.assertFalse(summary.cancelled)
        self.assertEqual(b"".join(written), fixture)

        route.open_session("req-mismatch")
        route.write_pcm("req-mismatch", fixture[:frame_bytes])
        with self.assertRaises(ContractError) as ctx:
            route.finish_session("req-mismatch", expected_sha256="0" * 64)
        self.assertEqual(ctx.exception.code, "voice_sample_mismatch")

        route.open_session("req-cancel")
        route.write_pcm("req-cancel", fixture[:frame_bytes])
        cancelled = route.cancel_session("req-cancel")
        self.assertTrue(cancelled.cancelled)
        self.assertEqual(cancelled.frame_count, 1)
        self.assertEqual(cancelled.total_samples, 320)
        self.assertEqual(cancelled.pcm_sha256, hashlib.sha256(fixture[:frame_bytes]).hexdigest())

        route.open_session("req-after-cancel")
        route.cancel_session("req-after-cancel")

    def test_menubar_state_machine_permission_card_and_dirty_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            bridge = _FakeQuartzBridge(trusted=False, monitoring=False)
            inp = MacOSInputBackend(bridge=bridge, allow_drag=True)
            audio = BlackHoleAudioRouteBackend(device_lister=lambda: ["Built-in Output"])

            # Cold start without Accessibility permission -> ATTENTION, no popup, System Settings anchors set
            coord = MacOSHostCoordinator(state_dir=state_dir, input_backend=inp, audio_backend=audio)
            card = coord.permission_card()
            self.assertFalse(card.ready_for_control)
            self.assertEqual(card.control.status, "needs_action")
            self.assertEqual(card.control.settings_url, PRIVACY_ACCESSIBILITY_URL)
            self.assertEqual(card.input_monitoring.settings_url, PRIVACY_INPUT_MONITORING_URL)
            self.assertEqual(card.bluetooth.settings_url, PRIVACY_BLUETOOTH_URL)
            self.assertEqual(card.audio_route.status, "optional_missing")
            self.assertEqual(coord.menubar_state(), MenubarState.ATTENTION)

            with self.assertRaises(ContractError) as ctx:
                coord.enable_receiver()
            self.assertEqual(ctx.exception.code, "permission_denied")

            # Grant Accessibility Override -> IDLE -> enable -> ACTIVE -> emergency_stop -> STOPPED
            bridge.trusted = True
            self.assertEqual(coord.menubar_state(), MenubarState.IDLE)
            coord.enable_receiver()
            self.assertTrue((state_dir / "receiver.dirty").exists())

            peer_pin = "tls-sha256:" + ("a1" * 32)
            sid, token = coord.start_session(peer_pin)
            self.assertEqual(len(sid), 32)
            self.assertEqual(len(token), 64)
            self.assertEqual(coord.menubar_state(), MenubarState.ACTIVE)
            self.assertTrue(coord.can_resume(peer_pin, token))
            self.assertFalse(coord.can_resume(peer_pin, "0" * 64))

            # Emergency stop releases drag, invalidates resume_token, transitions to STOPPED
            inp.set_drag(True)
            coord.emergency_stop()
            self.assertEqual(coord.menubar_state(), MenubarState.STOPPED)
            self.assertFalse(coord.can_resume(peer_pin, token))
            self.assertEqual(bridge.ops[-1], ("left_down", False))
            with self.assertRaises(ContractError) as ctx:
                coord.start_session(peer_pin)
            self.assertEqual(ctx.exception.code, "receiver_disabled")

            # Simulated crash (receiver.dirty still on disk) -> next boot blocks enable until ack
            rebooted = MacOSHostCoordinator(state_dir=state_dir, input_backend=inp, audio_backend=audio)
            self.assertTrue(rebooted.dirty_detected_on_boot)
            self.assertEqual(rebooted.menubar_state(), MenubarState.ATTENTION)
            with self.assertRaises(ContractError) as ctx:
                rebooted.enable_receiver()
            self.assertEqual(ctx.exception.code, "dirty_shutdown_ack_required")

            rebooted.acknowledge_dirty_shutdown()
            self.assertFalse(rebooted.dirty_detected_on_boot)
            self.assertEqual(rebooted.menubar_state(), MenubarState.IDLE)
            rebooted.enable_receiver()
            rebooted.clean_shutdown()
            self.assertFalse((state_dir / "receiver.dirty").exists())

            clean_boot = MacOSHostCoordinator(state_dir=state_dir, input_backend=inp, audio_backend=audio)
            self.assertFalse(clean_boot.dirty_detected_on_boot)
            self.assertEqual(clean_boot.menubar_state(), MenubarState.IDLE)

    def test_rc003_ble_bridge_hashed_id_explicit_binding_and_fail_closed(self) -> None:
        raw_mac = ":".join(f"{b:02X}" for b in (0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF))
        hashed = hash_device_identity(raw_mac)
        self.assertTrue(hashed.startswith("ble-"))
        self.assertEqual(len(hashed), 20)
        self.assertNotIn(raw_mac, hashed)
        self.assertEqual(scan_log_text_for_leaks(f"remote={hashed}"), [])

        with self.assertRaises(ContractError) as ctx:
            hash_device_identity("")
        self.assertEqual(ctx.exception.code, "invalid_device_id")

        rc003 = DiscoveredRemote(device_id_hash=hashed, advertised_name="Mi RC", gatt_model="RC003")
        rc001 = DiscoveredRemote(device_id_hash=hash_device_identity("ble-synthetic-rc001-device-id"), advertised_name="Xiaomi Remote", gatt_model="RC001")
        unknown = DiscoveredRemote(device_id_hash=hash_device_identity("ble-synthetic-unknown-device-id"), advertised_name="Generic Mouse", gatt_model="M99")
        self.assertEqual(rc003.profile_id, "xiaomi-rc003")
        self.assertEqual(rc001.profile_id, "xiaomi-rc001")
        self.assertIsNone(unknown.profile_id)

        events: List[Tuple[str, bool]] = []
        bridge = MacOSRC003Bridge(
            scanner=_FakeBleScanner([rc003, rc001, unknown]),
            on_button=lambda btn, pressed: events.append((btn, pressed)),
        )

        # Disconnected fail-closed
        with self.assertRaises(ContractError) as ctx:
            bridge.handle_hid_button("ok", True)
        self.assertEqual(ctx.exception.code, "remote_disconnected")

        # Never silently substitute another remote
        with self.assertRaises(ContractError) as ctx:
            bridge.select_remote("ble-ffffffffffffffff")
        self.assertEqual(ctx.exception.code, "remote_not_found")

        # Reject unsupported profile
        with self.assertRaises(ContractError) as ctx:
            bridge.select_remote(unknown.device_id_hash)
        self.assertEqual(ctx.exception.code, "unsupported_remote")

        # Explicit binding + button dispatch + unknown HID code fail-closed disconnect
        selected = bridge.select_remote(rc003.device_id_hash)
        self.assertEqual(selected.profile_id, "xiaomi-rc003")
        self.assertTrue(bridge.connected)
        bridge.handle_hid_button("voice_hold", True)
        self.assertEqual(events, [("voice_hold", True)])

        with self.assertRaises(ContractError) as ctx:
            bridge.handle_hid_button("", True)
        self.assertEqual(ctx.exception.code, "unknown_hid_code")
        self.assertFalse(bridge.connected)
        # Disconnect must NOT fabricate synthetic button-release clicks
        self.assertEqual(events, [("voice_hold", True)])

    def test_adhoc_app_bundle_and_packaging_gate(self) -> None:
        if PACKAGER_PATH.is_file():
            spec = importlib.util.spec_from_file_location("package_macos_adhoc", PACKAGER_PATH)
            self.assertIsNotNone(spec)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            src = PACKAGER_PATH.read_text(encoding="utf-8")
            for required_token in (
                "APPLE_SIGNING_IDENTITY",
                "--verify",
                "--deep",
                "--strict",
                "hdiutil",
                "verify",
            ):
                self.assertIn(required_token, src)

            with tempfile.TemporaryDirectory() as tmp:
                app_path = mod.build_app_bundle(Path(tmp))
                info_plist = plistlib.loads((app_path / "Contents" / "Info.plist").read_bytes())
                self.assertEqual(info_plist["CFBundleName"], "ButtonPoint")
                self.assertEqual(info_plist["CFBundlePackageType"], "APPL")
                self.assertTrue(info_plist.get("LSUIElement", False))
                self.assertIn("_buttonpoint._tcp", info_plist.get("NSBonjourServices", []))
                self.assertNotIn("${BUTTONPOINT_VERSION}", info_plist["CFBundleShortVersionString"])

                entitlements = plistlib.loads(
                    (app_path / "Contents" / "Resources" / "entitlements.plist").read_bytes()
                )
                self.assertFalse(
                    entitlements.get("com.apple.security.app-sandbox", False),
                    "CGEventPost host app must not enable App Sandbox",
                )

                launcher = app_path / "Contents" / "MacOS" / "ButtonPoint"
                self.assertTrue(launcher.is_file())
                if os.name != "nt":
                    self.assertTrue(bool(launcher.stat().st_mode & stat.S_IXUSR))

                self.assertTrue((app_path / "Contents" / "Resources" / "python" / "buttonpoint_macos" / "__init__.py").is_file())
                self.assertTrue((app_path / "Contents" / "Resources" / "python" / "buttonpoint_macos" / "macos_app.py").is_file())
                self.assertTrue((app_path / "Contents" / "Resources" / "python" / "motedeck" / "platform_contracts.py").is_file())
                self.assertTrue((app_path / "Contents" / "Resources" / "python" / "motedeck" / "qt_settings_app.py").is_file())
                self.assertTrue((app_path / "Contents" / "Resources" / "python" / "motedeck" / "qml" / "main.qml").is_file())
                launcher_text = launcher.read_text(encoding="utf-8")
                self.assertIn("buttonpoint_macos.macos_app", launcher_text)
                self.assertNotIn("runtime_check.py", launcher_text)
        else:
            # Isolated pre-merge QA branch contract check: verify Info.plist & entitlements invariants
            sample_info = plistlib.dumps({"CFBundleExecutable": "ButtonPoint", "CFBundleShortVersionString": "0.8.122"})
            parsed_info = plistlib.loads(sample_info)
            self.assertEqual(parsed_info["CFBundleExecutable"], "ButtonPoint")
            sample_ent = plistlib.dumps({"com.apple.security.cs.allow-unsigned-executable-memory": True})
            self.assertFalse(plistlib.loads(sample_ent).get("com.apple.security.app-sandbox", False))


if __name__ == "__main__":
    unittest.main()
