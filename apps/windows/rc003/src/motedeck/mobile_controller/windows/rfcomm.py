"""Windows-only Bluetooth Classic listener. No TCP, BLE or insecure fallback.

The CPython socket owns the Winsock handle. ctypes reads its connected peer
and publishes/deletes its SDP record. Device-address provenance is
the accepted transport, not a field in an application message. The caller must
still authorize that device/session before permitting input.

Microsoft SDK: ws2bth.h and winsock2.h. See:
https://learn.microsoft.com/windows/win32/bluetooth/bluetooth-and-socket-options
https://learn.microsoft.com/windows/win32/bluetooth/bluetooth-and-wsaqueryset-for-set-service
https://learn.microsoft.com/windows/win32/bluetooth/bluetooth-and-wsasetservice
"""
from __future__ import annotations

import ctypes as C
import logging
import math
import re
import socket
import sys
import threading
import time
import uuid


SERVICE_UUID = "34887e25-a743-4d02-84c3-19f19d8cca32"
LOG = logging.getLogger(__name__)
# Windows SDK values, not BlueZ rfcomm constants. CPython setsockopt expects
# a signed C int for optname, including for unsigned high-bit SDK macros.
_AF_BTH, _NS_BTH, _RFCOMM = 32, 16, 3
_AUTHENTICATE = C.c_int32(0x80000001).value
_ENCRYPT = 2
_PORT_ANY = 0xFFFFFFFF
_REGISTER, _DELETE = 0, 2
_ADDRESS_OCTETS = 6
_UNASSIGNED_ADDRESS = 0
_BROADCAST_ADDRESS = (1 << (8 * _ADDRESS_OCTETS)) - 1
_BIND_ANY = ":".join(("00",) * _ADDRESS_OCTETS)
_MAC = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", re.ASCII)


class _GUID(C.Structure):
    _fields_ = [("Data1", C.c_uint32), ("Data2", C.c_uint16),
                ("Data3", C.c_uint16), ("Data4", C.c_ubyte * 8)]


class _SockaddrBth(C.Structure):
    # ws2bth.h uses pshpack1; don't pack the outer Winsock structures.
    _pack_ = 1
    _fields_ = [("family", C.c_uint16), ("btAddr", C.c_uint64),
                ("serviceClassId", _GUID), ("port", C.c_uint32)]


class _SocketAddress(C.Structure):
    _fields_ = [("lpSockaddr", C.POINTER(_SockaddrBth)), ("length", C.c_int32)]


class _CsAddr(C.Structure):
    _fields_ = [("LocalAddr", _SocketAddress), ("RemoteAddr", _SocketAddress),
                ("iSocketType", C.c_int32), ("iProtocol", C.c_int32)]


class _Query(C.Structure):  # WSAQUERYSETW, SDK field order / native alignment.
    _fields_ = [
        ("dwSize", C.c_uint32), ("lpszServiceInstanceName", C.c_wchar_p),
        ("lpServiceClassId", C.POINTER(_GUID)), ("lpVersion", C.c_void_p),
        ("lpszComment", C.c_wchar_p), ("dwNameSpace", C.c_uint32),
        ("lpNSProviderId", C.c_void_p), ("lpszContext", C.c_wchar_p),
        ("dwNumberOfProtocols", C.c_uint32), ("lpafpProtocols", C.c_void_p),
        ("lpszQueryString", C.c_wchar_p), ("dwNumberOfCsAddrs", C.c_uint32),
        ("lpcsaBuffer", C.POINTER(_CsAddr)), ("dwOutputFlags", C.c_uint32),
        ("lpBlob", C.c_void_p),
    ]


def _endpoint_address(endpoint, *, peer: bool) -> str:
    if (not isinstance(endpoint, tuple) or len(endpoint) != 2
            or not isinstance(endpoint[0], str) or not _MAC.fullmatch(endpoint[0])):
        raise OSError("Invalid RFCOMM address from Windows")
    addr = endpoint[0].upper()
    if peer and int(addr.replace(":", ""), 16) in (_UNASSIGNED_ADDRESS, _BROADCAST_ADDRESS):
        raise OSError("Missing usable peer Bluetooth address")
    return addr


def _connected_peer_address(conn: socket.socket) -> int:
    # Query Winsock directly. CPython's address decoder can reject the accepted
    # RFCOMM socket even when accept() returned a valid Bluetooth endpoint.
    dll = C.WinDLL("Ws2_32.dll")
    query = dll.getpeername
    query.argtypes = (C.c_size_t, C.POINTER(_SockaddrBth), C.POINTER(C.c_int))
    query.restype = C.c_int
    last_error = dll.WSAGetLastError
    last_error.argtypes = ()
    last_error.restype = C.c_int
    peer = _SockaddrBth()
    length = C.c_int(C.sizeof(peer))
    if query(conn.fileno(), C.byref(peer), C.byref(length)) != 0:
        raise C.WinError(last_error())
    if length.value != C.sizeof(peer) or peer.family != _AF_BTH:
        raise OSError("Invalid connected Bluetooth peer address from Winsock")
    return peer.btAddr


