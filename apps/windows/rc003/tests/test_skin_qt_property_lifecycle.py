"""The skin Qt adapter must not head into shutdown with unreachable properties."""

import importlib.util
import subprocess
import sys
import unittest


class SkinQtPropertyLifecycleTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "PySide6 unavailable")
    def test_import_alone_releases_qt_properties_at_process_shutdown(self):
        result = subprocess.run(
            [
                sys.executable, "-W", "error::ResourceWarning", "-c",
                "import motedeck.skin.qt_adapter",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ResourceWarning:", result.stderr)
