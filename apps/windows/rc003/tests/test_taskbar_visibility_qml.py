"""Real settings clicks keep taskbar preference and existing tray-close distinct."""
import json
import os
import subprocess
import sys
import tempfile
from textwrap import indent
import unittest

from tests.qt_test_bootstrap import QT_TEST_BOOTSTRAP
from tests.test_qt_settings_app import _HAS_PYSIDE6, _THREE_PAGE_LAYOUT_PROBE_SCRIPT


_SETUP = _THREE_PAGE_LAYOUT_PROBE_SCRIPT.split(
    '\ntab_bar = find_child(window, "tabBar")', 1
)[0].replace(
    "app = QGuiApplication.instance() or QGuiApplication([])",
    """app = QGuiApplication.instance() or QGuiApplication([])
from PySide6.QtCore import QStandardPaths
QStandardPaths.setTestModeEnabled(True)
app.setOrganizationName("ButtonPointTests")
app.setApplicationName(os.path.basename(os.environ["LOCALAPPDATA"]))
from PySide6.QtGui import QFontDatabase
for name in ("segoeui.ttf", "msyh.ttc", "SegoeIcons.ttf", "segmdl2.ttf"):
    path = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", name)
    if os.path.isfile(path):
        QFontDatabase.addApplicationFont(path)""",
)

_PROBE = r'''
from unittest.mock import patch
from motedeck import taskbar_identity_windows as native
from motedeck.ui_translation import install_ui_translator

mouse_controller._timer.stop()
controller._refresh_bridge_status = lambda: False
diagnostics_controller.refreshDiagnostics = lambda: None
for name in ("bridgeStatusRefreshTimer", "bridgeLaunchPollTimer"):
    timer = find_child(window, name)
    if timer is not None:
        timer.setProperty("running", False)
tab = find_child(window, "tabBar")
tab.setProperty("currentIndex", 4)
render(window, app)
switch = find_child(window, "taskbarIconHiddenSwitch")
row = find_child(window, "taskbarIconRow")
close = find_child(window, "closeBehaviorSwitch")
assert switch is not None and row.isVisible()
assert not switch.property("checked")
assert close.property("checked") and controller.closeBehavior == "hide_to_tray"
hwnd = int(window.winId())
controller._settings_window_hwnd = hwnd

def click(control):
    assert control.isVisible() and control.property("enabled")
    point = control.mapToScene(QPointF(control.width() / 2, control.height() / 2)).toPoint()
    assert 0 <= point.x() < window.width() and 0 <= point.y() < window.height()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    render(window, app, 3)

with patch.object(native, "set_window_taskbar_visibility", return_value=True) as apply:
    click(switch)
    assert switch.property("checked") and controller.taskbarIconHidden
    apply.assert_called_once_with(hwnd, False)
    assert window.isVisible() and int(window.winId()) == hwnd
    assert m.config.load_config(m.config.config_path())["taskbar_icon_hidden"]
    assert controller.closeBehavior == "hide_to_tray" and close.property("checked")
    QMetaObject.invokeMethod(window, "requestWindowHide")
    render(window, app, 3)
    assert not window.isVisible()
    QMetaObject.invokeMethod(window, "restoreWindow")
    render(window, app, 3)
    assert window.isVisible() and switch.property("checked")
    assert int(window.winId()) == hwnd
    click(switch)
    assert not switch.property("checked") and not controller.taskbarIconHidden
    assert not m.config.load_config(m.config.config_path())["taskbar_icon_hidden"]

with patch.object(native, "set_window_taskbar_visibility", return_value=False):
    click(switch)
    assert not switch.property("checked")
    assert "无法更新任务栏图标" in controller.errorMessage
controller._set_error_message("")

with patch.object(native, "set_window_taskbar_visibility", return_value=True):
    with patch.object(m.config, "save_config_and_load", side_effect=OSError("locked")):
        click(switch)
    assert not switch.property("checked")
    assert "常规设置保存失败" in controller.errorMessage
controller._set_error_message("")

# Existing close choice is still the same control and independent setting.
click(close)
assert controller.closeBehavior == "quit" and not close.property("checked")
assert not controller.taskbarIconHidden
click(close)
assert controller.closeBehavior == "hide_to_tray" and close.property("checked")
assert not controller.taskbarIconHidden

translator = install_ui_translator(app, engine, m._qml_directory())
engine.setUiLanguage("en")
render(window, app, 3)
assert row.property("titleText") == "Hide taskbar icon"
assert "tray icon" in row.property("descriptionText")
engine.setUiLanguage("zh-CN")
render(window, app, 3)
directory = os.environ.get("TASKBAR_VISIBILITY_SCREENSHOTS")
if directory:
    assert window.grabWindow().save(os.path.join(directory, os.environ["PROBE_STYLE"] + "-settings.png"))
assert not warnings, [warning.toString() for warning in warnings]
assert mouse_controller.shutdown()
controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print(json.dumps({"taskbar_choice": "persisted", "close_behavior": "unchanged", "hwnd_stable": True}))
'''


@unittest.skipUnless(_HAS_PYSIDE6 and sys.platform == "win32", "Windows settings UI required")
class TaskbarSettingsQmlTests(unittest.TestCase):
    def _run_style(self, style):
        with tempfile.TemporaryDirectory(prefix="ButtonPointTaskbar-") as directory:
            env = dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                       RC003_DISABLE_LIVE_INPUT="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
                       PROBE_STYLE=style, PROBE_WIDTH="1160", PROBE_HEIGHT="680")
            # Keep the mouse worker and its shutdown assertion while isolating status file I/O.
            script = QT_TEST_BOOTSTRAP + (
                "from tests.qt_test_bootstrap import without_mouse_status_disk_writes\n"
                "with without_mouse_status_disk_writes():\n"
            ) + indent(_SETUP + _PROBE, "    ")
            result = subprocess.run([sys.executable, "-c", script],
                                    env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(json.loads(result.stdout.strip().splitlines()[-1])["hwnd_stable"])

    def test_basic_settings_clicks(self):
        self._run_style("Basic")

    def test_windows_settings_clicks(self):
        self._run_style("FluentWinUI3")


if __name__ == "__main__":
    unittest.main()
