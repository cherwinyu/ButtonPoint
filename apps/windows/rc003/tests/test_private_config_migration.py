"""Private root migration never imports or writes official installations."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from motedeck import config, private_profile as private, dev_session, vokie_bridge


class PrivateMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.old = private.legacy_config_root_for_base(str(self.base))
        self.new = private.config_root_for_base(str(self.base))
        self.old.mkdir(parents=True)
        self.old.joinpath('config.json').write_text('{"old":1}')

    def test_copy_nested_preserve_old_and_existing_new_files(self):
        self.old.joinpath('nested').mkdir()
        self.old.joinpath('nested/profile.json').write_text('profile')
        self.new.mkdir()
        self.new.joinpath('config.json').write_text('{"new":1}')
        self.assertEqual(private.migrate_private_config(str(self.base)), self.new)
        self.assertEqual(self.new.joinpath('config.json').read_text(), '{"new":1}')
        self.assertEqual(self.new.joinpath('nested/profile.json').read_text(), 'profile')
        self.assertEqual(self.old.joinpath('config.json').read_text(), '{"old":1}')
        self.assertTrue(self.new.joinpath(private.CONFIG_MIGRATION_MARKER).is_file())

    def test_failure_has_no_marker_and_retries_without_partial_target(self):
        with mock.patch.object(private.os, 'link', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError): private.migrate_private_config(str(self.base))
        self.assertFalse(self.new.joinpath(private.CONFIG_MIGRATION_MARKER).exists())
        self.assertFalse(self.new.joinpath('config.json').exists())
        self.assertEqual(list(self.new.glob('.buttonpoint-copy-*')), [])
        private.migrate_private_config(str(self.base))
        self.assertEqual(self.new.joinpath('config.json').read_text(), '{"old":1}')

    def test_official_config_not_automatically_imported(self):
        for official in private.official_config_roots(str(self.base)):
            official.mkdir(parents=True)
            official.joinpath('official-only.json').write_text('untouched')
        private.migrate_private_config(str(self.base))
        self.assertFalse(self.new.joinpath('official-only.json').exists())
        for official in private.official_config_roots(str(self.base)):
            self.assertEqual(official.joinpath('official-only.json').read_text(), 'untouched')

    def test_runtime_discovery_not_migrated(self):
        self.old.joinpath('vokie-bridge.json').write_text('{"token":"stale"}')
        private.migrate_private_config(str(self.base))
        self.assertFalse(self.new.joinpath('vokie-bridge.json').exists())

    def test_completed_marker_avoids_recopied_old_changes(self):
        private.migrate_private_config(str(self.base))
        self.old.joinpath('later.json').write_text('later')
        private.migrate_private_config(str(self.base))
        self.assertFalse(self.new.joinpath('later.json').exists())

    def test_concurrent_migrations_both_accept_the_completed_marker(self):
        script = """
import os
from pathlib import Path
import sys
import time
from motedeck import private_profile

base = Path(sys.argv[1])
number = int(sys.argv[2])
link = os.link

def publish(source, destination):
    if Path(destination).name == "config.json":
        (base / f"ready-{number}").touch()
        deadline = time.monotonic() + 10
        while not (base / f"ready-{1 - number}").is_file():
            if time.monotonic() >= deadline:
                raise TimeoutError("the other migration did not reach publication")
            time.sleep(.01)
    link(source, destination)

