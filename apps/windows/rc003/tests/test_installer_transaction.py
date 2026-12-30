import copy
import ctypes
import hashlib
import json
import runpy
import struct
import sys
import tempfile
import unittest
import uuid
import zipfile
import zlib
from pathlib import Path
from unittest import mock


INSTALLER = Path(__file__).resolve().parents[1] / "installer"
PREPARE = runpy.run_path(str(INSTALLER.parent / "build/prepare-buttonpoint-install.py"))
with mock.patch.object(sys, "path", [str(INSTALLER), *sys.path]):
    import install_transaction as transaction


class Registration:
    def __init__(self):
        self.values = None
        self.startup_value = None

    def read(self):
        return copy.deepcopy(self.values)

    def write(self, values):
        self.values = copy.deepcopy(values)

    def startup(self):
        return self.startup_value

    def replace_startup(self, expected, target):
        if self.startup_value != expected or expected is None:
            raise ValueError("startup changed")
        self.startup_value = target


@unittest.skipUnless(sys.platform == "win32", "Windows installer transaction")
class InstallerTransactionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        work = Path(temporary.name)
        self.registry = Registration()
        self.installation = transaction.Installation(
            work / "programs/ClickPilot", work / "start/ButtonPoint", work / "desktop", "0.8.99", "ButtonPoint 0.8.99.exe", self.registry,
        )
        self.installation.root.mkdir(parents=True)
        self.old_executable = self.installation.root / "MoteDeck 0.8.97.exe"
        self.old_executable.write_bytes(b"0.8.97")
        self._native(product="ClickPilot")
        self.old = {path.name: transaction.sha256(path) for path in self.installation.root.iterdir()}
        self.catalogue = {"0.8.97": {"files": {self.old_executable.name: self.old[self.old_executable.name]},
                                     "executable": self.old_executable.name,
                                     "uninstaller": self.old["unins000.exe"]}}
        self.old_registration = self.installation.registration() | {
            "DisplayName": ["ClickPilot", 1], "Publisher": ["ClickPilot", 1],
            "DisplayVersion": ["0.8.97", 1], "Inno Setup: App Path": [str(self.installation.root), 1],
            "InstallDate": ["20261215", 1], "DisplayIcon": [str(self.old_executable), 1],
        }
        self.registry.write(self.old_registration)
        self.old_startup = [f'"{self.old_executable}" --background', 1]
        self.registry.startup_value = self.old_startup
        self.payload = work / "program.zip"
        self._payload()
        self.original_link = self.installation.links()[0]
        self.original_link.parent.mkdir(parents=True)
        self._shell_link(self.original_link, self.old_executable, create=True)
        link = mock.patch.object(transaction, "shell_link", side_effect=self._shell_link)
        link.start()
        self.addCleanup(link.stop)

    def _payload(self):
        receipt = {"version": self.installation.version, "source_commit": "a" * 40, "source_tree": "b" * 40}
        candidate = {
            self.installation.executable.name: self.installation.version.encode(),
            "app/runtime.dll": b"runtime",
            "ButtonPointMaintenance.exe": b"maintenance",
            "buttonpoint-candidate.json": json.dumps(receipt).encode(),
            "buttonpoint-runtime-files.txt": b"inventory",
            "buttonpoint-runtime-sha256.txt": b"digests",
        }
        with zipfile.ZipFile(self.payload, "w") as archive:
            for name, data in candidate.items():
                archive.writestr(name, data)
        self.manifest = {name: hashlib.sha256(data).hexdigest() for name, data in candidate.items()}

    @staticmethod
    def _shell_link(path, executable, *, create=False):
        content = f'"{executable}" --settings'.encode()
        if create:
            path.write_bytes(content)
        transaction.require(path.read_bytes() == content, "Unexpected shortcut target")

    def _native(self, *, product="ButtonPoint"):
        root = self.installation.root
        (root / "unins000.exe").write_bytes(b"Inno uninstaller fixture")
        records = b"synthetic frame"
        framed = struct.pack("<3I", len(records), len(records) ^ 0xFFFFFFFF, zlib.crc32(records)) + records
        header = bytearray(448)
        identifier = b"Inno Setup Uninstall Log (b) 64-bit"
        header[:len(identifier)] = identifier
        header[64:64 + len(transaction.APP_ID)] = transaction.APP_ID.encode()
        product_bytes = product.encode("ascii")
        header[192:192 + len(product_bytes)] = product_bytes
        struct.pack_into("<4I", header, 320, 1054, 3, len(header) + len(framed), 0)
        struct.pack_into("<I", header, 444, zlib.crc32(header[:444]))
        (root / "unins000.dat").write_bytes(header + framed)

    def _prepare(self):
        self.installation.prepare(self.payload, self.manifest, self.catalogue, False)

    def _assert_old(self):
        root = self.installation.root
        self.assertEqual(self.old_executable.read_bytes(), b"0.8.97")
        self.assertEqual({path.name: transaction.sha256(path) for path in root.iterdir()}, self.old)
        self.assertEqual(self.registry.read(), self.old_registration)
        self.assertEqual(self.registry.startup(), self.old_startup)
        self._shell_link(self.original_link, self.old_executable)
        self.assertFalse(self.installation.links("0.8.99")[0].exists())

    def test_commit_installs_exact_program_registration_and_versioned_link(self):
        self._prepare()
        self.installation.activate()
        self._native()
        self.installation.finish()
        self.assertEqual(self.installation.executable.read_bytes(), b"0.8.99")
        self.assertEqual(self.registry.read(), self.installation.registration())
        self.assertFalse(self.original_link.exists())
        self._shell_link(self.installation.links("0.8.99")[0], self.installation.executable)
        self.assertEqual(self.installation.check_uninstall()[1], [f'"{self.installation.executable}" --background', 1])

    def test_uninstall_preserves_unowned_files_and_allows_missing_runtime_file(self):
        self._prepare()
        self.installation.activate()
        self._native()
        self.installation.finish()
        runtime = self.installation.root / "app/runtime.dll"
        unowned = runtime.with_name("unowned.txt")
        unowned.write_bytes(b"keep")
        runtime.write_bytes(b"replacement")
        with self.assertRaisesRegex(transaction.UpgradeError, "digest mismatch"):
            self.installation.check_uninstall()
        runtime.unlink()
        self.installation.check_uninstall()
        receipt = self.installation.root / "buttonpoint-candidate.json"
        receipt.unlink()
        with self.assertRaisesRegex(transaction.UpgradeError, "buttonpoint-candidate.json"):
            self.installation.check_uninstall()
        self.assertEqual(unowned.read_bytes(), b"keep")

    def test_first_record_write_failure_leaves_the_original_install_retryable(self):
        with mock.patch.object(transaction, "save", side_effect=OSError("first record write failed")):
            with self.assertRaisesRegex(OSError, "first record write failed"):
                self._prepare()
        self._assert_old()
        self.assertFalse(self.installation.work.exists())

        self._prepare()
        self.installation.activate()
        self._native()
        self.installation.finish()
        self.assertEqual(self.registry.read(), self.installation.registration())
        self.assertTrue(self.installation.executable.is_file())

    def test_bad_stage_digest_recovers_the_untouched_legacy_install(self):
        self.manifest[self.installation.executable.name] = "0" * 64
        with self.assertRaisesRegex(transaction.UpgradeError, "digest mismatch"):
            self._prepare()
        self.installation.recover()
        self._assert_old()

    def test_helper_keeps_the_setup_barrier_alive_after_parent_exit(self):
        name = rf"Local\ButtonPointFixture_{uuid.uuid4().hex}"
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.OpenMutexW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        with mock.patch.object(transaction, "MAINTENANCE", name):
            with self.assertRaisesRegex(transaction.UpgradeError, "has not acquired"):
                with transaction.maintenance_handles():
                    self.fail("a helper entered without Setup's maintenance lock")
            parent = kernel.CreateMutexW(None, False, name)
            self.assertIsNotNone(parent)
            with transaction.maintenance_handles():
                kernel.CloseHandle(parent)
                live = kernel.OpenMutexW(0x00100000, False, name)
                self.assertIsNotNone(live)
                kernel.CloseHandle(live)
                with self.assertRaisesRegex(transaction.UpgradeError, "Another ButtonPoint maintenance action"):
                    with transaction.maintenance_handles():
                        self.fail("a second helper entered an active transaction")
            self.assertIsNone(kernel.OpenMutexW(0x00100000, False, name))

    def test_running_or_occupied_file_stops_before_first_rename(self):
        self._prepare()
        with self.old_executable.open("rb"):
            with self.assertRaisesRegex(transaction.UpgradeError, "occupied"):
                self.installation.activate()
        self.installation.recover()
        self._assert_old()

    def test_unknown_program_file_is_preserved_and_blocks_upgrade(self):
        unknown = self.installation.root / "unknown.txt"
        unknown.write_bytes(b"belongs to someone else")
        with self.assertRaisesRegex(transaction.UpgradeError, "Unexpected runtime entry"):
            self._prepare()
        self.assertEqual(unknown.read_bytes(), b"belongs to someone else")
        self.assertFalse(self.installation.work.exists())

    def test_reparse_file_is_preserved_and_blocks_upgrade(self):
        target = self.installation.root.parent / "unrelated"
        target.mkdir()
        redirect = self.installation.root / "redirect"
        import subprocess

        result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(redirect), str(target)],
                                capture_output=True, check=False)
        if result.returncode != 0:
            self.skipTest("Windows junction creation unavailable")
        self.addCleanup(redirect.rmdir)
        with self.assertRaisesRegex(transaction.UpgradeError, "Redirected path"):
            self._prepare()
        self.assertTrue(redirect.is_junction())
        self.assertTrue(target.exists())

    def test_damaged_backup_refuses_recovery_and_preserves_new_program(self):
        self._prepare()
        self.installation.activate()
        old_binary = self.installation.previous / self.old_executable.name
        old_binary.write_bytes(b"damaged")
        with self.assertRaisesRegex(transaction.UpgradeError, "digest mismatch"):
            self.installation.recover()
        self.assertEqual(self.installation.executable.read_bytes(), b"0.8.99")
        self.assertEqual(old_binary.read_bytes(), b"damaged")
        old_binary.write_bytes(b"0.8.97")
        self.installation.recover()
        self._assert_old()

    def test_interruption_between_renames_restores_old_uninstaller_and_links(self):
        self._prepare()
        transaction.move(self.installation.root, self.installation.previous)
        self.assertFalse(self.installation.executable.exists())
        self.installation.recover()
        self._assert_old()

    def test_interrupted_native_uninstaller_copy_is_quarantined(self):
        self._prepare()
        self.installation.activate()
        (self.installation.root / "unins000.dat").touch()
        (self.installation.root / "is-0A14F8248B.tmp").write_bytes(b"incomplete native output")
        self.installation.recover()
        self._assert_old()
        retained = list(self.installation.root.parent.glob("ButtonPoint.install-*/failed/is-*.tmp"))
        self.assertEqual([item.read_bytes() for item in retained], [b"incomplete native output"])

    def test_mid_registration_failure_restores_the_snapshot(self):
        self._prepare()
        self.installation.activate()
        self._native()
        partial = self.old_registration | {"DisplayVersion": ["0.8.99", 1]}
        with mock.patch.object(self.registry, "write", side_effect=OSError("registration failed")):
            with self.assertRaisesRegex(OSError, "registration failed"):
                self.installation.finish()
        self.registry.values = partial
        self.installation.recover()
        self._assert_old()

    def test_shortcut_failure_restores_previous_registration_and_link(self):
        self._prepare()
        self.installation.activate()
        self._native()
        move = transaction.move

        def refused(source, target, **kwargs):
            if target == self.installation.links("0.8.99")[0]:
                raise OSError("shortcut failed")
            return move(source, target, **kwargs)

        with mock.patch.object(transaction, "move", side_effect=refused):
            with self.assertRaisesRegex(OSError, "shortcut failed"):
                self.installation.finish()
        self.installation.recover()
        self._assert_old()

    def test_interruption_before_commit_restores_before_any_retry(self):
        self._prepare()
        self.installation.activate()
        self._native()
        save = transaction.save

        def interrupted(path, value):
            if value.get("phase") == "committed":
                raise OSError("terminated before commit")
            return save(path, value)

        with mock.patch.object(transaction, "save", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "terminated before commit"):
                self.installation.finish()
        self.assertEqual(self.installation.executable.read_bytes(), b"0.8.99")
        self.installation.recover()
        self._assert_old()

    def _install_buttonpoint_predecessor(self):
        # Run the real install/finish path in a temporary tree, then open the
        # resulting versioned installation with a different candidate.
        first = self.installation
        first.version = "0.8.105"
        first.executable = first.root / "ButtonPoint 0.8.105.exe"
        self._payload()
        first.prepare(self.payload, self.manifest, self.catalogue, True)
        first.activate()
        self._native()
        first.finish()
        self.prior = first
        catalogue = first.root.parent / "predecessors.json"
        catalogue.write_text(json.dumps([{
            "product": "ButtonPoint", "version": first.version,
            "source_commit": "a" * 40, "source_tree": "b" * 40, "installer_sha256": "c" * 64,
            "manifest_sha256": hashlib.sha256(json.dumps(self.manifest, sort_keys=True).encode()).hexdigest(),
            "uninstaller_sha256": transaction.sha256(first.root / "unins000.exe"),
        }]), encoding="utf-8")
        self.old_registration = self.registry.read()
        self.old_startup = self.registry.startup()
        self.installation = transaction.Installation(
            first.root, first.start, first.desktop, "0.8.107", "ButtonPoint 0.8.107.exe", self.registry)
        self.payload = first.root.parent / "update.zip"
        self._payload()
        self.catalogue = PREPARE["previous_installations"](catalogue, self.installation.version)
        self.installation.inputs = {"manifest": self.manifest, "previous": self.catalogue}

    def test_same_product_upgrade_replaces_only_owned_versioned_links_and_retains_startup(self):
        self._install_buttonpoint_predecessor()
        config = self.installation.root.parent / "settings.json"
        config.write_bytes(b"retained")
        self._prepare()
        self.installation.activate()
        self._native()
        self.installation.finish()
        self.installation.check_uninstall()
        self.assertEqual(config.read_bytes(), b"retained")
        self.assertEqual(self.registry.read(), self.installation.registration())
        self.assertIn(self.installation.executable.name, self.registry.startup()[0])
        for path in self.prior.links(self.prior.version):
            self.assertFalse(path.exists())
        for path in self.installation.links(self.installation.version):
            self._shell_link(path, self.installation.executable)

    def test_same_product_interruption_recovers_registration_and_links_with_fresh_helper(self):
        self._install_buttonpoint_predecessor()
        new = self.installation
        self._prepare()
        new.activate()
        self._native()
        original = transaction.save

        def interrupt(path, state):
            if path == new.installed_log:
                raise OSError("interrupted after replacing links")
            return original(path, state)

        with mock.patch.object(transaction, "save", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "interrupted"):
                new.finish()
        retry = transaction.Installation(new.root, new.start, new.desktop, new.version, new.executable.name, self.registry)
        retry.inputs = copy.deepcopy(new.inputs)
        retry.recover()
        self.prior.check_uninstall()
        self.assertEqual(self.registry.read(), self.old_registration)
        self.assertEqual(self.registry.startup(), self.old_startup)
        self.assertTrue(all(p.exists() for p in self.prior.links(self.prior.version)))
        self.assertFalse(any(p.exists() for p in new.links(new.version)))

    def test_same_product_upgrade_rejects_unadmitted_downgrade_and_changed_receipts(self):
        self._install_buttonpoint_predecessor()
        new = self.installation
        with self.assertRaises(transaction.UpgradeError):
            new.prepare(self.payload, self.manifest, {}, False)
        for version in ("0.8.105", "0.8.104"):
            with mock.patch.object(new, "version", version), self.assertRaises(transaction.UpgradeError):
                self._prepare()
        for name in ("Publisher", "InstallLocation", "UninstallString"):
            self.registry.values[name] = ["unexpected", 1]
            with self.assertRaises(transaction.UpgradeError):
                self._prepare()
            self.registry.write(self.old_registration)
        changed = self.prior.executable
        changed.write_bytes(b"unexpected")
        record = transaction.load(self.prior.installed_log)
        record["files"][changed.name] = transaction.sha256(changed)
        transaction.save(self.prior.installed_log, record)
        with self.assertRaises(transaction.UpgradeError):
            self._prepare()
        self.assertFalse(new.work.exists())
        self.assertEqual(self.registry.read(), self.old_registration)
        self.assertEqual(changed.read_bytes(), b"unexpected")

    def test_same_product_rejects_untrusted_source_uninstaller_and_replaced_link(self):
        self._install_buttonpoint_predecessor()
        for key in ("source_commit", "source_tree", "uninstaller", "manifest_sha256"):
            with self.subTest(key=key), mock.patch.dict(self.catalogue[self.prior.version], {key: "0" * 64}):
                with self.assertRaises(transaction.UpgradeError):
                    self._prepare()
        link = self.prior.links(self.prior.version)[0]
        link.write_bytes(b"other program")
        with self.assertRaisesRegex(transaction.UpgradeError, "shortcut"):
            self._prepare()
        self.assertEqual(link.read_bytes(), b"other program")
        self.assertFalse(self.installation.work.exists())

    def test_same_product_recovery_requires_original_admission_and_can_retry(self):
        self._install_buttonpoint_predecessor()
        self._prepare()
        new = self.installation
        transaction.move(new.root, new.previous)
        with mock.patch.dict(new.inputs, {"previous": {}}), self.assertRaises(transaction.UpgradeError):
            new.recover()
        self.assertTrue(new.previous.is_dir())
        new.recover()
        self.prior.check_uninstall()
        self._prepare()
        new.activate()
        self._native()
        new.finish()
        self.assertEqual(new.executable.read_bytes(), b"0.8.107")

    def test_recovery_refuses_unowned_startup_or_link_before_moving_either_tree(self):
        self._install_buttonpoint_predecessor()
        new = self.installation
        self._prepare()
        new.activate()
        self._native()
        state = new.read_state()
        state["phase"] = "registering"
        new.reconcile_links(state, rollback=False)
        new.reconcile_startup(state, rollback=False)
        for key, replacement in (("previous_startup", ["wrong-target", 1]),
                                 ("previous_links", ["cmVwbGFjZWQ=", None]),
                                 ("new_links", [None, None])):
            transaction.save(new.record, state | {key: replacement})
            with self.subTest(key=key), self.assertRaises(transaction.UpgradeError):
                new.recover()
            self.assertTrue(new.executable.exists())
            self.assertTrue(new.previous.is_dir())
            self.assertEqual(self.registry.startup(), state["new_startup"])
        transaction.save(new.record, state)
        new.recover()
        self.prior.check_uninstall()

    def test_activation_rechecks_shortcuts_before_moving_either_program_tree(self):
        self._install_buttonpoint_predecessor()
        self._prepare()
        new = self.installation
        old = self.prior.links(self.prior.version)[0]
        saved = old.read_bytes()
        target = new.links(new.version)[0]
        for path in (old, target, target.with_name(target.name + ".buttonpoint-writing")):
            with self.subTest(path=path.name):
                path.write_bytes(b"foreign")
                with self.assertRaises(transaction.UpgradeError):
                    new.activate()
                self.assertEqual(path.read_bytes(), b"foreign")
                self.assertTrue(self.prior.executable.exists())
                self.assertFalse(new.previous.exists())
                self.assertTrue(new.stage.exists())
                if path == old:
                    path.write_bytes(saved)
                else:
                    path.unlink()

    def test_recovery_after_empty_or_partial_shortcut_write(self):
        self._install_buttonpoint_predecessor()
        new = self.installation
        original_open = Path.open
        for partial in (False, True):
            with self.subTest(partial=partial):
                self._prepare()
                new.activate()
                self._native()

                def interrupt(path, mode="r", *args, **kwargs):
                    stream = original_open(path, mode, *args, **kwargs)
                    if mode == "xb" and path.name.endswith(".buttonpoint-writing"):
                        with stream:
                            if partial:
                                stream.write(b"partial")
                        raise InterruptedError("shortcut write interrupted")
                    return stream

                with mock.patch.object(Path, "open", interrupt), self.assertRaises(InterruptedError):
                    new.finish()
                new.recover()
                self.prior.check_uninstall()
                self.assertEqual(self.registry.startup(), self.old_startup)
                self.assertFalse(new.links(new.version)[0].exists())

    def test_recovery_preflights_real_links_partial_files_and_registration_before_rollback(self):
        self._install_buttonpoint_predecessor()
        new = self.installation
        self._prepare()
        new.activate()
        self._native()
        with mock.patch.object(new, "reconcile_startup", wraps=new.reconcile_startup) as startup:
            original = transaction.save

            def interrupt(path, state):
                if path == new.installed_log:
                    raise OSError("interrupted")
                return original(path, state)

            with mock.patch.object(transaction, "save", side_effect=interrupt), self.assertRaises(OSError):
                new.finish()
            startup.assert_called_once()

        def refuse_unchanged():
            before = self.registry.read()
            with self.assertRaises(transaction.UpgradeError):
                new.recover()
            self.assertTrue(new.executable.exists())
            self.assertTrue(new.previous.is_dir())
            self.assertEqual(self.registry.read(), before)
            self.assertEqual(self.registry.startup(), new.read_state()["new_startup"])

        link = new.links(new.version)[1]
        contents = link.read_bytes()
        link.write_bytes(b"other shortcut")
        refuse_unchanged()
        self.assertEqual(link.read_bytes(), b"other shortcut")
        link.write_bytes(contents)
        partial = link.with_name(link.name + ".buttonpoint-writing")
        partial.write_bytes(b"other partial")
        refuse_unchanged()
        self.assertEqual(partial.read_bytes(), b"other partial")
        partial.unlink()
        self.registry.values["Other"] = ["external", 1]
        refuse_unchanged()
        del self.registry.values["Other"]
        new.recover()
        self.prior.check_uninstall()

    def test_preparing_journal_cannot_claim_a_new_shortcut(self):
        self._install_buttonpoint_predecessor()
        new = self.installation
        with mock.patch.object(transaction, "extract", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            self._prepare()
        state = new.read_state()
        link = new.links(new.version)[0]
        link.write_bytes(b"external")
        state["new_links"][0] = transaction.link_contents(link)
        transaction.save(new.record, state)
        with self.assertRaises(transaction.UpgradeError):
            new.recover()
        self.assertEqual(link.read_bytes(), b"external")
        self.assertTrue(self.prior.executable.exists())

    def test_reviewed_catalogue_refuses_duplicates_bad_evidence_or_non_upgrade(self):
        self._install_buttonpoint_predecessor()
        path = self.prior.root.parent / "predecessors.json"
        row, = json.loads(path.read_bytes())
        for entries in ([row, row], [row | {"manifest_sha256": "broken"}],
                        [row | {"version": "0.8.107"}], [row | {"version": "0.9.0"}]):
            path.write_text(json.dumps(entries), encoding="utf-8")
            with self.assertRaises(ValueError):
                PREPARE["previous_installations"](path, self.installation.version)

    def test_signed_inventory_requires_exact_verified_digest_and_name(self):
        choose = PREPARE["runtime_executable"]
        receipt = {"version": "0.8.107", "main_exe_sha256": "a" * 64}
        name = "ButtonPoint 0.8.107.exe"
        self.assertEqual(choose({name: "b" * 64}, receipt, "B" * 64), name)
        for files in ({name: "c" * 64}, {"Renamed 0.8.107.exe": "b" * 64}):
            with self.assertRaises(ValueError):
                choose(files, receipt, "b" * 64)
