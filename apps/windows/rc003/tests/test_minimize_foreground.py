import unittest

from motedeck import qt_settings_app, win32_input
from motedeck.win32_input import ForegroundWindow


def _window(**overrides) -> ForegroundWindow:
    fields = dict(
        hwnd=42,
        is_window=True,
        visible=True,
        iconic=False,
        shell=False,
        own_process=False,
    )
    fields.update(overrides)
    return ForegroundWindow(**fields)


class _FakePopup:
    def __init__(self, **properties):
        self._properties = properties

    def property(self, name):
        return self._properties.get(name)


class MinimizeForegroundTests(unittest.TestCase):
    def setUp(self):
        win32_input.register_own_main_settings_window(0)

    def tearDown(self):
        win32_input.register_own_main_settings_window(0)

    def test_minimizes_the_same_application_window_once(self):
        calls = []
        window = _window()

        result = win32_input.minimize_foreground_window(
            _query=lambda: window,
            _minimize=lambda hwnd: calls.append(hwnd) or True,
        )

        self.assertEqual(result, "minimized")
        self.assertEqual(calls, [42])

    def test_shell_desktop_and_taskbar_are_not_minimized(self):
        calls = []
        result = win32_input.minimize_foreground_window(
            _query=lambda: _window(shell=True),
            _minimize=lambda hwnd: calls.append(hwnd) or True,
        )
        self.assertEqual(result, "shell")
        self.assertEqual(calls, [])

    def test_own_process_is_not_minimized(self):
        calls = []
        result = win32_input.minimize_foreground_window(
            _query=lambda: _window(own_process=True),
            _minimize=lambda hwnd: calls.append(hwnd) or True,
        )
        self.assertEqual(result, "own_process")
        self.assertEqual(calls, [])

    def test_own_main_settings_window_is_minimized(self):
        calls = []
        result = win32_input.minimize_foreground_window(
            _query=lambda: _window(own_process=True, own_main_settings=True),
            _minimize=lambda hwnd: calls.append(hwnd) or True,
        )
        self.assertEqual(result, "minimized")
        self.assertEqual(calls, [42])

    def test_own_modal_or_draft_dialog_is_not_minimized(self):
        calls = []
        result = win32_input.minimize_foreground_window(
            _query=lambda: _window(
                own_process=True,
                own_main_settings=True,
                own_modal=True,
            ),
            _minimize=lambda hwnd: calls.append(hwnd) or True,
        )
        self.assertEqual(result, "own_modal")
        self.assertEqual(calls, [])

    def test_owned_dialog_window_is_not_minimized(self):
        calls = []
        result = win32_input.minimize_foreground_window(
            _query=lambda: _window(own_process=True, own_modal=True),
            _minimize=lambda hwnd: calls.append(hwnd) or True,
        )
        self.assertEqual(result, "own_modal")
        self.assertEqual(calls, [])

    def test_shell_protection_still_wins_over_own_main_settings(self):
        calls = []
        result = win32_input.minimize_foreground_window(
            _query=lambda: _window(
                shell=True,
                own_process=True,
                own_main_settings=True,
            ),
            _minimize=lambda hwnd: calls.append(hwnd) or True,
        )
        self.assertEqual(result, "shell")
        self.assertEqual(calls, [])

    def test_invalid_hidden_and_already_minimized_windows_are_skipped(self):
        calls = []
        for window in (
            None,
            _window(hwnd=0, is_window=False, visible=False),
            _window(visible=False),
            _window(iconic=True),
        ):
            result = win32_input.minimize_foreground_window(
                _query=lambda window=window: window,
                _minimize=lambda hwnd: calls.append(hwnd) or True,
            )
            self.assertEqual(result, "no_target")
        self.assertEqual(calls, [])

    def test_focus_change_before_minimize_does_nothing(self):
        calls = []
        windows = iter((_window(hwnd=7), _window(hwnd=8)))
        result = win32_input.minimize_foreground_window(
            _query=lambda: next(windows),
            _minimize=lambda hwnd: calls.append(hwnd) or True,
        )
        self.assertEqual(result, "focus_changed")
        self.assertEqual(calls, [])

    def test_invalid_handle_at_minimize_time_is_not_retried(self):
        calls = []
        result = win32_input.minimize_foreground_window(
            _query=lambda: _window(),
            _minimize=lambda hwnd: calls.append(hwnd) or False,
        )
        self.assertEqual(result, "invalid")
        self.assertEqual(calls, [42])

    def test_product_executable_names_do_not_match_python(self):
        self.assertTrue(
            win32_input.executable_is_this_product(
                r"C:\test-profile\AppData\Local\MoteDeck\MoteDeck 0.2.3.exe"
            )
        )
        self.assertTrue(
            win32_input.executable_is_this_product("RemoteMicRC003.exe")
        )
        self.assertFalse(win32_input.executable_is_this_product("python.exe"))
        self.assertFalse(win32_input.executable_is_this_product("notepad.exe"))
        self.assertFalse(win32_input.executable_is_this_product("MoteDeckNotes.exe"))

    def test_registered_main_settings_roles_and_modal_checker(self):
        win32_input.register_own_main_settings_window(42)
        self.assertEqual(
            win32_input._own_window_roles(42, own_process=True),
            (True, False),
        )
        self.assertEqual(
            win32_input._own_window_roles(99, own_process=True),
            (False, False),
        )
        self.assertEqual(
            win32_input._own_window_roles(99, own_process=True, owner_hwnd=42),
            (False, True),
        )
        self.assertEqual(
            win32_input._own_window_roles(42, own_process=True, modal_visible=True),
            (True, True),
        )
        self.assertEqual(
            win32_input._own_window_roles(7, own_process=False, owner_hwnd=42),
            (False, False),
        )

    def test_visible_modal_popup_properties(self):
        self.assertFalse(win32_input.is_visible_modal_popup())
        self.assertFalse(
            win32_input.is_visible_modal_popup(modal=True, visible=False)
        )
        self.assertTrue(
            win32_input.is_visible_modal_popup(modal=True, visible=True)
        )
        self.assertFalse(
            win32_input.is_visible_modal_popup(
                modal=True, visible=True, opened=False
            )
        )
        self.assertTrue(
            win32_input.is_visible_modal_popup(
                modal=True, visible=False, opened=True
            )
        )

    def test_settings_window_modal_children_are_detected_without_qt(self):
        open_dialog = _FakePopup(modal=True, visible=True, opened=True)
        closed_dialog = _FakePopup(modal=True, visible=False, opened=False)
        ordinary = _FakePopup(visible=True)
        self.assertTrue(
            qt_settings_app.settings_window_has_visible_modal(
                object(),
                _children=[ordinary, open_dialog],
            )
        )
        self.assertFalse(
            qt_settings_app.settings_window_has_visible_modal(
                object(),
                _children=[ordinary, closed_dialog],
            )
        )


if __name__ == "__main__":
    unittest.main()
