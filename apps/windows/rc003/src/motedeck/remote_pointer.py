"""Remote D-pad pointer motion that never uses keyboard arrow keys.

While mouse simulation is on, a remote single press or hold moves the
pointer with the official Mousemaster velocity profile. A remote double-tap
is reported to the caller as an arrow tap and never moves the pointer.
The physical keyboard is not hooked or remapped.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

DPAD_BUTTONS = ("up", "down", "left", "right")
DOUBLE_CLICK_SECONDS = 0.250
SINGLE_NUDGE_SECONDS = 0.080
TICK_SECONDS = 0.008

# Vectors in screen space (y grows downward).
_VECTORS = {
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}


class RemotePointerController:
    """Distinguish remote D-pad single/hold (pointer) from double-tap (arrow)."""

    def __init__(
        self,
        *,
        move: Callable[[int, int], None],
        arrow: Callable[[str], None],
        speeds: Callable[[], tuple[int, int, int]],
        enabled: Optional[Callable[[], bool]] = None,
        double_click_seconds: Optional[Callable[[], float]] = None,
        double_click_seconds_for: Optional[Callable[[str], float]] = None,
        clock: Callable[[], float] = time.monotonic,
        timer_factory: Optional[Callable[[float, Callable[[], None]], object]] = None,
    ) -> None:
        self._move = move
        self._arrow = arrow
        self._speeds = speeds
        self._enabled = enabled or (lambda: True)
        self._double_click_seconds_fn = double_click_seconds
        self._double_click_seconds_for = double_click_seconds_for
        self._double_click_seconds = float(DOUBLE_CLICK_SECONDS)
        self._clock = clock
        self._timer_factory = timer_factory or (
            lambda delay, callback: threading.Timer(delay, callback)
        )
        self._lock = threading.RLock()
        # Output callbacks can block in a platform backend. Never wait for
        # them while holding the gesture lock, or acknowledge unobserved work.
        self._outputs = threading.Condition()
        self._epoch = 0
        self._accepting = True
        self._settled = False
        self._inflight = 0
        self._down: set[str] = set()
        self._first_down_at: dict[str, float] = {}
        self._awaiting_second: dict[str, float] = {}
        self._is_double: set[str] = set()
        self._double_timers: dict[str, object] = {}
        self._hold_timers: dict[str, object] = {}
        self._hold_generations: dict[str, int] = {}
        self._single_generations: dict[str, int] = {}
        self._press_owner: dict[str, object] = {}
        self._moving: set[str] = set()
        self._nudge_until: dict[str, float] = {}
        self._velocity = 0.0
        self._frac_x = 0.0
        self._frac_y = 0.0
        self._tick_timer: Optional[object] = None
        self._tick_token = 0

    def is_busy(self) -> bool:
        with self._lock:
            now = self._clock()
            return bool(
                self._down
                or self._moving
                or any(now < deadline for deadline in self._nudge_until.values())
            )

    def _window_seconds(self, button_id: str = "") -> float:
        value = self._double_click_seconds
        if self._double_click_seconds_for is not None and button_id:
            try:
                value = float(self._double_click_seconds_for(button_id))
            except (TypeError, ValueError):
                value = self._double_click_seconds
        elif self._double_click_seconds_fn is not None:
            try:
                value = float(self._double_click_seconds_fn())
            except (TypeError, ValueError):
                value = self._double_click_seconds
        return max(0.0, min(0.500, value))

    def set_double_click_seconds(self, seconds: float) -> None:
        try:
            value = float(seconds)
        except (TypeError, ValueError):
            value = float(DOUBLE_CLICK_SECONDS)
        self._double_click_seconds = max(0.0, min(0.500, value))

    def set_double_click_seconds_for(
        self, resolver: Optional[Callable[[str], float]]
    ) -> None:
        self._double_click_seconds_for = resolver

    def _bump_hold_generation(self, button_id: str) -> int:
        nxt = self._hold_generations.get(button_id, 0) + 1
        self._hold_generations[button_id] = nxt
        return nxt

    def _bump_single_generation(self, button_id: str) -> int:
        nxt = self._single_generations.get(button_id, 0) + 1
        self._single_generations[button_id] = nxt
        return nxt

    def press(self, button_id: str, *, owner: object = None) -> None:
        if button_id not in _VECTORS:
            return
        epoch = self._admission()
        with self._lock:
            if epoch is None or self._admission() != epoch:
                return
            now = self._clock()
            self._press_owner[button_id] = owner
            if button_id in self._awaiting_second:
                # Second tap in the double-click window: unbind from pointer.
                self._cancel_timer(self._double_timers, button_id)
                self._cancel_timer(self._hold_timers, button_id)
                self._bump_hold_generation(button_id)
                self._bump_single_generation(button_id)
                self._awaiting_second.pop(button_id, None)
                self._is_double.add(button_id)
                self._down.add(button_id)
                self._moving.discard(button_id)
                self._nudge_until.pop(button_id, None)
                self._maybe_stop_tick_locked()
                return
            self._down.add(button_id)
            self._first_down_at[button_id] = now
            self._is_double.discard(button_id)
            if self._window_seconds(button_id) <= 0:
                # No double-tap window: start pointer motion immediately.
                self._start_move_locked(button_id)
            else:
                self._schedule_hold_locked(button_id)

    def release(self, button_id: str, *, owner: object = None) -> None:
        if button_id not in _VECTORS:
            return
        epoch = self._admission()
        with self._lock:
            if epoch is None or self._admission() != epoch or button_id not in self._press_owner:
                return
            accepted = self._press_owner.get(button_id, None)
            if button_id in self._press_owner and owner is not None and accepted != owner:
                return
            self._press_owner.pop(button_id, None)
            self._down.discard(button_id)
            self._cancel_timer(self._hold_timers, button_id)
            self._bump_hold_generation(button_id)
            was_moving = button_id in self._moving
            self._moving.discard(button_id)
            if was_moving:
                self._maybe_stop_tick_locked()
            if button_id in self._is_double:
                self._is_double.discard(button_id)
                arrow = button_id
            else:
                arrow = None
                if not was_moving:
                    if self._window_seconds(button_id) <= 0:
                        self._nudge_until[button_id] = self._clock() + SINGLE_NUDGE_SECONDS
                        self._start_move_locked(button_id)
                    else:
                        self._awaiting_second[button_id] = self._clock()
                        self._schedule_double_locked(button_id)
        if arrow:
            self._dispatch(epoch, self._arrow, arrow)

    def _admission(self):
        with self._outputs:
            return self._epoch if self._accepting else None

    def _dispatch(self, epoch, fn, *args):
        with self._outputs:
            if not self._accepting or epoch != self._epoch:
                return
            self._inflight += 1
        try:
            fn(*args)
        finally:
            with self._outputs:
                self._inflight -= 1
                self._outputs.notify_all()

    def quiesce(self, timeout: float = 0.2) -> bool:
        """Stop this pointer's timers and confirm its move/arrow calls returned.

        This is NOT an acknowledgement from external input drivers or other
        gesture/lease owners. Timeout leaves admission closed until retried.
        """
        deadline = time.monotonic() + max(0.0, timeout)
        with self._outputs:
            if self._accepting:
                self._accepting = False
                self._settled = False
                self._epoch += 1
            if self._settled:
                return True
            epoch = self._epoch
        if not self._lock.acquire(timeout=max(0.0, deadline-time.monotonic())):
            return False
        try:
            # Another waiter may have finished and allowed a new activation.
            if self._admission() is not None:
                return False
            with self._outputs:
                if epoch != self._epoch:
                    return False
            self.shutdown()
        finally:
            self._lock.release()
        with self._outputs:
            if not self._outputs.wait_for(lambda: not self._inflight,
                                          timeout=max(0.0, deadline-time.monotonic())):
                return False
            if epoch != self._epoch or self._accepting:
                return False
            self._settled = True
            return True

    def resume(self) -> bool:
        """Open a new input epoch only after the preceding one is drained."""
        with self._outputs:
            if self._accepting:
                return True
            if not self._settled or self._inflight:
                return False
            self._epoch += 1
            self._accepting = True
            self._settled = False
            return True

    def cancel_buttons(self, buttons) -> None:
        """Retire the specified direction gestures without a replay or release nudge."""
        with self._lock:
            for button in buttons:
                if button not in _VECTORS:
                    continue
                self._cancel_timer(self._hold_timers, button)
                self._cancel_timer(self._double_timers, button)
                self._bump_hold_generation(button)
                self._bump_single_generation(button)
                self._down.discard(button)
                self._moving.discard(button)
                self._is_double.discard(button)
                self._first_down_at.pop(button, None)
                self._awaiting_second.pop(button, None)
                self._press_owner.pop(button, None)
                self._nudge_until.pop(button, None)
            self._maybe_stop_tick_locked()

    def shutdown(self) -> None:
        with self._lock:
            for button in list(self._hold_timers):
                self._cancel_timer(self._hold_timers, button)
            for button in list(self._double_timers):
                self._cancel_timer(self._double_timers, button)
            for button in list(self._hold_generations):
                self._bump_hold_generation(button)
            for button in list(self._single_generations):
                self._bump_single_generation(button)
            self._down.clear()
            self._moving.clear()
            self._awaiting_second.clear()
            self._is_double.clear()
            self._first_down_at.clear()
            self._press_owner.clear()
            self._nudge_until.clear()
            self._stop_tick_locked()
            self._velocity = 0.0
            self._frac_x = 0.0
            self._frac_y = 0.0

    def _schedule_hold_locked(self, button_id: str) -> None:
        self._cancel_timer(self._hold_timers, button_id)
        generation = self._bump_hold_generation(button_id)
        timer = self._timer_factory(
            self._window_seconds(button_id),
            lambda bid=button_id, gen=generation: self._on_hold_ready(bid, gen),
        )
        self._hold_timers[button_id] = timer
        start = getattr(timer, "start", None)
        if callable(start):
            start()

    def _schedule_double_locked(self, button_id: str) -> None:
        self._cancel_timer(self._double_timers, button_id)
        generation = self._bump_single_generation(button_id)
        timer = self._timer_factory(
            self._window_seconds(button_id),
            lambda bid=button_id, gen=generation: self._on_single_timeout(bid, gen),
        )
        self._double_timers[button_id] = timer
        start = getattr(timer, "start", None)
        if callable(start):
            start()

    def _cancel_timer(self, table: dict, button_id: str) -> None:
        timer = table.pop(button_id, None)
        cancel = getattr(timer, "cancel", None) if timer is not None else None
        if callable(cancel):
            cancel()

    def _on_hold_ready(self, button_id: str, generation: object = None) -> None:
        with self._lock:
            if generation is not None and self._hold_generations.get(button_id) != generation:
                return
            if self._hold_timers.get(button_id) is None:
                return
            self._hold_timers.pop(button_id, None)
            if button_id not in self._down or button_id in self._is_double:
                return
            self._awaiting_second.pop(button_id, None)
            self._start_move_locked(button_id)

    def _on_single_timeout(self, button_id: str, generation: object = None) -> None:
        with self._lock:
            if generation is not None and self._single_generations.get(button_id) != generation:
                return
            self._double_timers.pop(button_id, None)
            if button_id not in self._awaiting_second or button_id in self._down:
                return
            self._awaiting_second.pop(button_id, None)
            self._nudge_until[button_id] = self._clock() + SINGLE_NUDGE_SECONDS
            self._start_move_locked(button_id)

    def _start_move_locked(self, button_id: str) -> None:
        if not self._moving:
            initial, _max_v, _acc = self._speeds()
            self._velocity = float(initial)
            self._frac_x = 0.0
            self._frac_y = 0.0
        self._moving.add(button_id)
        self._ensure_tick_locked()

    def _ensure_tick_locked(self) -> None:
        if self._tick_timer is not None:
            return
        self._tick_token += 1
        token = self._tick_token
        timer = self._timer_factory(TICK_SECONDS, lambda t=token: self._on_tick(t))
        self._tick_timer = timer
        start = getattr(timer, "start", None)
        if callable(start):
            start()

    def _stop_tick_locked(self) -> None:
        timer = self._tick_timer
        self._tick_timer = None
        self._tick_token += 1
        cancel = getattr(timer, "cancel", None) if timer is not None else None
        if callable(cancel):
            cancel()

    def _expire_nudges_locked(self, now: float) -> None:
        expired = [
            button
            for button, deadline in list(self._nudge_until.items())
            if now >= deadline
        ]
        for button in expired:
            self._nudge_until.pop(button, None)
            if button not in self._down:
                self._moving.discard(button)

    def _maybe_stop_tick_locked(self) -> None:
        now = self._clock()
        self._expire_nudges_locked(now)
        if self._moving or any(now < deadline for deadline in self._nudge_until.values()):
            return
        self._stop_tick_locked()
        self._velocity = 0.0

    def _on_tick(self, token: int) -> None:
        dx = dy = 0
        with self._lock:
            if token != self._tick_token:
                return
            self._tick_timer = None
            epoch = self._admission()
            if epoch is None or not self._enabled():
                self._moving.clear()
                self._nudge_until.clear()
                self._stop_tick_locked()
                return
            now = self._clock()
            self._expire_nudges_locked(now)
            if not self._moving:
                self._maybe_stop_tick_locked()
                return
            initial, max_v, accel = self._speeds()
            if self._velocity <= 0:
                self._velocity = float(initial)
            self._velocity = min(float(max_v), self._velocity + float(accel) * TICK_SECONDS)
            vx = 0.0
            vy = 0.0
            for button in self._moving:
                ox, oy = _VECTORS[button]
                vx += ox
                vy += oy
            length = (vx * vx + vy * vy) ** 0.5
            if length > 0:
                step = self._velocity * TICK_SECONDS / length
                self._frac_x += vx * step
                self._frac_y += vy * step
                dx = int(self._frac_x)
                dy = int(self._frac_y)
                self._frac_x -= dx
                self._frac_y -= dy
            self._ensure_tick_locked()
        if dx or dy:
            try:
                self._dispatch(epoch, self._move, dx, dy)
            except Exception:
                pass
