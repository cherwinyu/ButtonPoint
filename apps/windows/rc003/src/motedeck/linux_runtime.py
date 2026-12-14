"""Read-only prerequisites; never manufacture a ready hardware receipt."""

from __future__ import annotations
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sys


def check():
    result = {
        "platform": sys.platform,
        "ready": False,
        "scope": "prerequisites only; not RC003 hardware acceptance",
    }
    if not sys.platform.startswith("linux"):
        result["error"] = "Linux runtime check requires Linux"
        return result
    dependencies = {
        name: importlib.util.find_spec(name) is not None
        for name in ("bleak", "dbus_fast", "evdev", "PySide6", "numpy")
    }
    result["dependencies"] = dependencies
    try:
        fd = os.open("/dev/uinput", os.O_RDWR | os.O_CLOEXEC)
        os.close(fd)
        result["uinput_open"] = True
    except OSError as exc:
        result["uinput_open"] = False
        result["uinput_error"] = type(exc).__name__
    paths = list(Path("/dev/input").glob("event*"))
    result["evdev_nodes"] = len(paths)
    result["evdev_readable"] = bool(paths) and all(os.access(p, os.R_OK) for p in paths)
    from . import linux_audio

    result["audio_server"] = linux_audio.available()
    result["bluez"] = False
    if dependencies["dbus_fast"]:
        from .ble_transport_bluez import paired_devices

        try:
            result["paired_devices"] = len(asyncio.run(paired_devices()))
            result["bluez"] = True
        except Exception as exc:
            result["bluez_error"] = type(exc).__name__
    result["ready"] = bool(
        all(dependencies.values())
        and result["uinput_open"]
        and result["evdev_readable"]
        and result["audio_server"]
        and result["bluez"]
    )
    return result


def main():
    result = check()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ready"] else 3
