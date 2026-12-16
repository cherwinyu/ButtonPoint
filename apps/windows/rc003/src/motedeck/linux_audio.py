"""Owned PulseAudio/PipeWire-Pulse virtual mic, never the default speaker.

Explicit endpoint selection authorizes creation of two private audio nodes.
Only module IDs created by this object are unloaded. No global default changes.
The common bounded PCM writer and all ATVV/gesture timing remain unchanged.
"""

from __future__ import annotations
import array
import os
import select
import subprocess
import time
from .audio_output import AudioOutputUnavailableError

ENDPOINT_NAME = "ButtonPoint Virtual Microphone"
LEGACY_ENDPOINT_NAME = "ClickPilot Virtual Microphone"
PRIVATE_SINK_DESCRIPTION = "ButtonPoint Private Audio"
HOST_API = "PipeWire-PulseAudio"


def _pactl(*args):
    result = subprocess.run(
        ["pactl", *args], capture_output=True, text=True, timeout=3, check=False
    )
    if result.returncode:
        raise AudioOutputUnavailableError("PulseAudio/PipeWire server operation failed")
    return result.stdout.strip()


def available():
    import shutil

    if not shutil.which("pactl") or not shutil.which("pacat"):
        return False
    try:
        _pactl("info")
        return True
    except (OSError, subprocess.TimeoutExpired, AudioOutputUnavailableError):
        return False


class VirtualMicSink:
    def __init__(self, endpoint_name=ENDPOINT_NAME, host_api=HOST_API):
        if endpoint_name not in (ENDPOINT_NAME, LEGACY_ENDPOINT_NAME) or host_api != HOST_API:
            raise AudioOutputUnavailableError(
                "select the Linux virtual microphone explicitly"
            )
        self._modules = []
        self._process = None
        self._name = "clickpilot_private_mic"
        self._ready = False
        self.output_sample_rate_hz = 16000
        self.output_channels = 1
        self.endpoint_name = ENDPOINT_NAME

    @property
    def owns_stream(self):
        return bool(self._modules or self._process is not None)

    @property
    def ready(self):
        return (
            self._ready and self._process is not None and self._process.poll() is None
        )

    def open(self):
        if self.owns_stream:
            raise AudioOutputUnavailableError("audio owner already exists")
        try:
            rows = _pactl("list", "short", "sinks").splitlines()
            if any(
                len(row.split()) > 1 and row.split()[1] == self._name for row in rows
            ):
                raise AudioOutputUnavailableError("private microphone is already owned")
            for args in [
                (
                    "module-null-sink",
                    f"sink_name={self._name}",
                    "rate=16000",
                    "channels=1",
                    "channel_map=mono",
                    f"sink_properties=device.description=\"{PRIVATE_SINK_DESCRIPTION}\"",
                ),
                (
                    "module-remap-source",
                    f"master={self._name}.monitor",
                    f"source_name={self._name}_mic",
                    f"source_properties=device.description=\"{ENDPOINT_NAME}\"",
                ),
            ]:
                value = _pactl("load-module", *args)
                if not value.isdecimal():
                    raise AudioOutputUnavailableError(
                        "invalid owned audio module receipt"
                    )
                self._modules.append(value)
            self._process = subprocess.Popen(
                [
                    "pacat",
                    "--playback",
                    "--raw",
                    "--format=s16le",
                    "--rate=16000",
                    "--channels=1",
                    "--channel-map=mono",
                    "--latency-msec=5",
                    "--device=" + self._name,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            os.set_blocking(self._process.stdin.fileno(), False)
            self._ready = True
        except BaseException as exc:
            try:
                self.close()
            except Exception:
                pass  # caller sees owns_stream and retains us
            if isinstance(exc, AudioOutputUnavailableError):
                raise
            raise AudioOutputUnavailableError(
                "Linux private microphone could not open"
            ) from exc

    def write(self, samples):
        if not self.ready:
            raise AudioOutputUnavailableError("Linux audio writer is not ready")
        pcm = array.array("h", samples)
        import sys

        if sys.byteorder != "little":
            pcm.byteswap()
        data = memoryview(pcm.tobytes())
        # No unbounded pipe wait in the common writer thread. Keep queue budget.
        deadline = time.monotonic() + 0.05
        while data:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([], [self._process.stdin], [], left)[1]:
                self._ready = False
                raise AudioOutputUnavailableError(
                    "Linux audio backpressure exceeded bounded write budget"
                )
            try:
                size = os.write(self._process.stdin.fileno(), data)
            except BlockingIOError:
                continue
            if size <= 0:
                raise AudioOutputUnavailableError("Linux audio pipe closed")
            data = data[size:]

    def close(self):
        self._ready = False
        process = self._process
        if process is not None:
            if process.stdin is not None and not process.stdin.closed:
                process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    raise AudioOutputUnavailableError(
                        "owned audio process has not exited"
                    )
            self._process = None
        for module in tuple(reversed(self._modules)):
            _pactl("unload-module", module)
            self._modules.remove(module)
