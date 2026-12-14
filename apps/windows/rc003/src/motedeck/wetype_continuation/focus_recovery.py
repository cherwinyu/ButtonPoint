"""Gesture-scoped feedback for repeated missing keyboard focus."""

import time
from typing import NamedTuple


class _Miss(NamedTuple):
    sequence: int
    expires: float
    repeated: bool


class FocusRecovery:
    """Track accepted gestures, never window handles, audio or pending actions."""

    WINDOW_SECONDS = 60

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._sequence = 0
        self._miss = None

    def reset(self) -> None:
        # Continuation's sequence keeps increasing across cancellation.
        self._miss = None

    def begin(self, sequence: int, target) -> bool:
        """Return True once when a new gesture can start fresh after repeated misses."""
        if sequence <= self._sequence:
            return False
        self._sequence = sequence
        now = self._clock()
        previous = self._miss
        recent = previous is not None and now < previous.expires
        if target is None:
            self._miss = _Miss(sequence, now + self.WINDOW_SECONDS, recent)
            return False
        self.reset()
        return recent and previous.repeated

    def message(self, sequence: int) -> str | None:
        # A previous recording may finish saving after a new press.
        miss = self._miss
        if miss is None or sequence != miss.sequence or self._clock() >= miss.expires:
            return None
        if miss.repeated:
            return "连续未检测到键盘焦点，请点击输入框后重新按语音键"
        return "未检测到键盘焦点，请点击输入框"
