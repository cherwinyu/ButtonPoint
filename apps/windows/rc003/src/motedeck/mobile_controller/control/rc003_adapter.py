"""RC003-only ingress for the live control confirmation and device list."""

from __future__ import annotations

import time
from typing import Callable

from .physical_picker import NAV_KEYS
from .remote_confirm import LONG_PRESS_SECONDS


class Rc003ConfirmAdapter:
    def __init__(self, service, interval_seconds: Callable[[], float], *, clock=time.monotonic) -> None:
        self.service = service
        self.interval_seconds = interval_seconds
        self.clock = clock
        self.held: set[str] = set()
        self.owner = None
        self.opened = False
        self._opening = {}

    def invalidate(self) -> None:
        if self.owner is not None:
            self.service.observe_physical(*self.owner, False)
        self.owner = None
        self.held.clear()
        self._opening.clear()

    def edge(
        self,
        button: str,
        pressed: bool,
        *,
        device_id: str,
        generation: int,
        consumed: bool,
        interception_armed: bool,
        open_picker: bool = False,
        desktop_available: bool | None = None,
    ) -> bool:
        self.opened = False
        if not interception_armed or not consumed or not device_id or generation is None:
            return False
        owner = (device_id, int(generation))
        if self.owner != owner:
            self.invalidate()
            self.owner = owner
            self.service.note_physical_level(set())
            self.service.observe_physical(*owner, True)
        if pressed:
            self.held.add(button)
        else:
            self.held.discard(button)
        self.service.note_physical_level(set(self.held))
        self.service.interval_resolver = self.interval_seconds

        if button in NAV_KEYS and self.service.offer_consumed_hid(
            device_id=device_id,
            generation=int(generation),
            button=button,
            pressed=pressed,
            consumed=True,
            desktop_available=desktop_available,
        ):
            self._opening.pop(button, None)
            return True
        if pressed and open_picker:
            self._opening.setdefault(button, self.clock())
            return True
        if not pressed and button in self._opening:
            pressed_at = self._opening.pop(button)
            if open_picker and desktop_available is True and self.clock() - pressed_at < LONG_PRESS_SECONDS:
                self.opened = self.service.open_physical_picker(device_id, int(generation), self.held)
            return True
        return False
