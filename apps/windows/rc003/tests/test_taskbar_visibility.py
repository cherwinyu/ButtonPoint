"""Taskbar updates are restricted to owned HWNDs and recover native failures."""
from contextlib import nullcontext
import ctypes
import os
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

from motedeck import taskbar_identity_windows as taskbar
from tests.qt_test_bootstrap import QT_TEST_BOOTSTRAP


class _WindowApi:
    def __init__(self, *, visible=True, owner=None):
        self.style = taskbar._WS_EX_APPWINDOW | 8
        self.IsWindow = mock.Mock(return_value=True)
        self.IsWindowVisible = mock.Mock(return_value=visible)
        self.GetWindowThreadProcessId = mock.Mock(side_effect=lambda _hwnd, pid: setattr(
            pid._obj, "value", os.getpid() if owner is None else owner))
        self.GetWindowLongPtrW = mock.Mock(side_effect=lambda *_args: self.style)
        self.SetWindowLongPtrW = mock.Mock(side_effect=self._set_style)
        self.SetWindowPos = mock.Mock(return_value=True)

    def _set_style(self, _hwnd, _index, style):
        old, self.style = self.style, style
        return old


class TaskbarVisibilityTests(unittest.TestCase):
    def _apply(self, api, writer, show):
        with mock.patch.object(taskbar, "_window_api", return_value=api), \
                mock.patch.object(taskbar, "_taskbar_button_writer", return_value=nullcontext(writer)):
            return taskbar.set_window_taskbar_visibility(123, show, platform="win32")

    def test_hide_and_show_keep_unrelated_styles_and_do_not_recreate_the_window(self):
        api = _WindowApi()
        writer = mock.Mock(return_value=True)
        self.assertTrue(self._apply(api, writer, False))
        self.assertEqual(api.style, taskbar._WS_EX_TOOLWINDOW | 8)
        self.assertTrue(self._apply(api, writer, True))
        self.assertEqual(api.style, taskbar._WS_EX_APPWINDOW | 8)
        self.assertEqual(writer.call_args_list, [mock.call(123, False), mock.call(123, True)])
        for call in api.SetWindowPos.call_args_list:
            self.assertEqual(call.args[-1], 0x37)  # no move, resize, z-order or activation

    def test_show_preference_does_not_add_a_hidden_tray_window_to_taskbar(self):
        api = _WindowApi(visible=False)
        writer = mock.Mock(return_value=True)
        self.assertTrue(self._apply(api, writer, True))
        writer.assert_called_once_with(123, False)

    def test_foreign_process_window_is_never_modified(self):
        api = _WindowApi(owner=os.getpid() + 1)
        writer = mock.Mock(return_value=True)
        self.assertFalse(self._apply(api, writer, False))
        api.SetWindowLongPtrW.assert_not_called()
        writer.assert_not_called()

    def test_missing_window_is_never_modified(self):
        api = _WindowApi()
        api.IsWindow.return_value = False
        writer = mock.Mock(return_value=True)
        self.assertFalse(self._apply(api, writer, False))
        api.SetWindowLongPtrW.assert_not_called()
        writer.assert_not_called()

    def test_shell_failure_restores_style_and_previous_button(self):
        api = _WindowApi()
        original = api.style
        writer = mock.Mock(side_effect=[False, True])
        self.assertFalse(self._apply(api, writer, False))
        self.assertEqual(api.style, original)
        self.assertEqual(writer.call_args_list, [mock.call(123, False), mock.call(123, True)])

    def test_style_failure_restores_before_reporting_failure(self):
        api = _WindowApi()
        original = api.style
        api.SetWindowLongPtrW.side_effect = None
        writer = mock.Mock(return_value=True)
        self.assertFalse(self._apply(api, writer, False))
        self.assertEqual(api.style, original)
        writer.assert_called_once_with(123, True)

    def test_com_failure_does_not_change_window_style(self):
        api = _WindowApi()
        with mock.patch.object(taskbar, "_window_api", return_value=api), \
                mock.patch.object(taskbar, "_taskbar_button_writer", side_effect=OSError("unavailable")):
            self.assertFalse(taskbar.set_window_taskbar_visibility(123, False, platform="win32"))
        api.SetWindowLongPtrW.assert_not_called()

    def test_other_platform_does_not_load_windows_apis(self):
        with mock.patch.object(taskbar, "_window_api") as api:
            self.assertFalse(taskbar.set_window_taskbar_visibility(123, False, platform="linux"))
        api.assert_not_called()

    def test_failed_or_foreign_style_update_does_not_write_window_identity(self):
        with mock.patch.object(taskbar, "_set_ex_appwindow", return_value=False), \
                mock.patch.object(taskbar, "_set_hwnd_relaunch_props") as properties:
            self.assertFalse(taskbar.apply_taskbar_app_identity(
                SimpleNamespace(winId=lambda: 123), platform="win32",
            ))
        properties.assert_not_called()