private_profile.os.link = publish
private_profile.migrate_private_config(str(base))
"""
        results = []
        with subprocess.Popen(
            [sys.executable, "-c", script, str(self.base), "0"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as first:
            try:
                second = subprocess.run(
                    [sys.executable, "-c", script, str(self.base), "1"],
                    capture_output=True, text=True, timeout=15,
                )
                results.append((second.returncode, second.stderr))
                _, stderr = first.communicate(timeout=15)
                results.append((first.returncode, stderr))
            finally:
                if first.poll() is None:
                    first.kill()
        for returncode, stderr in results:
            self.assertEqual(returncode, 0, stderr)
            self.assertEqual(stderr, "")
        self.assertEqual(self.new.joinpath("config.json").read_bytes(), self.old.joinpath("config.json").read_bytes())
        self.assertEqual(self.new.joinpath(private.CONFIG_MIGRATION_MARKER).read_bytes(), b"private-config-v1\n")

    def test_truncated_marker_is_not_accepted_as_complete(self):
        self.new.mkdir()
        marker = self.new / private.CONFIG_MIGRATION_MARKER
        marker.write_bytes(b"")
        with self.assertRaises(OSError):
            private.migrate_private_config(str(self.base))
        self.assertFalse(self.new.joinpath("config.json").exists())
        self.assertEqual(marker.read_bytes(), b"")

    def test_existing_windows_marker_preserves_a_deliberately_missing_file(self):
        self.new.mkdir()
        self.new.joinpath(private.CONFIG_MIGRATION_MARKER).write_bytes(b"private-config-v1\r\n")
        self.assertEqual(private.migrate_private_config(str(self.base)), self.new)
        self.assertFalse(self.new.joinpath("config.json").exists())

    def test_marker_publication_failure_keeps_existing_data_and_can_retry(self):
        link = os.link

        def fail_marker(source, destination):
            if destination.name == private.CONFIG_MIGRATION_MARKER:
                raise PermissionError("marker publication denied")
            link(source, destination)

        with mock.patch.object(private.os, "link", side_effect=fail_marker):
            with self.assertRaises(PermissionError):
                private.migrate_private_config(str(self.base))
        self.assertFalse(self.new.joinpath(private.CONFIG_MIGRATION_MARKER).exists())
        new_config = self.new / "config.json"
        new_config.write_bytes(b'{"new":1}')
        private.migrate_private_config(str(self.base))
        self.assertEqual(new_config.read_bytes(), b'{"new":1}')
        self.assertEqual(self.new.joinpath(private.CONFIG_MIGRATION_MARKER).read_bytes(), b"private-config-v1\n")

    def test_config_entrypoint_migrates_only_active_private(self):
        with mock.patch.dict(os.environ, {'LOCALAPPDATA':str(self.base)}), mock.patch.object(private,'_active',True), mock.patch.object(dev_session,'is_isolated',return_value=False):
            self.assertEqual(config.config_root(), self.new)
        self.assertTrue(self.new.joinpath('config.json').exists())

    def test_isolated_entrypoint_does_not_touch_production(self):
        isolated = self.base/'dev'
        with mock.patch.object(dev_session,'is_isolated',return_value=True), mock.patch.object(dev_session,'isolated_root',return_value=isolated), mock.patch.object(private,'migrate_private_config') as migrate:
            self.assertEqual(config.config_root(), isolated)
            migrate.assert_not_called()

    def test_source_symlink_rejected_without_marker(self):
        target = self.base/'external';target.mkdir()
        try: self.old.joinpath('redirect').symlink_to(target,target_is_directory=True)
        except OSError as exc: self.skipTest(str(exc))
        with self.assertRaises(OSError): private.migrate_private_config(str(self.base))
        self.assertFalse(self.new.joinpath(private.CONFIG_MIGRATION_MARKER).exists())
        self.assertEqual(list(target.iterdir()), [])

    def test_destination_symlink_rejected(self):
        external=self.base/'external';external.mkdir()
        try:self.new.symlink_to(external,target_is_directory=True)
        except OSError as exc:self.skipTest(str(exc))
        with self.assertRaises(OSError): private.migrate_private_config(str(self.base))
        self.assertEqual(list(external.iterdir()), [])

    def test_windows_reparse_flag_rejected_even_without_symlink_mode(self):
        real = Path.lstat
        def lstat(path):
            if path == self.old:
                return SimpleNamespace(st_mode=stat.S_IFDIR,st_file_attributes=0x400)
            return real(path)
        with mock.patch.object(Path,'lstat',lstat):
            with self.assertRaises(OSError): private.assert_no_links(self.old/'config.json')

    def test_explicit_new_official_import_is_read_only(self):
        official = self.base/'MoteDeck';official.mkdir()
        official.joinpath('config.json').write_text('{"official":1}')
        self.assertEqual(private.official_config_root(str(self.base)),official)
        self.assertEqual(private.import_official_config(official,self.new),['config.json'])
        self.assertEqual(official.joinpath('config.json').read_text(),'{"official":1}')
        self.assertFalse(official.joinpath('config.json.bak').exists())

    def test_dual_discovery_only_for_exact_active_production_root(self):
        with mock.patch.dict(os.environ, {'LOCALAPPDATA':str(self.base)}), mock.patch.object(private,'_active',True), mock.patch.object(dev_session,'is_isolated',return_value=False):
            self.assertEqual(vokie_bridge.discovery_paths(self.new),[self.new/'vokie-bridge.json',self.old/'vokie-bridge.json'])
            self.assertEqual(vokie_bridge.discovery_paths(self.base/'other'),[self.base/'other/vokie-bridge.json'])
            with mock.patch.object(dev_session,'is_isolated',return_value=True):
                self.assertEqual(vokie_bridge.discovery_paths(self.new),[self.new/'vokie-bridge.json'])

    def test_discovery_dual_write_and_owned_cleanup(self):
        bridge = SimpleNamespace(_config_root=self.new,_port=1234,_token='owned')
        with mock.patch.dict(os.environ, {'LOCALAPPDATA':str(self.base)}), mock.patch.object(private,'_active',True), mock.patch.object(dev_session,'is_isolated',return_value=False):
            vokie_bridge.VokieBridge._write_discovery(bridge)
            for root in (self.new,self.old):self.assertEqual(json.loads((root/'vokie-bridge.json').read_text())['token'],'owned')
            self.old.joinpath('vokie-bridge.json').write_text('{"token":"newer"}')
            vokie_bridge.VokieBridge._remove_discovery(bridge)
            self.assertFalse(self.new.joinpath('vokie-bridge.json').exists())
            self.assertTrue(self.old.joinpath('vokie-bridge.json').exists())
            self.assertFalse(self.base.joinpath('MoteDeck').exists())
            self.assertFalse(self.base.joinpath('RemoteMic').exists())

    def test_stop_cleans_owned_discovery_after_clearing_runtime_token(self):
        bridge = vokie_bridge.VokieBridge(self.new)
        bridge._port = 1234
        bridge._token = 'owned'
        with mock.patch.dict(os.environ, {'LOCALAPPDATA':str(self.base)}), mock.patch.object(private,'_active',True), mock.patch.object(dev_session,'is_isolated',return_value=False):
            bridge._write_discovery()
            bridge.stop()
            self.assertEqual(bridge._token, '')
            self.assertFalse(self.new.joinpath('vokie-bridge.json').exists())
            self.assertFalse(self.old.joinpath('vokie-bridge.json').exists())


if __name__ == '__main__':unittest.main()
