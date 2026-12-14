"""Causal gain for PCM sent to WeType by either input source."""
from __future__ import annotations

import array


def next_auto_scale(samples, previous: float | None) -> tuple[float, float | None]:
    """Return the applied gain and the state carried into the next frame."""
    peak = max(max(samples, default=0), -min(samples, default=0))
    if peak <= 0:
        return 1.0, previous
    target = min(6.0, max(0.5, 0.7 * 32768.0 / peak))
    current = target if previous is None else previous
    scale = current * 0.7 + target * 0.3
    return scale, scale


def apply_gain(samples, scale: float):
    if scale == 1.0:
        return samples
    source = array.array("h", samples)
    return array.array("h", (max(-32768, min(32767, int(value * scale))) for value in source))
