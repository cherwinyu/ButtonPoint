"""Decorative taskbar overlay for the settings window's active skin."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from PySide6.QtCore import QAbstractNativeEventFilter, QTimer

from ..taskbar_identity_windows import set_skin_taskbar_badge


class TaskbarSkinBadge(QAbstractNativeEventFilter):
    def __init__(self, app, window, is_hidden):
        super().__init__()
        self._app = app
        self._window = window
        self._hwnd = int(window.winId())
        self._is_hidden = is_hidden
        register = ctypes.WinDLL("user32").RegisterWindowMessageW
        register.argtypes = (wintypes.LPCWSTR,)
        register.restype = wintypes.UINT
        self._created_message = register("TaskbarButtonCreated")
        self._source = None
        self._temporary = None
        self._ico = None
        self._applied = False
        self._closed = False
        app.installNativeEventFilter(self)
        app.aboutToQuit.connect(self.close)

    def set_artwork(self, path: Path | None):
        if self._closed or self._source == path:
            return
        self._source = path
        self._ico = None
        if path is not None:
            try:
                if self._temporary is None:
                    self._temporary = TemporaryDirectory(prefix="buttonpoint-taskbar-badge-")
                ico = Path(self._temporary.name) / "badge.ico"
                with Image.open(path, formats=("PNG",)) as artwork:
                    artwork.convert("RGBA").save(ico, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
                self._ico = ico
            except (OSError, ValueError):
                self._source = None
        self.refresh()

    def refresh(self, *_args):
        if self._closed:
            return
        desired = self._ico if self._window.isVisible() and not self._is_hidden() else None
        if (desired is not None or self._applied) and set_skin_taskbar_badge(self._hwnd, desired):
            self._applied = desired is not None

    def nativeEventFilter(self, event_type, message):
        if self._created_message and bytes(event_type) == b"windows_generic_MSG":
            incoming = wintypes.MSG.from_address(int(message))
            if incoming.hWnd == self._hwnd and incoming.message == self._created_message:
                QTimer.singleShot(0, self.refresh)
        return False, 0

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._app.removeNativeEventFilter(self)
        if self._applied:
            set_skin_taskbar_badge(self._hwnd, None)
        if self._temporary is not None:
            self._temporary.cleanup()
