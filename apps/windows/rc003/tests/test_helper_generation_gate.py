"""Source-only helper-generation gate checks; no install, UAC or user data."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "helper_generation_gate", ROOT / "build" / "check-helper-generation.py")
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


class HelperGenerationGateTests(unittest.TestCase):
    def run_gate(self, *arguments):
        with mock.patch("sys.argv", ["check-helper-generation.py", *arguments]), \
                contextlib.redirect_stdout(io.StringIO()):
            return gate.main()

    def test_repository_sources_match_recorded_generation(self):
        self.assertEqual(self.run_gate(), 0)

    def test_changed_sources_require_bump_and_explicit_record_update(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "helper.py"
            record = root / "generation.json"
            source.write_text("HELPER_GENERATION = 21\n", encoding="utf-8")
            with mock.patch.object(gate, "RC003_ROOT", root), \
                    mock.patch.object(gate, "HELPER_SOURCE", source), \
                    mock.patch.object(gate, "RECORD_PATH", record), \
                    mock.patch.object(gate, "helper_source_files", return_value=[source]):
                self.assertEqual(self.run_gate("--update"), 0)
                baseline = record.read_bytes()
                source.write_text("HELPER_GENERATION = 21\n# changed dependency\n", encoding="utf-8")
                self.assertEqual(self.run_gate(), 1)
                self.assertEqual(record.read_bytes(), baseline)
                source.write_text("HELPER_GENERATION = 22\n# changed dependency\n", encoding="utf-8")
                self.assertEqual(self.run_gate(), 1)
                self.assertEqual(record.read_bytes(), baseline)
                self.assertEqual(self.run_gate("--update"), 0)
                self.assertEqual(json.loads(record.read_text())["generation"], 22)
                self.assertEqual(self.run_gate(), 0)
                source.write_text("HELPER_GENERATION = 21\n", encoding="utf-8")
                self.assertEqual(self.run_gate(), 1)
