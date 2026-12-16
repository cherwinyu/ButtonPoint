"""Catalog coverage and the interface language switch in the real QML shell."""
import json
import os
from pathlib import Path
import re
import string
import subprocess
import sys
import tempfile
import unittest

from tests.qt_test_bootstrap import QT_TEST_BOOTSTRAP, run_isolated_probe
from tests.test_qt_settings_app import _HAS_PYSIDE6, _THREE_PAGE_LAYOUT_PROBE_SCRIPT


QML_DIRECTORY = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "qml"
CATALOG_PATH = QML_DIRECTORY / "i18n" / "en.json"
HAN = re.compile(r"[\u3400-\u9fff]")
QML_LITERAL = re.compile(r'\bqsTr\(\s*("(?:\\.|[^"\\])*")')
QT_ARGUMENT = re.compile(r"%[1-9][0-9]*")


class TranslationCatalogTests(unittest.TestCase):
    def test_chinese_qml_source_strings_have_english_and_matching_arguments(self):
        messages = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["messages"]
        for path in QML_DIRECTORY.rglob("*.qml"):
            for match in QML_LITERAL.finditer(path.read_text(encoding="utf-8")):
                source = json.loads(match.group(1))
                if not HAN.search(source):
                    continue
                with self.subTest(file=path.name, source=source):
                    self.assertIn(source, messages)
                    target = messages[source]
                    self.assertTrue(target.strip())
                    self.assertIsNone(HAN.search(target))
                    self.assertCountEqual(QT_ARGUMENT.findall(source), QT_ARGUMENT.findall(target))

    def test_runtime_templates_preserve_all_arguments(self):
        templates = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["templates"]
        for source, target in templates.items():
            with self.subTest(source=source):
                arguments = [key for _, key, _, _ in string.Formatter().parse(target) if key is not None]
                self.assertEqual(arguments, [""] * source.count("{}"))


