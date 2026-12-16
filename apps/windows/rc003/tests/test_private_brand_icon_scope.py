"""Mock-only regression coverage for private ButtonPoint icon updates."""

from __future__ import annotations

import ast
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from motedeck import window_chrome_windows


class PrivateIconScopeTests(unittest.TestCase):
    def test_native_theme_updates_reuse_four_private_handles(self):
        chrome = window_chrome_windows
        user32 = mock.Mock()
        user32.LoadImageW.side_effect = range(1, 120)
        with (
            TemporaryDirectory() as directory,
            mock.patch.object(chrome.ctypes, "WinDLL", return_value=user32, create=True),
            mock.patch.object(chrome, "_native_icon_handles", {}, create=True),
        ):
            paths = [
                Path(directory, name)
                for name in ("remote-mic.ico", "remote-mic-on-dark.ico")
            ]
            for path in paths:
                path.touch()
            external = Path(directory, "MoteDeck.ico")
            external.touch()
            retired = Path(directory, "remote-mic-classic.ico")
            retired.touch()
            nested = Path(directory, "external-copy")
            nested.mkdir()
            alternate = nested / paths[0].name
            alternate.touch()
            window = SimpleNamespace(winId=lambda: 1)
            for _ in range(15):
                for path in paths:
                    self.assertTrue(chrome.apply_native_window_icon(window, str(path), platform="win32"))
            self.assertEqual(user32.LoadImageW.call_count, 4)
            self.assertFalse(chrome.apply_native_window_icon(window, str(external), platform="win32"))
            self.assertFalse(chrome.apply_native_window_icon(window, str(retired), platform="win32"))
            self.assertFalse(chrome.apply_native_window_icon(window, str(alternate), platform="win32"))
            self.assertEqual(user32.LoadImageW.call_count, 4)
            self.assertEqual(user32.SendMessageW.call_count, 60)
            self.assertEqual(user32.SetClassLongPtrW.call_count, 60)
            user32.DestroyIcon.assert_not_called()

    def test_failed_native_load_is_not_cached(self):
        chrome = window_chrome_windows
        user32 = mock.Mock()
        user32.LoadImageW.side_effect = [23, 0, 24, 25]
        with (
            TemporaryDirectory() as directory,
            mock.patch.object(chrome.ctypes, "WinDLL", return_value=user32, create=True),
            mock.patch.object(chrome, "_native_icon_handles", {}, create=True),
        ):
            path = Path(directory, "remote-mic.ico")
            path.touch()
            window = SimpleNamespace(winId=lambda: 1)
            self.assertFalse(chrome.apply_native_window_icon(window, str(path), platform="win32"))
            self.assertTrue(chrome.apply_native_window_icon(window, str(path), platform="win32"))
            self.assertEqual(user32.LoadImageW.call_count, 3)

    def test_brand_callback_only_updates_live_private_window_and_taskbar(self):
        # Exercise the real closure body with fake resources and HWND; don't
        # construct the settings runtime (which can touch devices/services).
        source_path = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "qt_settings_app.py"
        parsed = ast.parse(source_path.read_text(encoding="utf-8"))
        callback = next(
            node for node in ast.walk(parsed)
            if isinstance(node, ast.FunctionDef) and node.name == "update_native_window_icon"
        )
        chrome = mock.Mock()
        taskbar = mock.Mock()
        resources = mock.Mock()
        resources.find_window_icon.return_value = "remote-mic.ico"
        controller = SimpleNamespace(taskbarIconHidden=False)
        window = object()
        env = dict(
            window_chrome_windows=chrome, controller=controller,
            resources=resources, root_window=window,
            sys=SimpleNamespace(executable="MoteDeck 0.3.3.exe"),
            __package__="motedeck",
            __builtins__={
                "str": str, "Exception": Exception,
                "__import__": lambda *_args, **_kwargs: SimpleNamespace(taskbar_identity_windows=taskbar),
            },
        )
        exec(compile(ast.Module(body=[callback], type_ignores=[]), str(source_path), "exec"), env)
        update = env[callback.name]
        update()
        controller.taskbarIconHidden = True
        update()
        self.assertEqual(chrome.mock_calls, [
            mock.call.apply_native_window_icon(window, "remote-mic.ico"),
            mock.call.apply_native_window_icon(window, "remote-mic.ico"),
        ])
        self.assertEqual(taskbar.mock_calls, [
            mock.call.apply_taskbar_app_identity(window, icon_path="remote-mic.ico", show_in_taskbar=True),
            mock.call.apply_taskbar_app_identity(window, icon_path="remote-mic.ico", show_in_taskbar=False),
        ])
        self.assertIn(
            "controller.taskbarChromeChanged.connect(update_native_window_icon)",
            source_path.read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
