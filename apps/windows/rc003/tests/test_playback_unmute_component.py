"""Sealed checks for the audited playback-unmute component.

No Windows loader, audio device, microphone, or GUI is used. PE facts are
read from the file bytes.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from motedeck import playback_unmute_component as component


ROOT = Path(__file__).resolve().parents[1] / "src" / "motedeck"


class RealComponentTests(unittest.TestCase):
    def test_source_tree_component_verifies(self):
        report = component.evaluate_directory(ROOT)
        self.assertTrue(report.ok, report.detail)
        self.assertEqual(report.reason, "ok")
        self.assertTrue(report.dll_path.is_absolute())
        info = component.inspect_pe(report.dll_path.read_bytes())
        self.assertEqual(info["machine"], component.MACHINE_AMD64)
        self.assertEqual(info["magic"], component.PE32_PLUS)
        self.assertEqual([name.casefold() for name in info["imports"]], ["kernel32.dll"])
        self.assertEqual(info["delay_imports"], [])
        self.assertIn("playback_unmute_sink_abi_version", info["exports"])
        self.assertIn("playback_unmute_sink_pointer_width", info["exports"])
        self.assertIn("playback_unmute_table_create", info["exports"])

    def test_zip_and_stage_copies_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "component.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                for name in (
                    component.COMPONENT_DLL,
                    component.COMPONENT_MANIFEST,
                    component.COMPONENT_SOURCE,
                ):
                    handle.write(ROOT / name, name)
            extracted = root / "unzipped"
            extracted.mkdir()
            with zipfile.ZipFile(archive) as handle:
                handle.extractall(extracted)
            self.assertTrue(component.evaluate_directory(extracted).ok)
            stage = root / "cython-stage" / "src" / "motedeck"
            stage.mkdir(parents=True)
            for name in (
                component.COMPONENT_DLL,
                component.COMPONENT_MANIFEST,
                component.COMPONENT_SOURCE,
            ):
                shutil.copy2(ROOT / name, stage / name)
            self.assertTrue(component.evaluate_directory(stage).ok)

    def test_packaging_sources_fail_closed(self):
        spec = (ROOT.parents[1] / "build" / "RemoteMicRC003.spec").read_text(encoding="utf-8")
        prepare = (ROOT.parents[1] / "build" / "prepare-cython-core.py").read_text(encoding="utf-8")
        project = (ROOT.parents[1] / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("evaluate_directory", spec)
        self.assertIn("required playback unmute component failed verification", spec)
        self.assertNotIn("if _PLAYBACK_UNMUTE_SINK.is_file()", spec)
        self.assertIn("playback unmute component is required in the stage", prepare)
        self.assertNotIn("cl.exe is required to compile playback_unmute_sink.c", prepare)
        for name in (
            "playback_unmute_sink.dll",
            "playback_unmute_sink.manifest.json",
            "playback_unmute_sink.c",
        ):
            self.assertIn(name, project)

    def test_loader_refuses_a_relative_path_and_records_system32_search(self):
        with self.assertRaises(OSError):
            component.open_library(Path(component.COMPONENT_DLL))
        self.assertEqual(component.LOAD_LIBRARY_SEARCH_SYSTEM32, 0x00000800)
        source = Path(component.__file__).read_text(encoding="utf-8")
        self.assertIn("winmode=LOAD_LIBRARY_SEARCH_SYSTEM32", source)
        self.assertNotIn("LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR", source)


class TamperTests(unittest.TestCase):
    def _copy(self) -> Path:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        for name in (
            component.COMPONENT_DLL,
            component.COMPONENT_MANIFEST,
            component.COMPONENT_SOURCE,
        ):
            shutil.copy2(ROOT / name, root / name)
        return root

    def test_missing_manifest_and_dll(self):
        root = self._copy()
        (root / component.COMPONENT_MANIFEST).unlink()
        report = component.evaluate_directory(root)
        self.assertFalse(report.ok)
        self.assertEqual(report.reason, "missing")
        (root / component.COMPONENT_DLL).unlink()
        self.assertEqual(component.evaluate_directory(root).reason, "missing")

    def test_tampered_dll_and_source_mismatch(self):
        root = self._copy()
        dll = root / component.COMPONENT_DLL
        data = bytearray(dll.read_bytes())
        data[-20] ^= 0xFF
        dll.write_bytes(data)
        self.assertEqual(component.evaluate_directory(root).reason, "tampered")
        shutil.copy2(ROOT / component.COMPONENT_DLL, dll)
        source = root / component.COMPONENT_SOURCE
        source.write_text(source.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assertEqual(component.evaluate_directory(root).reason, "source_mismatch")

    def test_wrong_arch_export_abi_import_and_delay(self):
        info = component.inspect_pe((ROOT / component.COMPONENT_DLL).read_bytes())
        manifest = json.loads((ROOT / component.COMPONENT_MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(component.policy_failures(info, manifest), [])
        arch = dict(info, machine=0x14C, magic=0x10B)
        self.assertIn("arch", component.policy_failures(arch, manifest))
        missing = dict(info, exports=[name for name in info["exports"] if "abi_version" not in name])
        self.assertIn("export", component.policy_failures(missing, manifest))
        bad_abi = dict(manifest, abi_version=99, pointer_width=4)
        self.assertIn("abi", component.policy_failures(info, bad_abi))
        imported = dict(info, imports=["KERNEL32.dll", "VERSION.dll"])
        self.assertIn("import", component.policy_failures(imported, manifest))
        delayed = dict(info, delay_imports=["KERNEL32.dll"])
        self.assertIn("delay_import", component.policy_failures(delayed, manifest))

    def test_patched_machine_is_visible_to_the_parser(self):
        data = bytearray((ROOT / component.COMPONENT_DLL).read_bytes())
        pe = int.from_bytes(data[0x3C:0x40], "little")
        data[pe + 4:pe + 6] = (0x14C).to_bytes(2, "little")
        info = component.inspect_pe(bytes(data))
        self.assertEqual(info["machine"], 0x14C)
