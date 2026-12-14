"""Exercise real Qt class creation and shutdown in a child interpreter.

The complete suite's output warning gate lives in build-candidate.ps1. This
regression exercises the cached PySide classes and teardown ordering without
recursively launching the entire suite a second time.
"""
from tests.qt_test_bootstrap import QT_TEST_BOOTSTRAP
import os
import subprocess
import sys
import unittest
from pathlib import Path

_RC003_ROOT = Path(__file__).resolve().parents[1]


class NoResourceWarningAtShutdownTests(unittest.TestCase):
    def _run_clean_qt_subprocess(self, code, *args):
        try:
            import PySide6.QtCore
        except ImportError:
            self.skipTest("PySide6-Essentials not installed")
        src_root = (Path(os.environ["RC003_NATIVE_STAGE"]) / "src"
                    if os.environ.get("RC003_NATIVE_STAGE") else _RC003_ROOT / "src")
        env = dict(os.environ, PYTHONPATH=str(src_root),
                   QT_QPA_PLATFORM="offscreen", QML_DISABLE_DISK_CACHE="1",
                   RC003_DISABLE_LIVE_INPUT="1", RC003_ALLOW_LIVE_INPUT_TESTS="0")
        result = subprocess.run(
            [sys.executable, "-W", "default::ResourceWarning", "-c", QT_TEST_BOOTSTRAP + code, *args],
            cwd=_RC003_ROOT, env=env, capture_output=True, text=True,
            encoding="utf-8", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("ResourceWarning:", result.stdout)
        self.assertNotIn("ResourceWarning:", result.stderr)

    def test_qt_lifecycle_subprocess_has_no_resourcewarning_at_shutdown(self):
        self._run_clean_qt_subprocess(
            "from motedeck import mouse_control_qt; "
            "import runpy; runpy.run_module('unittest', run_name='__main__')",
            "tests.test_qt_settings_app.ButtonMappingModelTests",
            "tests.test_qt_settings_app.DiagnosticsShutdownOrderingTests",
        )

    def test_mouse_controller_import_is_clean_without_cached_settings_classes(self):
        self._run_clean_qt_subprocess(
            "from motedeck import qt_settings_app, mouse_control_qt; "
            "assert qt_settings_app._qt_classes_cache is None"
        )


if __name__ == "__main__":
    unittest.main()
