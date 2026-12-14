"""Connection evidence for WeType dictation, sampled outside the input paths."""

from __future__ import annotations

import ctypes
from collections import deque
from dataclasses import dataclass
from enum import Enum
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class VoiceNetwork(str, Enum):
    ONLINE = "online"
    WEAK = "weak"
    OFFLINE = "offline"
    PORTAL = "portal"
    UNKNOWN = "unknown"

    @property
    def permits_start(self) -> bool:
        return self in (VoiceNetwork.ONLINE, VoiceNetwork.WEAK)


MESSAGES = {
    VoiceNetwork.WEAK: "网络不稳定，微信语音可能延迟",
    VoiceNetwork.OFFLINE: "网络已断开，请联网后重按语音键",
    VoiceNetwork.PORTAL: "当前网络需要登录，请登录后重按语音键",
    VoiceNetwork.UNKNOWN: "暂无法确认网络连接，请稍后重按语音键",
}

@dataclass
class PendingVoiceStart:
    config: dict
    press: object
    ble_generation: int
    slot: int
    send_device_open: bool
    extra_button: str
    deadline: float
    timer: threading.Timer | None = None


START_BUDGET = 0.4
CONTROL_RETRY_DELAY = 0.5
_SAMPLE_INTERVAL = 0.5
_SAMPLE_MAX_AGE = 1.5
_PROBE_MAX_AGE = 25.0
_SLOW_RESPONSE = 0.55
_PROBE_INTERVAL = 0.25
_PROBE_URL = "https://z.weixin.qq.com/"
_INTERNET_MASK = 0x40 | 0x400  # NLM IPv4/IPv6 Internet


class _ConnectivityHint(ctypes.Structure):
    _fields_ = [
        ("level", ctypes.c_int),
        ("cost", ctypes.c_int),
        ("approaching_limit", ctypes.c_ubyte),
        ("over_limit", ctypes.c_ubyte),
        ("roaming", ctypes.c_ubyte),
    ]


def _windows_reports_portal() -> bool:
    try:
        get_hint = ctypes.WinDLL("iphlpapi").GetNetworkConnectivityHint
    except (OSError, AttributeError):  # Windows 10 versions before 2004
        return False
    get_hint.argtypes = (ctypes.POINTER(_ConnectivityHint),)
    get_hint.restype = ctypes.c_ulong
    hint = _ConnectivityHint()
    return get_hint(ctypes.byref(hint)) == 0 and hint.level == 4


def _read_windows_network(manager) -> tuple[VoiceNetwork, tuple]:
    flags = manager.GetConnectivity()
    if flags == 0:
        return VoiceNetwork.OFFLINE, ()
    # Profile names live only in memory, to expire old samples after a switch
    # that kept the same connectivity flags. No name reaches status or logs.
    try:
        profiles = tuple(sorted(network.GetName() for network in manager.GetNetworks(1)))
    except Exception:
        profiles = ()
    if flags & _INTERNET_MASK:
        return VoiceNetwork.ONLINE, profiles
    if _windows_reports_portal():
        return VoiceNetwork.PORTAL, profiles
    return VoiceNetwork.UNKNOWN, profiles


class _ProbeFailure(Enum):
    TRANSPORT = "transport"


_ProbeSample = float | _ProbeFailure | None
_TRANSPORT_ERRORS = (TimeoutError, ConnectionResetError, ConnectionAbortedError)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _probe_latency() -> _ProbeSample:
    """Time a TLS-authenticated request to the public site, not its speech API."""
    started_at = time.monotonic()
    request = Request(_PROBE_URL, method="HEAD")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=1.1) as response:
            status = response.status
    except HTTPError as exc:
        status = exc.code
        exc.close()
    except URLError as exc:
        return _ProbeFailure.TRANSPORT if isinstance(exc.reason, _TRANSPORT_ERRORS) else None
    except _TRANSPORT_ERRORS:
        return _ProbeFailure.TRANSPORT
    except OSError:
        return None
    # The web origin currently answers HEAD with 405. This still proves a
    # round trip to the origin without downloading the page or using cookies.
    if 200 <= status < 300 or status == 405:
        return time.monotonic() - started_at
    return None


