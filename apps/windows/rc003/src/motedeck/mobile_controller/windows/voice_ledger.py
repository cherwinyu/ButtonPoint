"""Validate the capture source's PCM boundary, independently of playback.

Counts and SHA-256 cover the original PCM16LE bytes, before any gain. Matching
the receiver's own prefix is not sufficient: END must commit the source count,
cutoff and digest. This proves transport identity, not recognition or focus.
"""
from __future__ import annotations

import hashlib
import re

from .protocol import InvalidMessage, PCM_LIMIT

STREAMING_MODE = "streaming_v2"
STREAMING_CAPABILITY = "voice_streaming_v2"
MAX_SAMPLES = 16_000 * 60
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class VoiceLedger:
    def __init__(self):
        self.frames = 0
        self.samples = 0
        self.finished = False
        self._digest = hashlib.sha256()
        self._source = None

    @staticmethod
    def _integer(message, name, minimum, maximum):
        value = message.get(name)
        if type(value) is not int or not minimum <= value <= maximum:
            raise InvalidMessage("voice_sample_metadata")
        return value

    def accept(self, message, pcm: bytes):
        if self.finished:
            raise InvalidMessage("voice_data_after_end")
        if type(pcm) is not bytes or not 2 <= len(pcm) <= PCM_LIMIT or len(pcm) % 2:
            raise InvalidMessage("voice_frame")
        frame = self._integer(message, "frame_seq", 0, MAX_SAMPLES)
        offset = self._integer(message, "sample_offset", 0, MAX_SAMPLES)
        count = self._integer(message, "sample_count", 1, PCM_LIMIT // 2)
        if frame != self.frames or offset != self.samples or count * 2 != len(pcm):
            raise InvalidMessage("voice_sample_sequence")
        if self.samples + count > MAX_SAMPLES:
            raise InvalidMessage("voice_limit")
        self._digest.update(pcm)
        self.frames += 1
        self.samples += count

    def finish(self, message):
        if self.finished:
            raise InvalidMessage("voice_duplicate_end")
        frames = self._integer(message, "frame_count", 0, MAX_SAMPLES)
        samples = self._integer(message, "total_samples", 0, MAX_SAMPLES)
        cutoff = self._integer(message, "source_cutoff_samples", 0, MAX_SAMPLES)
        digest = message.get("pcm_sha256")
        if type(digest) is not str or _DIGEST.fullmatch(digest) is None:
            raise InvalidMessage("voice_sample_metadata")
        if (frames != self.frames or samples != self.samples or cutoff != samples
                or digest != self._digest.hexdigest()):
            raise InvalidMessage("voice_sample_mismatch")
        self.finished = True
        self._source = {"frame_count": frames, "total_samples": samples,
                        "source_cutoff_samples": cutoff, "pcm_sha256": digest}

    def summary(self):
        result = {"received_frames": self.frames, "received_samples": self.samples,
                  "received_pcm_sha256": self._digest.hexdigest(),
                  "source_verified": self.finished}
        if self._source is not None:
            result["source"] = dict(self._source)
        return result
