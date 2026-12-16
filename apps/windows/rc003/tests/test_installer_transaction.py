import copy
import ctypes
import hashlib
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
        candidate = {
            self.installation.executable.name: b"0.8.99",
            "app/runtime.dll": b"runtime",
            "ButtonPointMaintenance.exe": b"maintenance",
            "buttonpoint-candidate.json": b"receipt",
            "buttonpoint-runtime-files.txt": b"inventory",
            "buttonpoint-runtime-sha256.txt": b"digests",
        }
        with zipfile.ZipFile(self.payload, "w") as archive:
            for name, data in candidate.items():
                archive.writestr(name, data)
        self.manifest = {name: hashlib.sha256(data).hexdigest() for name, data in candidate.items()}
        self.original_link = self.installation.links()[0]
        self.original_link.parent.mkdir(parents=True)
        self.original_link.write_bytes(b"legacy shortcut")
        link = mock.patch.object(transaction, "shell_link", side_effect=self._shell_link)
        link.start()
        self.addCleanup(link.stop)

    @staticmethod
    def _shell_link(path, executable, *, create=False):
        if create:
            path.write_bytes(b"versioned shortcut")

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
        self.assertEqual(self.original_link.read_bytes(), b"legacy shortcut")
        self.assertFalse(self.installation.links("0.8.99")[0].exists())

    def test_commit_installs_exact_program_registration_and_versioned_link(self):
        self._prepare()
        self.installation.activate()
        self._native()
        self.installation.finish()
        self.assertEqual(self.installation.executable.read_bytes(), b"0.8.99")
        self.assertEqual(self.registry.read(), self.installation.registration())
        self.assertFalse(self.original_link.exists())
        self.assertEqual(self.installation.links("0.8.99")[0].read_bytes(), b"versioned shortcut")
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