def _network_decision(system: VoiceNetwork, samples: tuple[_ProbeSample, ...]) -> VoiceNetwork:
    if system in (VoiceNetwork.OFFLINE, VoiceNetwork.PORTAL):
        return system
    responses = [sample for sample in samples if isinstance(sample, float)]
    failed = samples.count(_ProbeFailure.TRANSPORT)
    slow = sum(sample >= _SLOW_RESPONSE for sample in responses)
    if responses or system is VoiceNetwork.ONLINE:
        return VoiceNetwork.WEAK if failed + slow >= 2 else VoiceNetwork.ONLINE
    return VoiceNetwork.UNKNOWN


class VoiceNetworkMonitor:
    """Sample Windows locally and probe HTTPS only around WeType activity."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._reader: threading.Thread | None = None
        self._prober: threading.Thread | None = None
        self._system = VoiceNetwork.UNKNOWN
        self._profiles: tuple = ()
        self._sample_at = 0.0
        self._generation = 0
        self._probe_requested = False
        self._probe_at = 0.0
        self._samples: deque[_ProbeSample] = deque(maxlen=3)

    def watch(self, *, probe: bool = False) -> None:
        if sys.platform != "win32":
            return
        with self._lock:
            if self._stop.is_set():
                return
            now = time.monotonic()
            expired = not self._probe_at or now - self._probe_at >= _PROBE_MAX_AGE
            if probe and expired and not self._probe_requested:
                self._probe_requested = True
                self._wake.set()
            if self._reader is None:
                reader = threading.Thread(
                    target=self._read_loop, name="wetype-network-status", daemon=True,
                )
                try:
                    reader.start()
                except RuntimeError:
                    return
                self._reader = reader

    def current(self) -> VoiceNetwork:
        with self._lock:
            now = time.monotonic()
            if (self._stop.is_set() or not self._sample_at
                    or now - self._sample_at > _SAMPLE_MAX_AGE):
                return VoiceNetwork.UNKNOWN
            samples = tuple(self._samples) if now - self._probe_at < _PROBE_MAX_AGE else ()
            return _network_decision(self._system, samples)

    def stop(self, timeout: float = 0.2) -> bool:
        with self._lock:
            self._stop.set()
            self._wake.set()
            reader = self._reader
        if reader is not None:
            reader.join(max(0.0, timeout))
        # A stalled resolver can outlive this monitor. Probe callbacks only
        # update this instance's samples and stop publishing after shutdown.
        return reader is None or not reader.is_alive()

    def _read_loop(self) -> None:
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()
        except (ImportError, OSError):
            self._maintain(None)
            return
        try:
            self._maintain(comtypes.client)
        finally:
            comtypes.CoUninitialize()

    def _maintain(self, client) -> None:
        manager = None
        while not self._stop.is_set():
            self._wake.clear()
            state, profiles = VoiceNetwork.UNKNOWN, ()
            if client is not None:
                try:
                    if manager is None:
                        manager = client.CreateObject(
                            "{DCB00C01-570F-4A9B-8D69-199FDBA5723B}", dynamic=True,
                        )
                    state, profiles = _read_windows_network(manager)
                except Exception:
                    manager = None
            self._publish(state, profiles)
            self._wake.wait(_SAMPLE_INTERVAL)

    def _publish(self, state: VoiceNetwork, profiles: tuple) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            now = time.monotonic()
            if ((state, profiles) != (self._system, self._profiles)
                    or (self._sample_at and now - self._sample_at > _SAMPLE_MAX_AGE)):
                had_recent_activity = (
                    self._probe_at and now - self._probe_at < _PROBE_MAX_AGE
                )
                self._generation += 1
                self._probe_at = 0.0
                self._samples.clear()
                self._probe_requested = self._probe_requested or bool(had_recent_activity)
            self._system, self._profiles = state, profiles
            self._sample_at = now
            if (self._probe_requested and state not in (VoiceNetwork.OFFLINE, VoiceNetwork.PORTAL)
                    and (self._prober is None or not self._prober.is_alive())):
                self._probe_requested = False
                self._probe_at = now
                prober = threading.Thread(
                    target=self._probe, args=(self._generation,),
                    name="wetype-network-probe", daemon=True,
                )
                try:
                    prober.start()
                except RuntimeError:
                    return
                self._prober = prober

    def _probe(self, generation: int) -> None:
        for _ in range(3):
            if self._stop.is_set():
                return
            try:
                latency = _probe_latency()
            except (OSError, ValueError):
                latency = None
            with self._lock:
                if self._stop.is_set() or generation != self._generation:
                    return
                self._samples.append(latency)
            if self._stop.wait(_PROBE_INTERVAL):
                return
