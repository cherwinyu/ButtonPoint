"""Exercise the old title using synthetic assets and an offscreen Qt process."""

import os
import sys
import tempfile
import unittest

from tests.qt_test_bootstrap import QT_TEST_BOOTSTRAP, run_isolated_probe


_CHECK = QT_TEST_BOOTSTRAP + r"""
from dataclasses import replace
from pathlib import Path
import time

from PIL import Image
from PySide6.QtCore import QEvent, QObject, QUrl
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from motedeck.skin.qt_adapter import SkinController, _SkinPreview
from motedeck.skin.store import ASUKA_ID, SkinSnapshot

app = QGuiApplication([])
if sys.platform == "win32":
    QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / "SegUIVar.ttf"))
root = Path(os.environ["LOCALAPPDATA"])
controller = SkinController(root / "absent")
hashes = {}
for theme in ("light", "dark"):
    directory = root / theme / "app"
    directory.mkdir(parents=True)
    # Magenta marks the obsolete wordmark. Only the red badge may remain.
    title = Image.new("RGBA", (512, 128))
    title.paste("#ff00ff", (6, 26, 350, 102))
    title.paste("#ff0000", (372, 26, 508, 102))
    title.save(directory / "title.png")
    Image.new("RGB", (128, 128), "#0000ff").save(directory / "icon.png")
    for name in ("icon", "title"):
        hashes[f"{theme}/app/{name}.png"] = "a" * 64

snapshot = SkinSnapshot(
    skin_id=ASUKA_ID, directory=root, hashes=hashes,
    revision="d96e04bc73191f57f4962ce338866707972dd85b270d1743ad552b2dac62b2d4",
    window_title="ClickPilot · EVA-02 · 明日香",
)
controller._snapshot = snapshot
example = replace(snapshot, skin_id="preview",
                  revision="c0fcfa5b6f41bda9f87cf751bddc027cf8cc26dffe750e8950b3e5e2db96ab9b")
preview = _SkinPreview(controller._contract, example, {}, "Example", "", None, None, None)
for model in (controller, preview):
    assert model.windowTitle == "ButtonPoint · EVA-02 · 明日香"
    assert model._snapshot.window_title == snapshot.window_title
    for dark in (False, True):
        assert model.asset("app/title", dark, "")["legacyAsuka"]
        assert "legacyAsuka" not in model.asset("app/icon", dark, "")

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("sample", preview)
engine.loadData(b'''
import QtQuick
Window {
    visible: true
    width: 280
    height: 40
    color: "#777777"
    property bool dark: false
    property Tokens paletteTokens: Tokens {
        previewMode: true
        previewSkin: sample
        previewDark: parentWindow.dark
    }
    id: parentWindow
    ButtonPointWordmark {
        objectName: "wordmark"
        markHeight: 10.5
        maximumLabelWidth: 210
        labelText: sample.windowTitle
        useTitleArt: true
        artTokens: parentWindow.paletteTokens
    }
}
''', QUrl.fromLocalFile(str(Path.cwd() / "src/motedeck/qml/TestLegacyTitle.qml")))
window, = engine.rootObjects()
assert isinstance(window, QQuickWindow)
wordmark = window.findChild(QObject, "wordmark")
label, = [child for child in wordmark.findChildren(QObject) if child.inherits("QQuickText")]
art = wordmark.findChild(QObject, "skinTitleArt")
for dark in (False, True):
    window.setProperty("dark", dark)
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        QTest.qWait(15)
        shot = window.grabWindow()
        if art.property("hasTexture"):
            break
    assert art.property("hasTexture") and label.property("visible")
    assert label.property("text") == "ButtonPoint" and not label.property("truncated")
    assert label.property("color").lightness() > 200 if dark else label.property("color").lightness() < 50
    colors = {shot.pixelColor(x, y).name() for x in range(shot.width()) for y in range(shot.height())}
    assert "#ff0000" in colors and "#0000ff" in colors and "#ff00ff" not in colors
window.close()
# close() hides the window. Destroy its bindings while the Python preview
# still exists, before interpreter shutdown can clear the context property.
window.deleteLater()
app.sendPostedEvents(window, QEvent.Type.DeferredDelete)
assert not engine.rootObjects()
controller._snapshot = replace(snapshot, revision="a" * 64)
assert controller.windowTitle == snapshot.window_title
assert "legacyAsuka" not in controller.asset("app/title", True, "")
"""


class LegacySkinBrandingTests(unittest.TestCase):
    def test_caption_wordmark_and_badge_in_both_themes(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_isolated_probe(
                [sys.executable, "-c", _CHECK],
                env=dict(os.environ, LOCALAPPDATA=directory, QT_QPA_PLATFORM="offscreen",
                         QT_QUICK_BACKEND="software", RC003_DISABLE_LIVE_INPUT="1"),
                timeout=20, encoding="utf-8",
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for warning in ("ReferenceError", "TypeError", "Binding loop"):
            self.assertNotIn(warning, result.stderr)
