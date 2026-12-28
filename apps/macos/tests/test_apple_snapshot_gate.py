"""Verify cloud snapshot generator satisfies verify_apple_snapshots.py for macOS and iOS."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
GEN_SCRIPT = REPO_ROOT / "apps/macos/build/generate_apple_snapshots.py"
VERIFY_SCRIPT = REPO_ROOT / "skin-spec/verify_apple_snapshots.py"


class AppleSnapshotGateTest(unittest.TestCase):
    def test_generated_macos_and_ios_snapshots_pass_verifier(self) -> None:
        if importlib.util.find_spec("PIL") is None:
            self.skipTest("Pillow not installed in this environment")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for platform in ("macos", "ios"):
                out_dir = tmp_path / platform
                subprocess.run(
                    [sys.executable, str(GEN_SCRIPT), "--platform", platform, "--output-dir", str(out_dir)],
                    check=True,
                )
                subprocess.run(
                    [sys.executable, str(VERIFY_SCRIPT), "--check-dir", str(out_dir), "--platform", platform],
                    check=True,
                )


if __name__ == "__main__":
    unittest.main()
