import unittest
from unittest.mock import patch

from motedeck.wetype_continuation import focus_diagnostics as diag


class Windows:
    def __init__(self):
        self.window = 11
        self.focus = 33
        self.capture = self.caret = self.menu = 0
        self.gui_flags = 0
        self.cursor_flags = 0
        self.gui_ok = self.cursor_ok = True
        self.windows = None
        self.class_name = "TestEdit"
        self.layout = 134481924
        self.ime_open = 0
        self.ime_ok = True

    def GetForegroundWindow(self):
        return next(self.windows) if self.windows else self.window

    def GetWindowThreadProcessId(self, window, pid):
        pid._obj.value = 22
        return 44

    def GetClassNameW(self, window, buf, capacity):
        buf.value = self.class_name
        return len(buf.value)

    def GetGUIThreadInfo(self, thread, info):
        state = info._obj
        state.flags, state.focus = self.gui_flags, self.focus
        state.capture, state.caret, state.menu = self.capture, self.caret, self.menu
        return self.gui_ok

    def GetCursorInfo(self, out):
        out._obj.flags = self.cursor_flags
        return self.cursor_ok

    def GetKeyboardLayout(self, thread):
        return self.layout

    def SendMessageTimeoutW(self, ime, message, command, value, flags, timeout, out):
        out._obj.value = self.ime_open
        return self.ime_ok


class FocusDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.windows = Windows()
        substitute = patch.object(diag, "_user32", return_value=self.windows)
        substitute.start()
        self.addCleanup(substitute.stop)

    def sample(self):
        return diag.snapshot((11, 22, 33))

    def test_native_caret_and_mouse_pointer_have_separate_states(self):
        self.windows.gui_flags = 1
        self.windows.caret = self.windows.focus
        data = self.sample()
        self.assertTrue(data["same_focus"])
        self.assertTrue(data["native_caret_in_focus"])
        self.assertFalse(data["in_menu"])
        self.assertFalse(data["cursor_showing"])
        self.windows.caret = 0
        self.windows.cursor_flags = 1
        new = self.sample()
        self.assertTrue(new["cursor_showing"])
        self.assertFalse(new["has_native_caret"])
        self.assertTrue(new["same_focus"])

    def test_window_and_control_transitions_are_independent(self):
        self.windows.focus = 99
        self.windows.gui_flags = 4
        self.windows.capture = 77
        data = self.sample()
        self.assertTrue(data["same_foreground"])
        self.assertFalse(data["same_focus"])
        self.assertTrue(data["in_menu"])
        self.assertTrue(data["has_mouse_capture"])
        self.windows.window = 12
        self.assertFalse(self.sample()["same_foreground"])
        self.assertIsNone(diag.snapshot(None)["same_focus"])

    def test_foreground_race_does_not_attribute_focus_or_class(self):
        self.windows.windows = iter((11, 99))
        self.windows.cursor_flags = 2
        data = self.sample()
        self.assertFalse(data["foreground_stable"])
        self.assertIsNone(data["foreground_pid"])
        self.assertIsNone(data["foreground_class"])
        self.assertIsNone(data["same_focus"])
        self.assertTrue(data["cursor_suppressed"])
        self.assertFalse(data["cursor_showing"])

    def test_missing_api_returns_unknown_and_never_raises(self):
        self.windows.gui_ok = self.windows.cursor_ok = False
        self.windows.class_name = "Trace\nField"
        data = self.sample()
        self.assertTrue(data["same_foreground"])
        self.assertEqual(data["foreground_class"], "Trace?Field")
        self.assertIsNone(data["cursor_showing"])
        self.assertIsNone(data["has_keyboard_focus"])
        with patch.object(diag, "_user32", side_effect=OSError("unavailable")):
            self.assertTrue(all(value is None for value in self.sample().values()))

    def test_ime_mode_distinguishes_closed_from_unavailable_and_checks_focus_after_query(self):
        def sample():
            return diag.snapshot((11, 22, 33), sample_ime=True)

        with patch.object(diag, "_default_ime_window", return_value=lambda focus: 77):
            self.assertIs(sample()["ime_open"], False)
            self.windows.ime_open = 1
            self.assertIs(sample()["ime_open"], True)
            self.windows.ime_ok = False
            data = sample()
            self.assertIsNone(data["ime_open"])
            self.assertEqual(data["keyboard_layout"], 134481924)
            self.windows.windows = iter((11, 11, 99))
            data = sample()
            self.assertIsNone(data["ime_open"])
            self.assertIsNone(data["keyboard_layout"])
