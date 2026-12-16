"""Windows rendering and native skin handshake checks (no user config or Bluetooth)."""

import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from motedeck import atomic_files
from motedeck.skin import native_assets
from tests.qt_test_bootstrap import QT_TEST_BOOTSTRAP, run_isolated_probe


class SkinAssetUrlTests(unittest.TestCase):
    def test_repeated_bindings_reuse_url_and_new_revision_replaces_it(self):
        from motedeck.skin import qt_adapter
        from motedeck.skin.contract import Contract
        from motedeck.skin.store import SkinSnapshot

        artwork = qt_adapter._SkinArtwork()
        artwork._contract = Contract("windows")
        artwork._widgets = {}
        resource = "light/surfaces/card.png"
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            qt_adapter.QUrl, "fromLocalFile", wraps=qt_adapter.QUrl.fromLocalFile,
        ) as make_url:
            root = Path(temporary)
            artwork._snapshot = SkinSnapshot(directory=root / "first", hashes={resource: "a"})
            first = artwork.asset("surfaces/card", False, "1")
            first["slice"].clear()
            same = artwork.asset("surfaces/card", False, "1")
            self.assertEqual(first["source"], same["source"])
            self.assertTrue(same["slice"])
            self.assertEqual(make_url.call_count, 1)

            artwork._snapshot = SkinSnapshot(directory=root / "second", hashes={resource: "b"})
            second = artwork.asset("surfaces/card", False, "2")
            self.assertNotEqual(second["source"], same["source"])
            self.assertEqual(make_url.call_count, 2)


def _png(size, color):
    from PIL import Image
    pixels = Image.new("RGBA", size, color)
    with io.BytesIO() as output:
        pixels.save(output, "PNG")
        return output.getvalue()


class NativeSkinTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.gen = "a" * 32
        self.descriptor = {"generation": self.gen, "assets": {"dark": {}}}
        self.apply = []
        self.watcher = native_assets.NativeSkinWatcher(self.root, self._apply)
        self.addCleanup(self.watcher.stop)

    def _apply(self, snapshot):
        self.apply.append(snapshot)
        return "applied"

    def _write(self, phase, descriptor):
        atomic_files.write_text_atomic(self.root / f"native-{phase}.json", json.dumps(descriptor))

    def _wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            leases = list((self.root / "native-consumers").glob("*.json"))
            if leases:
                try:
                    receipt = json.loads(leases[0].read_text(encoding="utf-8"))
                except OSError:
                    pass
                else:
                    if predicate(receipt):
                        return receipt
            time.sleep(.025)
        self.fail("Native watcher did not confirm the requested state")

    def _add_mode(self):
        path = "version/dark/voice/mode-bg.png"
        image = _png((384, 128), (217, 134, 55, 119))
        local = self.root / path
        local.parent.mkdir(parents=True)
        local.write_bytes(image)
        self.descriptor["assets"]["dark"]["mode"] = {
            "path": path, "sha256": hashlib.sha256(image).hexdigest(),
            "slice": [64, 32, 64, 32], "insets": [16, 8, 16, 8],
        }

    def test_stage_ack_precedes_commit_and_applied_dib_has_premultiplied_bgra(self):
        self._add_mode()
        self.watcher.start()
        self._write("request", self.descriptor)
        receipt = self._wait_for(lambda value: value["ready"] == self.gen)
        self.assertIsNone(receipt["applied"])
        self.assertEqual(self.apply, [])
        self._write("active", self.descriptor)
        self._wait_for(lambda value: value["applied"] == self.gen)
        snapshot = self.apply[-1]
        texture = snapshot.texture("mode", "dark")
        self.assertIsNone(snapshot.texture("level", "dark"))
        for scale in (1.0, 1.25, 1.5, 2.0, 3.0, 4.0):
            with self.subTest(scale=scale):
                width, height = round(136 * scale), round(32 * scale)
                pixels = native_assets.native_surface(texture, (width, height), scale, (251, 251, 251),
                                                       (width // 4, 4, width * 3 // 4, height - 5))
                self.assertEqual(len(pixels), width * height * 4)
                self.assertEqual(pixels[:4], bytes((26, 63, 101, 119)))
                self.assertEqual(pixels[(height // 2 * width + width // 2) * 4:
                                        (height // 2 * width + width // 2) * 4 + 4],
                                 bytes((0, 0, 0, 255)))
                self.assertTrue(all(max(pixels[i:i + 3]) <= pixels[i + 3]
                                    for i in range(0, len(pixels), 4)))
                if evidence := os.environ.get("CLICKPILOT_SKIN_QA_DIR"):
                    from PIL import Image

                    directory = Path(evidence)
                    directory.mkdir(parents=True, exist_ok=True)
                    bgra = Image.frombytes("RGBA", (width, height), pixels, "raw", "BGRA", 0, -1)
                    rgba = Image.frombytes("RGBa", bgra.size, bgra.tobytes()).convert("RGBA")
                    rgba.save(directory / f"native-mode-dib-{scale:g}.png")
        self.assertTrue(self.watcher.stop())
        self.assertEqual(list((self.root / "native-consumers").glob("*.json")), [])

    def test_failed_preparation_preserves_previous_applied_generation(self):
        self._add_mode()
        self.watcher.start()
        self._write("active", self.descriptor)
        self._wait_for(lambda value: value["applied"] == self.gen)
        next_gen = "b" * 32
        self.descriptor["generation"] = next_gen
        self.descriptor["assets"]["dark"]["mode"]["sha256"] = "c" * 64
        self._write("request", self.descriptor)
        receipt = self._wait_for(lambda value: value["failed"] == next_gen)
        self.assertEqual(receipt["applied"], self.gen)
        self.assertIsNone(receipt["ready"])
        self.assertEqual(len(self.apply), 1)


VISUAL_CHECK = QT_TEST_BOOTSTRAP + r"""
import time
from pathlib import Path

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPalette
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from motedeck.mobile_controller.windows.host import HostStatus
from motedeck.mobile_controller.windows.host_qt import PhoneWindow

app = QApplication([])
if sys.platform == "win32":
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
    if QFontDatabase.addApplicationFont(str(font_path)) >= 0:
        app.setFont(QFont("Microsoft YaHei UI", 9))
workspace = Path(os.environ["LOCALAPPDATA"]).resolve()
evidence = os.environ.get("CLICKPILOT_SKIN_QA_DIR")
panel = QImage(64, 64, QImage.Format.Format_ARGB32)
panel.fill(QColor("#f51090"))
for y in range(64):
    for x in range(0, 16):
        panel.setPixelColor(x, y, QColor("#18b542"))
path = workspace / "panel.png"
panel.save(str(path))

class Skin(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.active = False

    generation = Property(int, lambda self: int(self.active), notify=changed)
    theme = Property(str, lambda self: "light" if self.active else "", notify=changed)
    currentId = Property(str, lambda self: "visual-probe" if self.active else "", notify=changed)

    @Slot(str, bool, int, result="QVariantMap")
    def asset(self, slot, dark, revision):
        if self.active and slot in ("surfaces/card", "surfaces/phone-panel", "surfaces/phone-list",
                                    "controls/button-normal", "controls/primary-normal"):
            return {"source": QUrl.fromLocalFile(str(path)), "size": [64, 64],
                    "slice": [16, 16, 16, 16], "insets": [4, 4, 4, 4], "mode": "nine"}
        return {}

    @Slot(str, bool, int, result=str)
    def color(self, role, dark, revision):
        return "#fdf6d4" if self.active and role == "background" else ""

    @Slot(str)
    def setLanguage(self, language):
        pass

    def qt_image(self, slot, dark):
        return panel if self.asset(slot, dark, self.generation) else None

skin = Skin()
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("skin", skin)
engine.rootContext().setContextProperty(
    "isolatedAppearanceSettingsUrl",
    QUrl.fromLocalFile(str(Path(os.environ["LOCALAPPDATA"]) / "ui.ini")),
)
qml = Path.cwd() / "src" / "motedeck" / "qml"
engine.loadData(br'''
import QtQuick

Window {
    width: 240
    height: 110
    visible: true
    color: "#101010"
    property Tokens tokens: Tokens {}
    SkinLayer {
        objectName: "sampleSurface"
        anchors.fill: undefined
        x: 20
        y: 16
        width: 200
        height: 73
        tokens: parent.tokens
        slotId: "surfaces/card"
    }
}
''', QUrl.fromLocalFile(str(qml / "VisualTest.qml")))
assert engine.rootObjects() and isinstance(engine.rootObjects()[0], QQuickWindow), "real skin QML failed to load"
window = engine.rootObjects()[0]

class Host:
    def status(self):
        return HostStatus(phase="listening", problem="", voice_available=True, invite=None, configured=True)

    def devices(self):
        return []

    def cancel_invite(self):
        pass

phone = PhoneWindow(Host(), skin)
phone.show()

def capture(color=None):
    deadline = time.monotonic() + 5
    while True:
        app.processEvents()
        qml_image = window.grabWindow()
        if color is None or qml_image.pixelColor(21, 30).name() == color or time.monotonic() >= deadline:
            return qml_image, phone.grab().toImage()
        QTest.qWait(20)

default_qml, default_phone = capture()
assert default_qml.pixelColor(21, 30).name() == "#101010"
skin.active = True
skin.changed.emit()
custom_qml, custom_phone = capture("#18b542")
assert custom_qml.pixelColor(21, 30).name() == "#18b542", "left source cap moved"
assert custom_qml.pixelColor(32, 30).name() == "#f51090", "center row failed to stretch"
assert custom_qml.pixelColor(19, 30).name() == "#101010", "decoration escaped its box"
assert phone.palette().color(QPalette.ColorRole.Window).name() == "#fdf6d4"
assert default_phone != custom_phone
assert phone.enable.isChecked() and phone.invite.isEnabled()

if evidence:
    Path(evidence).mkdir(parents=True, exist_ok=True)
    for name, img in (("qml-slice-default", default_qml), ("qml-slice-custom", custom_qml),
                      ("phone-default", default_phone), ("phone-custom", custom_phone)):
        assert img.save(str(Path(evidence) / (name + ".png")))

skin.active = False
skin.changed.emit()
restored_qml, refreshed_phone = capture("#101010")
assert restored_qml == default_qml
assert refreshed_phone == default_phone
phone.close()
window.close()
"""

LATE_IMAGE_CHECK = QT_TEST_BOOTSTRAP + r"""
from pathlib import Path

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickAsyncImageProvider, QQuickImageResponse
from PySide6.QtTest import QTest

app = QGuiApplication([])
engine = QQmlApplicationEngine()

class Failure(QQuickImageResponse):
    def errorString(self):
        return "controlled delayed failure"

class DelayedImages(QQuickAsyncImageProvider):
    def __init__(self):
        super().__init__()
        self.requests = {}

    def requestImageResponse(self, identity, size):
        response = Failure()
        self.requests[identity] = response
        return response

provider = DelayedImages()
engine.addImageProvider("skincheck", provider)
image = QImage(40, 40, QImage.Format.Format_ARGB32)
image.fill(QColor("magenta"))
path = Path(os.environ["LOCALAPPDATA"]) / "ready.png"
assert image.save(str(path))

class Skin(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.epoch = 0
        self.source = "image://skincheck/old"
        self.errors = []

    generation = Property(int, lambda self: self.epoch, notify=changed)
    presentationEpoch = Property(int, lambda self: self.epoch, notify=changed)
    currentId = Property(str, lambda self: "probe", constant=True)
    theme = Property(str, lambda self: "light", constant=True)

    @Slot(str, bool, int, result="QVariantMap")
    def asset(self, slot, dark, generation):
        return {"source": self.source, "mode": "stretch"}

    @Slot(str, bool, int, result=str)
    def color(self, role, dark, generation):
        return ""

    @Slot(int, str)
    def visualError(self, epoch, slot):
        self.errors.append((epoch, slot))

    def switch(self, source):
        self.epoch += 1
        self.source = source
        self.changed.emit()

skin = Skin()
engine.rootContext().setContextProperty("skin", skin)
qml = Path.cwd() / "src" / "motedeck" / "qml"
engine.loadData(b'''
import QtQuick
Window {
    width: 60
    height: 60
    visible: true
    property Tokens tokens: Tokens {}
    SkinLayer { objectName: "probe"; tokens: parent.tokens; slotId: "surfaces/window-bg" }
}
''', QUrl.fromLocalFile(str(qml / "LateImageTest.qml")))
window, = engine.rootObjects()
layer = window.findChild(QObject, "probe")

def wait_for(predicate):
    for _ in range(250):
        if predicate():
            return
        QTest.qWait(10)
    raise AssertionError("timed out waiting for the QML image")

wait_for(lambda: "old" in provider.requests)
skin.switch(QUrl.fromLocalFile(str(path)).toString())
wait_for(lambda: layer.property("hasTexture"))
provider.requests["old"].finished.emit()
for _ in range(12):
    window.grabWindow()
    QTest.qWait(10)
assert layer.property("hasTexture")
assert not skin.errors, skin.errors

skin.switch("image://skincheck/current")
wait_for(lambda: "current" in provider.requests)
provider.requests["current"].finished.emit()
wait_for(lambda: bool(skin.errors))
assert skin.errors == [(2, "surfaces/window-bg")], skin.errors
window.close()
"""



REAL_WINDOW_CHECK = QT_TEST_BOOTSTRAP + r'''
import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw
from PySide6.QtCore import Q_ARG, QEventLoop, QMetaObject, QObject, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QFontDatabase, QImage
from PySide6.QtQml import QQmlExpression
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from motedeck import qt_settings_app as m
from motedeck.skin.contract import Contract
from motedeck.skin.qt_adapter import SkinController, eva08_resource
from motedeck.skin.store import EVA08_ID, SkinStore
from motedeck.mouse_control_qt import MouseControlController
from motedeck.ui_translation import install_ui_translator

workspace = Path(os.environ["LOCALAPPDATA"]).resolve()
screens = os.environ.get("CLICKPILOT_SKIN_QA_DIR")
if screens:
    Path(screens).mkdir(parents=True, exist_ok=True)
contract = Contract("windows")
release_sample = os.environ.get("CLK_REAL_SKIN_SAMPLE")
builtin_eva = os.environ.get("CLK_BUILTIN_EVA08") == "1"
if release_sample:
    sample = Path(release_sample).resolve(strict=True)
else:
    sample = workspace / "QA Coral.zip"
    with zipfile.ZipFile(sample, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("skin.json", json.dumps({"format": "clickpilot-skin", "formatVersion": 1,
            "assetContract": {"windows": 1, "android": 1}, "templateRevision": 1}))
        for theme in ("light", "dark"):
            for slot_id in ("surfaces/window-bg", "surfaces/sidebar", "surfaces/page", "surfaces/card",
                            "controls/button-normal", "controls/primary-normal", "voice/mode-bg",
                            "surfaces/dialog", "direction/unused"):
                slot = contract.by_id.get(slot_id)
                if slot is None:
                    continue
                bitmap = Image.new("RGBA", slot.size, "#a82c4d")
                painter = ImageDraw.Draw(bitmap)
                for offset in range(0, max(slot.size) * 2, 31):
                    painter.line((offset, 0, 0, offset), fill="#f09458", width=9)
                with io.BytesIO() as buffer:
                    bitmap.save(buffer, "PNG")
                    archive.writestr(f"windows/{theme}/{slot.path}", buffer.getvalue())

classes = m._load_qt_classes()
classes["QQuickStyle"].setStyle("FluentWinUI3")
app = classes["QGuiApplication"]([])
if sys.platform == "win32":
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for filename in ("segoeui.ttf", "msyh.ttc", "msyhbd.ttc", "georgia.ttf", "georgiab.ttf", "simsun.ttc"):
        QFontDatabase.addApplicationFont(str(fonts / filename))
m._apply_ui_font_fallbacks(app)
m.single_instance.bridge_instance_running = lambda: False
m.audio_output.enumerate_output_endpoints = lambda: []
model = classes["ButtonMappingModel"]()
settings = classes["SettingsController"](model)
diagnostics = classes["DiagnosticsController"](settings, workspace, auto_refresh=False)
diagnostics.startInitialDiagnostics = lambda: None
for name, owner in (("SettingsController", settings), ("ButtonMappingModel", model),
                    ("DiagnosticsController", diagnostics)):
    classes["qmlRegisterSingletonInstance"](classes[name], "OvbRc003Settings", 1, 0, name, owner)
mouse = MouseControlController(follow_bridge=False)
classes["qmlRegisterSingletonInstance"](MouseControlController, "OvbRc003Settings", 1, 0, "MouseControlController", mouse)

engine = classes["QQmlApplicationEngine"]()
skin = SkinController(workspace / "skin-store", parent=engine,
                      eva08_archive=eva08_resource() if builtin_eva or os.environ.get("CLK_TEST_PREVIEW_RUNTIME") else None)
engine.rootContext().setContextProperty("skin", skin)
appearance_path = workspace / "isolated" / "ui.ini"
engine.rootContext().setContextProperty(
    "isolatedAppearanceSettingsUrl", QUrl.fromLocalFile(str(appearance_path)),
)
if os.environ.get("CLK_TEST_DESKTOP_RUNTIME") == "1":
    m._watch_skin_input(app, skin)
qml = m._qml_directory()
engine.addImportPath(str(qml))
translator = install_ui_translator(app, engine, qml)
warnings = []
engine.warnings.connect(lambda values: warnings.extend(e.toString() for e in values))
engine.load(QUrl.fromLocalFile(str(qml / "main.qml")))
assert engine.rootObjects() and isinstance(engine.rootObjects()[0], QQuickWindow), warnings
window = engine.rootObjects()[0]
window.setWidth(int(os.environ.get("CLK_SKIN_SCREEN_WIDTH", "1160")))
window.setHeight(int(os.environ.get("CLK_SKIN_SCREEN_HEIGHT", "680")))
tab = window.findChild(QObject, "tabBar")
language = os.environ.get("CLK_SKIN_SCREEN_LANGUAGE", "zh")
if language == "en":
    tab.setProperty("currentIndex", 4)
    app.processEvents()
    picker = window.findChild(QObject, "uiLanguageOptions")
    assert picker is not None and QMetaObject.invokeMethod(picker, "activated", Q_ARG(int, 1))

def settle(steps=12):
    for _ in range(steps):
        app.processEvents()
        window.grabWindow()
        QTest.qWait(10)

def wait_for(condition):
    if condition():
        return
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(20)
    poll.timeout.connect(lambda: loop.quit() if condition() else None)
    expiry = QTimer()
    expiry.setSingleShot(True)
    expiry.timeout.connect(loop.quit)
    expiry.start(35000 if release_sample else 10000)
    poll.start()
    loop.exec()
    poll.stop()
    expiry.stop()
    assert condition(), (skin.status, skin.renderingPending, warnings)


def check_title_variants():
    wordmark = window.findChild(QObject, "titleWordmark")
    art = wordmark.findChild(QObject, "skinTitleArt")
    label, = [item for item in wordmark.findChildren(QObject) if item.inherits("QQuickText")]
    default_caption = window.property("title")

    def title_package(name, caption, art_size):
        path = workspace / (name + ".zip")
        manifest = {"format": "clickpilot-skin", "formatVersion": 1,
                    "assetContract": {"windows": 1}, "templateRevision": 1}
        if caption is not None:
            manifest["appearance"] = {"windows": {"windowTitle": caption}}
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("skin.json", json.dumps(manifest))
            if art_size is not None:
                with io.BytesIO() as data:
                    Image.new("RGBA", art_size, "#c42d63").save(data, "PNG")
                    archive.writestr("windows/light/app/title.png", data.getvalue())
        return path

    def assert_title(case, caption, text, artwork):
        wait_for(lambda: not skin.busy and not skin.renderingPending)
        settle()
        assert window.property("title") == caption, case
        assert art.property("hasTexture") == artwork, case
        assert label.property("visible") != artwork, case
        assert label.property("text") == text, case
        if screens:
            shot = window.grabWindow()
            point = wordmark.mapToScene(QPointF(0, 0))
            dpr = window.devicePixelRatio()
            assert shot.copy(int(point.x() * dpr), int(point.y() * dpr),
                             int(wordmark.property("implicitWidth") * dpr),
                             int(wordmark.property("implicitHeight") * dpr)).save(
                str(Path(screens) / ("title-" + case + ".png")))

    skin.setTheme("light")
    wait_for(lambda: skin.theme == "light" and not skin.busy)
    assert_title("default", default_caption, "ButtonPoint", False)
    for case, caption, size in (("caption-only", "Caption only", None),
                                ("art-only", None, (512, 128)),
                                ("both", "Caption with artwork", (512, 128))):
        package = title_package(case, caption, size)
        # Keep the artwork-only and combined archives distinct without changing v1 paths.
        print("TITLE_PACKAGE", case, hashlib.sha256(package.read_bytes()).hexdigest())
        skin.importFile(QUrl.fromLocalFile(str(package)), "")
        wait_for(lambda: skin.currentName == case and not skin.busy)
        assert_title(case, caption or default_caption, caption or "ButtonPoint", size is not None)
    previous = skin.currentId
    bad = title_package("invalid-title", "Rejected", (511, 128))
    print("TITLE_PACKAGE", "invalid-title", hashlib.sha256(bad.read_bytes()).hexdigest())
    skin.importFile(QUrl.fromLocalFile(str(bad)), "")
    wait_for(lambda: not skin.busy and skin.hasError)
    assert skin.currentId == previous
    assert_title("bad-art-keeps-prior", "Caption with artwork", "Caption with artwork", True)
    skin.setTheme("dark")
    wait_for(lambda: skin.theme == "dark" and not skin.busy)
    assert_title("missing-dark-art", "Caption with artwork", "Caption with artwork", False)
    skin.restoreDefault()
    wait_for(lambda: not skin.currentId and not skin.busy)
    assert_title("restored", default_caption, "ButtonPoint", False)


def pages(prefix):
    results = []
    for index, name in enumerate(("devices", "mapping", "voice", "mouse", "settings")):
        tab.setProperty("currentIndex", index)
        settle()
        image = window.grabWindow()
        assert image.width() >= window.width() and image.height() >= window.height()
        if screens:
            filename = f"{prefix}-{name}-{window.width()}-{window.devicePixelRatio():g}-{language}.png"
            assert image.save(str(Path(screens) / filename))
        rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
        results.append(Image.frombytes("RGBA", (rgba.width(), rgba.height()), bytes(rgba.constBits())).convert("RGB"))
    return results


def check_skin_menu(picker, section, theme, name):
    skin.setTheme(theme)
    wait_for(lambda: not skin.busy and skin.theme == theme)
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    if section is not None:
        scroll = window.findChild(QObject, "settingsScroll")
        y = section.mapToItem(scroll.property("contentItem"), QPointF(0, 0)).y()
        scroll.setProperty("contentY", y)
    settle()
    picker.forceActiveFocus()
    QTest.keyClick(window, Qt.Key.Key_Space)
    def read_menu(script):
        expression = QQmlExpression(engine.contextForObject(picker), picker, script)
        value, undefined = expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return None if undefined else value

    wait_for(lambda: read_menu("popup.opened"))
    index = 1 if picker.property("currentIndex") == 0 else 0
    QTest.keyClick(window, Qt.Key.Key_Down if index else Qt.Key.Key_Up)
    wait_for(lambda: picker.property("highlightedIndex") == index)
    panel = read_menu("popup.background.color")
    assert panel is not None and panel.alpha() == 255, "Popup must use an opaque themed surface"
    if theme == "dark":
        assert panel.lightness() < 128

    def luminance(color):
        channels = (color.redF(), color.greenF(), color.blueF())
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return sum(channel * weight for channel, weight in zip(linear, (.2126, .7152, .0722)))

    for i in range(2):
        row = f"popup.contentItem.itemAtIndex({i})"
        fill = read_menu(f"{row}.background.color")
        ink = read_menu(f"{row}.contentItem.color")
        assert fill.alpha() == 255
        assert read_menu(f"{row}.highlighted") == (i == index)
        if i == index:
            assert fill != panel
        shades = sorted((luminance(fill), luminance(ink)))
        assert (shades[1] + .05) / (shades[0] + .05) >= 4.5, (theme, i, fill.name(), ink.name())
    if screens:
        assert window.grabWindow().save(str(Path(screens) / f"skin-menu-{name}-{theme}.png"))
    QTest.keyClick(window, Qt.Key.Key_Escape)
    wait_for(lambda: not read_menu("popup.visible"))


def check_desktop_runtime():
    from types import SimpleNamespace
    from PySide6.QtGui import QColor, QPalette

    def set_window_palette(color):
        palette = app.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(color))
        app.setPalette(palette)

    owner = m._attach_phone_desktop(
        app, window, SimpleNamespace(automatic_services_allowed=lambda: True), skin
    )
    assert owner is not None and window.property("phoneControllerAvailable")
    try:
        window.openPhoneControllerRequested.emit()
        assert owner._panel is not None and owner._panel.isVisible()
        owner._panel.close()

        set_window_palette("#ffffff")
        skin.setTheme("system")
        wait_for(lambda: not skin.busy and skin.theme == "system")
        wait_for(lambda: not window.property("darkMode"))
        QTest.keyPress(window, Qt.Key.Key_Shift)
        try:
            assert skin._input_active
            set_window_palette("#121212")
            settle()
            expression = QQmlExpression(engine.contextForObject(window), window, "tokens.observedSystemDark")
            assert expression.evaluate() == (True, False)
            assert not skin.systemDark and not window.property("darkMode")
            assert not owner._panel._skin_dark
        finally:
            QTest.keyRelease(window, Qt.Key.Key_Shift)
        wait_for(lambda: window.property("darkMode") and owner._panel._skin_dark)

        tab.setProperty("currentIndex", 4)
        settle()
        picker = window.findChild(QObject, "uiLanguageOptions")
        assert QMetaObject.invokeMethod(picker, "activated", Q_ARG(int, 1))
        wait_for(lambda: appearance_path.is_file() and "language=en" in appearance_path.read_text(encoding="utf-8"))
    finally:
        owner.shutdown()


try:
    if os.environ.get("CLK_TEST_TITLE_VARIANTS") == "1":
        check_title_variants()
        sys.exit(0)
    if os.environ.get("CLK_TEST_DESKTOP_RUNTIME") == "1":
        check_desktop_runtime()
    if os.environ.get("CLK_TEST_PREVIEW_RUNTIME") == "1":
        import shutil

        tab.setProperty("currentIndex", 4)
        settle()
        picker = window.findChild(QObject, "uiLanguageOptions")
        assert QMetaObject.invokeMethod(picker, "activated", Q_ARG(int, 1))
        wait_for(lambda: appearance_path.is_file() and "language=en" in appearance_path.read_text(encoding="utf-8"))
        preview_dialog = window.findChild(QObject, "skinPreviewDialog")
        assert preview_dialog is not None
        archive = workspace / "preview-test.zip"
        shutil.copyfile(sample, archive)
        store = SkinStore(workspace / "skin-store")
        identity, _ = store.install(store.prepare(sample))
        before = (skin.generation, skin.currentId)

        def data_state():
            files = list(store.root.rglob("*")) + [appearance_path]
            return {file: (hashlib.sha256(file.read_bytes()).hexdigest(), file.stat().st_mtime_ns)
                    for file in files if file.is_file()}

        def open_and_close(request):
            saved = data_state()
            request()
            wait_for(lambda: skin.preview is not None and preview_dialog.property("visible"))
            settle()
            assert skin.preview.actionKind in ("", "apply", "import")
            for index in (0, 1):
                probe = QQmlExpression(engine.contextForObject(preview_dialog), preview_dialog,
                    f"samples.itemAt({index}).appearanceTokens.darkMode === {str(bool(index)).lower()} && "
                    f"samples.itemAt({index}).appearanceTokens.uiSettings === null")
                assert probe.evaluate() == (True, False), probe.error().toString()
            assert QMetaObject.invokeMethod(preview_dialog, "close")
            wait_for(lambda: skin.preview is None)
            assert (skin.generation, skin.currentId) == before
            after = data_state()
            assert after == saved, [(file.name, saved.get(file), after.get(file))
                                    for file in saved.keys() | after.keys() if saved.get(file) != after.get(file)]

        open_and_close(lambda: skin.previewArchive(QUrl.fromLocalFile(str(archive)), ""))
        open_and_close(lambda: skin.previewInstalled(identity))
        if os.environ.get("CLK_PUBLIC_SKIN_TEST") != "1":
            open_and_close(lambda: skin.previewInstalled(EVA08_ID))
        else:
            assert eva08_resource() is None
            saved = data_state()
            skin.previewInstalled(EVA08_ID)
            wait_for(lambda: not skin.busy and skin.hasError)
            assert skin.preview is None and data_state() == saved
        open_and_close(lambda: skin.previewInstalled(""))
        saved = data_state()
        skin.previewArchive(QUrl.fromLocalFile(str(workspace / "missing.zip")), "")
        wait_for(lambda: not skin.busy and skin.hasError)
        assert skin.preview is None and data_state() == saved
        skin.previewArchive(QUrl.fromLocalFile(str(archive)), "")
        wait_for(lambda: skin.preview is not None and preview_dialog.property("visible"))
        archive.write_bytes(b"changed after preview")
        apply_preview = preview_dialog.findChild(QObject, "confirmSkinPreview")
        assert apply_preview is not None and QMetaObject.invokeMethod(apply_preview, "clicked")
        wait_for(lambda: skin.currentId == identity and not skin.busy)
        skin.restoreDefault()
        wait_for(lambda: not skin.currentId and not skin.busy)
    if os.environ.get("CLK_TEST_AUTHOR_RUNTIME") == "1":
        tab.setProperty("currentIndex", 4)
        settle()
        button = window.findChild(QObject, "openSkinAuthor")
        assert button is not None and QMetaObject.invokeMethod(button, "clicked")
        dialog = window.findChild(QObject, "skinAuthorDialog")
        wait_for(lambda: dialog is not None and dialog.property("visible"))
        selector = window.findChild(QObject, "authorPlatformSelector")
        assert selector is not None
        check_skin_menu(selector, None, "dark", "author-platform")
        output = workspace / "author-test.zip"
        skin.exportAuthorTemplate(QUrl.fromLocalFile(str(output)), {
            "platform": "dual", "theme": "dark", "variant": "basic", "example": "",
            "windowTitle": "Author test", "editorial": False, "metadata": {"name": "Author test"},
        })
        wait_for(lambda: not skin.busy and "SHA-256" in skin.authorResult)
        assert output.is_file() and not skin.currentId
        assert not (workspace / "skin-store" / "selection.json").exists()
        assert QMetaObject.invokeMethod(dialog, "close")
    default = pages("builtin")
    assert window.findChild(QObject, "skinSettingsSection") is not None
    assert not skin.currentId
    requested_theme = os.environ.get("CLK_SKIN_SCREEN_THEME", "")
    if requested_theme:
        skin.setTheme(requested_theme)
        wait_for(lambda: not skin.busy and skin.theme == requested_theme)
        default = pages("builtin-" + requested_theme)
    default_title = window.property("title")
    import_started = time.monotonic()
    if builtin_eva:
        section = window.findChild(QObject, "skinSettingsSection")
        picker = window.findChild(QObject, "installedSkinSelector")
        assert picker.property("count") == 2
        assert skin.installations[0]["name"] == "EVA 08"
        assert not (workspace / "skin-store" / "versions" / EVA08_ID).exists()
        check_skin_menu(picker, section, "light", "default")
        check_skin_menu(picker, section, requested_theme, "default")
        picker.setProperty("currentIndex", 1)
        assert QMetaObject.invokeMethod(picker, "activated", Q_ARG(int, 1))
        assert section.property("chosenBuiltin")
        apply = window.findChild(QObject, "applySelectedSkin")
        assert QMetaObject.invokeMethod(apply, "clicked")
    else:
        skin.importFile(QUrl.fromLocalFile(str(sample)), "")
    wait_for(lambda: bool(skin.currentId) and not skin.busy)
    if builtin_eva:
        assert skin.currentId == EVA08_ID
        reopened, _, error = SkinStore(workspace / "skin-store").start()
        assert error is None and reopened.skin_id == EVA08_ID
        check_skin_menu(picker, section, requested_theme, "eva08")
    sample_sha = hashlib.sha256(sample.read_bytes()).hexdigest()
    sample_label = f"{sample.stem}-{sample_sha[:12]}"
    if release_sample:
        print(f"{sample.stem} [{sample_sha}] import to visible ACK: {time.monotonic() - import_started:.3f}s")
    name = "EVA 08" if builtin_eva else sample.stem
    assert skin.currentName == name
    picker = window.findChild(QObject, "installedSkinSelector")
    assert picker.property("currentText") == name
    custom = pages(sample_label + ("-" + requested_theme if requested_theme else ""))
    if screens:
        identity = {
            "archive": sample.name,
            "archiveSha256": sample_sha,
            "name": skin.currentName,
            "skinId": skin.currentId,
            "generation": skin.generation,
            "theme": requested_theme or "system",
            "language": language,
            "logicalSize": [window.width(), window.height()],
            "dpr": window.devicePixelRatio(),
            "states": ["five pages", "management", "tray", "restored"],
        }
        index_name = f"{sample_label}-{requested_theme or 'system'}-{language}-evidence.json"
        (Path(screens) / index_name).write_text(json.dumps(identity, indent=2, ensure_ascii=False), encoding="utf-8")

    if os.environ.get("CLK_SKIN_EXPECT_BUILTIN") == "1":
        for page, before, after in zip(("devices", "mapping", "voice", "mouse", "settings"), default, custom):
            red, green, blue = ImageChops.difference(before, after).split()
            differences = ImageChops.lighter(ImageChops.lighter(red, green), blue).histogram()
            changed = sum(differences[3:]) / (before.width * before.height)
            print(f"Template {page}: {changed:.5%} pixels differ by more than 2")
            assert changed <= .01, (page, changed)
    else:
        assert all(before != after for before, after in zip(default, custom))
    eva_example = sample.stem == "ButtonPoint-Skin-EVA-08"
    if eva_example:
        assert skin.editorial and window.property("title") == "ButtonPoint · EVA 08"
        assert window.findChild(QObject, "skinAppMark").property("hasTexture")
        assert window.findChild(QObject, "skinTitleArt").property("hasTexture")
        tab.setProperty("currentIndex", 0)
        settle()
        hero = window.findChild(QObject, "currentDeviceRow")
        expected = "#8d231f" if window.property("darkMode") else "#941f1b"
        assert hero.property("color").name() == expected
        assert window.findChild(QObject, "deviceHeroPhotoImage").property("source").isLocalFile()
        assert window.findChild(QObject, "selectRemoteButton").property("visible")
        tab.setProperty("currentIndex", 4)
        settle()
    if not release_sample:
        assert "槽位" in skin.details or "slots" in skin.details

    def management_screenshot(name):
        if screens:
            scroll = window.findChild(QObject, "settingsScroll")
            section = window.findChild(QObject, "skinSettingsSection")
            y = section.mapToItem(scroll.property("contentItem"), QPointF(0, 0)).y()
            scroll.setProperty("contentY", y)
            settle()
            assert window.grabWindow().save(str(Path(screens) / f"{sample_label}-{name}-{window.width()}-{window.devicePixelRatio():g}-{language}.png"))

    management_screenshot("import-success")
    assert not warnings, warnings
    if os.environ.get("CLICKPILOT_SKIN_MANAGEMENT_NEGATIVE", "1") == "1":
        broken = workspace / "broken.zip"
        broken.write_bytes(b"not an archive")
        prior_id = skin.currentId
        skin.importFile(QUrl.fromLocalFile(str(broken)), "")
        wait_for(lambda: not skin.busy)
        assert skin.hasError and skin.currentId == prior_id
        management_screenshot("import-error")

    assert QMetaObject.invokeMethod(window, "showTrayMenu")
    settle()
    tray = window.property("trayMenuWindow")
    restore = tray.findChild(QObject, "trayRestoreAppearance")
    assert restore is not None and restore.property("visible")
    assert restore.property("protectedAppearance")
    if screens:
        assert tray.grabWindow().save(str(Path(screens) / f"{sample_label}-tray-{window.width()}-{window.devicePixelRatio():g}-{language}.png"))
    assert QMetaObject.invokeMethod(restore, "triggered")
    wait_for(lambda: not skin.busy and not skin.currentId)
    if eva_example:
        assert not skin.editorial and window.property("title") == default_title
    if builtin_eva:
        assert picker.property("count") == 2 and skin.installations[0]["id"] == EVA08_ID
    assert not warnings, warnings
    management_screenshot("restored")
finally:
    window.close()
    settle(2)
    settings.shutdownBackgroundTasks()
    mouse.shutdown()
    m._shutdown_diagnostics_workers()
'''


CONTRAST_CHECK = QT_TEST_BOOTSTRAP + r"""
import hashlib
import json
import os
import time
import zipfile
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QMetaObject, QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from motedeck.skin.contract import Contract
from motedeck.skin.qt_adapter import SkinController

app = QApplication([])
directory = Path(os.environ["LOCALAPPDATA"])
controller = SkinController(directory / "skins-v1")
contract = Contract("windows")
archive = directory / "Contrast.zip"
with zipfile.ZipFile(archive, "w") as output:
    output.writestr("skin.json", json.dumps({"format": "clickpilot-skin", "formatVersion": 1,
        "assetContract": {"windows": 1}, "templateRevision": 1}))
    colors = {
        "surfaces/card": "black",
        "icons/chevron-down": (255, 255, 255, 1),
        "surfaces/dialog": "cyan",
        "controls/tooltip": "magenta",
    }
    for slot_id, color in colors.items():
        slot = contract.by_id[slot_id]
        image = Image.new("RGBA", slot.size, color)
        image.save(directory / "image.png")
        output.write(directory / "image.png", "windows/light/" + slot.path)

def idle():
    for _ in range(500):
        if not controller.busy:
            return
        app.processEvents()
        time.sleep(.01)
    raise AssertionError("Skin operation timed out")

controller.importFile(QUrl.fromLocalFile(str(archive)), "")
idle()
assert controller.currentId, controller.message
idle()
controller.setTheme("light")
idle()
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("skin", controller)
engine.rootContext().setContextProperty(
    "isolatedAppearanceSettingsUrl",
    QUrl.fromLocalFile(str(Path(os.environ["LOCALAPPDATA"]) / "ui.ini")),
)
engine.loadData(br'''
import QtQuick
import QtQuick.Layouts

Window {
    id: probeWindow
    width: 250
    height: 110
    visible: true
    color: "white"
    property Tokens tokens: Tokens {
        surface: "white"
        textPrimary: "#767676"
        textTertiary: "#767676"
    }
    ColumnLayout {
        width: 200
        SectionFrame {
            tokens: parent.parent.tokens
            SettingRow {
                tokens: probeWindow.tokens
                showDivider: false
                titleText: "Settings"
            }
        }
    }
    SvgIcon { x: 210; y: 10; name: "chevron"; color: "black" }
    Item {
        x: 48
        y: 96
        CompactToolTip {
            objectName: "skinTooltipProbe"
            tokens: probeWindow.tokens
            persistent: true
            text: "Tooltip test label"
        }
    }
    SettingsDialog {
        objectName: "skinDialogProbe"
        tokens: probeWindow.tokens
        preferredWidth: 170
        title: "Dialog test label"
        contentItem: Item { implicitHeight: 10 }
    }
}
''', QUrl.fromLocalFile(str(Path.cwd() / "src/motedeck/qml/ContrastCheck.qml")))
window = engine.rootObjects()[0]
QTest.qWait(350)
image = window.grabWindow()
shade = image.pixelColor(25, 10).red()
def linear(value):
    return ((value / 255 + .055) / 1.055) ** 2.4
failures = []
if (linear(shade) + .05) / (linear(118) + .05) < 4.5:
    failures.append(f"SettingRow background brightness {shade}")
if sum(image.pixelColor(x, y).red() < 150 for x in range(211, 229) for y in range(11, 30)) < 10:
    failures.append("The near-transparent custom chevron hid the program arrow")
tooltip = window.findChild(QObject, "skinTooltipProbe")
tooltip.setProperty("active", True)
QTest.qWait(350)
tip = window.grabWindow()
tip_pixels = sum(tip.pixelColor(x, y).name() == "#ff00ff"
                 for x in range(30, 180) for y in range(50, 98))
if tip_pixels < 5:
    failures.append(f"Tooltip frame only displays {tip_pixels} custom pixels")
tooltip.setProperty("active", False)
dialog = window.findChild(QObject, "skinDialogProbe")
assert QMetaObject.invokeMethod(dialog, "open")
QTest.qWait(350)
panel = window.grabWindow()
def is_dialog_texture(pixel):
    return 150 <= pixel.red() < 220 and pixel.green() > 230 and pixel.blue() > 230
dialog_pixels = sum(is_dialog_texture(panel.pixelColor(x, y))
                    for x in range(45, 205) for y in range(15, 96))
if dialog_pixels < 100:
    failures.append(f"Dialog frame only displays {dialog_pixels} custom pixels")
if evidence := os.environ.get("CLICKPILOT_SKIN_QA_DIR"):
    directory = Path(evidence)
    directory.mkdir(parents=True, exist_ok=True)
    for filename, screenshot in (("windows-contrast.png", image), ("windows-tooltip.png", tip),
                                 ("windows-dialog.png", panel)):
        assert screenshot.save(str(directory / filename))
    (directory / archive.name).write_bytes(archive.read_bytes())
    (directory / "windows-contrast-evidence.json").write_text(json.dumps({
        "archive": archive.name,
        "archiveSha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "skinId": controller.currentId,
        "generation": controller.generation,
        "name": controller.currentName,
        "theme": "light",
        "language": "en",
        "logicalSize": [250, 110],
        "dpr": window.devicePixelRatio(),
        "states": ["SettingRow", "chevron", "tooltip visible", "dialog open"],
    }), encoding="utf-8")
window.close()
assert not failures, failures
"""


class WindowsSkinVisualTests(unittest.TestCase):
    def test_caption_and_visible_artwork_are_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", REAL_WINDOW_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1",
                         CLK_TEST_TITLE_VARIANTS="1", CLK_SKIN_SCREEN_LANGUAGE="en"),
                timeout=30, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        if os.environ.get("CLICKPILOT_SKIN_QA_DIR"):
            print(result.stdout.strip())

    def test_late_image_error_does_not_invalidate_the_incoming_appearance(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", LATE_IMAGE_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1"),
                timeout=20, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_preview_uses_immutable_archive_and_does_not_write_active_files(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", REAL_WINDOW_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1",
                         CLK_TEST_PREVIEW_RUNTIME="1",
                         CLK_PUBLIC_SKIN_TEST=str(int((
                             Path(__file__).resolve().parents[4] / ".buttonpoint-public-source"
                         ).is_file()))),
                timeout=60, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("ReferenceError", result.stderr)
        self.assertNotIn("TypeError", result.stderr)

    def test_author_dialog_exports_checked_dual_template_without_selecting(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", REAL_WINDOW_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1",
                         CLK_TEST_AUTHOR_RUNTIME="1"),
                timeout=60, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("ReferenceError", result.stderr)
        self.assertNotIn("TypeError", result.stderr)

    def test_contrast_at_setting_row_and_near_transparent_chevron(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", CONTRAST_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", QT_SCALE_FACTOR="1"),
                timeout=25, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rendered_source_caps_widget_palette_and_default_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", VISUAL_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", QT_SCALE_FACTOR="1"),
                timeout=25, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("ReferenceError", result.stderr)
        self.assertNotIn("TypeError", result.stderr)

    @unittest.skipUnless(sys.platform == "win32", "Windows phone desktop")
    def test_desktop_phone_attach_system_theme_hold_and_isolated_language(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", REAL_WINDOW_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1",
                         CLK_TEST_DESKTOP_RUNTIME="1"),
                timeout=65, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_real_qml_import_applies_on_five_pages_and_restores(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", REAL_WINDOW_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1"),
                timeout=60, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("ReferenceError", result.stderr)
        self.assertNotIn("TypeError", result.stderr)
        if os.environ.get("CLK_REAL_SKIN_SAMPLE"):
            print(result.stdout.strip())

    @unittest.skipIf(
        (Path(__file__).resolve().parents[4] / ".buttonpoint-public-source").is_file(), "private sample artwork",
    )
    def test_eva08_example_renders_and_restores_both_themes(self):
        example = Path(__file__).resolve().parents[4] / "skin-spec/examples/ButtonPoint-Skin-EVA-08.clickpilotskin"
        for theme in ("light", "dark"):
            with self.subTest(theme=theme), tempfile.TemporaryDirectory() as directory:
                result = run_isolated_probe(
                    [sys.executable, "-c", REAL_WINDOW_CHECK],
                    env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                             QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1", QT_SCALE_FACTOR="1",
                             CLK_REAL_SKIN_SAMPLE=str(example), CLK_SKIN_SCREEN_THEME=theme,
                             CLK_SKIN_SCREEN_LANGUAGE="en"),
                    timeout=60, encoding="utf-8",
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


    @unittest.skipIf(
        (Path(__file__).resolve().parents[4] / ".buttonpoint-public-source").is_file(), "private sample artwork",
    )
    def test_builtin_eva08_is_listed_and_applied_without_importing(self):
        example = Path(__file__).resolve().parents[4] / "skin-spec/examples/ButtonPoint-Skin-EVA-08.clickpilotskin"
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", REAL_WINDOW_CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1", QT_SCALE_FACTOR="1",
                         CLK_REAL_SKIN_SAMPLE=str(example), CLK_BUILTIN_EVA08="1",
                         CLK_SKIN_SCREEN_THEME="dark", CLK_SKIN_SCREEN_LANGUAGE="en"),
                timeout=60, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


CONTROLLER_BARRIERS = QT_TEST_BOOTSTRAP + r"""
import io
import json
import time
import zipfile
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QCoreApplication, QUrl
from motedeck.skin.qt_adapter import SkinController

app = QCoreApplication([])
root = Path(os.environ["LOCALAPPDATA"]).resolve()
skin = SkinController(root / "skins-v1")
skin.registerVisualConsumer()
manifest = {"format": "clickpilot-skin", "formatVersion": 1,
            "assetContract": {"windows": 1, "android": 1}, "templateRevision": 1}

def package(name, rgb):
    path = root / (name + ".zip")
    with io.BytesIO() as png:
        Image.new("RGB", (256, 256), rgb).save(png, "PNG")
        with zipfile.ZipFile(path, "w") as out:
            out.writestr("skin.json", json.dumps(manifest))
            out.writestr("windows/light/surfaces/card.png", png.getvalue())
    return QUrl.fromLocalFile(str(path))

def wait_for(condition):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError((skin.currentName, skin.status, skin.generation))

selection = root / "skins-v1" / "selection.json"
skin.importFile(package("First", (100, 120, 139)), "")
wait_for(lambda: skin.renderingPending)
assert skin.busy and skin.currentName == "First"
if selection.exists():
    assert json.loads(selection.read_text("utf-8")).get("skinId") in ("", None)
skin.visualReady(skin.presentationEpoch)
wait_for(lambda: not skin.busy and selection.is_file())
first = skin.currentId
assert json.loads(selection.read_text("utf-8"))["skinId"] == first
skin.importFile(package("Second", (185, 130, 119)), "")
wait_for(lambda: skin.renderingPending)
assert json.loads(selection.read_text("utf-8"))["skinId"] == first
rejected_epoch = skin.presentationEpoch
skin.visualError(rejected_epoch, "surfaces/card")
wait_for(lambda: not skin.busy and skin.hasError)
skin.visualReady(rejected_epoch)
skin.visualError(rejected_epoch, "late render")
app.processEvents()
assert skin.currentId == first and "surfaces/card" in skin.status
assert json.loads(selection.read_text("utf-8"))["skinId"] == first

skin.set_input_active(True)
skin.setTheme("dark")
skin.setTheme("light")
assert skin.waiting and not skin.theme
skin.set_input_active(False)
wait_for(lambda: skin.renderingPending and skin.theme == "light")
catalogue = root / "skins-v1" / "catalogue.json"
assert json.loads(catalogue.read_text("utf-8"))["theme"] == ""
skin.visualReady(skin.presentationEpoch)
wait_for(lambda: not skin.busy and skin.theme == "light")
assert json.loads(catalogue.read_text("utf-8"))["theme"] == "light"
skin.setTheme("dark")
wait_for(lambda: skin.renderingPending)
skin.visualError(skin.presentationEpoch, "dark/surfaces/card")
wait_for(lambda: not skin.busy and skin.hasError)
assert skin.theme == "light"
assert json.loads(catalogue.read_text("utf-8"))["theme"] == "light"
skin.set_input_active(True)
skin.setTheme("dark")
skin.cancelApply()
skin.set_input_active(False)
assert skin.theme == "light" and not skin.waiting
skin.setTheme("system")
wait_for(lambda: skin.renderingPending)
skin.visualReady(skin.presentationEpoch)
wait_for(lambda: not skin.busy and skin.theme == "system")
generation = skin.generation
settled_epoch = skin.presentationEpoch
skin.set_input_active(True)
skin.setSystemDark(True)
skin.setSystemDark(False)
skin.setSystemDark(True)
assert not skin.systemDark
skin.set_input_active(False)
wait_for(lambda: skin.systemDark and skin.renderingPending)
assert skin.generation == generation
dark_epoch = skin.presentationEpoch
assert dark_epoch != settled_epoch
skin.visualReady(settled_epoch)
assert skin.renderingPending
skin.set_input_active(True)
skin.visualReady(dark_epoch)
assert skin.renderingPending
skin.set_input_active(False)
skin.visualError(dark_epoch, "dark/surfaces/card")
wait_for(lambda: not skin.busy and skin.hasError)
assert not skin.systemDark and skin.generation == generation
assert json.loads(catalogue.read_text("utf-8"))["theme"] == "system"
skin.setSystemDark(False)
skin.setSystemDark(True)
wait_for(lambda: skin.systemDark and skin.renderingPending)
skin.visualReady(skin.presentationEpoch)
wait_for(lambda: not skin.busy)
assert skin.systemDark and skin.generation == generation
skin.visualError(dark_epoch, "late system render")
app.processEvents()
assert skin.systemDark and skin.currentId == first

changes = []
skin.changed.connect(lambda: changes.append((skin.currentId, skin.systemDark)))
skin.set_input_active(True)
skin.setSystemDark(False)
skin.restoreDefault()
assert skin.currentId == first and skin.systemDark
skin.set_input_active(False)
wait_for(lambda: skin.renderingPending)
assert not skin.currentId and not skin.systemDark
assert all(dark == bool(identity) for identity, dark in changes)
skin.visualError(skin.presentationEpoch, "combined presentation")
wait_for(lambda: not skin.busy and skin.hasError)
assert skin.currentId == first and skin.systemDark
"""


class SkinControllerBarrierTests(unittest.TestCase):
    def test_render_receipts_commit_and_rollback_and_themes_queue_for_release(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", CONTROLLER_BARRIERS],
                env=dict(os.environ, LOCALAPPDATA=directory),
                timeout=25, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
