"""Tests for native Windows settings-window chrome."""

from __future__ import annotations

import ctypes
import unittest
from types import SimpleNamespace
from unittest import mock

from motedeck import window_chrome_windows


class _Color:
    def __init__(self, red: int, green: int, blue: int) -> None:
        self._channels = red, green, blue

    def red(self) -> int:
        return self._channels[0]

    def green(self) -> int:
        return self._channels[1]

    def blue(self) -> int:
        return self._channels[2]


class _Window:
    def __init__(self) -> None:
        self._properties = {
            "nativeBorderColor": _Color(216, 216, 216),
            "nativeCaptionColor": _Color(229, 229, 229),
            "nativeCaptionTextColor": _Color(23, 25, 29),
        }

    def winId(self) -> int:
        return 4321

    def property(self, name: str) -> object:
        return self._properties[name]


class WindowChromeWindowsTests(unittest.TestCase):
    def test_non_windows_is_a_noop(self) -> None:
        self.assertFalse(
            window_chrome_windows.apply_settings_window_chrome(
                _Window(),
                platform="linux",
            )
        )

    def test_applies_border_caption_and_text_colors(self) -> None:
        calls: list[tuple[int, int, int]] = []

        def set_attribute(hwnd, attribute, value, size) -> int:
            calls.append(
                (
                    int(hwnd.value),
                    int(attribute.value),
                    ctypes.cast(value, ctypes.POINTER(ctypes.c_uint32)).contents.value,
                )
            )
            self.assertEqual(int(size.value), ctypes.sizeof(ctypes.c_uint32))
            return 0

        # Model Windows LLP64 locally, not the host Linux c_ulong width.
        windows_types = SimpleNamespace(
            HWND=ctypes.c_void_p, DWORD=ctypes.c_uint32,
        )
        with mock.patch.object(window_chrome_windows, "wintypes", windows_types):
            self.assertTrue(
                window_chrome_windows.apply_settings_window_chrome(
                    _Window(),
                    platform="win32",
                    set_window_attribute=set_attribute,
                )
            )
        self.assertEqual(
            calls,
            [
                (4321, 34, 0x00D8D8D8),
                (4321, 35, 0x00E5E5E5),
                (4321, 36, 0x001D1917),
            ],
        )

    def test_missing_qml_properties_fails_without_touching_dwm(self) -> None:
        class MissingProperties:
            def winId(self) -> int:
                return 4321

        touched = False

        def set_attribute(*_args) -> int:
            nonlocal touched
            touched = True
            return 0

        self.assertFalse(
            window_chrome_windows.apply_settings_window_chrome(
                MissingProperties(),
                platform="win32",
                set_window_attribute=set_attribute,
            )
        )
        self.assertFalse(touched)


class FramelessWindowDpiTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from PySide6 import QtGui
        except ImportError as exc:
            self.skipTest(f"PySide6 unavailable: {exc}")

        self.chrome = window_chrome_windows
        self.window = mock.Mock()
        self.window.winId.return_value = 4321
        self.window.isVisible.return_value = False
        self.window.devicePixelRatio.return_value = 1.0
        self.window.minimumWidth.return_value = 1080
        self.window.minimumHeight.return_value = 660
        self.user32 = mock.Mock()
        self.user32.IsZoomed.return_value = False
        self.user32.GetWindowRect.side_effect = self._get_window_rect
        self.user32.GetDpiForWindow.return_value = 96
        self.app = mock.Mock()
        self.enterContext(mock.patch.object(QtGui, "QGuiApplication"))
        QtGui.QGuiApplication.instance.return_value = self.app
        self.enterContext(mock.patch.object(ctypes, "WinDLL", return_value=self.user32, create=True))
        self.enterContext(mock.patch.object(self.chrome, "_install_dwm"))
        self.enterContext(mock.patch.object(self.chrome, "_filters", []))

    @staticmethod
    def _get_window_rect(_handle, pointer):
        rect = ctypes.cast(pointer, ctypes.POINTER(ctypes.wintypes.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = -1500, -150, -300, 550
        return True

    def _install(self, *, resizable=True) -> None:
        self.assertTrue(self.chrome.install_frameless_window(
            self.window, platform="win32", resizable=resizable,
        ))
        self.event_filter = self.app.installNativeEventFilter.call_args.args[0]

    def _native_message(self, command, lparam):
        msg = ctypes.wintypes.MSG()
        msg.hWnd = self.window.winId()
        msg.message = command
        msg.lParam = lparam
        return self.event_filter.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg))

    def _hit_test(self, x, y):
        lparam = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        return self._native_message(self.chrome._WM_NCHITTEST, lparam)

    def _minimum_track_size(self):
        bounds = self.chrome._MINMAXINFO()
        self.assertEqual(self._native_message(self.chrome._WM_GETMINMAXINFO, ctypes.addressof(bounds)), (True, 0))
        return bounds.ptMinTrackSize.x, bounds.ptMinTrackSize.y

    def test_hit_testing_follows_current_window_dpi_while_qt_lags(self) -> None:
        self._install()
        c = self.chrome
        self.assertEqual(self._hit_test(-1493, -143), (True, c._HTCLIENT))
        self.assertEqual(self._minimum_track_size(), (1080, 660))

        self.user32.GetDpiForWindow.return_value = 144
        self.assertEqual(self._hit_test(-1493, -143), (True, c._HTTOPLEFT))
        self.assertEqual(self._hit_test(-307, -125), (True, c._HTRIGHT))
        self.assertEqual(self._hit_test(-1000, -143), (True, c._HTTOP))
        self.assertEqual(self._hit_test(-1000, 543), (True, c._HTBOTTOM))
        for x in (-900, -500, -450, -400):
            self.assertEqual(self._hit_test(x, -125), (True, c._HTCLIENT))
        self.assertEqual(self._minimum_track_size(), (1620, 990))
        self.assertEqual(self.user32.GetDpiForWindow.call_args.args[0].value, 4321)

        self.user32.IsZoomed.return_value = True
        self.assertEqual(self._hit_test(-1493, -143), (False, 0))
        self.user32.IsZoomed.return_value = False
        self.user32.GetDpiForWindow.return_value = 96
        self.window.devicePixelRatio.return_value = 1.5
        self.assertEqual(self._hit_test(-1493, -143), (True, c._HTCLIENT))
        self.assertEqual(self._minimum_track_size(), (1080, 660))

    def test_dpi_lookup_failure_falls_back_to_qt(self) -> None:
        self._install()
        self.window.devicePixelRatio.return_value = 1.5
        self.user32.GetDpiForWindow.return_value = 0
        self.assertEqual(self._hit_test(-1493, -143), (True, self.chrome._HTTOPLEFT))
        self.user32.GetDpiForWindow.side_effect = OSError("DPI unavailable")
        self.assertEqual(self._minimum_track_size(), (1620, 990))

    def test_missing_dpi_api_does_not_disable_frameless_window(self) -> None:
        del self.user32.GetDpiForWindow
        self.window.devicePixelRatio.return_value = 1.5
        self._install()
        self.assertEqual(self._minimum_track_size(), (1620, 990))


if __name__ == "__main__":
    unittest.main()
