"""Retired brand settings must never reactivate upstream product artwork."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from motedeck import bridge_tray_windows, config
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
    path = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", font)
    if os.path.isfile(path):
        QFontDatabase.addApplicationFont(path)""",
).replace(
    "model = ButtonMappingModel()",
    """stored = m.config.default_config()
stored["brand_icon_mode"] = 1
m.config.save_config(m.config.config_path(), stored)
model = ButtonMappingModel()""",
)

_PROBE = r'''
from pathlib import Path
from PySide6.QtQml import QQmlExpression

mouse_controller._timer.stop()
controller._refresh_bridge_status = lambda: False
diagnostics_controller.refreshDiagnostics = lambda: None
for name in ("bridgeStatusRefreshTimer", "bridgeLaunchPollTimer"):
    timer = find_child(window, name)
    if timer is not None:
        timer.setProperty("running", False)
assert controller._config["brand_icon_mode"] == 1
assert controller.brandIconSource.endswith("remote-mic.png"), controller.brandIconSource
assert controller.metaObject().indexOfProperty("brandIconMode") == -1
assert controller.metaObject().indexOfMethod("setBrandIconMode(int)") == -1
assert find_child(window, "brandIconDialog") is None
assert find_child(window, "aboutAuthorLink") is None
logo = find_child(window, "appLogo")
assert logo is not None
assert not any("MouseArea" in child.metaObject().className() for child in logo.children())
about = find_child(window, "aboutDialog")
assert about is not None
assert find_child(window, "aboutWebsiteLink").property("value") == "ButtonPoint"
assert find_child(window, "aboutWebsiteLink").property("label") == "项目说明"
for url in (m.WEBSITE_URL, m.WEBSITE_GUIDE_URL, m.LICENSE_URL,
            m.HELP_CENTER_URL, m.VOICE_KEY_TUTORIAL_URL):
    assert Path(url).is_file(), url
assert "GPL" in find_child(window, "aboutLicenseLink").property("value")
assert find_child(window, "aboutAttributionLabel").property("text")

for theme in (1, 2):
    expression = QQmlExpression(engine.contextForObject(window), window, f"tokens.setThemeMode({theme})")
    expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    render(window, app, 3)
    expected = "brand-mark-dark.svg" if theme == 2 else "brand-mark.svg"
    assert logo.property("source").toString().endswith(expected), logo.property("source")
    point = logo.mapToScene(QPointF(logo.width() / 2, logo.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(180)
    render(window, app, 3)
    assert find_child(window, "brandIconDialog") is None
    assert not about.property("visible")

    assert QMetaObject.invokeMethod(about, "open")
    QTest.qWait(180)
    render(window, app, 3)
    assert about.property("visible")
    about_icon = find_child(window, "aboutBrandIcon")
    expected_about = "brand-mark-dark.svg" if theme == 2 else "remote-mic.png"
    assert about_icon.property("source").toString().endswith(expected_about)
    loaded = QQmlExpression(engine.contextForObject(about_icon), about_icon, "status === Image.Ready")
    assert loaded.evaluate()[0] and not loaded.hasError(), loaded.error().toString()
    directory = os.environ.get("CLICKPILOT_BRAND_SCREENSHOTS")
    if directory:
        assert window.grabWindow().save(os.path.join(directory, f"about-{os.environ['PROBE_STYLE']}-{theme}.png"))
    assert QMetaObject.invokeMethod(about, "close")
    QTest.qWait(180)

assert not warnings, [warning.toString() for warning in warnings]
assert mouse_controller.shutdown()
controller.shutdownBackgroundTasks()
m._shutdown_diagnostics_workers()
print(json.dumps({"legacy_mode_ignored": True, "chooser_removed": True, "themes": 2}))
'''


class BrandAssetPolicyTests(unittest.TestCase):
    def test_retired_components_and_artwork_are_not_shipped(self):
        source = Path(__file__).resolve().parents[1] / "src" / "motedeck"
        self.assertFalse((source / "qml" / "BrandIconDialog.qml").exists())
        self.assertFalse((source / "qml" / "MoteDeckWordmark.qml").exists())
        self.assertEqual(list((source / "qml" / "assets").glob("*classic*")), [])
        self.assertEqual(list((source / "assets" / "icons").glob("*classic*")), [])

    def test_standalone_tray_does_not_read_retired_brand_preferences(self):
        with mock.patch.object(config, "load_config", side_effect=AssertionError("retired preference read")):
            tray = bridge_tray_windows.BridgeTray(on_open_settings=lambda: None, on_exit_requested=lambda: None)
        self.assertFalse(hasattr(tray, "_classic_mode"))


@unittest.skipUnless(_HAS_PYSIDE6, "Qt runtime unavailable")
class FixedBrandQmlTests(unittest.TestCase):
    def _run_style(self, style):
        with tempfile.TemporaryDirectory(prefix="ButtonPointBrand-") as directory:
            env = dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                       RC003_DISABLE_LIVE_INPUT="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
                       PROBE_STYLE=style, PROBE_WIDTH="1160", PROBE_HEIGHT="680")
            result = subprocess.run([sys.executable, "-c", QT_TEST_BOOTSTRAP + _SETUP + _PROBE],
                                    env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(json.loads(result.stdout.strip().splitlines()[-1])["legacy_mode_ignored"])

    def test_basic_legacy_config_uses_fixed_brand(self):
        self._run_style("Basic")

    def test_windows_legacy_config_uses_fixed_brand(self):
        self._run_style("FluentWinUI3")


if __name__ == "__main__":
    unittest.main()
