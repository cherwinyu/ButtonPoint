"""Locates the optional RC003 product photo for the settings window.

The photo itself lives once at the repository root (Resources/RC003-remote-
photo.png) and is not duplicated here; this only searches a couple of
plausible relative locations (packaged build vs. source checkout) and
returns None if it can't be found, so the settings UI degrades to a text-only
button list rather than fabricating or stretching an image (see
XRBM-014 for why this candidate does not
attempt clickable image hotspots).

Frozen (PyInstaller one-dir) layout (XRBM-018 RETRY 1 P2 #4, wording
corrected in XRBM-019 P2 #7 - see XRBM-018's independent review
round 2's product-contract follow-up): the spec's ``datas`` entry collects
the photo under a ``Resources`` folder inside the COLLECT output, which
PyInstaller's bootloader exposes at runtime via ``sys._MEIPASS`` -
documented as "the path to the folder from which the frozen application is
run", i.e. wherever the bootloader actually placed the bundled ``datas``,
regardless of the exact on-disk layout. That is NOT necessarily the same
directory as the executable file itself in a modern one-dir build: since
PyInstaller 6's default one-dir layout, most bundled content (including
anything listed in ``datas``) is placed in the configured one-dir contents
subdirectory (``程序文件`` in current packages)
next to the executable, not loose alongside it, and ``sys._MEIPASS`` points
at that contents directory rather than the top-level dist folder the
``.exe`` itself lives in. Checking ``Path(sys._MEIPASS) / "Resources" /
...`` first (below) is correct regardless of which exact subdirectory
``_MEIPASS`` resolves to, precisely because it is always wherever the
bootloader put ``datas`` - the code does not need to know or assume the
internal layout, only trust ``sys._MEIPASS`` itself. The previous version
of this docstring incorrectly claimed ``sys._MEIPASS`` "equals the
directory containing the frozen executable itself"; that claim is wrong
for this layout and has been removed, without changing the lookup logic
itself, which was already correct. The previous *code* (before XRBM-018)
only checked a ``Resources`` path relative to the process's current working
directory, which is NOT guaranteed to be the executable's own directory
either (it depends on how the user/shortcut launched it) - a real gap
between "the photo was bundled" and "the running app can find it".
``sys._MEIPASS`` is checked first, and only when actually set (i.e. only in
a frozen build); the source-checkout and CWD-relative fallbacks below still
cover the unfrozen/dev case exactly as before.
"""

from __future__ import annotations

import sys
import importlib.machinery
from pathlib import Path
from typing import Iterator, Optional

_PHOTO_FILENAME = "RC003-remote-photo.png"
_RC001_PHOTO_FILENAME = "RC001-remote-photo.png"
_CHROMECAST_PHOTO_FILENAME = "Chromecast-remote-photo.png"
_DEVICE_PROFILES_DIRECTORY = "device-profiles"
_APP_ICON_DIRECTORY = "app_icons"
_APP_ICON_FILENAMES = {
    "off": "remote-mic-stopped.png",
    "waiting": "remote-mic.png",
    "connected": "remote-mic.png",
}


def _source_resource_root() -> Path:
    module_path = Path(__file__).resolve()
    packaged = module_path.parent / "assets"
    if (packaged / _DEVICE_PROFILES_DIRECTORY).is_dir():
        return packaged
    if any(str(module_path).endswith(s) for s in importlib.machinery.EXTENSION_SUFFIXES):
        # Unfrozen native-stage tests use the build's copied resources. Frozen
        # execution still exclusively uses _MEIPASS in the callers below.
        return module_path.parents[2]
    return module_path.parents[5] if len(module_path.parents) > 5 else module_path.parent


