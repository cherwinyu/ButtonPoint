"""Offline plugin artifact keeps private identity and never replaces an existing file."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

SCRIPT=Path(__file__).resolve().parents[4]/'plugins/MoteDeck2Vokie/package_private.py'
spec=importlib.util.spec_from_file_location('private_plugin_packager',SCRIPT)
packager=importlib.util.module_from_spec(spec)
spec.loader.exec_module(packager)

class PrivatePluginPackageTests(unittest.TestCase):
    def test_deterministic_archive_hash_and_isolated_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path,digest=packager.package(Path(tmp))
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),digest)
            same,same_digest=packager.package(Path(tmp))
            self.assertEqual((same,same_digest),(path,digest))
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(set(archive.namelist()),set(packager.FILES))
                manifest=json.loads(archive.read('vokie.plugin.json'))
                self.assertEqual(manifest['name'],'ButtonPoint2Vokie')
                self.assertNotEqual(manifest['id'],'a1c62aba-e47a-45fb-8b6b-d4ca8c95b677')
                self.assertEqual(manifest['version'],'0.2.1')
            self.assertIn(digest,path.with_suffix('.zip.sha256').read_text())

    def test_existing_different_artifact_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'owned.zip';path.write_bytes(b'keep')
            with self.assertRaises(ValueError):
                packager.write_new_or_identical(path,b'replacement')
            self.assertEqual(path.read_bytes(),b'keep')
