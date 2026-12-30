"""Click evidence and gesture-scoped feedback for missing keyboard focus."""

import ctypes
from ctypes import wintypes
import time
from typing import NamedTuple


def primary_down():
    """Observe a physical down edge, never the shared 'recently pressed' bit."""
    user = ctypes.windll.user32
    key = 0x02 if user.GetSystemMetrics(23) else 0x01  # SM_SWAPBUTTON
    return bool(user.GetAsyncKeyState(key) & 0x8000)


def click_point(window):
    """Use the same physical coordinates as UIA. Never move or click the pointer."""
    user = ctypes.WinDLL("user32")
    point = wintypes.POINT()
    user.WindowFromPhysicalPoint.restype = wintypes.HWND
    user.GetAncestor.restype = wintypes.HWND
    if user.GetPhysicalCursorPos(ctypes.byref(point)):
        hit = user.WindowFromPhysicalPoint(point)
        if hit and user.GetAncestor(wintypes.HWND(hit), 2) == window:  # GA_ROOT
            return point.x, point.y
    return None


def same_point(start, end):
    return bool(start and end and abs(end[0] - start[0]) <= 5 and abs(end[1] - start[1]) <= 5)


class ClickWait:
    """One live voice hold. Never keep click positions across gestures."""

    def __init__(self, window):
        self.window = window
        self.was_down = primary_down()
        self.point = None
        self.routed = None
        self.dispatching = False
        self.conflict = False
        self.observed_down = False

    def before_tap(self):
        # A single SendInput batch may be seen by polling as well. Only the
        # dispatch result may authorize it, even when the callback runs late.
        point = click_point(self.window)
        started = time.monotonic()
        self.conflict |= self.dispatching or self.routed is not None or self.was_down
        self.dispatching = True
        self.observed_down = False

        def finished(success):
            self.dispatching = False
            if success and same_point(point, click_point(self.window)):
                self.routed = (started, point)
        return finished

    def interrupted(self):
        """Once verifying an editor, no further click may replace the first."""
        return self.conflict or self.dispatching or self.routed is not None or primary_down()

    def poll(self):
        down = primary_down()
        if down and not self.was_down:
            if self.dispatching:
                self.conflict |= self.observed_down
                self.observed_down = True
            elif self.routed is not None:
                self.conflict = True
            else:
                self.point = click_point(self.window)
        self.was_down = down
        if down or self.dispatching or self.conflict:
            return None
        point, self.point = self.point, None
        routed, self.routed = self.routed, None
        if point is None and routed and time.monotonic() - routed[0] <= .15:
            point = routed[1]
        if point and same_point(point, click_point(self.window)):
            return point
        return None


def clicked_edit(client, element, value_interface, point):
    """Confirm a writable Edit at the click without reading its value."""
    if (element.CurrentControlType != 50004 or element.CurrentIsPassword
            or not element.CurrentHasKeyboardFocus or not element.CurrentIsEnabled
            or element.CurrentIsOffscreen):
        return False
    rect = element.CurrentBoundingRectangle
    x, y = point
    if not (rect.left <= x < rect.right and rect.top <= y < rect.bottom):
        return False
    # Overlaid buttons can be inside the editor's rectangle. Chromium can
    # also return a text fragment underneath the pointer instead of its Edit.
    hit = client.ElementFromPoint(wintypes.POINT(x, y))
    for _ in range(10):
        if not hit:
            return False
        if client.CompareElements(hit, element):
            break
        # Rich text lists appear as ListItem/List inside the same Edit.
        # Exclude interactive children such as suggestion pickers.
        if (hit.CurrentControlType not in (50007, 50008, 50020, 50026, 50033)
                or hit.CurrentIsKeyboardFocusable or hit.GetCurrentPattern(10000)
                or hit.GetCurrentPattern(10010)):  # Invoke, SelectionItem
            return False
        hit = client.RawViewWalker.GetParentElement(hit)
    else:
        return False
    pattern = element.GetCurrentPattern(10002)  # UIA_ValuePatternId
    return bool(pattern and not pattern.QueryInterface(value_interface).CurrentIsReadOnly)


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