def _candidate_paths(profile: str = "xiaomi-rc003") -> Iterator[Path]:
    if profile == "chromecast-remote":
        filename = _CHROMECAST_PHOTO_FILENAME
    elif profile == "xiaomi-rc001":
        filename = _RC001_PHOTO_FILENAME
    else:
        filename = _PHOTO_FILENAME
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        # Packaged (frozen) build: PyInstaller's bootloader sets this before
        # any application code runs, so it's always current - checked
        # dynamically here (not cached at import time) so tests can
        # simulate a frozen bundle by monkeypatching sys._MEIPASS.
        yield Path(frozen_root) / "Resources" / filename
    # Unfrozen packaged build (e.g. launched with CWD already set to the
    # dist folder): PyInstaller spec copies the photo next to the exe.
    yield Path("Resources") / filename
    # Source checkout: apps/windows/rc003/src/motedeck/resources.py -> repo root.
    yield _source_resource_root() / "Resources" / filename
    yield Path(__file__).resolve().parent / "assets" / "Resources" / filename


def find_remote_photo(profile: str = "xiaomi-rc003") -> Optional[Path]:
    for candidate in _candidate_paths(profile):
        if candidate.is_file():
            return candidate
    return None


def _device_profile_directory_candidates() -> Iterator[Path]:
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        yield Path(frozen_root) / _DEVICE_PROFILES_DIRECTORY
        return
    # Source checkout: apps/windows/rc003/src/motedeck/resources.py -> repo root.
    yield _source_resource_root() / _DEVICE_PROFILES_DIRECTORY
    yield Path(__file__).resolve().parent / "assets" / "device-profiles"


def find_device_profiles_directory() -> Optional[Path]:
    """Returns only a real shared-catalog directory; never a CWD fallback."""

    for candidate in _device_profile_directory_candidates():
        if candidate.is_dir():
            return candidate
    return None


def _app_icon_directory_candidates() -> Iterator[Path]:
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        yield Path(frozen_root) / _APP_ICON_DIRECTORY
        return
    yield Path(__file__).resolve().parent / "assets" / "icons"


def find_tray_icon(
    state: str = "waiting",
    *,
    taskbar_is_light: bool = True,
    classic: bool = False,
) -> Optional[Path]:
    """Tray artwork for one existing runtime state.

    Light taskbar uses the dark figure. Dark taskbar uses the light figure.
    The multi-size ``.ico`` is preferred so Windows can pick the 16 or 24
    pixel master instead of scaling the 256 image. A directory that only has
    the PNG (tests, older bundles) still resolves. The retired ``classic``
    keyword is accepted for compatibility and never selects upstream artwork.
    """

    stem = {
        "off": "remote-mic-stopped",
        "waiting": "remote-mic-tray",
        "connected": "remote-mic-connected",
        "error": "remote-mic-error",
        "recording": "remote-mic-recording",
        "paused": "remote-mic-paused",
    }.get(str(state), "remote-mic-tray")
    if not taskbar_is_light:
        stem = f"{stem}-on-dark"
    for directory in _app_icon_directory_candidates():
        ico = directory / f"{stem}.ico"
        png = directory / f"{stem}.png"
        if ico.is_file():
            return ico
        if png.is_file():
            return png
    return None


def find_app_icon(state: str = "waiting", classic: bool = False) -> Optional[Path]:
    """Find ButtonPoint artwork; ignore the retired compatibility keyword."""
    filename = _APP_ICON_FILENAMES.get(str(state), _APP_ICON_FILENAMES["waiting"])
    for directory in _app_icon_directory_candidates():
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None


def find_window_icon(classic: bool = False) -> Optional[Path]:
    """Window icon for the title bar, Alt-Tab, and the taskbar button.

    It never follows the service state. Default ButtonPoint artwork follows
    the system taskbar theme, so a dark taskbar gets the light figure. The
    desktop shortcut still points at ``remote-mic.ico`` (the dark figure).
    The retired ``classic`` keyword is ignored for compatibility.
    """

    from . import taskbar_theme

    filename = (
        "remote-mic.ico"
        if taskbar_theme.taskbar_is_light()
        else "remote-mic-on-dark.ico"
    )
    for directory in _app_icon_directory_candidates():
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None
