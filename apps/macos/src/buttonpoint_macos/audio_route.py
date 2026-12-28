"""macOS BlackHole virtual audio route implementing ``AudioRouteBackend``."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

from motedeck.platform_contracts import (
    AudioSessionSummary,
    ContractError,
    MAX_PCM_FRAME_BYTES,
)

BLACKHOLE_PREFIX = "blackhole"


def list_macos_audio_devices() -> List[str]:
    """Query macOS CoreAudio device names via ``system_profiler`` (headless-safe)."""
    if sys.platform != "darwin":
        return []
    try:
        raw = subprocess.check_output(
            ["system_profiler", "SPAudioDataType", "-json"],
            stderr=subprocess.DEVNULL,
            timeout=5.0,
        )
        data = json.loads(raw.decode("utf-8"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    names: List[str] = []
    for section in data.get("SPAudioDataType", []):
        for item in section.get("_items", []):
            name = item.get("_name")
            if isinstance(name, str) and name:
                names.append(name)
    return names


@dataclass
class _AudioSessionState:
    hasher: "hashlib._Hash" = field(default_factory=hashlib.sha256)
    frame_count: int = 0
    total_samples: int = 0


class BlackHoleAudioRouteBackend:
    """BlackHole CoreAudio route with streaming_v2 SHA-256 ledger enforcement."""

    def __init__(
        self,
        *,
        device_lister: Callable[[], Sequence[str]] = list_macos_audio_devices,
        sink_writer: Optional[Callable[[bytes], None]] = None,
    ) -> None:
        self._device_lister = device_lister
        self._sink_writer = sink_writer
        self._active_id: Optional[str] = None
        self._state: Optional[_AudioSessionState] = None

    @property
    def route_name(self) -> str:
        return self.matched_device() or "blackhole_unavailable"

    def matched_device(self) -> Optional[str]:
        for name in self._device_lister():
            if BLACKHOLE_PREFIX in name.casefold():
                return name
        return None

    def is_available(self) -> bool:
        return self.matched_device() is not None

    def open_session(
        self, request_id: str, *, sample_rate: int = 16000, channels: int = 1
    ) -> None:
        if not self.is_available():
            raise ContractError("voice_route_unavailable", "BlackHole virtual audio device not found")
        if self._active_id is not None:
            raise ContractError("voice_busy", "another voice session owns BlackHole route")
        if sample_rate != 16000 or channels != 1:
            raise ContractError("voice_mode_unsupported", "expected 16 kHz mono PCM16 LE")
        if not isinstance(request_id, str) or not request_id:
            raise ContractError("invalid_request", "empty request_id")
        self._active_id = request_id
        self._state = _AudioSessionState()

    def write_pcm(self, request_id: str, pcm16_le: bytes) -> int:
        if self._active_id != request_id or self._state is None:
            raise ContractError("voice_request_unknown", "no matching active session")
        n = len(pcm16_le)
        if n < 2 or n > MAX_PCM_FRAME_BYTES or (n % 2) != 0:
            raise ContractError("voice_sample_metadata", f"invalid PCM frame length {n}")
        self._state.hasher.update(pcm16_le)
        self._state.frame_count += 1
        samples = n // 2
        self._state.total_samples += samples
        if self._sink_writer is not None:
            self._sink_writer(pcm16_le)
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
            raise ContractError("voice_sample_mismatch", "PCM SHA-256 ledger mismatch")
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
        return summary