class _Advertisement:
    """Keep record, GUID, strings and bound channel alive for paired DELETE."""

    def __init__(self, service_id: uuid.UUID, endpoint):
        addr = _endpoint_address(endpoint, peer=False)
        channel = endpoint[1]
        if type(channel) is not int or not 1 <= channel <= 30:
            raise OSError("Windows did not allocate a valid RFCOMM channel")
        self.guid = _GUID.from_buffer_copy(service_id.bytes_le)
        self.bound = _SockaddrBth(family=_AF_BTH, btAddr=int(addr.replace(":", ""), 16),
                                  port=channel)
        sa = _SocketAddress(C.pointer(self.bound), C.sizeof(self.bound))
        self.cs = _CsAddr(sa, sa, socket.SOCK_STREAM, _RFCOMM)
        self.query = _Query(dwSize=C.sizeof(_Query), lpszServiceInstanceName="ButtonPoint Mobile",
                            lpServiceClassId=C.pointer(self.guid), dwNameSpace=_NS_BTH,
                            dwNumberOfCsAddrs=1, lpcsaBuffer=C.pointer(self.cs))
        self.dll = C.WinDLL("Ws2_32.dll", use_last_error=True)
        self.set_service = self.dll.WSASetServiceW
        self.set_service.argtypes = (C.POINTER(_Query), C.c_int32, C.c_uint32)
        self.set_service.restype = C.c_int32
        self.get_error = self.dll.WSAGetLastError
        self.get_error.argtypes = ()
        self.get_error.restype = C.c_int32

    def change(self, operation: int) -> None:
        if self.set_service(C.byref(self.query), operation, 0) != 0:
            raise C.WinError(self.get_error())


def _new_listener_socket() -> socket.socket:
    if sys.platform != "win32":
        raise OSError("ButtonPoint RFCOMM requires Windows desktop Bluetooth Classic")
    if (getattr(socket, "AF_BLUETOOTH", None) != _AF_BTH
            or getattr(socket, "BTPROTO_RFCOMM", None) != _RFCOMM):
        raise OSError("This Windows Python build lacks RFCOMM socket support")
    return socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)


class RFCOMMListener:
    """Single-consumer listener. Idle accept raises TimeoutError (default 0.1s).

    accept returns (blocking socket, uppercase BT address); the caller now owns
    the connection and must set a session I/O timeout and close it. close()
    doesn't revoke already returned connections. It waits for an in-flight
    accept's socket timeout, not any established session. After a failed SDP
    delete, no further accepts are allowed; keep this instance and retry close.
    The bound channel is retained so a retry cannot delete another listener's
    record. Windows also removes this process's records when the process exits.
    """
    def __init__(self, uuid_string: str, *, accept_timeout: float = 0.1):
        self._uuid = uuid.UUID(uuid_string)
        if self._uuid.int == 0:
            raise ValueError("A nonzero service UUID is required")
        if not math.isfinite(accept_timeout) or not 0 < accept_timeout <= 5.0:
            raise ValueError("accept_timeout must be in (0, 5] seconds")
        self._timeout = accept_timeout
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._socket = None
        self._advert = None

    def listen(self) -> RFCOMMListener:
        with self._lock:
            if self._closing.is_set():
                raise OSError("RFCOMM listener is closing or closed")
            if self._socket is not None:
                return self
            sock = _new_listener_socket()
            try:
                # Win32 uses a four-byte ULONG TRUE. These options are
                # SET-only; setting either must succeed *before* accept.
                enabled = (1).to_bytes(4, "little")
                sock.setsockopt(_RFCOMM, _AUTHENTICATE, enabled)
                sock.setsockopt(_RFCOMM, _ENCRYPT, enabled)
                sock.bind((_BIND_ANY, _PORT_ANY))
                sock.listen(1)
                sock.settimeout(self._timeout)
                advert = _Advertisement(self._uuid, sock.getsockname())
                advert.change(_REGISTER)
            except BaseException:
                sock.close()
                raise
            self._socket = sock
            self._advert = advert
            LOG.info("phone rfcomm stage=sdp_listening ns=%d", time.perf_counter_ns())
            return self

    def local_identity(self) -> str:
        """Adapter address for this listener, from the bound socket."""

        with self._lock:
            if self._socket is None:
                raise OSError("RFCOMM listener not accepting")
            return _endpoint_address(self._socket.getsockname(), peer=False).replace(":", "")

    def accept(self) -> tuple[socket.socket, str]:
        with self._lock:
            if self._closing.is_set() or self._socket is None:
                raise OSError("RFCOMM listener not accepting")
            conn, endpoint = self._socket.accept()
            try:
                addr = _endpoint_address(endpoint, peer=True)
                # Both are OS-provided; never trust a MAC supplied by the app.
                if _connected_peer_address(conn) != int(addr.replace(":", ""), 16):
                    raise OSError("Inconsistent Bluetooth peer identity")
                if self._closing.is_set():
                    raise OSError("RFCOMM listener closing")
                conn.settimeout(None)
                return conn, addr
            except BaseException:
                conn.close()
                raise

    def close(self) -> None:
        self._closing.set()
        with self._lock:
            if self._advert is not None:
                self._advert.change(_DELETE)
                self._advert = None
            if self._socket is not None:
                self._socket.close()
                self._socket = None
                LOG.info("phone rfcomm stage=listener_closed ns=%d", time.perf_counter_ns())
