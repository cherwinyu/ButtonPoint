"""Non-modal RC003 picker. ControlService holds its lock for every operation."""

from dataclasses import dataclass

from .remote_confirm import LONG_PRESS_SECONDS

NAV_KEYS = frozenset({"up", "down", "ok", "back"})
PRESENTATION_LEASE = .35
PICKER_TIMEOUT = 20.0


@dataclass(frozen=True)
class PickerView:
    token: int
    revision: int
    phones: tuple[str, ...]
    selected: str | None


class PhysicalPicker:
    def __init__(self):
        self.owner = None
        self.token = 0
        self.revision = 0
        self.deadline = 0.0
        self.phones = ()
        self.selected = None
        self.shown_until = 0.0
        self.shown = False
        self.held = {}
        self.selected_intent = None

    @property
    def blocks_confirmation(self):
        return self.owner is not None and (self.deadline != 0 or bool(self.held))

    def open(self, owner, held, now):
        if self.blocks_confirmation or self.selected_intent:
            return False
        self.owner = owner
        self.token += 1
        self.revision += 1
        self.deadline = now + PICKER_TIMEOUT
        self.phones = ()
        self.selected = None
        self.held = {button: None for button in held & NAV_KEYS}
        return True

    def reconcile(self, owner, now):
        if self.owner != owner:
            self.close()
            self.owner = None
            self.held.clear()
        elif self.deadline and (now >= self.deadline or (self.shown and now >= self.shown_until)):
            self.close()
        if self.selected_intent and (self.selected_intent[0] != owner or now >= self.selected_intent[3]):
            self.selected_intent = None

    def close(self):
        self.deadline = self.shown_until = 0.0
        self.shown = False

    def view(self):
        if not self.deadline:
            return None
        return PickerView(self.token, self.revision, self.phones, self.selected)

    def set_phones(self, token, phones):
        if self.deadline and token == self.token and phones != self.phones:
            self.phones = phones
            if self.selected not in phones:
                self.selected = phones[0] if phones else None
            self.revision += 1
            # Do not transfer an old presentation receipt to a different row.
            self.shown = False
            self.shown_until = 0.0
        return self.view()

    def presented(self, token, revision, shown, now):
        if not self.deadline or token != self.token or revision != self.revision:
            return
        if not shown:
            self.close()
        else:
            self.shown = True
            self.shown_until = now + PRESENTATION_LEASE

    def edge(self, owner, button, pressed, desktop, now):
        if self.owner != owner or button not in NAV_KEYS:
            return False
        if not desktop:
            self.selected_intent = None
            self.close()
        if not self.deadline:
            if button not in self.held:
                return False
            if not pressed:
                self.held.pop(button)
            return True
        if pressed:
            ready = self.shown and not self.held
            self.held.setdefault(button, (now, self.revision) if ready else None)
            return True
        start = self.held.pop(button, None)
        if start is None:
            return True
        at, revision = start
        if not self.shown or revision != self.revision or now - at >= LONG_PRESS_SECONDS:
            return True
        if button in {"up", "down"} and self.selected is not None:
            index = self.phones.index(self.selected)
            next_index = (index + (1 if button == "down" else -1)) % len(self.phones)
            if next_index != index:
                self.selected = self.phones[next_index]
                self.revision += 1
                self.shown = False
                self.shown_until = 0.0
        elif button == "back":
            self.close()
        elif button == "ok" and self.selected is not None:
            self.selected_intent = (owner, self.token, self.selected, now + PRESENTATION_LEASE)
            self.close()
        return True

    def take(self, token, desktop, now):
        intent = self.selected_intent
        if not intent or token != intent[1]:
            return None
        self.selected_intent = None
        if desktop and now < intent[3]:
            return intent[2]
        return None
