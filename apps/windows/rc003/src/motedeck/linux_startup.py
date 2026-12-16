"""Owned XDG desktop autostart, with no shell or Windows registry fallback."""

from __future__ import annotations
import os
from pathlib import Path
import sys

_MARKER = "X-ClickPilot-Owned=true"


def path():
    base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    if not base.is_absolute():
        base = Path.home() / ".config"
    return base / "autostart" / "clickpilot.desktop"


def desktop_text():
    def quote(value):
        if any(c in value for c in "\0\n\r"):
            raise ValueError("invalid Exec argument")
        return (
            '"'
            + value.replace("\\", "\\\\\\\\")
            .replace('"', '\\"')
            .replace("`", "\\`")
            .replace("$", "\\$")
            .replace("%", "%%")
            + '"'
        )

    command = [sys.executable, "-m", "motedeck", "--background"]
    return (
        "[Desktop Entry]\nType=Application\nName=ButtonPoint\nExec="
        + " ".join(map(quote, command))
        + "\nTerminal=false\n"
        + _MARKER
        + "\n"
    )


def read():
    from .startup_windows import StartupState

    try:
        return StartupState(path().read_text() == desktop_text())
    except FileNotFoundError:
        return StartupState(False)
    except OSError as exc:
        return StartupState(False, type(exc).__name__)


def set_enabled(enabled):
    from .startup_windows import StartupState
    from .atomic_files import write_text_atomic

    target = path()
    try:
        if target.exists() and _MARKER not in target.read_text().splitlines():
            return StartupState(False, "Unowned autostart entry was not modified")
        if enabled:
            target.parent.mkdir(parents=True, exist_ok=True)
            write_text_atomic(target, desktop_text())
        else:
            target.unlink(missing_ok=True)
        return read()
    except (OSError, ValueError) as exc:
        return StartupState(False, type(exc).__name__)
