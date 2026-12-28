"""macOS CGEvent + AXUIElement input backend implementing ``InputBackend``.

Key design invariants:
- All low-level Quartz/ApplicationServices calls are isolated behind
  ``QuartzBridge`` so 100% of keymap translation, macOS 27.3 TCC permission
  gating, bounds enforcement (|dx|,|dy| <= 128 for move; <= 8 for scroll),
  drag fail-closed checks, and focus-change detection run in headless cloud CI.
- On real macOS, ``NativeQuartzBridge`` loads ``ApplicationServices`` and
  ``CoreGraphics`` via ``ctypes`` with zero extra binary dependencies.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Dict, Optional, Protocol, Tuple

from motedeck.platform_contracts import (
    ContractError,
    InputCapabilities,
    MAX_MOVE_DELTA,
    MAX_SCROLL_DELTA,
    PermissionStatus,
)

# macOS virtual keycodes (Carbon HIToolbox Events.h)
MAC_KEYCODES: Dict[str, int] = {
    "a": 0x00,
    "c": 0x08,
    "v": 0x09,
    "m": 0x2E,
    "return": 0x24,
    "tab": 0x30,
    "space": 0x31,
    "delete": 0x33,
    "escape": 0x35,
    "page_up": 0x74,
    "page_down": 0x79,
    "left": 0x7B,
    "right": 0x7C,
    "down": 0x7D,
    "up": 0x7E,
}

# CGEventFlags bitmasks
FLAG_SHIFT = 0x00020000
FLAG_CONTROL = 0x00040000
FLAG_OPTION = 0x00080000
FLAG_COMMAND = 0x00100000

# Semantic action catalog -> (macOS virtual keycode, CGEventFlags)
ACTION_TO_MAC_KEY: Dict[str, Tuple[int, int]] = {
    "keyboard.arrow.up": (MAC_KEYCODES["up"], 0),
    "keyboard.arrow.down": (MAC_KEYCODES["down"], 0),
    "keyboard.arrow.left": (MAC_KEYCODES["left"], 0),
    "keyboard.arrow.right": (MAC_KEYCODES["right"], 0),
    "keyboard.enter": (MAC_KEYCODES["return"], 0),
    "keyboard.ctrl_enter": (MAC_KEYCODES["return"], FLAG_COMMAND),
    "keyboard.shift_enter": (MAC_KEYCODES["return"], FLAG_SHIFT),
    "keyboard.backspace": (MAC_KEYCODES["delete"], 0),
    "keyboard.escape": (MAC_KEYCODES["escape"], 0),
    "keyboard.tab": (MAC_KEYCODES["tab"], 0),
    "keyboard.copy": (MAC_KEYCODES["c"], FLAG_COMMAND),
    "keyboard.paste": (MAC_KEYCODES["v"], FLAG_COMMAND),
    "keyboard.page_up": (MAC_KEYCODES["page_up"], 0),
    "keyboard.page_down": (MAC_KEYCODES["page_down"], 0),
    "window.minimize_foreground": (MAC_KEYCODES["m"], FLAG_COMMAND),
    "window.switch_app": (MAC_KEYCODES["tab"], FLAG_COMMAND),
}

POINTER_CLICKS = {
    "pointer.click.left": "left",
    "pointer.click.right": "right",
    "pointer.click.middle": "middle",
}

POINTER_STEP = 32
POINTER_MOVES = {
    "pointer.move.up": (0, -POINTER_STEP),
    "pointer.move.down": (0, POINTER_STEP),
    "pointer.move.left": (-POINTER_STEP, 0),
    "pointer.move.right": (POINTER_STEP, 0),
}


class QuartzBridge(Protocol):
    """Low-level macOS Quartz/AX bridge (mockable in headless cloud CI)."""

    def is_accessibility_trusted(self) -> bool: ...

    def is_input_monitoring_granted(self) -> bool: ...

    def post_key_tap(self, keycode: int, flags: int) -> None: ...

    def post_mouse_move(self, dx: int, dy: int) -> None: ...

    def post_mouse_click(self, button: str) -> None: ...

    def post_scroll(self, dx: int, dy: int) -> None: ...

    def set_left_button_down(self, down: bool) -> None: ...

    def focused_element_token(self) -> Optional[str]: ...


class NativeQuartzBridge:
    """ctypes wrapper around macOS ApplicationServices / CoreGraphics."""

    def __init__(self) -> None:
        if sys.platform != "darwin":
            raise ContractError("backend_unavailable", "NativeQuartzBridge requires macOS")
        self._app_services = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        self._app_services.AXIsProcessTrusted.restype = ctypes.c_bool
        self._cg = ctypes.CDLL(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        self._cg.CGPreflightListenEventAccess.restype = ctypes.c_bool

    def is_accessibility_trusted(self) -> bool:
        return bool(self._app_services.AXIsProcessTrusted())

    def is_input_monitoring_granted(self) -> bool:
        return bool(self._cg.CGPreflightListenEventAccess())

    def post_key_tap(self, keycode: int, flags: int) -> None:
        kCGHIDEventTap = 0
        self._cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
        self._cg.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
        self._cg.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        self._cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        self._cg.CFRelease.argtypes = [ctypes.c_void_p]
        for down in (True, False):
            ev = self._cg.CGEventCreateKeyboardEvent(None, keycode, down)
            if not ev:
                raise ContractError("cgevent_failed", "CGEventCreateKeyboardEvent returned NULL")
            try:
                if flags:
                    self._cg.CGEventSetFlags(ev, flags)
                self._cg.CGEventPost(kCGHIDEventTap, ev)
            finally:
                self._cg.CFRelease(ev)

    def post_mouse_move(self, dx: int, dy: int) -> None:
        # Phase 1 hardware hook: relative CGEventPost delta will be wired to
        # current CGEventGetLocation + kCGEventMouseMoved during real-Mac pass.
        raise ContractError("native_mouse_unwired", f"delta=({dx},{dy})")

    def post_mouse_click(self, button: str) -> None:
        raise ContractError("native_mouse_unwired", f"button={button}")

    def post_scroll(self, dx: int, dy: int) -> None:
        kCGHIDEventTap = 0
        kCGScrollEventUnitLine = 1
        self._cg.CGEventCreateScrollWheelEvent.restype = ctypes.c_void_p
        self._cg.CGEventCreateScrollWheelEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_int32,
            ctypes.c_int32,
        ]
        self._cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        self._cg.CFRelease.argtypes = [ctypes.c_void_p]
        ev = self._cg.CGEventCreateScrollWheelEvent(None, kCGScrollEventUnitLine, 2, -dy, -dx)
        if not ev:
            raise ContractError("cgevent_failed", "CGEventCreateScrollWheelEvent returned NULL")
        try:
            self._cg.CGEventPost(kCGHIDEventTap, ev)
        finally:
            self._cg.CFRelease(ev)

    def set_left_button_down(self, down: bool) -> None:
        raise ContractError("drag_disabled", "native drag disabled in Phase 1")

    def focused_element_token(self) -> Optional[str]:
        return None


class MacOSInputBackend:
    """macOS input backend implementing ``motedeck.platform_contracts.InputBackend``."""

    def __init__(
        self,
        bridge: Optional[QuartzBridge] = None,
        *,
        allow_drag: bool = False,
    ) -> None:
        self._bridge: QuartzBridge = bridge if bridge is not None else NativeQuartzBridge()
        self._caps = InputCapabilities(pointer=True, keyboard=True, scroll=True, drag=allow_drag)
        self._drag_active = False

    @property
    def backend_name(self) -> str:
        return "macos_cgevent"

    def capabilities(self) -> InputCapabilities:
        return self._caps

    def check_permissions(self) -> PermissionStatus:
        return PermissionStatus(
            accessibility_override=self._bridge.is_accessibility_trusted(),
            input_monitoring=self._bridge.is_input_monitoring_granted(),
            bluetooth=True,
            microphone=True,
            local_network=True,
        )

    def _require_control(self) -> None:
        if not self._bridge.is_accessibility_trusted():
            raise ContractError(
                "permission_denied",
                "macOS Accessibility / System & App Protection Override not granted",
            )

    def execute_action(self, action_id: str) -> None:
        self._require_control()
        if action_id in ACTION_TO_MAC_KEY:
            keycode, flags = ACTION_TO_MAC_KEY[action_id]
            self._bridge.post_key_tap(keycode, flags)
            return
        if action_id in POINTER_CLICKS:
            self._bridge.post_mouse_click(POINTER_CLICKS[action_id])
            return
        if action_id in POINTER_MOVES:
            dx, dy = POINTER_MOVES[action_id]
            self.move_pointer(dx, dy)
            return
        raise ContractError("action_unavailable", f"unsupported action {action_id}")

    def move_pointer(self, dx: int, dy: int) -> None:
        self._require_control()
        if type(dx) is not int or type(dy) is not int:
            raise ContractError("invalid_delta", "non-integer move delta")
        if abs(dx) > MAX_MOVE_DELTA or abs(dy) > MAX_MOVE_DELTA:
            raise ContractError("invalid_delta", "move delta exceeds 128")
        self._bridge.post_mouse_move(dx, dy)

    def scroll(self, dx: int, dy: int) -> None:
        self._require_control()
        if type(dx) is not int or type(dy) is not int:
            raise ContractError("invalid_delta", "non-integer scroll delta")
        if abs(dx) > MAX_SCROLL_DELTA or abs(dy) > MAX_SCROLL_DELTA:
            raise ContractError("invalid_delta", "scroll delta exceeds 8")
        self._bridge.post_scroll(dx, dy)

    def set_drag(self, enabled: bool) -> None:
        self._require_control()
        if not self._caps.drag:
            raise ContractError("drag_disabled", "drag capability disabled")
        self._drag_active = bool(enabled)
        self._bridge.set_left_button_down(self._drag_active)

    def release_all(self) -> None:
        if self._drag_active:
            self._drag_active = False
            try:
                self._bridge.set_left_button_down(False)
            except ContractError:
                pass

    def focused_element_token(self) -> Optional[str]:
        return self._bridge.focused_element_token()
