"""evdev/uinput backend. No implicit privilege changes or X11/Wayland shortcuts.

The kernel provides the same device protocol under both desktop systems.
The session user must already have udev-granted access. Import opens no device.
"""

from __future__ import annotations
import os
import threading
from . import win32_keys

_lock = threading.RLock()
_device = None
_owned: set[int] = set()
_physical_devices = []
_physical_stamp = None


def _codes():
    from evdev import ecodes as e

    names = {
        "ctrl": "LEFTCTRL",
        "control": "LEFTCTRL",
        "lctrl": "LEFTCTRL",
        "rctrl": "RIGHTCTRL",
        "alt": "LEFTALT",
        "lalt": "LEFTALT",
        "ralt": "RIGHTALT",
        "shift": "LEFTSHIFT",
        "lshift": "LEFTSHIFT",
        "rshift": "RIGHTSHIFT",
        "win": "LEFTMETA",
        "lwin": "LEFTMETA",
        "rwin": "RIGHTMETA",
        "enter": "ENTER",
        "return": "ENTER",
        "escape": "ESC",
        "esc": "ESC",
        "tab": "TAB",
        "space": "SPACE",
        "backspace": "BACKSPACE",
        "delete": "DELETE",
        "insert": "INSERT",
        "home": "HOME",
        "end": "END",
        "pageup": "PAGEUP",
        "pagedown": "PAGEDOWN",
        "up": "UP",
        "down": "DOWN",
        "left": "LEFT",
        "right": "RIGHT",
        "capslock": "CAPSLOCK",
        "volume_up": "VOLUMEUP",
        "volume_down": "VOLUMEDOWN",
        "volume_mute": "MUTE",
        "play_pause": "PLAYPAUSE",
        "media_play_pause": "PLAYPAUSE",
        "media_next_track": "NEXTSONG",
        "media_prev_track": "PREVIOUSSONG",
        "comma": "COMMA",
        "period": "DOT",
        "minus": "MINUS",
        "equal": "EQUAL",
        "slash": "SLASH",
        "backslash": "BACKSLASH",
        "semicolon": "SEMICOLON",
        "apostrophe": "APOSTROPHE",
        "grave": "GRAVE",
        "left_bracket": "LEFTBRACE",
        "right_bracket": "RIGHTBRACE",
    }
    names.update(
        {
            "apps": "COMPOSE",
            "caps_lock": "CAPSLOCK",
            "num_lock": "NUMLOCK",
            "scroll_lock": "SCROLLLOCK",
            "print_screen": "SYSRQ",
            "pause": "PAUSE",
            "browser_back": "BACK",
            "browser_forward": "FORWARD",
            "media_next": "NEXTSONG",
            "media_previous": "PREVIOUSSONG",
            "media_stop": "STOPCD",
            "equals": "EQUAL",
            "backtick": "GRAVE",
            "quote": "APOSTROPHE",
            "numpad_multiply": "KPASTERISK",
            "numpad_add": "KPPLUS",
            "numpad_subtract": "KPMINUS",
            "numpad_decimal": "KPDOT",
            "numpad_divide": "KPSLASH",
        }
    )
    names.update({f"numpad{i}": f"KP{i}" for i in range(10)})
    names.update({c: c.upper() for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
    names.update({f"f{i}": f"F{i}" for i in range(1, 25)})
    out = {}
    for token, name in names.items():
        if token in win32_keys.VK_CODES and hasattr(e, "KEY_" + name):
            out[win32_keys.VK_CODES[token]] = getattr(e, "KEY_" + name)
    return out


def key_code(vk):
    try:
        return _codes()[int(vk)]
    except KeyError as exc:
        raise ValueError("shortcut key has no Linux mapping") from exc


def _get_device():
    global _device
    if os.environ.get("RC003_DISABLE_LIVE_INPUT") == "1":
        raise PermissionError("live input disabled")
    if _device is None:
        from evdev import UInput, ecodes as e

        _device = UInput(
            {
                e.EV_KEY: sorted(
                    set(_codes().values())
                    | {e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE, e.BTN_SIDE, e.BTN_EXTRA}
                ),
                e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL],
            },
            name="ButtonPoint virtual input",
            phys="clickpilot/uinput",
            bustype=e.BUS_VIRTUAL,
        )
    return _device


def _write_keys(events):
    from evdev import ecodes as e

    # Validate whole batch before any native side effect.
    events = [(int(code), int(value)) for code, value in events]
    sent = 0
    device = _get_device()
    for code, value in events:
        try:
            device.write(e.EV_KEY, code, value)
            if value:
                _owned.add(code)
            device.syn()
        except OSError:
            if not sent:
                raise
            return sent
        if value:
            _owned.add(code)
        else:
            _owned.discard(code)
        sent += 1
    return sent


def send_keys(events):
    translated = [(key_code(vk), 0 if up else 1) for vk, up in events]
    with _lock:
        return _write_keys(translated)


def send_mouse(events):
    from evdev import ecodes as e

    buttons = {
        2: (e.BTN_LEFT, 1),
        4: (e.BTN_LEFT, 0),
        8: (e.BTN_RIGHT, 1),
        16: (e.BTN_RIGHT, 0),
        32: (e.BTN_MIDDLE, 1),
        64: (e.BTN_MIDDLE, 0),
    }
    translated = []
    for flags, data in events:
        if flags in buttons:
            translated.append(("key", *buttons[flags]))
        elif flags in (128, 256) and data in (1, 2):
            translated.append(
                (
                    "key",
                    e.BTN_SIDE if data == 1 else e.BTN_EXTRA,
                    1 if flags == 128 else 0,
                )
            )
        elif flags in (2048, 4096):
            # Windows wheel data is in units of 120; preserve direction.
            value = int(data)
            if value >= 2**31:
                value -= 2**32
            translated.append(
                (
                    "rel",
                    e.REL_WHEEL if flags == 2048 else e.REL_HWHEEL,
                    int(value / 120),
                )
            )
        else:
            raise ValueError("unsupported Linux mouse packet")
    with _lock:
        device = _get_device()
        count = 0
        for kind, code, value in translated:
            if kind == "key":
                count += _write_keys([(code, value)])
            else:
                device.write(e.EV_REL, code, value)
                device.syn()
                count += 1
        return count


def move(dx, dy):
    from evdev import ecodes as e

    with _lock:
        device = _get_device()
        device.write(e.EV_REL, e.REL_X, int(dx))
        device.write(e.EV_REL, e.REL_Y, int(dy))
        device.syn()


def _physical_code_is_down(code):
    """Cache read-only fds; refresh on input-directory changes, never guess UP."""
    global _physical_stamp, _physical_devices
    from evdev import InputDevice, ecodes as e
    from pathlib import Path

    directory = Path("/dev/input")
    with _lock:
        stat = directory.stat()
        stamp = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns)
        if stamp != _physical_stamp:
            opened = []
            try:
                paths = sorted(directory.glob("event*"))
                if not paths:
                    raise PermissionError("physical key state is unavailable")
                for path in paths:
                    device = InputDevice(path)
                    try:
                        if (
                            device.phys == "clickpilot/uinput"
                            or e.EV_KEY not in device.capabilities()
                        ):
                            device.close()
                        else:
                            opened.append(device)
                    except BaseException:
                        device.close()
                        raise
            except BaseException:
                for device in opened:
                    device.close()
                raise
            for device in _physical_devices:
                device.close()
            _physical_devices = opened
            _physical_stamp = stamp
        # Query all devices even after a DOWN is seen; inaccessible state must
        # not be silently promoted to a successful ownership snapshot.
        states = [code in device.active_keys() for device in _physical_devices]
        return any(states)


def physical_key_is_down(vk):
    return _physical_code_is_down(key_code(vk))


def physical_button_is_down(button):
    from evdev import ecodes as e

    code = {
        "left": e.BTN_LEFT,
        "right": e.BTN_RIGHT,
        "middle": e.BTN_MIDDLE,
        "x1": e.BTN_SIDE,
        "x2": e.BTN_EXTRA,
    }[button]
    return _physical_code_is_down(code)


def tracking_available(vk_codes):
    try:
        for vk in vk_codes:
            physical_key_is_down(vk)
    except (OSError, ValueError):
        return False
    return True


def close():
    global _device, _physical_stamp, _physical_devices
    with _lock:
        if _device is None and not _physical_devices:
            return True
        # Retain owner on failure, so cleanup can be retried without stuck keys.
        for code in tuple(_owned):
            if _write_keys([(code, 0)]) != 1:
                raise OSError("Linux key release incomplete")
        if _device is not None:
            _device.close()
            _device = None
        for device in tuple(_physical_devices):
            device.close()
            _physical_devices.remove(device)
        _physical_stamp = None
        return True
