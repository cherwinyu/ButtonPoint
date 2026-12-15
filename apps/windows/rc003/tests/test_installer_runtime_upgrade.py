import hashlib
import importlib.util
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "installer" / "runtime_upgrade.py"
SPEC = importlib.util.spec_from_file_location("installer_runtime_upgrade", SCRIPT)
upgrade = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(upgrade)


class RuntimeUpgradeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.current = self.workspace / "current"
        self.staged = self.workspace / "staged"
        self.previous = self.workspace / "previous"
        self.old_content = {"old.exe": b"old", "app/shared.dll": b"old library"}
        self.new_content = {"new.exe": b"new", "app/shared.dll": b"new library"}
        self.old = self._write(self.current, self.old_content)
        self.new = self._write(self.staged, self.new_content)

    @staticmethod
    def _write(root, content):
        for relative, data in content.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}

    def _activate(self):
        return upgrade.activate_runtime(self.current, self.staged, self.previous, self.old, self.new)

    def _check_tree(self, root, content):
        self.assertEqual(
            {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()},
            content,
        )

    def test_activate_retains_previous_and_rerun_validates_both_generations(self):
        self.assertIs(self._activate(), upgrade.UpgradeResult.ACTIVATED)
        self._check_tree(self.current, self.new_content)
        self._check_tree(self.previous, self.old_content)
        self.assertFalse(self.staged.exists())
        self.assertIs(self._activate(), upgrade.UpgradeResult.ALREADY_ACTIVE)
        (self.previous / "old.exe").write_bytes(b"broken")
        with self.assertRaisesRegex(upgrade.UpgradeError, "digest mismatch"):
            self._activate()
        self._check_tree(self.current, self.new_content)

    def test_staging_copies_verified_source_and_refuses_existing_destination(self):
        fresh = self.workspace / "fresh-stage"
        upgrade.stage_runtime(self.staged, fresh, self.new)
        self._check_tree(fresh, self.new_content)
        self._check_tree(self.staged, self.new_content)
        with self.assertRaisesRegex(upgrade.UpgradeError, "absent destination"):
            upgrade.stage_runtime(self.staged, fresh, self.new)

    def test_disk_failure_leaves_active_runtime_and_incomplete_stage_unpromoted(self):
        fresh = self.workspace / "fresh-stage"
        with mock.patch.object(upgrade.shutil, "copyfileobj", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(upgrade.UpgradeError, "disk full"):
                upgrade.stage_runtime(self.staged, fresh, self.new)
        with self.assertRaisesRegex(upgrade.UpgradeError, "digest mismatch"):
            upgrade.activate_runtime(self.current, fresh, self.previous, self.old, self.new)
        self._check_tree(self.current, self.old_content)
        self.assertFalse(self.previous.exists())

    def test_reverse_swap_restores_old_after_success_without_discarding_new(self):
        self.assertIs(self._activate(), upgrade.UpgradeResult.ACTIVATED)
        result = upgrade.activate_runtime(self.current, self.previous, self.staged, self.new, self.old)
        self.assertIs(result, upgrade.UpgradeResult.ACTIVATED)
        self._check_tree(self.current, self.old_content)
        self._check_tree(self.staged, self.new_content)
        self.assertFalse(self.previous.exists())

    def test_wrong_old_or_new_digest_prevents_the_first_move(self):
        for root, content in ((self.current, self.old_content), (self.staged, self.new_content)):
            with self.subTest(root=root):
                path = root / "app/shared.dll"
                path.write_bytes(b"corrupt")
                with self.assertRaisesRegex(upgrade.UpgradeError, "digest mismatch"):
                    self._activate()
                path.write_bytes(content["app/shared.dll"])
        self._check_tree(self.current, self.old_content)
        self._check_tree(self.staged, self.new_content)
        self.assertFalse(self.previous.exists())

    def test_unknown_file_empty_directory_or_missing_file_prevents_activation(self):
        extra = self.current / "unknown.txt"
        extra.write_bytes(b"keep")
        with self.assertRaisesRegex(upgrade.UpgradeError, "Unexpected runtime entry"):
            self._activate()
        self.assertEqual(extra.read_bytes(), b"keep")
        extra.unlink()
        directory = self.staged / "unknown-directory"
        directory.mkdir()
        with self.assertRaisesRegex(upgrade.UpgradeError, "Unexpected runtime entry"):
            self._activate()
        directory.rmdir()
        (self.staged / "new.exe").unlink()
        with self.assertRaisesRegex(upgrade.UpgradeError, "Missing runtime entry"):
            self._activate()
        self._check_tree(self.current, self.old_content)
        self.assertFalse(self.previous.exists())

    def test_invalid_and_case_colliding_manifest_paths_are_rejected(self):
        digest = self.new["new.exe"]
        for invalid in ("../escape", "app\\file", "app/COn.txt", "app/word. ", "APP/other.dll"):
            with self.subTest(path=invalid):
                self.new[invalid] = digest
                with self.assertRaisesRegex(upgrade.UpgradeError, "manifest path"):
                    self._activate()
                del self.new[invalid]
        self._check_tree(self.current, self.old_content)
        self.assertFalse(self.previous.exists())

    def test_reparse_point_or_symbolic_link_is_rejected_before_reading(self):
        real_lstat = Path.lstat
        redirected_path = self.staged / "app"
        for mode, flags in ((stat.S_IFDIR, stat.FILE_ATTRIBUTE_REPARSE_POINT), (stat.S_IFLNK, 0)):
            with self.subTest(mode=mode, flags=flags):
                def redirected(path):
                    if path == redirected_path:
                        return SimpleNamespace(st_mode=mode, st_file_attributes=flags)
                    return real_lstat(path)

                with mock.patch.object(Path, "lstat", redirected), self.assertRaisesRegex(
                    upgrade.UpgradeError, "Redirected path",
                ):
                    self._activate()
        self._check_tree(self.current, self.old_content)
        self.assertFalse(self.previous.exists())

    def test_first_rename_failure_preserves_both_input_trees(self):
        with mock.patch.object(Path, "rename", side_effect=PermissionError("locked old file")):
            with self.assertRaisesRegex(upgrade.UpgradeError, "locked old file"):
                self._activate()
        self._check_tree(self.current, self.old_content)
        self._check_tree(self.staged, self.new_content)
        self.assertFalse(self.previous.exists())

    def test_second_rename_failure_restores_previous_and_preserves_stage(self):
        real_rename = Path.rename

        def fail_activation(path, target):
            if path == self.staged:
                raise PermissionError("locked staged file")
            return real_rename(path, target)

        with mock.patch.object(Path, "rename", fail_activation), self.assertRaisesRegex(
            upgrade.UpgradeError, "previous runtime was restored",
        ):
            self._activate()
        self._check_tree(self.current, self.old_content)
        self._check_tree(self.staged, self.new_content)
        self.assertFalse(self.previous.exists())

    def test_interrupted_swap_restores_previous_then_can_be_retried(self):
        self.current.rename(self.previous)
        self.assertIs(self._activate(), upgrade.UpgradeResult.RESTORED_PREVIOUS)
        self._check_tree(self.current, self.old_content)
        self._check_tree(self.staged, self.new_content)
        self.assertFalse(self.previous.exists())
        self.assertIs(self._activate(), upgrade.UpgradeResult.ACTIVATED)

    def test_failed_recovery_rename_preserves_verified_backup_for_retry(self):
        real_rename = Path.rename

        def lock_destination(path, target):
            if target == self.current:
                raise PermissionError("locked destination")
            return real_rename(path, target)

        with mock.patch.object(Path, "rename", lock_destination), self.assertRaisesRegex(
            upgrade.UpgradeError, "recovery required",
        ):
            self._activate()
        self.assertFalse(self.current.exists())
        self._check_tree(self.previous, self.old_content)
        self._check_tree(self.staged, self.new_content)
        self.assertIs(self._activate(), upgrade.UpgradeResult.RESTORED_PREVIOUS)

    def test_ambiguous_three_tree_state_is_preserved(self):
        unknown = {"unknown.exe": b"unknown"}
        self._write(self.previous, unknown)
        with self.assertRaisesRegex(upgrade.UpgradeError, "Unexpected runtime swap state"):
            self._activate()
        self._check_tree(self.current, self.old_content)
        self._check_tree(self.staged, self.new_content)
        self._check_tree(self.previous, unknown)


if __name__ == "__main__":
    unittest.main()
