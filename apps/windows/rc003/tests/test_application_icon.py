import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from motedeck import qt_settings_app, resources


_RC003_ROOT = Path(__file__).resolve().parents[1]
_ICON_DIR = _RC003_ROOT / "src" / "motedeck" / "assets" / "icons"
_GENERATOR = _RC003_ROOT / "build" / "generate-app-icon.py"
_APP_ICON_SHA256 = "df408c15e66c0f3e9ac74a0f71307396f20d34245650f7224c1a6b8a7af665bf"
_TRAY_ICON_SHA256 = "df408c15e66c0f3e9ac74a0f71307396f20d34245650f7224c1a6b8a7af665bf"
_WIZARD_ICON_SHA256 = "03abbf251361bd7d59c1396fa34b0cbdde5c1c3d3a9b6a5a1037ef5716bfd7ad"


class ApplicationIconTests(unittest.TestCase):
    def test_application_icon_is_a_valid_square_png(self):
        from PySide6.QtGui import QImage

        image = QImage(str(_ICON_DIR / "remote-mic.png"))
        self.assertFalse(image.isNull())
        self.assertEqual(image.width(), image.height())

    def test_application_png_matches_the_approved_high_resolution_source(self):
        path = _ICON_DIR / "remote-mic.png"
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), _APP_ICON_SHA256)

    def test_tray_png_matches_the_approved_source(self):
        path = _ICON_DIR / "remote-mic-tray.png"
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), _TRAY_ICON_SHA256)

    def test_wizard_png_is_scaled_from_the_application_png(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage

        import runpy
        # Pin the reviewed artifact rather than replacing it during tests.
        # Qt's smooth scaling can differ by one channel value across runtimes.
        approved = (_RC003_ROOT / "installer" / "wizard-small.png").read_bytes()
        self.assertEqual(hashlib.sha256(approved).hexdigest(), _WIZARD_ICON_SHA256)
        original = QImage.fromData(approved, "PNG")
        self.assertEqual((original.width(), original.height()), (55, 55))
        source = QImage(str(_ICON_DIR / "remote-mic.png"))
        expected = source.scaled(55, 55, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        generator = runpy.run_path(str(_GENERATOR))
        actual = QImage.fromData(generator["_render_png"](source, 55), "PNG")
        self.assertEqual((actual.width(), actual.height()), (55, 55))
        self.assertEqual(
            actual.convertToFormat(QImage.Format_ARGB32),
            expected.convertToFormat(QImage.Format_ARGB32),
        )

    def test_tray_ico_is_derived_from_the_independent_png(self):
        import runpy
        from PySide6.QtGui import QImage

        generator = runpy.run_path(str(_GENERATOR))
        content = (_ICON_DIR / "remote-mic-tray.ico").read_bytes()
        generated = generator["build_ico"](_ICON_DIR / "remote-mic-tray.png")
        # Encoders may change compressed bytes without changing pixels.
        # Compare the decoded PNG frames (and sizes) rather than raw ICO bytes.
        for index, size in enumerate(generator["ICON_SIZES"]):
            def _frame(blob: bytes):
                entry = struct.unpack_from("<BBBBHHII", blob, 6 + 16 * index)
                image = QImage.fromData(blob[entry[7]:entry[7] + entry[6]], "PNG")
                return image.convertToFormat(QImage.Format_ARGB32)
            committed = _frame(content)
            rebuilt = _frame(generated)
            self.assertEqual((committed.width(), committed.height()), (size, size))
            self.assertEqual((rebuilt.width(), rebuilt.height()), (size, size))
            self.assertEqual(committed, rebuilt)

    def test_icon_generator_is_idempotent_and_preserves_png_sources(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name) / "rc003"
        icon_dir = root / "src" / "motedeck" / "assets" / "icons"
        generator_path = root / "build" / _GENERATOR.name
        source_paths = [path for path in _ICON_DIR.rglob("*") if path.is_file()]
        source_paths.append(_RC003_ROOT / "installer" / "wizard-small.png")
        original_bytes = {path: path.read_bytes() for path in source_paths}
        shutil.copytree(_ICON_DIR, icon_dir)
        generator_path.parent.mkdir(parents=True)
        shutil.copy2(_GENERATOR, generator_path)
        (root / "installer").mkdir()
        shutil.copy2(_RC003_ROOT / "installer" / "wizard-small.png",
                     root / "installer" / "wizard-small.png")
        application_png = icon_dir / "remote-mic.png"
        tray_png = icon_dir / "remote-mic-tray.png"
        before = application_png.read_bytes(), tray_png.read_bytes()
        result = subprocess.run(
            [sys.executable, str(generator_path)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        after = application_png.read_bytes(), tray_png.read_bytes()
        self.assertEqual(after, before)
        first_generated = (
            (icon_dir / "remote-mic.ico").read_bytes(),
            (icon_dir / "remote-mic-tray.ico").read_bytes(),
            (root / "installer" / "wizard-small.png").read_bytes(),
        )
        result = subprocess.run(
            [sys.executable, str(generator_path)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            first_generated,
            (
                (icon_dir / "remote-mic.ico").read_bytes(),
                (icon_dir / "remote-mic-tray.ico").read_bytes(),
                (root / "installer" / "wizard-small.png").read_bytes(),
            ),
        )
        self.assertEqual({path: path.read_bytes() for path in source_paths}, original_bytes)

    def test_find_tray_icon_keeps_stopped_state_and_uses_separate_running_source(self):
        self.assertEqual(resources.find_tray_icon("off").name, "remote-mic-stopped.ico")
        self.assertEqual(resources.find_tray_icon("waiting").name, "remote-mic-tray.ico")
        self.assertEqual(resources.find_tray_icon("connected").name, "remote-mic-connected.ico")
        self.assertEqual(resources.find_tray_icon("error").name, "remote-mic-error.ico")
        self.assertEqual(resources.find_tray_icon("recording").name, "remote-mic-recording.ico")
        self.assertEqual(resources.find_tray_icon("paused").name, "remote-mic-paused.ico")
        self.assertEqual(
            resources.find_tray_icon("connected", taskbar_is_light=False).name,
            "remote-mic-connected-on-dark.ico",
        )
        self.assertEqual(resources.find_app_icon("connected").name, "remote-mic.png")
        with mock.patch("motedeck.taskbar_theme.taskbar_is_light", return_value=True):
            self.assertEqual(resources.find_window_icon().name, "remote-mic.ico")
        with mock.patch("motedeck.taskbar_theme.taskbar_is_light", return_value=False):
            self.assertEqual(resources.find_window_icon().name, "remote-mic-on-dark.ico")

    def test_navigation_mark_has_no_white_plate_and_uses_the_light_figure(self):
        from xml.etree import ElementTree

        qml_dir = _RC003_ROOT / "src" / "motedeck" / "qml"
        main = (qml_dir / "main.qml").read_text(encoding="utf-8")
        logo = main.split('id: appLogo', 1)[1].split('Column {', 1)[0]
        # ButtonPoint keeps its own figure in both themes and offers no chooser.
        self.assertIn(
            '? "assets/brand-mark-dark.svg" : "assets/brand-mark.svg"',
            logo,
        )
        self.assertNotIn("brand-mark-classic", logo)
        self.assertNotIn("brandIconMode", main)
        self.assertNotIn("BrandIconDialog", main)
        self.assertNotIn("MouseArea", logo)
        self.assertNotIn("remote-mic.png", logo)
        self.assertNotIn('color: "#ECEBE7"', logo)
        light = ElementTree.parse(qml_dir / "assets/brand-mark.svg").getroot()
        dark = ElementTree.parse(qml_dir / "assets/brand-mark-dark.svg").getroot()
        light_elements = {item.get("id"): (item.tag, item.attrib) for item in light.iter() if item.get("id")}
        dark_elements = {item.get("id"): (item.tag, item.attrib) for item in dark.iter() if item.get("id")}
        self.assertNotIn("tile", light_elements)
        self.assertNotIn("tile", dark_elements)
        self.assertEqual(light_elements, dark_elements)
        self.assertIn("figure", light_elements)
        self.assertIn('ButtonPointWordmark {\n                    objectName: "titleWordmark"', main)

    def test_qt_icon_is_applied_to_the_application_and_native_window(self):
        calls = []

        class FakeIcon:
            def __init__(self, path):
                self.path = path

        class FakeApplication:
            def setWindowIcon(self, icon):
                calls.append(("application", icon.path))

        class FakeWindow:
            def setIcon(self, icon):
                calls.append(("window", icon.path))

        icon_path = _ICON_DIR / "remote-mic.png"
        qt_settings_app._apply_application_icon(
            FakeApplication(), FakeWindow(), FakeIcon, icon_path
        )

        self.assertEqual(
            calls,
            [
                ("application", str(icon_path)),
                ("window", str(icon_path)),
            ],
        )

    def test_windows_ico_is_generated_from_the_shared_png(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            generated = Path(tmpdir) / "remote-mic.ico"
            result = subprocess.run(
                [
                    sys.executable,
                    str(_GENERATOR),
                    "--source",
                    str(_ICON_DIR / "remote-mic.png"),
                    "--output",
                    str(generated),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                generated.read_bytes(),
                (_ICON_DIR / "remote-mic.ico").read_bytes(),
            )

            content = generated.read_bytes()
            _reserved, image_type, image_count = struct.unpack_from("<HHH", content)
            self.assertEqual(image_type, 1)
            self.assertEqual(image_count, 9)

    def test_window_and_taskbar_icon_never_follow_the_tray_state(self):
        """Only the tray icon may reflect service state.

        0.2.1 applied the state icon to ``QGuiApplication.setWindowIcon`` and
        ``window.setIcon`` too, so stopping the service turned the title bar
        and taskbar icon red along with the tray. The window icon has to stay
        on the fixed brand source.
        """

        source = (
            _RC003_ROOT / "src" / "motedeck" / "qt_settings_app.py"
        ).read_text(encoding="utf-8")

        self.assertNotIn("find_app_icon(controller._tray_icon_state())", source)
        self.assertNotIn("trayStateChanged.connect(update_application_icon)", source)
        # The window icon uses fixed private artwork, never the tray state.
        self.assertIn("resources.find_window_icon(", source)
        self.assertIn("window_chrome_windows.apply_native_window_icon(", source)
        self.assertIn("update_native_window_icon()", source)

    def test_legacy_build_generates_icons_and_public_ci_checks_committed_icons(self):
        local_build = (_RC003_ROOT / "build" / "build-candidate.ps1").read_text(
            encoding="utf-8"
        )
        ci = (
            _RC003_ROOT.parents[2]
            / ".github"
            / "workflows"
            / "windows-rc003-ci.yml"
        ).read_text(encoding="utf-8")

        self.assertIn("generate-app-icon.py", local_build)
        self.assertIn("unittest discover", ci)
        self.assertNotIn("python build/generate-app-icon.py", ci)

    def test_development_shortcut_uses_the_shared_ico_directly(self):
        script = (_RC003_ROOT / "build" / "install-dev-shortcut.ps1").read_text(
            encoding="utf-8"
        )

        self.assertIn("src\\motedeck\\assets\\icons\\remote-mic.ico", script)
        self.assertNotIn("dist\\RemoteMicRC003\\RemoteMicRC003.exe", script)


if __name__ == "__main__":
    unittest.main()