class TaskbarComLifetimeTests(unittest.TestCase):
    def _exercise(self, *, initialize=0, create=0, ready=0):
        calls = []
        function = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
        release = function(ctypes.c_uint32, ctypes.c_void_p)(lambda _obj: calls.append("release") or 0)
        init = function(taskbar.HRESULT, ctypes.c_void_p)(lambda _obj: calls.append("ready") or ready)
        add = function(taskbar.HRESULT, ctypes.c_void_p, ctypes.c_void_p)(lambda _obj, hwnd: calls.append(("add", hwnd)) or 0)
        remove = function(taskbar.HRESULT, ctypes.c_void_p, ctypes.c_void_p)(lambda _obj, hwnd: calls.append(("delete", hwnd)) or 0)
        table = (ctypes.c_void_p * 6)(0, 0, *[ctypes.cast(fn, ctypes.c_void_p).value for fn in (release, init, add, remove)])
        obj = (ctypes.c_void_p * 1)(ctypes.addressof(table))
        ole32 = mock.Mock()
        ole32.CoInitializeEx.return_value = initialize
        def make(_clsid, _outer, _context, _iid, output):
            output._obj.value = ctypes.addressof(obj) if create == 0 else None
            return create
        ole32.CoCreateInstance.side_effect = make
        with mock.patch.object(taskbar.ctypes, "WinDLL", return_value=ole32, create=True), \
                mock.patch.object(taskbar.ctypes, "WINFUNCTYPE", function, create=True):
            if initialize not in (0, 1, -2147417850) or create != 0 or ready != 0:
                with self.assertRaises(OSError):
                    with taskbar._taskbar_button_writer():
                        self.fail("failed COM setup yielded a writer")
            else:
                with taskbar._taskbar_button_writer() as write:
                    self.assertTrue(write(123, False))
                    self.assertTrue(write(123, True))
        return calls, ole32

    def test_success_initializes_before_button_calls_and_balances_com(self):
        for initialized in (0, 1):
            with self.subTest(initialized=initialized):
                calls, ole = self._exercise(initialize=initialized)
                self.assertEqual(calls, ["ready", ("delete", 123), ("add", 123), "release"])
                ole.CoUninitialize.assert_called_once_with()

    def test_existing_other_apartment_is_not_uninitialized(self):
        calls, ole = self._exercise(initialize=-2147417850)
        self.assertEqual(calls[-1], "release")
        ole.CoUninitialize.assert_not_called()

    def test_factory_failure_balances_initialization(self):
        calls, ole = self._exercise(create=-1)
        self.assertEqual(calls, [])
        ole.CoUninitialize.assert_called_once_with()

    def test_list_initialization_failure_releases_the_interface(self):
        calls, ole = self._exercise(ready=-1)
        self.assertEqual(calls, ["ready", "release"])
        ole.CoUninitialize.assert_called_once_with()

    def test_apartment_failure_neither_creates_nor_uninitializes(self):
        calls, ole = self._exercise(initialize=-1)
        self.assertEqual(calls, [])
        ole.CoCreateInstance.assert_not_called()
        ole.CoUninitialize.assert_not_called()


@unittest.skipUnless(sys.platform == "win32", "native Windows window required")
class NativeOwnedWindowTests(unittest.TestCase):
    def _run_window_probe(self, visible):
        probe = r'''
import os
os.environ["QT_QPA_PLATFORM"] = "windows"
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QWindow
from motedeck import taskbar_identity_windows as t
app = QGuiApplication([])
window = QWindow()
window.setTitle("ButtonPoint taskbar QA")
window.setFlag(Qt.WindowDoesNotAcceptFocus, True)
window.resize(240, 100)
window.create()
hwnd = int(window.winId())
visible = os.environ["TASKBAR_NATIVE_VISIBLE"] == "1"
if visible:
    window.show()
    app.processEvents()
try:
    for show in (False, True, False, True):
        assert t.set_window_taskbar_visibility(hwnd, show)
        app.processEvents()
        api = t._window_api()
        style = int(api.GetWindowLongPtrW(hwnd, t._GWL_EXSTYLE))
        assert bool(style & t._WS_EX_APPWINDOW) == show
        assert bool(style & t._WS_EX_TOOLWINDOW) != show
        assert window.isVisible() == visible
        assert int(window.winId()) == hwnd
finally:
    t.set_window_taskbar_visibility(hwnd, False)
    window.hide()
    window.destroy()
print("owned native HWND roundtrip passed")
'''
        result = subprocess.run([sys.executable, "-c", QT_TEST_BOOTSTRAP + probe],
                                env=dict(os.environ, TASKBAR_NATIVE_VISIBLE="1" if visible else "0"),
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_hidden_native_window_roundtrip_keeps_hwnd_and_rejects_ghost_button(self):
        self._run_window_probe(False)

    def test_visible_native_window_roundtrip_keeps_hwnd_and_visibility(self):
        self._run_window_probe(True)
