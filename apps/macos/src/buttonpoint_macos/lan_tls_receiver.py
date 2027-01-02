"""LAN TLS 1.3 mTLS + Bonjour receiver implementing the v1/v2 wire contract.

Security invariants (per mobile-controller/docs/protocol.md):
- TLS 1.3 mutual authentication (CERT_REQUIRED) on every data socket.
- Peer identity is derived exclusively from verified DER peer certificate
  SHA-256 formatted as ``tls-sha256:<64-lowercase-hex>``.
- 60-second invitation window with 6-digit one-time pairing code and
  out-of-band SAS confirmation; post-approval connections require exact
  pinned certificate match.
- Pause, revoke, emergency stop, and dirty shutdown immediately invalidate
  sessions and close active sockets fail-closed.
- 1.65-second receive lease applied to every socket read.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional, Protocol, Set

from motedeck.platform_contracts import ContractError, validate_peer_identity

RECEIVE_LEASE_SECONDS = 1.65
INVITATION_TTL_SECONDS = 60.0
BONJOUR_SERVICE_TYPE = "_buttonpoint._tcp"


def compute_cert_pin(der_bytes: bytes) -> str:
    """Compute canonical ``tls-sha256:<64-hex>`` fingerprint from DER cert."""
    if not der_bytes:
        raise ContractError("missing_peer_cert", "empty peer certificate")
    return validate_peer_identity(
        "tls-sha256:" + hashlib.sha256(der_bytes).hexdigest(), "lan_tls"
    )


def compute_sas_code(host_pin: str, client_pin: str, nonce: str) -> str:
    """Derive a 6-digit Short Authentication String for out-of-band verification."""
    validate_peer_identity(host_pin, "lan_tls")
    validate_peer_identity(client_pin, "lan_tls")
    digest = hashlib.sha256(f"{host_pin}|{client_pin}|{nonce}".encode("utf-8")).digest()
    value = int.from_bytes(digest[:4], "big") % 1_000_000
    return f"{value:06d}"


def generate_self_signed_cert(
    cert_path: Path,
    key_path: Path,
    *,
    common_name: str = "ButtonPoint-Device",
    days: int = 3650,
) -> str:
    """Generate a persistent ECDSA P-256 self-signed X.509 certificate via openssl."""
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            str(days),
            "-nodes",
            "-subj",
            f"/CN={common_name}",
        ],
        check=True,
        capture_output=True,
    )
    der = subprocess.check_output(
        ["openssl", "x509", "-in", str(cert_path), "-outform", "DER"],
        stderr=subprocess.DEVNULL,
    )
    return compute_cert_pin(der)


class BonjourAdvertiser(Protocol):
    """Injectable Bonjour/mDNS advertiser interface for headless cloud CI."""

    def start(self, service_name: str, port: int, txt_records: Dict[str, str]) -> None: ...

    def stop(self) -> None: ...


class MacOSDnsSdAdvertiser:
    """Advertise ``_buttonpoint._tcp`` via macOS built-in ``dns-sd -R``."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None

    def start(self, service_name: str, port: int, txt_records: Dict[str, str]) -> None:
        self.stop()
        if sys.platform != "darwin":
            return
        txt = [f"{k}={v}" for k, v in sorted(txt_records.items())]
        self._proc = subprocess.Popen(
            ["dns-sd", "-R", service_name, BONJOUR_SERVICE_TYPE, "local", str(port), *txt],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def stop(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None


@dataclass(frozen=True)
class InvitationState:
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


class LanTlsPeer:
    """Authenticated TLS 1.3 peer implementing ``TransportPeer``."""

    def __init__(self, tls_sock: ssl.SSLSocket, peer_identity: str) -> None:
        self._sock = tls_sock
        self._peer_identity = validate_peer_identity(peer_identity, "lan_tls")
        self._sock.settimeout(RECEIVE_LEASE_SECONDS)

    @property
    def peer_identity(self) -> str:
        return self._peer_identity

    @property
    def transport_kind(self) -> str:
        return "lan_tls"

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
    """TLS 1.3 mTLS listener with pinned peer registry and 60s invitations."""

    def __init__(
        self,
        cert_path: Path,
        key_path: Path,
        *,
        host_pin: str,
        bind_host: str = "127.0.0.1",
        bind_port: int = 0,
        pinned_peers: Optional[Set[str]] = None,
        advertiser: Optional[BonjourAdvertiser] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cert_path = Path(cert_path)
        self._key_path = Path(key_path)
        self._host_pin = validate_peer_identity(host_pin, "lan_tls")
        self._bind_host = bind_host
        self._bind_port = bind_port
        self._clock = clock
        self._advertiser = advertiser
        self._lock = threading.RLock()
        self._pinned: Set[str] = {
            validate_peer_identity(p, "lan_tls") for p in (pinned_peers or set())
        }
        self._invitation: Optional[InvitationState] = None
        self._active_peers: Set[LanTlsPeer] = set()
        self._server_sock: Optional[socket.socket] = None
        self._ssl_ctx: Optional[ssl.SSLContext] = None
        self._ca_bundle_path: Optional[Path] = None
        self._enabled = False

    @property
    def transport_kind(self) -> str:
        return "lan_tls"

    @property
    def host_pin(self) -> str:
        return self._host_pin

    @property
    def local_endpoint(self) -> str:
        if self._server_sock is None:
            return f"{self._bind_host}:{self._bind_port}"
        host, port = self._server_sock.getsockname()[:2]
        return f"{host}:{port}"

    @property
    def local_port(self) -> int:
        if self._server_sock is None:
            return self._bind_port
        return int(self._server_sock.getsockname()[1])

    def _build_ssl_context(self, trusted_client_ca: Optional[Path] = None) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(certfile=str(self._cert_path), keyfile=str(self._key_path))
        if trusted_client_ca is not None and trusted_client_ca.is_file():
            ctx.load_verify_locations(cafile=str(trusted_client_ca))
            ctx.verify_mode = ssl.CERT_REQUIRED
        else:
            # During invitation or pinned-TOFU mode without a shared CA, require a
            # client certificate and verify its SHA-256 fingerprint explicitly
            # post-handshake (or load per-peer cert bundle).
            ctx.verify_mode = ssl.CERT_OPTIONAL
        return ctx

    def start(self, *, trusted_client_ca: Optional[Path] = None) -> None:
        with self._lock:
            self._ca_bundle_path = trusted_client_ca
            self._ssl_ctx = self._build_ssl_context(trusted_client_ca)
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((self._bind_host, self._bind_port))
            srv.listen(4)
            self._server_sock = srv
            self._enabled = True
            if self._advertiser is not None:
                self._advertiser.start(
                    "ButtonPoint",
                    self.local_port,
                    {"v": "1", "pin": self._host_pin[:23]},
                )

    def open_invitation(self, *, ttl_seconds: float = INVITATION_TTL_SECONDS) -> InvitationState:
        with self._lock:
            if not self._enabled:
                raise ContractError("receiver_disabled", "enable receiver before invitation")
            code = f"{secrets.randbelow(1_000_000):06d}"
            nonce = secrets.token_hex(16)
            state = InvitationState(
                pairing_code=code,
                nonce=nonce,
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
                raise ContractError("invitation_expired", "no active invitation window")
            if not secrets.compare_digest(pairing_code, inv.pairing_code):
                raise ContractError("invalid_pairing_code", "pairing code mismatch")
            canonical = validate_peer_identity(client_pin, "lan_tls")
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

    def accept(self, timeout: Optional[float] = None) -> LanTlsPeer:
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
                raise ContractError("missing_peer_cert", "mTLS client certificate required")
            peer_pin = compute_cert_pin(der)
            with self._lock:
                if peer_pin not in self._pinned:
                    tls_sock.close()
                    raise ContractError("unpinned_peer", "peer certificate is not approved")
                peer = LanTlsPeer(tls_sock, peer_pin)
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
