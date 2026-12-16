"""Click the real device-page switches without starting hardware services."""
import json
import os
import subprocess
import sys
import tempfile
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
for font in ("segoeui.ttf", "msyh.ttc", "SegoeIcons.ttf", "segmdl2.ttf"):
    font_path = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", font)
    if os.path.isfile(font_path):
        QFontDatabase.addApplicationFont(font_path)""",
)

_PROBE = r'''
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtQml import QQmlExpression

controller._refresh_bridge_status = lambda: False
diagnostics_controller.refreshDiagnostics = lambda: None
mouse_controller._timer.stop()
for name in ("bridgeStatusRefreshTimer", "bridgeLaunchPollTimer"):
    timer = find_child(window, name)
    if timer is not None:
        timer.setProperty("running", False)
controller._config = dict(controller._config, remote_selection={
    "schema": 1,
    "devices": [{"key": "a" * 64, "profile": "xiaomi-rc003"}],
    "active": "a" * 64,
})
controller.remoteSelectionChanged.emit()
controller._automatic_bridge_start_pending = False
diagnostics_controller._check_rows = [{
    "checkId": "ble_candidate", "status": "pass", "resultCode": "ready",
}]
diagnostics_controller.checkResultsChanged.emit()
switch = find_child(window, "remoteServiceSwitch")
mouse_switch = find_child(window, "deviceMouseControlSwitch")
label = find_child(window, "remoteServiceToggleLabel")
tile = find_child(window, "remoteServiceRow")
action = find_child(window, "bridgeActionButton")
dialog = find_child(window, "stopBridgeConfirmDialog")
assert all(value is not None for value in (switch, mouse_switch, label, tile, action, dialog))
checks = []

def check(name, condition):
    assert condition, name
    checks.append(name)

def settle():
    # FluentWinUI3 animates popup entry/exit; wait before the next real click.
    QTest.qWait(180)
    render(window, app, 3)

def click(control):
    assert control.isVisible() and control.property("enabled"), control.objectName()
    point = control.mapToScene(QPointF(control.width() / 2, control.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    settle()

def dialog_button(value):
    expression = QQmlExpression(engine.contextForObject(dialog), dialog, f"standardButton({value})")
    button, _undefined = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return button

def publish(running, *, phase="idle", connected=False, connection="waiting_for_device",
            reconnect=False, restart=False, tap="ready"):
    controller._set_bridge_running(running)
    controller._set_bridge_launch_phase(phase)
    controller._set_bridge_connected(connected)
    controller._set_bridge_connection_state(connection if running else "stopped")
    controller._set_bridge_reconnect_busy(False)
    controller._set_bridge_reconnect_available(reconnect)
    controller._set_bridge_restart_recommended(restart)
    controller._set_bridge_input_states(SimpleNamespace(
        raw_input_state="ready", hid_tap_state=tap, voice_key_physicalizer_state="ready",
    ) if running else None)
    settle()

with ExitStack() as stack:
    stack.enter_context(patch.object(mouse_controller._service, "request_start"))
    stack.enter_context(patch.object(mouse_controller._service, "request_stop"))
    stack.enter_context(patch.object(m.bridge_runtime_status, "read_status", return_value=None))
    start_process = stack.enter_context(patch.object(controller, "_start_bridge_process"))
    restart_service = stack.enter_context(patch.object(controller, "_begin_bridge_restart"))
    reconnect_service = stack.enter_context(patch.object(controller, "reconnectBridgeNow"))
    # stopBridge queues its real worker, but native service exit is never called.
    workers = []
    stack.enter_context(patch.object(controller, "_start_background_task",
                                    side_effect=lambda target, name: workers.append((target, name))))
    exit_service = stack.enter_context(patch.object(m.bridge_control_windows, "request_bridge_exit",
                                                   return_value=SimpleNamespace(stopped=True, error="")))

    publish(False)
    check("matching switch size", switch.size() == mouse_switch.size())
    check("initial off", not switch.property("checked") and label.property("text") == "已关闭")
    check("no startup button", not action.isVisible())
    click(switch)
    check("start dispatched once", start_process.call_count == 1)
    check("startup pending stays off", not switch.property("checked") and not switch.property("enabled"))
    check("startup status", tile.property("stateText") == "启动中")
    point = switch.mapToScene(QPointF(10, 10)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    settle()
    check("busy click ignored", start_process.call_count == 1)
    controller._finish_bridge_launch(m.bridge_launcher.LaunchResult(
        m.bridge_launcher.LaunchOutcome.LAUNCH_FAILED, (), error="Simulated startup failure"))
    settle()
    check("startup failure stays off", not switch.property("checked") and switch.property("enabled"))
    check("startup failure feedback", tile.property("stateText") == "启动失败"
          and "Simulated startup failure" in controller.launchStatusText)

    publish(True, connected=True)
    check("connected on", switch.property("checked") and label.property("text") == "已开启")
    check("healthy action hidden", not action.isVisible())
    click(switch)
    check("confirmation visible", dialog.property("visible"))
    check("confirmation preserves on", switch.property("checked") and not workers)
    click(dialog_button(4194304))  # Dialog.Cancel
    check("cancel keeps on", not dialog.property("visible") and switch.property("checked") and not workers)
    click(switch)
    QTest.keyClick(window, Qt.Key_Escape)
    settle()
    check("escape keeps on", not dialog.property("visible") and switch.property("checked") and not workers)
    switch.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Space)
    settle()
    check("keyboard opens confirmation", dialog.property("visible") and switch.property("checked"))
    click(dialog_button(4194304))
    click(switch)
    click(dialog_button(1024))  # Dialog.Ok
    check("confirmed queues one stop", len(workers) == 1)
    check("stop pending stays on", switch.property("checked") and not switch.property("enabled"))
    target, name = workers.pop()
    check("correct stop worker", name == "remote-mic-bridge-stop")
    target()
    settle()
    check("stop called once", exit_service.call_count == 1)
    check("successful stop turns off", not switch.property("checked") and switch.property("enabled")
          and label.property("text") == "已关闭")

    publish(True, connected=True)
    click(switch)
    click(dialog_button(1024))
    exit_service.return_value = SimpleNamespace(stopped=False, error="Simulated stop failure")
    workers.pop()[0]()
    settle()
    check("failed stop keeps on", switch.property("checked") and switch.property("enabled"))
    check("failed stop feedback", controller.errorMessage == "Simulated stop failure")
    check("failed stop can retry", not dialog.property("visible"))

    publish(True, connection="retry_wait", reconnect=True)
    check("disconnected service stays on", switch.property("checked"))
    check("reconnect visible", action.isVisible() and action.property("text") == "重新连接")
    click(action)
    check("reconnect dispatch", reconnect_service.call_count == 1)
    publish(True, connected=True, restart=True)
    check("restart visible", action.isVisible() and action.property("text") == "重启服务")
    click(action)
    check("restart dispatch", restart_service.call_count == 1)
    for tap in ("authorization_cancelled", "authorization_failed"):
        publish(True, tap=tap)
        check(tap + " authorization visible", action.isVisible() and action.property("text") == "重新授权")
        click(action)
    check("authorization uses restart", restart_service.call_count == 3)

    for phase in ("starting", "restarting", "stopping", "saving"):
        publish(True, phase=phase, connected=True)
        check(phase + " disables toggle", not switch.property("enabled") and switch.property("checked"))
    publish(True, connected=True)
    controller._set_bridge_reconnect_busy(True)
    settle()
    check("reconnect disables toggle", not switch.property("enabled"))
    publish(True, connected=True)
    controller._voice_hotkey_busy = True
    controller.voiceHotkeyBusyChanged.emit()
    settle()
    check("voice work disables toggle", not switch.property("enabled"))
    controller._voice_hotkey_busy = False
    controller.voiceHotkeyBusyChanged.emit()
    controller._endpoint_preflight_busy = True
    controller.endpointPreflightBusyChanged.emit()
    settle()
    check("output work disables toggle", not switch.property("enabled"))
    controller._endpoint_preflight_busy = False
    controller.endpointPreflightBusyChanged.emit()

    from motedeck.ui_translation import install_ui_translator
    translator = install_ui_translator(app, engine, qml_dir)
    engine.setUiLanguage("en")
    settle()
    check("English on label", label.property("text") == "On")
    publish(False)
    check("English off label", label.property("text") == "Off")
    check("English pointer label", find_child(window, "deviceMouseControlToggleLabel").property("text") == "Off")
    engine.setUiLanguage("zh_CN")
    controller._set_error_message("")
    settle()

    for theme in (1, 2):
        expression = QQmlExpression(engine.contextForObject(window), window, f"tokens.setThemeMode({theme})")
        expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        publish(True, connected=True)
        check(f"theme {theme} aligned", abs(bounds(window, "remoteServiceSwitch")["y"]
              - bounds(window, "deviceMouseControlSwitch")["y"]) < 1)
        screenshot_dir = os.environ.get("SERVICE_SWITCH_SCREENSHOTS")
        if screenshot_dir:
            image = render(window, app, 3)
            assert image.save(os.path.join(screenshot_dir, f"{os.environ['PROBE_STYLE']}-{theme}.png"))

    window.setWidth(640)
    window.setHeight(480)
    publish(True, connection="retry_wait", reconnect=True)
    box = bounds(window, "remoteServiceRow")
    for name in ("remoteServiceSwitch", "remoteServiceToggleLabel", "bridgeActionButton"):
        control = bounds(window, name)
        check(name + " fits minimum width", control["x"] >= box["x"]
              and control["right"] <= box["right"] and control["bottom"] <= box["bottom"])

check("no QML warnings", not warnings)
from tests.qt_test_bootstrap import without_mouse_status_disk_writes
try:
    with without_mouse_status_disk_writes():
        assert mouse_controller.shutdown()
finally:
    controller._set_bridge_running(False)
    controller.shutdownBackgroundTasks()
    m._shutdown_diagnostics_workers()
print(json.dumps({"checks": checks}, ensure_ascii=False))
'''


@unittest.skipUnless(_HAS_PYSIDE6, "Qt runtime unavailable")
class DeviceServiceSwitchTests(unittest.TestCase):
    def _run_style(self, style):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=directory,
                       RC003_DISABLE_LIVE_INPUT="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
                       PROBE_STYLE=style, PROBE_WIDTH="1160", PROBE_HEIGHT="680")
            result = subprocess.run([sys.executable, "-c", QT_TEST_BOOTSTRAP + _SETUP + _PROBE],
                                    env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            data = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertGreaterEqual(len(data["checks"]), 35)

    def test_basic_service_switch_flows(self):
        self._run_style("Basic")

    def test_windows_service_switch_flows(self):
        self._run_style("FluentWinUI3")


if __name__ == "__main__":
    unittest.main()
