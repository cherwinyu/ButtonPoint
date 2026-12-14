"""Bounded, pull-based speech catch-up for 16 kHz mono signed 16-bit Windows PCM.

The caller owns both the original growing bytearray and the paced output sink.
Pull only when the previous packet has been accepted. Retry a pending write
with that same packet; a failed output must keep the original recording.
"""
from array import array
import math
from operator import mul


SAMPLE_RATE = 16000
FRAME = 320                    # one 20 ms device packet
LIVE_MARGIN = 2560             # return to 1x with <= 160 ms in hand
PROTECTED_ONSET = 36 * FRAME   # first 720 ms reach a newly opened mic at original speed
_OVERLAP = 192                 # 12 ms for a pitch-synchronous splice
_SEARCH = 104                  # seek +/- 6.5 ms around the absolute 2x clock


try:
    from math import sumprod as _dot
except ImportError:            # Python 3.10 and 3.11
    def _dot(left, right):
        return sum(map(mul, left, right))


def _aligned_end(samples, pos, expected, lower, upper):
    """Choose the nearby continuation most like the end of this output grain."""
    reference = samples[pos + FRAME - _OVERLAP:pos + FRAME:4]
    reference_energy = _dot(reference, reference)
    if not reference_energy or lower == upper:
        return expected

    def similarity(end):
        other = samples[end - _OVERLAP:end:4]
        power = _dot(other, other)
        if not power:
            return -2.0
        # A small distance penalty resolves near-ties in steady voiced speech
        # without letting quiet/strong candidates distort the pitch match.
        return (_dot(reference, other) / math.sqrt(reference_energy * power)
                - .015 * abs(end - expected) / _SEARCH)

    best = max(range(lower, upper + 1, 4), key=similarity)
    return max(range(max(lower, best - 3), min(upper, best + 3) + 1), key=similarity)


def _splice(samples, start, end, count):
    """Emit count samples across [start,end), retaining the last source sample."""
    if end - start == count:
        return array("h", samples[start:end])
    overlap = min(_OVERLAP, max(0, count - 1))
    direct = count - overlap
    out = array("h", samples[start:start + direct])
    if overlap:
        left = samples[start + direct:start + count]
        right = samples[end - overlap:end]
        for i, (old, new) in enumerate(zip(left, right), 1):
            out.append((old * (overlap - i) + new * i) // overlap)
    return out


class AdaptivePCM:
    """One source cursor, with at most one switch from fast to original speech.

    All positions and counters are mono samples, including switch_residual.
    next_frame borrows the source only for the duration of the call. It never
    creates a second prefix or retains a memoryview that would prevent append.
    """
    def __init__(self, rate=2):
        if rate not in (1, 2):
            raise ValueError("Continuation supports rates 1 and 2")
        self.rate = rate
        self.cursor = 0
        self.output_samples = 0
        self.fast_output_samples = 0
        self.normal_from = None
        self.switch_residual = None
        self.finished = False

    def next_frame(self, pcm, *, closed=False):
        """Return one unpaced frame, or None when waiting for input or finished."""
        if len(pcm) % 2:
            raise ValueError("Partial source sample")
        available = len(pcm) // 2
        remaining = available - self.cursor
        if remaining < 0 or self.finished and remaining:
            raise ValueError("Source changed after consumption")
        if not remaining:
            self.finished = bool(closed or self.finished)
            return None
        if remaining < FRAME and not closed:
            return None

        # The preceding frame was paced/accepted before this decision. A live
        # source with little queued speech should stay raw from this point on.
        if self.normal_from is None and (self.rate == 1 or
                remaining <= LIVE_MARGIN and (not closed or not self.fast_output_samples)):
            self.normal_from = self.cursor
            self.switch_residual = remaining if self.fast_output_samples else None

        with memoryview(pcm).cast("h") as samples:
            preserve_onset = self.cursor < PROTECTED_ONSET
            if self.normal_from is not None or preserve_onset:
                end = min(available, self.cursor + FRAME)
                frame = array("h", samples[self.cursor:end])
            elif remaining < 2 * FRAME:
                # Finish a closed source without skipping its tail. Live input
                # switched to raw above before entering this short-last-grain case.
                end = available
                count = min(FRAME, (remaining + 1) // 2)
                if remaining <= FRAME:
                    count = remaining
                frame = _splice(samples, self.cursor, end, count)
            else:
                target = PROTECTED_ONSET + 2 * (self.fast_output_samples + FRAME)
                lower = max(self.cursor + FRAME, target - _SEARCH)
                upper = min(available, target + _SEARCH)
                expected = min(upper, max(lower, target))
                end = _aligned_end(samples, self.cursor, expected, lower, upper)
                frame = _splice(samples, self.cursor, end, FRAME)

        self.cursor = end
        self.output_samples += len(frame)
        if self.normal_from is None and not preserve_onset:
            self.fast_output_samples += len(frame)
        self.finished = bool(closed and self.cursor == available)
        return frame
