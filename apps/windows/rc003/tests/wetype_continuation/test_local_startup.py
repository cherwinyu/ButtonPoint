"""Exercise host loading with only the ButtonPoint source package on PYTHONPATH."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


@unittest.skipUnless(sys.platform == "win32", "Windows desktop host")
class LocalStartupTests(unittest.TestCase):
    def test_private_source_default_and_overrides(self):
        source = Path(__file__).resolve().parents[2] / "src"
        with tempfile.TemporaryDirectory() as profile:
            env = dict(os.environ, PYTHONPATH=str(source), LOCALAPPDATA=profile)
            env.pop("CLICKPILOT_WETYPE_AUTO_CONTINUATION", None)
            env.pop("REMOTE_MIC_ISOLATED_TEST", None)
            script = textwrap.dedent("""
                import os
                import sys
                from unittest.mock import patch
                from motedeck import config, private_profile, voice_continuation_settings as settings
                from motedeck.app import RC003App
                private_profile.activate()
                root = config.config_root()
                # Source checkouts may not yet have built the Windows helper.
                # Only stand in for that file; exercise the real plugin import.
                from pathlib import Path
                real_is_file = Path.is_file
                def is_file(path):
                    return path.name == "WeTypeMicProbe.exe" or real_is_file(path)
                with patch.object(Path, "is_file", is_file):
                    assert settings.enabled_locally(root)
                    with patch.object(sys, "frozen", True, create=True):
                        assert settings.enabled_locally(root)
                    assert RC003App()._wetype_auto is not None
                    settings.set_enabled_locally(root, False)
                    assert not settings.enabled_locally(root)
                    with patch.object(sys, "frozen", True, create=True):
                        assert not settings.enabled_locally(root)
                    assert RC003App()._wetype_auto is None
                    os.environ["CLICKPILOT_WETYPE_AUTO_CONTINUATION"] = "1"
                    assert RC003App()._wetype_auto is not None
                    del os.environ["CLICKPILOT_WETYPE_AUTO_CONTINUATION"]
                    settings.set_enabled_locally(root, True)
                    assert (root / settings.ENABLED_MARKER).is_file()
                    assert RC003App()._wetype_auto is not None
                    os.environ["CLICKPILOT_WETYPE_AUTO_CONTINUATION"] = "0"
                    assert RC003App()._wetype_auto is None
            """)
            result = subprocess.run([sys.executable, "-B", "-c", script], cwd=profile,
                                    env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
