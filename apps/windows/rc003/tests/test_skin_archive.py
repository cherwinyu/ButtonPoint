"""Exercise the permanent v1 archive corpus and validated rendering inputs."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from motedeck.skin.archive import validate_archive
from motedeck.skin.authoring import _archive_report, _publish, build, edit_archive, export_template, inspect
from motedeck.skin.contract import Contract, SkinError


FIXTURES = Path(__file__).resolve().parents[4] / "skin-spec" / "fixtures"


class SharedSkinArchiveTests(unittest.TestCase):
    def test_author_archive_edit_uses_the_contents_it_validated(self):
        dual = FIXTURES / "v1-complete-dual.zip"
        replacement = FIXTURES / "v1-complete-android.zip"
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "source.clickpilotskin"
            shutil.copyfile(dual, source)

            def replace_after_validation(archive, scratch, platform):
                result = _archive_report(archive, scratch, platform)
                if scratch.name == "original":
                    shutil.copyfile(replacement, source)
                return result

            with mock.patch("motedeck.skin.authoring._archive_report", side_effect=replace_after_validation):
                result = edit_archive(source, directory / "edited.zip", {
                    "replaceMetadata": True, "metadata": {"name": "Edited EVA"},
                    "replaceWindows": False,
                }, directory / "work")

            self.assertEqual(source.read_bytes(), replacement.read_bytes())
            expected = inspect(dual, directory / "expected", "auto")["platforms"]
            self.assertEqual(set(result["platforms"]), set(expected))
            for platform, original in expected.items():
                self.assertEqual(result["platforms"][platform]["assets"], original["assets"])

    def test_author_archive_edit_preserves_artwork_and_supports_explicit_clearing(self):
        fixture = FIXTURES / "v1-complete-dual.zip"
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "original.zip"
            edit_archive(fixture, source, {
                "replaceMetadata": False, "replaceWindows": True,
                "windowTitle": "Original title", "editorial": True,
            }, directory / "prepare")
            original = inspect(source, directory / "inspect", "auto")
            edit = directory / "metadata.zip"
            options = {
                "replaceMetadata": True, "metadata": {"name": "Edited EVA"},
                "replaceWindows": False, "windowTitle": "", "editorial": False,
            }
            metadata_edit = edit_archive(source, edit, options, directory / "edit")["platforms"]
            cleared = edit_archive(edit, directory / "cleared.zip", {
                **options, "metadata": {}, "replaceWindows": True,
            }, directory / "clear")["platforms"]
            for platform, unchanged in original["platforms"].items():
                self.assertEqual(metadata_edit[platform]["visualFingerprint"], unchanged["visualFingerprint"])
                self.assertEqual(metadata_edit[platform]["metadata"], {"name": "Edited EVA"})
                self.assertEqual(cleared[platform]["metadata"], {})
                self.assertEqual(cleared[platform]["assets"], unchanged["assets"])
            self.assertEqual(cleared["windows"]["appearance"], {"windowTitle": "", "editorial": False})
            self.assertNotEqual(cleared["windows"]["visualFingerprint"], metadata_edit["windows"]["visualFingerprint"])
            self.assertEqual(cleared["android"]["visualFingerprint"], metadata_edit["android"]["visualFingerprint"])

    @unittest.skipUnless(sys.platform == "win32", "Windows same-volume rename contract")
    def test_author_output_needs_no_hard_link_and_preserves_a_competing_file(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = FIXTURES / "v1-minimal.clickpilotskin"
            output = directory / "new.zip"
            with mock.patch("motedeck.skin.authoring.os.link", side_effect=AssertionError("hard link used")):
                _publish(source, output)
            self.assertEqual(output.read_bytes(), source.read_bytes())

            output = directory / "competing.zip"
            real_rename = Path.rename

            def publish_after_competitor(staged, target):
                target.write_bytes(b"other writer")
                return real_rename(staged, target)

            with mock.patch.object(Path, "rename", publish_after_competitor):
                with self.assertRaisesRegex(ValueError, "already exists"):
                    _publish(source, output)
            self.assertEqual(output.read_bytes(), b"other writer")
            self.assertFalse(list(directory.glob(".skin-build-*")))

    @unittest.skipUnless(os.name == "nt", "Windows tempfile retries EACCES on writable-looking directories")
    def test_publish_propagates_write_protection_without_retrying_staging(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            archive = FIXTURES / "v1-minimal.clickpilotskin"
            output = directory / "readonly.zip"
            real_mkdir = os.mkdir
            attempts = []

            def mkdir(path, *args, **kwargs):
                if Path(path).name.startswith(".skin-build-"):
                    attempts.append(path)
                    raise PermissionError("write-protected destination")
                return real_mkdir(path, *args, **kwargs)

            with (
                mock.patch.object(os, "mkdir", side_effect=mkdir),
                mock.patch.object(os, "access", return_value=True),
                mock.patch.object(tempfile, "TMP_MAX", 3),
            ):
                with self.assertRaisesRegex(PermissionError, "write-protected destination"):
                    _publish(archive, output)
            self.assertEqual(len(attempts), 1)
            self.assertFalse(output.exists())

    @unittest.skipIf(
        (Path(__file__).resolve().parents[4] / ".buttonpoint-public-source").is_file(), "private sample artwork",
    )
    def test_eva08_authoring_keeps_only_the_selected_platforms(self):
        builder = FIXTURES.parent / "skin-builder.py"
        for choice, platforms in (
            ("windows", {"windows"}), ("android", {"android"}), ("dual", {"windows", "android"}),
        ):
            for theme in ("light", "dark", "both"):
                with self.subTest(platform=choice, theme=theme), tempfile.TemporaryDirectory() as root:
                    directory = Path(root)
                    workspace = directory / "author"
                    subprocess.run(
                        [sys.executable, str(builder), "init", str(workspace), "--platform", choice,
                         "--theme", theme, "--example", "eva08"],
                        check=True, capture_output=True, env=os.environ.copy(),
                    )
                    manifest = json.loads((workspace / "skin.json").read_text(encoding="utf-8"))
                    self.assertEqual("windows" in manifest.get("appearance", {}), "windows" in platforms)
                    cli = directory / "builder.zip"
                    built = build(workspace, cli, directory / "build-stage", "auto")
                    exported = directory / "author-dialog.zip"
                    gui = export_template(exported, {
                        "platform": choice, "theme": theme, "example": "eva08", "variant": "complete",
                        "metadata": {}, "windowTitle": "", "editorial": False,
                    }, directory / "export-stage")
                    self.assertEqual(set(built["platforms"]), platforms)
                    self.assertEqual(set(gui["platforms"]), platforms)
                    self.assertEqual(built["platforms"], gui["platforms"])
                    if "windows" not in platforms:
                        for package in (cli, exported):
                            with self.assertRaises(SkinError) as rejected:
                                validate_archive(package, directory / "unexpected", Contract("windows"))
                            self.assertEqual(rejected.exception.code, "no-assets")

    @unittest.skipIf(
        (Path(__file__).resolve().parents[4] / ".buttonpoint-public-source").is_file(), "private sample artwork",
    )
    def test_dual_eva08_preserves_each_platform_revision(self):
        examples = FIXTURES.parent / "examples"
        for platform, suffix, count in (("windows", "", 10), ("android", "-Android", 34)):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as root:
                directory = Path(root)
                contract = Contract(platform)
                standalone = validate_archive(
                    examples / f"ButtonPoint-Skin-EVA-08{suffix}.clickpilotskin", directory / "single", contract,
                )
                combined = validate_archive(
                    examples / "ButtonPoint-Skin-EVA-08-Dual.clickpilotskin", directory / "dual", contract,
                )
                self.assertEqual(combined, standalone)
                self.assertEqual(len(combined.hashes), count)

    def test_v1_archive_corpus(self):
        records = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
        for record in records:
            for platform in ("windows", "android"):
                with self.subTest(file=record["file"], platform=platform), tempfile.TemporaryDirectory() as root:
                    directory = Path(root)
                    archive = FIXTURES / record["file"]
                    expected = record[platform]
                    if expected == "ok":
                        result = validate_archive(archive, directory, Contract(platform))
                        installed = {path.relative_to(directory).as_posix() for path in directory.rglob("*.png")}
                        self.assertEqual(set(result.hashes), installed)
                        self.assertTrue(installed)
                    else:
                        with self.assertRaises(SkinError) as rejected:
                            validate_archive(archive, directory, Contract(platform))
                        self.assertEqual(rejected.exception.code, expected)

    def test_version_identity_disregards_external_metadata_order_and_other_platform(self):
        for platform in ("windows", "android"):
            fingerprints = []
            for file in ("v1-minimal.clickpilotskin", "v1-reordered.zip", "v1-extra.zip", "v1-wrapper.zip"):
                with tempfile.TemporaryDirectory() as root:
                    installed = validate_archive(FIXTURES / file, Path(root), Contract(platform))
                    fingerprints.append(installed.fingerprint)
            self.assertEqual(len(set(fingerprints)), 1)

    def test_orphan_is_reported_without_risky_cross_theme_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            result = validate_archive(FIXTURES / "v1-optional-missing.zip", Path(root), Contract("windows"))
            self.assertIn("dark/controls/button-pressed.png", result.orphaned)
            self.assertNotIn("dark/controls/button-pressed.png", result.hashes)

    def test_full_templates_cover_registry(self):
        for platform in ("windows", "android"):
            for scope in (platform, "dual"):
                with self.subTest(platform=platform, scope=scope), tempfile.TemporaryDirectory() as root:
                    result = validate_archive(
                        FIXTURES / f"v1-complete-{scope}.zip", Path(root), Contract(platform),
                    )
                    self.assertEqual(result.missing, ())
                    self.assertEqual(result.orphaned, ())
                    self.assertEqual(set(result.palettes), {"light", "dark"})


if __name__ == "__main__":
    unittest.main()
