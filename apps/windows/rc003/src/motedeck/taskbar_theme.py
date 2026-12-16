"""Which figure to draw on the Windows taskbar.

The notification area follows the system theme (SystemUsesLightTheme), not
the app theme (AppsUseLightTheme) and not ButtonPoint's own appearance
setting. A light app on a dark taskbar still needs the light figure.
"""

from __future__ import annotations

import os
import sys
from typing import Callable, Optional


_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_ENV = "CLICKPILOT_TASKBAR_LIGHT"


def _registry_system_uses_light_theme() -> Optional[int]:
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE) as key:
            value, _kind = winreg.QueryValueEx(key, "SystemUsesLightTheme")
    except OSError:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def taskbar_is_light(
    reader: Optional[Callable[[], Optional[int]]] = None,
) -> bool:
    """True when the taskbar background is light, so the figure should be dark.

    ``CLICKPILOT_TASKBAR_LIGHT`` overrides the registry for tests and for
    hosts that have no Windows personalize key. It is not a background
    service. When nothing can be read, the fallback is a light taskbar.
    """

    override = os.environ.get(_ENV)
    if override is not None and override.strip() != "":
        return override.strip() not in {"0", "false", "False", "no"}
    value = (reader or _registry_system_uses_light_theme)()
    if value is None:
        return True
    return int(value) != 0
