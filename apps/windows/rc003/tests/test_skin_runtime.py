"""Windows skin transaction, restart, fallback and native apply checks."""

import os
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from motedeck.skin.contract import SkinError
from motedeck.skin.store import SkinStore, SkinSwitchDeferred, _read_json, _write_json

from tests.test_skin_archive import FIXTURES


class SkinStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = SkinStore(Path(temporary.name) / "skins-v1", native_timeout=0.3)

    def _install(self, file="v1-minimal.clickpilotskin", update=""):
        prepared = self.store.prepare(FIXTURES / file)
        return self.store.install(prepared, update)[0]

    def test_metadata_only_update_preserves_visual_revision_and_local_name(self):
        archive = self.store.root.parent / "info.clickpilotskin"

        def package(metadata, fixture="v1-minimal.clickpilotskin"):
            with ZipFile(FIXTURES / fixture) as source, ZipFile(archive, "w") as output:
                manifest = json.loads(source.read("skin.json"))
                manifest["metadata"] = metadata
                output.writestr("skin.json", json.dumps(manifest))
                for name in source.namelist():
                    if name != "skin.json":
                        output.writestr(name, source.read(name))

        package({"name": "Juniper", "author": "Studio", "version": "1"})
        prepared = self.store.prepare(archive)
        self.assertEqual(prepared.name, "Juniper")
        identity, state = self.store.install(prepared)
        revision = state["skins"][identity]["current"]
        self.store.rename(identity, "My Juniper")
        package({"name": "Juniper", "author": "Studio", "version": "2"})
        prepared = self.store.prepare(archive)
        self.assertEqual(prepared.result.fingerprint, revision)
        self.assertEqual(self.store.choices(prepared), (None, identity))
        self.store.install(prepared, identity)
        restarted = SkinStore(self.store.root)
        _, state, error = restarted.start()
        self.assertIsNone(error)
        installed = state["skins"][identity]
        self.assertEqual(installed["name"], "My Juniper")
        self.assertEqual(installed["metadata"]["version"], "2")
        self.assertEqual(installed["current"], revision)
        self.assertIsNone(installed["previous"])

        package({"name": "Juniper", "author": "Studio", "version": "3"}, "v1-complete-windows.zip")
        restarted.install(restarted.prepare(archive), identity)
        latest, _ = restarted.apply(identity)
        self.assertNotEqual(latest.revision, revision)
        earlier, state = restarted.apply(identity, rollback=True)
        self.assertEqual(earlier.revision, revision)
        installed = state["skins"][identity]
        self.assertEqual(installed["metadata"]["version"], "3")
        self.assertEqual(installed["revisionMetadata"][earlier.revision]["version"], "2")
        reopened, state, error = SkinStore(self.store.root).start()
        self.assertIsNone(error)
        self.assertEqual(reopened.revision, revision)
        self.assertEqual(state["skins"][identity]["name"], "My Juniper")
        self.assertEqual(state["skins"][identity]["revisionMetadata"][reopened.revision]["version"], "2")

        package({"name": "<b>Juniper</b>"})
        with self.assertRaises(SkinError):
            self.store.prepare(archive)

    def test_restarts_preserve_selection_rollback_theme_and_catalogue(self):
        identity = self._install()
        first, _ = self.store.apply(identity)
        self.store.set_theme("dark")
        self.store.rename(identity, "<Juniper>")
        self._install("v1-complete-windows.zip", identity)
        second, _ = self.store.apply(identity)
        self.assertNotEqual(first.revision, second.revision)
        for expected in (second, first):
            reopened = SkinStore(self.store.root)
            snapshot, state, error = reopened.start()
            self.assertEqual(snapshot.revision, expected.revision)
            self.assertIsNone(error)
            self.assertEqual(state["theme"], "dark")
            self.assertEqual(state["skins"][identity]["name"], "<Juniper>")
            if expected is second:
                self.store.apply(identity, rollback=True)

    def test_bad_update_and_failed_registration_keep_active_revision(self):
        identity = self._install()
        first, _ = self.store.apply(identity)
        with self.assertRaises(SkinError):
            self.store.prepare(FIXTURES / "v1-damaged-image.zip")
        with self.assertRaises(OSError):
            prepared = self.store.prepare(FIXTURES / "v1-complete-windows.zip")
            with patch("motedeck.skin.store._write_json", side_effect=OSError("disk full")):
                self.store.install(prepared, identity)
        active, state, error = self.store.start()
        self.assertIsNone(error)
        self.assertEqual(first.revision, active.revision)
        self.assertEqual(state["skins"][identity]["current"], first.revision)

    def test_corrupt_active_asset_recovers_without_editing_other_configuration(self):
        private_file = self.store.root.parent / "config.json"
        private_file.write_bytes(b'{"example":"unchanged"}')
        identity = self._install()
        active, _ = self.store.apply(identity)
        (active.directory / "light" / "controls" / "button-normal.png").unlink()
        restored, state, error = SkinStore(self.store.root).start()
        self.assertIsNotNone(error)
        self.assertEqual(restored.skin_id, "")
        self.assertIn(identity, state["skins"])
        self.assertEqual(private_file.read_bytes(), b'{"example":"unchanged"}')
        self.assertEqual(_read_json(self.store.active_path)["skinId"], "")
        self.assertEqual(_read_json(self.store.root / "recovery.json")["code"], "installed")

        recovered = self.store.prepare(FIXTURES / "v1-minimal.clickpilotskin")
        duplicate, repair_target = self.store.choices(recovered)
        self.assertIsNone(duplicate)
        self.assertEqual(repair_target, identity)
        self.assertEqual(self.store.install(recovered, repair_target)[0], identity)
        repaired, _ = self.store.apply(identity)
        self.assertEqual(repaired.revision, active.revision)

    def test_crash_before_desktop_confirmation_restores_committed_revision(self):
        identity = self._install()
        initial, _ = self.store.apply(identity)
        pending, _ = self.store.apply("", defer_commit=True)
        self.assertNotEqual(initial.generation, pending.generation)
        self.assertEqual(_read_json(self.store.active_path)["skinId"], "")
        self.assertEqual(_read_json(self.store.selection_path)["skinId"], identity)
        reopened = SkinStore(self.store.root)
        snapshot, _, error = reopened.start()
        self.assertIsNone(error)
        self.assertEqual(snapshot.generation, initial.generation)
        self.assertEqual(_read_json(self.store.active_path)["skinId"], identity)
        second_pending, _ = reopened.apply("", defer_commit=True)
        reopened.confirm_generation(second_pending.generation)
        self.assertEqual(SkinStore(self.store.root).start()[0].skin_id, "")

    def test_expired_native_preview_is_reissued_before_confirmation(self):
        from motedeck.skin.native_assets import _current_descriptor

        identity = self._install()
        initial, _ = self.store.apply(identity)
        pending, _ = self.store.apply("", defer_commit=True)
        provisional = _read_json(self.store.active_path)
        provisional["producer"]["deadline"] = time.time() - 1
        _write_json(self.store.active_path, provisional)
        self.assertEqual(_current_descriptor(self.store.root)["generation"], initial.generation)
        self.store.confirm_generation(pending.generation)
        self.assertEqual(_current_descriptor(self.store.root)["generation"], pending.generation)

    def test_new_hold_during_preparation_preserves_prior_native_snapshot(self):
        identity = self._install()
        previous, _ = self.store.apply("")
        with self.assertRaises(SkinSwitchDeferred):
            self.store.apply(identity, may_publish=lambda: False)
        self.assertFalse(self.store.request_path.exists())
        self.assertEqual(_read_json(self.store.active_path)["generation"], previous.generation)
        self.assertEqual(_read_json(self.store.selection_path)["generation"], previous.generation)

    def test_malformed_catalogue_recovers_from_backup_and_allows_changes(self):
        identity = self._install()
        self.store.apply(identity)
        self.store.set_theme("dark")
        current = _read_json(self.store.state_path)
        del current["skins"][identity]["previous"]
        _write_json(self.store.state_path, current)
        reopened = SkinStore(self.store.root)
        snapshot, state, error = reopened.start()
        self.assertIsNotNone(error)
        self.assertEqual(snapshot.skin_id, identity)
        self.assertIn(identity, state["skins"])
        self.assertEqual(reopened.set_theme("light")["theme"], "light")
        self.assertTrue(list(reopened.root.glob("catalogue-damaged-*.json")))

    def test_delete_requires_an_inactive_non_builtin_identity(self):
        identity = self._install()
        self.store.apply(identity)
        for protected in ("", identity):
            with self.assertRaises(SkinError) as exc:
                self.store.delete(protected)
            self.assertEqual(exc.exception.code, "in-use")
        self.store.apply("")
        state = self.store.delete(identity)
        self.assertNotIn(identity, state["skins"])

    def test_same_content_and_same_name_have_distinct_policies(self):
        identity = self._install()
        prepared = self.store.prepare(FIXTURES / "v1-reordered.zip")
        self.addCleanup(prepared.close)
        duplicate, conflict = self.store.choices(prepared)
        self.assertEqual(duplicate, identity)
        self.assertIsNone(conflict)
        self.store.rename(identity, "v1-complete-windows")
        replacement = self.store.prepare(FIXTURES / "v1-complete-windows.zip")
        self.addCleanup(replacement.close)
        duplicate, conflict = self.store.choices(replacement)
        self.assertIsNone(duplicate)
        self.assertEqual(conflict, identity)

    def test_native_acknowledgement_keeps_prior_selection_until_commit(self):
        identity = self._install()
        clients = self.store.root / "native-consumers"
        lease = clients / (str(os.getpid()) + "-test.json")
        _write_json(lease, {"updated": time.time()})
        await_native = self.store._await_native
        phases = []

        def acknowledge(generation, phase):
            staged = _read_json(self.store.request_path)
            self.assertEqual(staged["generation"], generation)
            if phase == "ready":
                self.assertFalse(self.store.active_path.exists())
            else:
                self.assertEqual(_read_json(self.store.active_path), staged)
            self.assertFalse(self.store.selection_path.exists())
            _write_json(lease, {"updated": time.time(), "ready": generation, phase: generation})
            await_native(generation, phase)
            phases.append(phase)

        with patch.object(self.store, "_await_native", side_effect=acknowledge):
            snapshot, _ = self.store.apply(identity)
        self.assertEqual(snapshot.skin_id, identity)
        self.assertEqual(phases, ["ready", "applied"])
        before = _read_json(self.store.active_path)
        with self.assertRaises(SkinError) as exc:
            self.store.apply("")
        self.assertEqual(exc.exception.code, "sync")
        self.assertEqual(before, _read_json(self.store.active_path))
        self.assertFalse(self.store.request_path.exists())

    def test_malformed_native_reference_defers_collection_without_failing_install(self):
        from motedeck.skin.store import _write_json

        identity = self._install("v1-optional-missing.zip")
        _write_json(self.store.active_path, {"skinId": ["incomplete"], "revision": {}})
        updated = self._install("v1-complete-windows.zip", identity)
        self.assertEqual(updated, identity)
        self.assertEqual(len(list((self.store.root / "versions" / identity).iterdir())), 2)
        chosen, _ = self.store.apply(identity)
        self.assertEqual(chosen.skin_id, identity)

    def test_30_apply_update_restore_rollback_cycles_remain_bounded(self):
        import io
        from zipfile import ZipFile

        from PIL import Image

        identity = self._install("v1-optional-missing.zip")
        alternate = self.store.root.parent / "changed.zip"
        prior = self.store.apply(identity)[0].revision
        seen = {prior}
        versions = self.store.root / "versions" / identity
        for revision in range(30):
            with ZipFile(FIXTURES / "v1-complete-windows.zip") as source, ZipFile(alternate, "w") as target:
                target.writestr("skin.json", source.read("skin.json"))
                slot = self.store.contract.by_id["surfaces/card"]
                with io.BytesIO() as image:
                    Image.new("RGBA", slot.size, (revision, 80, 130)).save(image, "PNG")
                    target.writestr("windows/light/" + slot.path, image.getvalue())
            self.store.install(self.store.prepare(alternate), identity)
            applied = self.store.apply(identity)[0]
            self.assertNotIn(applied.revision, seen)
            seen.add(applied.revision)
            self.assertEqual(self.store.apply(identity, rollback=True)[0].revision, prior)
            prior = applied.revision
            self.assertLessEqual(len(list(versions.iterdir())), 3)
        self.store.apply("")
        self.store.delete(identity)
        self.assertLessEqual(len(list(versions.iterdir())) if versions.exists() else 0, 1)
        snapshot, state, error = SkinStore(self.store.root).start()
        self.assertIsNone(error)
        self.assertFalse(snapshot.skin_id)
        self.assertEqual(state["skins"], {})
        self.assertFalse(versions.exists())


if __name__ == "__main__":
    unittest.main()