@unittest.skipUnless(_HAS_PYSIDE6, "Qt runtime unavailable")
class EnglishInterfaceTests(unittest.TestCase):
    def test_language_switch_retranslates_real_pages_and_persists(self):
        setup = _THREE_PAGE_LAYOUT_PROBE_SCRIPT.split('tab_bar = find_child(window, "tabBar")', 1)[0]
        setup = setup.replace(
            "app = QGuiApplication.instance() or QGuiApplication([])",
            """app = QGuiApplication.instance() or QGuiApplication([])
from PySide6.QtCore import QStandardPaths
from motedeck.ui_translation import install_ui_translator
QStandardPaths.setTestModeEnabled(True)
app.setApplicationName(os.path.basename(os.environ["LOCALAPPDATA"]))""",
        ).replace(
            "engine.addImportPath(str(qml_dir))",
            "engine.addImportPath(str(qml_dir))\ntranslator = install_ui_translator(app, engine, qml_dir)",
        )
        probe = r'''
from copy import deepcopy
from pathlib import Path
from PySide6.QtCore import Q_ARG

tab_bar = find_child(window, "tabBar")
assert tab_bar is not None

def show_page(index):
    tab_bar.setProperty("currentIndex", index)
    render(window, app)

def label(name, field="text"):
    return find_child(window, name).property(field)

def choose_language(index):
    options = find_child(window, "uiLanguageOptions")
    assert QMetaObject.invokeMethod(options, "activated", Qt.ConnectionType.DirectConnection, Q_ARG(int, index))
    render(window, app)

show_page(4)
original = deepcopy(controller._bindings)
if os.environ["PROBE_LANGUAGE_PASS"] == "first":
    assert label("settingsPageTitle") == "设置"
    choose_language(1)
else:
    assert engine.uiLanguage() == "en", engine.uiLanguage()
assert label("settingsPageTitle") == "Settings"
if sys.platform.startswith("linux"):
    assert label("launchAtLoginRow", "titleText") == "Start at Linux login"
assert label("uiLanguageRow", "titleText") == "Interface language"
assert label("vokieIntegrationRow", "titleText") == "Vokie integration (optional)"
assert label("voiceDiagnosticSummaryButton") == "Diagnostic summary"
summary = controller.voiceDiagnosticSummary().splitlines()
assert len(summary) == 5, summary
for prefix, line in zip(
    ("ButtonPoint version ", "Remote ", "Current voice mode ", "Output type ", "Last voice session "),
    summary,
):
    assert line.startswith(prefix) and line.isascii(), line
controller._set_error_message("语音设置保存失败：example.json", 4)
render(window, app)
assert label("globalStatusText") == "Could not save voice settings: example.json", (
    label("globalStatusText"), controller.feedbackPageIndex, controller.activePageIndex,
    translator.translate("", controller.errorMessage),
)
controller._set_error_message("")
for index, name, expected in (
    (0, "devicePageTitle", "Devices"),
    (1, "mappingPageTitle", "Button mappings"),
    (2, "voicePageTitle", "Voice"),
    (3, "mouseControlTitle", "Pointer"),
):
    show_page(index)
    assert label(name) == expected, (name, label(name))
show_page(1)
assert label("restoreMappingDefaultsButton") == "Reset current button layout"
assert label("mappingList", "count") == 13
reset_layout = find_child(window, "restoreMappingDefaultsButton")
assert reset_layout.width() >= reset_layout.implicitWidth()
assert bounds(window, "restoreMappingDefaultsButton")["right"] <= window.width()
controller.setButtonDoubleClickIntervalMs("up", 220)
render(window, app)
assert label("mappingDelayReset_up", "visible")
assert label("mappingDelayReset_up") == "Use default", label("mappingDelayReset_up")
assert not label("mappingDelayReset_up", "font").bold()
for control_name in ("mappingDelayField_up", "mappingDelayReset_up"):
    assert bounds(window, control_name)["right"] <= bounds(window, "editMapping_up")["right"], (
        control_name, bounds(window, control_name), bounds(window, "editMapping_up"),
    )
controller.clearButtonDoubleClickIntervalMs("up")
render(window, app)
assert label("mappingDelayInherited_up", "visible")
assert label("mappingDelayInherited_up") == "Default", label("mappingDelayInherited_up")
assert not label("mappingDelayReset_up", "visible")
show_page(2)
assert label("outputEndpointRow", "titleText") == "Send audio to"
assert label("testVbCableChannelButton") == "Test VB-CABLE"
for row_name in ("virtualAudioRow", "playbackUnmuteOnVoiceRow"):
    title = find_child(window, row_name + "_titleLabel")
    assert not title.property("truncated"), (
        row_name, title.property("text"), title.width(), title.implicitWidth(),
    )
assert not label("virtualAudioRow_descriptionLabel", "truncated")
show_page(4)
assert controller._bindings == original
if os.environ["PROBE_LANGUAGE_PASS"] == "second":
    choose_language(0)
    assert engine.uiLanguage() == "zh-CN"
    assert label("settingsPageTitle") == "设置"
    assert label("voiceDiagnosticSummaryButton") == "诊断摘要"
    assert controller.voiceDiagnosticSummary().startswith("ButtonPoint 版本 ")
    # Remove only the file created for this unique test application name.
    preference = Path(QStandardPaths.writableLocation(QStandardPaths.AppConfigLocation)) / "ui.ini"
    assert preference.parent.name == app.applicationName()
    preference.unlink(missing_ok=True)
assert not warnings, [warning.toString() for warning in warnings]
controller.shutdownBackgroundTasks()
mouse_controller.shutdown()
m._shutdown_diagnostics_workers()
app.removeTranslator(translator)
'''
        with tempfile.TemporaryDirectory(prefix="ButtonPointLanguage-") as temporary:
            for style, phase in (("Basic", "first"), ("FluentWinUI3", "second")):
                with self.subTest(style=style, phase=phase):
                    env = dict(
                        os.environ,
                        LOCALAPPDATA=temporary,
                        QT_QPA_PLATFORM="offscreen",
                        RC003_DISABLE_LIVE_INPUT="1",
                        PROBE_STYLE=style,
                        PROBE_LANGUAGE_PASS=phase,
                        PROBE_WIDTH="1080",
                        PROBE_HEIGHT="660",
                    )
                    result = run_isolated_probe(
                        [sys.executable, "-c", QT_TEST_BOOTSTRAP + setup + probe],
                        env=env,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=90,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


@unittest.skipUnless(_HAS_PYSIDE6, "Qt runtime unavailable")
class EnglishTranslatorUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication, QObject
        from motedeck.ui_translation import UiTranslator

        if QCoreApplication.instance() is None:
            cls._app = QCoreApplication([])
        else:
            cls._app = QCoreApplication.instance()

        class Engine(QObject):
            def uiLanguage(self):
                return getattr(self, "_language", "en-US")

        cls._engine = Engine()
        cls._translator = UiTranslator(cls._engine, CATALOG_PATH)

    def test_exact_messages_and_device_template_groups_are_translated(self):
        translate = self._translator.translate
        self.assertEqual(translate("", "打开ButtonPoint"), "Open ButtonPoint")
        self.assertEqual(
            translate("", "Grok 回车，否则 Ctrl+Enter"),
            "Enter in Grok Bot, otherwise Ctrl+Enter",
        )
        self.assertEqual(
            translate("", "小米蓝牙遥控器 2 Pro · AABBCC"),
            "Xiaomi Bluetooth Remote 2 Pro · AABBCC",
        )
        about = (
            "基于 open-voice-bridge（ZSTDJan/windows-remote-mic-app）的 Windows 实现改造，"
            "并增加实验性 Linux 原生适配，GPL-3.0-only；完整归属与改动声明见安装目录的 "
            "ATTRIBUTION 文档。"
        )
        self.assertIn("experimental native Linux support", translate("", about))

    def test_configuration_banner_translates_details_and_flush_suffix(self):
        banner = (
            " 原文件已保留，当前仅供查看；未读出的内容使用临时显示值。"
            "保存和遥控器服务已暂停，可在设备页导出日志；修复配置后请重新打开。"
        )
        source = (
            f"settings.json：JSON 内容不完整或格式错误。；voice.json：文件无法读取。"
            f"{banner} 本次原因未能完整写入日志。"
        )
        translated = self._translator.translate("", source)
        self.assertIn("settings.json: The JSON is incomplete or malformed.", translated)
        self.assertIn("voice.json: The file could not be read.", translated)
        self.assertIn("The original file was kept.", translated)
        self.assertIn("The reason could not be fully written to the log.", translated)
        self.assertNotIn("；", translated)
        self.assertNotRegex(translated, r"[㐀-鿿]")

    def test_non_english_language_keeps_the_source_text(self):
        self._engine._language = "zh-CN"
        try:
            source = "打开ButtonPoint"
            self.assertEqual(self._translator.translate("", source), source)
        finally:
            self._engine._language = "en-US"



    def test_host_qt_strings_are_in_the_english_catalog(self):
        import ast

        host_qt = (
            Path(__file__).resolve().parents[1]
            / "src" / "motedeck" / "mobile_controller" / "windows" / "host_qt.py"
        )
        tree = ast.parse(host_qt.read_text(encoding="utf-8"))
        sources = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and HAN.search(node.value):
                sources.append(node.value)
        messages = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["messages"]
        missing = [source for source in sources if source not in messages]
        self.assertEqual(missing, [])
        for source in sources:
            target = messages[source]
            self.assertTrue(target.strip())
            self.assertIsNone(HAN.search(target))


class TranslateUserTextTests(unittest.TestCase):
    def test_network_preflight_messages_translate_when_english_is_installed(self):
        from PySide6.QtCore import QCoreApplication, QObject
        from motedeck import ui_translation, voice_network

        if QCoreApplication.instance() is None:
            QCoreApplication([])
        app = QCoreApplication.instance()

        class Engine(QObject):
            def uiLanguage(self):
                return "en-US"

        translator = ui_translation.UiTranslator(Engine(), CATALOG_PATH)
        app.installTranslator(translator)
        try:
            source = voice_network.MESSAGES[voice_network.VoiceNetwork.OFFLINE]
            self.assertEqual(
                ui_translation.translate_user_text(source),
                "Network disconnected. Reconnect and press the voice key again.",
            )
        finally:
            app.removeTranslator(translator)
