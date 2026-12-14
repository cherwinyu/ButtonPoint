"""Physical RC003 confirmation for one switch request.

The double-press window is the OK interval already in effect. Callers pass
that value from ``config.button_double_click_interval_seconds``. A stored
0 ms window does not become a single press, and this module does not write
the user's interval back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ...button_gesture import ButtonGestureDispatcher


TRUSTED_SOURCE = "rc003_hid"
LONG_PRESS_SECONDS = ButtonGestureDispatcher.LONG_PRESS_SECONDS


def effective_ok_double_click_seconds(config_data, bindings=None) -> float:
    """Read the OK interval through the existing per-button resolver."""

    from ...config import button_double_click_interval_seconds

    return float(button_double_click_interval_seconds(config_data, "ok", bindings))


@dataclass(frozen=True)
class ConfirmEvent:
    source: str
    device_id: str
    generation: int
    button: str
    phase: str
    at: float


@dataclass(frozen=True)
class ConfirmResult:
    consumed: bool
    decision: Optional[str] = None


class RemoteConfirm:
    """One armed request. A decision is produced at most once."""

    def __init__(
        self,
        *,
        request_id: str,
        device_id: str,
        generation: int,
        deadline: float,
        mode: str,
        interval_seconds: float,
        long_press_seconds: float = LONG_PRESS_SECONDS,
    ) -> None:
        if mode not in {"double", "single"}:
            raise ValueError("mode")
        self.request_id = request_id
        self.device_id = device_id
        self.generation = generation
        self.deadline = float(deadline)
        self.mode = mode
        self.interval_seconds = max(0.0, float(interval_seconds))
        self.long_press_seconds = float(long_press_seconds)
        self.armed = False
        self.closed = False
        self.decision: Optional[str] = None
        self._preheld: set[str] = set()
        self._held: dict[str, float] = {}
        self._clicks = 0
        self._first_up_at: Optional[float] = None

    @property
    def double_confirm_available(self) -> bool:
        return self.mode == "single" or self.interval_seconds > 0

    @property
    def unavailable_reason(self) -> Optional[str]:
        if self.mode == "double" and self.interval_seconds <= 0:
            return "double_window_zero"
        return None

    def note_already_down(self, button: str) -> None:
        """A key that was already held when the request arrived."""

        if button in {"ok", "back"}:
            self._preheld.add(button)

    def arm(self, *, shown: bool) -> None:
        if shown and not self.closed:
            self.armed = True

    def handle(self, event: ConfirmEvent) -> ConfirmResult:
        if not self._matches(event):
            return ConfirmResult(False)
        if self.closed:
            return self._finish_owned(event)
        if not self.armed:
            return ConfirmResult(False)
        if self._preheld:
            return self._wait_for_neutral(event)
        if event.at >= self.deadline:
            self._close_without_decision()
            return self._finish_owned(event) if event.button in self._held else ConfirmResult(False)
        if event.phase == "down":
            return self._down(event)
        if event.phase == "up":
            return self._up(event)
        return ConfirmResult(True)

    def _matches(self, event: ConfirmEvent) -> bool:
        return (
            event.source == TRUSTED_SOURCE
            and event.device_id == self.device_id
            and event.generation == self.generation
            and event.button in {"ok", "back"}
            and event.phase in {"down", "up"}
        )

    def _wait_for_neutral(self, event: ConfirmEvent) -> ConfirmResult:
        if event.phase == "up" and event.button in self._preheld:
            self._preheld.discard(event.button)
        elif event.phase == "down":
            self._preheld.add(event.button)
        return ConfirmResult(True)

    def _finish_owned(self, event: ConfirmEvent) -> ConfirmResult:
        if event.button not in self._held and event.button not in self._preheld:
            return ConfirmResult(False)
        if event.phase == "up":
            self._held.pop(event.button, None)
            self._preheld.discard(event.button)
        return ConfirmResult(True)

    def _down(self, event: ConfirmEvent) -> ConfirmResult:
        if event.button in self._held:
            return ConfirmResult(True)
        self._held[event.button] = event.at
        return ConfirmResult(True)

    def _up(self, event: ConfirmEvent) -> ConfirmResult:
        if event.button not in self._held:
            return ConfirmResult(False)
        started = self._held.pop(event.button)
        if started >= self.deadline:
            self._close_without_decision()
            return ConfirmResult(True)
        if event.button == "back":
            return self._close("reject")
        if event.at - started >= self.long_press_seconds:
            self._clicks = 0
            self._first_up_at = None
            return ConfirmResult(True)
        if not self.double_confirm_available:
            return ConfirmResult(True)
        if (
            self.mode == "double"
            and self._clicks == 1
            and self._first_up_at is not None
            and started - self._first_up_at > self.interval_seconds
        ):
            self._clicks = 0
        self._clicks += 1
        self._first_up_at = event.at
        if self.mode == "single" or self._clicks >= 2:
            return self._close("accept")
        return ConfirmResult(True)

    def _close(self, decision: str) -> ConfirmResult:
        self.closed = True
        self.decision = decision
        self.armed = False
        return ConfirmResult(True, decision)

    def _close_without_decision(self) -> None:
        self.closed = True
        self.armed = False
