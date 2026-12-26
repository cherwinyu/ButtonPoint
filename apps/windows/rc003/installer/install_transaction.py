"""Per-user Windows Setup transaction. Inno holds the application barriers.

The only mutable locations are the fixed program root, a sibling transaction
directory, this AppId's HKCU key, verified ButtonPoint shell links, and the
existing startup value if it names the verified old ButtonPoint executable.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import hashlib
import json
import os
import re
import stat
import struct
import subprocess
import sys
import tempfile
import uuid
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from runtime_upgrade import UpgradeError, _existing_directory, _manifest, _plain_mode, _verify_tree


APP_ID = "{01A26418-849E-71D0-A513-432B20153177}"
REGISTRATION = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "MoteDeckMouseControlPrivate"
NATIVE_FILES = ("unins000.exe", "unins000.dat", "unins000.msg")
MAINTENANCE = r"Global\MoteDeckMouseControlPrivate_InstallerMaintenance"
LEGACY_VALUES = {
    "Inno Setup: Setup Version", "Inno Setup: App Path", "Inno Setup: Icon Group",
    "Inno Setup: User", "Inno Setup: Selected Tasks", "Inno Setup: Deselected Tasks",
    "Inno Setup: Language", "Inno Setup: Setup Type", "Inno Setup: Selected Components",
    "Inno Setup: Deselected Components", "Inno Setup: No Icons",
    "DisplayName", "DisplayVersion", "InstallLocation", "UninstallString", "QuietUninstallString",
    "DisplayIcon", "Publisher", "NoModify", "NoRepair", "EstimatedSize", "InstallDate",
    "MajorVersion", "MinorVersion", "VersionMajor", "VersionMinor",
}


def require(condition, message):
    if not condition:
        raise UpgradeError(message)


@contextmanager
def maintenance_handles():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.restype = ctypes.c_void_p
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    # Keep Setup's barrier alive if its process is killed while the helper is
    # changing files. A second installer must wait until the helper exits.
    barrier = kernel.OpenMutexW(0x00100000, False, MAINTENANCE)
    require(barrier is not None, "ButtonPoint Setup has not acquired its maintenance lock")
    action = None
    try:
        ctypes.set_last_error(0)
        action = kernel.CreateMutexW(None, False, MAINTENANCE + "_Action")
        require(action is not None and ctypes.get_last_error() != 183, "Another ButtonPoint maintenance action is active")
        yield
    finally:
        if action is not None:
            kernel.CloseHandle(action)
        kernel.CloseHandle(barrier)


def sha256(path):
    mode = _plain_mode(path)
    require(mode is not None and stat.S_ISREG(mode), f"Expected a plain file: {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def same_path(left, right):
    return os.path.normcase(str(left).rstrip("\\")) == os.path.normcase(str(right).rstrip("\\"))


def direct_directory(path, *, missing=False):
    for directory in (*reversed(path.parents), path):
        require(_existing_directory(directory) or missing, f"Missing directory: {directory}")


def move(source, target, *, replace=False):
    direct_directory(source.parent)
    direct_directory(target.parent)
    require(_plain_mode(source) is not None, f"Missing move source: {source}")
    require(_plain_mode(target) is None or replace, f"Occupied move destination: {target}")
    flags = 8 | int(replace)  # MOVEFILE_WRITE_THROUGH | MOVEFILE_REPLACE_EXISTING
    if not ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW(str(source), str(target), flags):
        raise ctypes.WinError(ctypes.get_last_error())


def save(path, value):
    temporary = path.with_name(path.name + ".writing")
    with temporary.open("xb") as stream:
        stream.write(json.dumps(value, sort_keys=True).encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    move(temporary, path, replace=True)


def load(path):
    direct_directory(path.parent)
    require(_plain_mode(path) is not None and path.is_file(), f"Missing transaction record: {path}")
    return json.loads(path.read_bytes())


def extract(payload, stage, files):
    manifest = _manifest(files)
    stage.mkdir()
    with zipfile.ZipFile(payload) as archive:
        require(sorted(archive.namelist()) == sorted(files), "Candidate archive inventory differs")
        for name in files:
            destination = stage / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as source, destination.open("xb") as output:
                while data := source.read(1024 * 1024):
                    output.write(data)
                output.flush()
                os.fsync(output.fileno())
    _verify_tree(stage, manifest)


def verify_available(root, files):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    invalid = ctypes.c_void_p(-1).value
    for name in files:
        path = root / name
        handle = open_file(str(path), 0x80000000, 0, None, 3, 0x00200000, None)
        require(handle != invalid, f"ButtonPoint file is occupied or inaccessible: {path}")
        kernel.CloseHandle(handle)


def check_uninstall_log(path, product="ButtonPoint"):
    def read_crc_block(stream, size, checksum):
        block = stream.read(size)
        require(len(block) == size and zlib.crc32(block) == checksum, f"Invalid native uninstall log block: {path}")

    # Inno Setup 6.7's 64-bit header and CRC-framed undo data. Reject Inno's
    # debug bypass and incomplete writes before accepting a legacy backup.
    with path.open("rb") as stream:
        header = stream.read(448)
        require(len(header) == 448 and header[:64].rstrip(b"\0") == b"Inno Setup Uninstall Log (b) 64-bit"
                and header[64:192].rstrip(b"\0") == APP_ID.encode()
                and header[192:320].rstrip(b"\0") == product.encode("ascii")
                and struct.unpack_from("<I", header, 444)[0] == zlib.crc32(header[:444]),
                f"Unverified native uninstall log header: {path}")
        version, records, end, flags = struct.unpack_from("<4I", header, 320)
        require(1 <= version <= 1054 and records >= 3 and end == path.stat().st_size and not flags & 2,
                f"Unsupported or incomplete native uninstall log: {path}")
        while stream.tell() < end:
            frame = stream.read(12)
            require(len(frame) == 12, f"Incomplete native uninstall log frame: {path}")
            size, inverse, checksum = struct.unpack("<3I", frame)
            require(0 < size <= 4096 and size ^ inverse == 0xFFFFFFFF and stream.tell() + size <= end,
                    f"Invalid native uninstall log frame: {path}")
            read_crc_block(stream, size, checksum)


class WindowsRegistration:
    def __init__(self):
        import winreg

        self.reg = winreg

    def read(self):
        reg = self.reg
        try:
            key = reg.OpenKey(reg.HKEY_CURRENT_USER, REGISTRATION)
        except FileNotFoundError:
            return None
        with key:
            subkeys, count, _ = reg.QueryInfoKey(key)
            require(not subkeys, "Unexpected child in ButtonPoint's registration")
            values = {}
            for index in range(count):
                name, value, kind = reg.EnumValue(key, index)
                require(kind in {reg.REG_SZ, reg.REG_DWORD}, f"Unexpected registration value type: {name}")
                values[name] = [value, kind]
            return values

    def write(self, values):
        reg = self.reg
        current = self.read()
        if values is None:
            if current is not None:
                reg.DeleteKey(reg.HKEY_CURRENT_USER, REGISTRATION)
            return
        with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, REGISTRATION, 0, reg.KEY_WRITE) as key:
            for name in (current or {}).keys() - values.keys():
                reg.DeleteValue(key, name)
            for name, (value, kind) in values.items():
                reg.SetValueEx(key, name, 0, kind, value)
            reg.FlushKey(key)

    def startup(self):
        reg = self.reg
        try:
            with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY) as key:
                value, kind = reg.QueryValueEx(key, RUN_VALUE)
                return [value, kind]
        except FileNotFoundError:
            return None

    def replace_startup(self, expected, target):
        require(expected is not None and self.startup() == expected, "ButtonPoint's startup command changed")
        reg = self.reg
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE) as key:
            if target is None:
                reg.DeleteValue(key, RUN_VALUE)
            else:
                reg.SetValueEx(key, RUN_VALUE, 0, reg.REG_SZ, target[0])
            reg.FlushKey(key)


def shell_link(path, executable, *, create=False):
    # Keep paths as environment values, separate from the constant script.
    script = """
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($env:buttonpoint_LINK_PATH)
if ($env:buttonpoint_LINK_CREATE -eq 'yes') {
    $link.TargetPath = $env:buttonpoint_LINK_TARGET
    $link.Arguments = '--settings'
    $link.WorkingDirectory = Split-Path -LiteralPath $env:buttonpoint_LINK_TARGET
    $link.Save()
}
if ($link.TargetPath -ine $env:buttonpoint_LINK_TARGET -or $link.Arguments -cne '--settings') { exit 31 }
"""
    environment = os.environ | {
        "buttonpoint_LINK_PATH": str(path), "buttonpoint_LINK_TARGET": str(executable),
        "buttonpoint_LINK_CREATE": "yes" if create else "no",
    }
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand",
         base64.b64encode(script.encode("utf-16-le")).decode("ascii")],
        env=environment, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, check=False,
    )
    require(result.returncode == 0, f"Could not verify or create ButtonPoint shortcut ({result.returncode}): {path}")


def link_contents(path):
    direct_directory(path.parent, missing=True)
    if _plain_mode(path) is None:
        return None
    require(path.is_file(), f"Expected a ButtonPoint shortcut file: {path}")
    return base64.b64encode(path.read_bytes()).decode("ascii")


class Installation:
    def __init__(self, root, start, desktop, version, executable, registry=None):
        self.root = root
        self.start = start
        self.desktop = desktop
        self.version = version
        self.executable = root / executable
        self.registry = registry if registry is not None else WindowsRegistration()
        self.work = root.with_name("ButtonPoint.installing")
        self.stage = self.work / "staged"
        self.previous = self.work / "previous"
        self.failed = self.work / "failed"
        self.record = self.work / "transaction.json"
        self.installed_log = self.root / "buttonpoint-install.json"
        self.inputs = None

    def links(self, version=""):
        if version:
            name = f"ButtonPoint {version}.lnk"
            return self.start / name, self.desktop / name
        return (self.start.with_name("ClickPilot") / "ClickPilot.lnk",
                self.desktop / "ClickPilot.lnk")

    @staticmethod
    def validate_startup(value, executable):
        if value is not None:
            command, kind = value
            expected = subprocess.list2cmdline([str(executable), "--background"])
            quoted = f'"{executable}" --background'
            require(kind == 1 and command in {expected, quoted}, "Ambiguous ButtonPoint startup command")
        return value

    def owned_startup(self, executable):
        return self.validate_startup(self.registry.startup(), executable)

    def registration(self, version=None):
        executable = self.executable if version is None else self.root / f"ButtonPoint {version}.exe"
        uninstaller = self.root / NATIVE_FILES[0]
        values = {
            "DisplayName": "ButtonPoint", "DisplayVersion": version or self.version, "Publisher": "ButtonPoint",
            "InstallLocation": str(self.root) + "\\", "DisplayIcon": str(executable),
            "UninstallString": f'"{uninstaller}"', "QuietUninstallString": f'"{uninstaller}" /SILENT',
        }
        return {name: [value, 1] for name, value in values.items()} | {"NoModify": [1, 4], "NoRepair": [1, 4]}

    def previous_links(self, registration):
        if registration and registration.get("DisplayName") == ["ButtonPoint", 1]:
            version = registration["DisplayVersion"][0]
            require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
                    and registration == self.registration(version), "Unexpected previous ButtonPoint registration")
            return self.links(version)
        return self.links()

    def verify_predecessor(self, source, registration, files, root):
        # The installer supplies the reviewed manifest digest. The installed
        # receipt alone cannot authorize a new version or altered payload.
        version, kind = registration["DisplayVersion"]
        require(kind == 1 and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
                and tuple(map(int, version.split("."))) < tuple(map(int, self.version.split(".")))
                and registration == self.registration(version), "Not an approved older ButtonPoint registration")
        manifest = {name: sha for name, sha in files.items()
                    if name not in NATIVE_FILES and name != self.installed_log.name}
        expected = f"ButtonPoint {version}.exe"
        require(source["executable"] == expected and expected in manifest
                and self.installed_log.name in files and NATIVE_FILES[1] in files
                and files.get(NATIVE_FILES[0]) == source["uninstaller"]
                and hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest() == source["manifest_sha256"],
                "The previous ButtonPoint installation differs from the approved build")
        receipt_path = root / "buttonpoint-candidate.json"
        receipt = load(receipt_path)
        require(sha256(receipt_path) == manifest.get(receipt_path.name) and receipt["version"] == version
                and receipt["source_commit"] == source["source_commit"] and receipt["source_tree"] == source["source_tree"],
                "Unapproved ButtonPoint source revision")

    def previous_installation(self, catalogue, registration):
        version = registration.get("DisplayVersion", [None])[0]
        old = catalogue.get(version)
        require(old is not None, f"Unsupported installed ButtonPoint version: {version}; retained at {self.root}")
        if old.get("product") == "ButtonPoint":
            record = load(self.installed_log)
            files = record["files"]
            require(record["version"] == version and self.installed_log.name not in files,
                    "Invalid previous ButtonPoint receipt")
            files = files | {self.installed_log.name: sha256(self.installed_log)}
            self.verify_predecessor(old, registration, files, self.root)
            require(self.native_files(self.root) == {name: files[name] for name in NATIVE_FILES if name in files},
                    "The previous native uninstaller files changed")
            _verify_tree(self.root, _manifest(files))
            return files, self.root / old["executable"], record["links"]
        require(set(registration) <= LEGACY_VALUES, "Unknown values in legacy ButtonPoint registration")
        expected = {
            "DisplayName": "ClickPilot", "Publisher": "ClickPilot", "Inno Setup: App Path": str(self.root),
            "InstallLocation": str(self.root), "UninstallString": f'"{self.root / NATIVE_FILES[0]}"',
            "QuietUninstallString": f'"{self.root / NATIVE_FILES[0]}" /SILENT',
        }
        old_executable = self.root / old["executable"]
        require(old["executable"] in old["files"], "Legacy executable was not in its program inventory")
        expected["DisplayIcon"] = str(old_executable)
        for name, value in expected.items():
            actual, kind = registration.get(name, [None, None])
            require(kind == 1 and same_path(actual, value), f"Unverified legacy ButtonPoint registration: {name}")
        files = old["files"] | self.native_files(self.root, product="ClickPilot")
        require(files[NATIVE_FILES[0]] == old["uninstaller"], "Unverified legacy ButtonPoint uninstaller executable")
        _verify_tree(self.root, _manifest(files))
        return files, old_executable, None

    @staticmethod
    def native_files(root, *, product="ButtonPoint"):
        direct_directory(root)
        files = {name: sha256(root / name) for name in NATIVE_FILES if _plain_mode(root / name) is not None}
        require(all(name in files for name in NATIVE_FILES[:2]), "Missing native uninstaller or uninstall log")
        check_uninstall_log(root / NATIVE_FILES[1], product)
        return files

    def prepare(self, payload, manifest, catalogue, desktop):
        direct_directory(self.root.parent, missing=True)
        self.root.parent.mkdir(parents=True, exist_ok=True)
        if _existing_directory(self.work):
            self.recover()
            raise UpgradeError("Recovered the previous installation. Run Setup again to install.")
        registration = self.registry.read()
        present = _existing_directory(self.root)
        require(present == (registration is not None), f"Installation directory and AppId disagree: {self.root}")
        old_files, old_executable, recorded_links = (
            self.previous_installation(catalogue, registration) if present else (None, self.executable, None)
        )
        startup = self.owned_startup(old_executable)
        require(present or startup is None, "Existing ButtonPoint startup command without an installed product")
        old_paths = self.previous_links(registration)
        previous_links = [link_contents(path) for path in old_paths]
        if registration and registration.get("DisplayName") == ["ButtonPoint", 1]:
            require(isinstance(recorded_links, list) and len(recorded_links) == 2
                    and all(found is None or found == recorded for found, recorded in zip(previous_links, recorded_links)),
                    "An installed ButtonPoint shortcut has been replaced")
        for path, contents in zip(old_paths, previous_links):
            if contents is not None:
                require(present, f"Unregistered ButtonPoint shortcut: {path}")
                shell_link(path, old_executable)
        for path in self.links(self.version):
            require(link_contents(path) is None, f"Occupied versioned ButtonPoint shortcut: {path}")
        state = {
            "format": 1, "root": str(self.root), "version": self.version, "phase": "preparing",
            "previous_files": old_files, "previous_registration": registration, "previous_startup": startup,
            "new_startup": [subprocess.list2cmdline([str(self.executable), "--background"]), 1] if startup else None,
            "previous_links": previous_links, "new_links": [None, None], "manifest": manifest,
            "desktop": desktop or previous_links[1] is not None,
        }
        # Publish the work directory only after its recovery record is durable.
        with tempfile.TemporaryDirectory(prefix="ButtonPoint.begin-", dir=self.root.parent) as directory:
            initial = Path(directory)
            save(initial / self.record.name, state)
            move(initial, self.work)
        extract(payload, self.stage, manifest)
        for index in range(1 + state["desktop"]):
            path = self.work / f"new-{index}.lnk"
            shell_link(path, self.executable, create=True)
            state["new_links"][index] = link_contents(path)
        state["phase"] = "ready"
        save(self.record, state)

    def read_state(self):
        state = load(self.record)
        require(state["format"] == 1 and state["root"] == str(self.root) and state["version"] == self.version,
                f"A different ButtonPoint installer is required for recovery at {self.work}")
        require(state["phase"] in {"preparing", "ready", "registering", "committed"}, "Unknown ButtonPoint transaction phase")
        if self.inputs is not None:
            require(state["manifest"] == self.inputs["manifest"], "Recovery requires the exact ButtonPoint candidate")
            require(len(state["new_links"]) == len(state["previous_links"]) == 2, "Incomplete shortcut record")
            self.validate_startup(state["new_startup"], self.executable)
            require((state["previous_startup"] is None) == (state["new_startup"] is None),
                    "Inconsistent startup ownership")
            registration = state["previous_registration"]
            files = state["previous_files"]
            if registration is not None:
                source = self.inputs["previous"].get(registration.get("DisplayVersion", [None])[0])
                require(source is not None and files is not None, "Missing approved previous installation")
                self.validate_startup(state["previous_startup"], self.root / source["executable"])
                if source.get("product") == "ButtonPoint":
                    old_root = self.previous if _existing_directory(self.previous) else self.root
                    self.verify_predecessor(source, registration, files, old_root)
                    log_path = old_root / self.installed_log.name
                    prior = load(log_path)
                    require(sha256(log_path) == files[self.installed_log.name]
                            and prior["version"] == registration["DisplayVersion"][0]
                            and prior["files"] == {n: h for n, h in files.items() if n != self.installed_log.name}
                            and len(prior["links"]) == 2
                            and all(a is None or a == b for a, b in zip(state["previous_links"], prior["links"])),
                            "Previous ButtonPoint receipt changed during maintenance")
                else:
                    require(files.get(NATIVE_FILES[0]) == source["uninstaller"] and
                            {name: sha for name, sha in files.items() if name not in NATIVE_FILES} == source["files"],
                            "Recovery requires the original admitted ButtonPoint installation")
            else:
                require(files is None and state["previous_startup"] is None and state["previous_links"] == [None, None],
                        "Unexpected backup inventory for first install")
            if state["phase"] == "preparing":
                require(state["new_links"] == [None, None], "Unexpected shortcuts during preparation")
            else:
                require(isinstance(state["desktop"], bool)
                        and [item is not None for item in state["new_links"]] == [True, state["desktop"]],
                        "Incomplete staged shortcut record")
                for index, saved in enumerate(state["new_links"]):
                    shortcut = self.work / f"new-{index}.lnk"
                    require(saved == link_contents(shortcut), "Staged ButtonPoint shortcut changed")
                    if saved is not None:
                        shell_link(shortcut, self.executable)
        return state

    def activate(self):
        state = self.read_state()
        require(state["phase"] == "ready", "Candidate staging is incomplete")
        _verify_tree(self.stage, _manifest(state["manifest"]))
        require(self.registry.read() == state["previous_registration"], "ButtonPoint registration changed before replacement")
        require(self.registry.startup() == state["previous_startup"], "ButtonPoint startup changed before replacement")
        self.reconcile_links(state, rollback=False, check_only=True)
        if state["previous_files"] is not None:
            _verify_tree(self.root, _manifest(state["previous_files"]))
            verify_available(self.root, state["previous_files"])
            move(self.root, self.previous)
        move(self.stage, self.root)

    def reconcile_links(self, state, *, rollback, check_only=False):
        for paths, previous, desired in (
            (self.previous_links(state["previous_registration"]), state["previous_links"], [None, None]),
            (self.links(self.version), [None, None], state["new_links"]),
        ):
            for path, old, new in zip(paths, previous, desired):
                actual = link_contents(path)
                if check_only and not rollback:
                    require(actual == old, f"ButtonPoint shortcut changed before replacement: {path}")
                else:
                    require(actual in (old, new), f"ButtonPoint shortcut changed during maintenance: {path}")
                temporary = path.with_name(path.name + ".buttonpoint-writing")
                partial = link_contents(temporary)
                if partial is not None:
                    require(rollback and partial in (old, new), f"Unrecognized unfinished ButtonPoint shortcut: {temporary}")
                if check_only:
                    continue
                if partial is not None:
                    temporary.unlink()
                target = old if rollback else new
                if actual == target:
                    continue
                if target is None:
                    path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    # A crash in an exclusive write can leave zero or partial bytes.
                    # Keep them in the transaction archive, not at the reserved
                    # legacy name above. A relocated desktop on another volume
                    # needs a unique sibling for an atomic, no-replace rename.
                    direct_directory(path.parent)
                    folder = self.work if self.work.stat().st_dev == path.parent.stat().st_dev else path.parent
                    temporary = folder / f"ButtonPoint-{uuid.uuid4().hex}.buttonpoint-writing"
                    with temporary.open("xb") as stream:
                        stream.write(base64.b64decode(target, validate=True))
                        stream.flush()
                        os.fsync(stream.fileno())
                    move(temporary, path)

    def reconcile_registration(self, state, *, rollback, check_only=False):
        old = state["previous_registration"]
        new = self.registration()
        actual = self.registry.read()
        for name, value in (actual or {}).items():
            require(value in ((old or {}).get(name), new.get(name)), f"Unknown registration value at recovery: {name}")
        target = old if rollback else new
        if not check_only and actual != target:
            self.registry.write(target)

    def reconcile_startup(self, state, *, rollback):
        old, new = state["previous_startup"], state["new_startup"]
        actual = self.registry.startup()
        require(actual in (old, new), "ButtonPoint startup changed during maintenance")
        target = old if rollback else new
        if actual != target:
            self.registry.replace_startup(actual, target)

    def finish(self):
        state = self.read_state()
        require(state["phase"] == "ready" and not _existing_directory(self.stage), "Candidate activation is incomplete")
        native = self.native_files(self.root)
        _verify_tree(self.root, _manifest(state["manifest"] | native))
        if state["previous_files"] is not None:
            _verify_tree(self.previous, _manifest(state["previous_files"]))
        require(self.registry.startup() == state["previous_startup"], "ButtonPoint startup changed during replacement")
        state["native"] = native
        state["phase"] = "registering"
        save(self.record, state)
        self.reconcile_registration(state, rollback=False)
        self.reconcile_links(state, rollback=False)
        self.reconcile_startup(state, rollback=False)
        save(self.installed_log, {"version": self.version, "files": state["manifest"] | native,
                                  "links": state["new_links"]})
        state["phase"] = "committed"
        save(self.record, state)
        self.archive()

    def archive(self):
        archive = self.work.with_name(f"ButtonPoint.install-{uuid.uuid4().hex}")
        move(self.work, archive)
        print(f"ButtonPoint transaction retained at {archive}.")

    def recover(self):
        state = self.read_state()
        if state["phase"] == "committed":
            self.archive()
            return
        require(self.registry.startup() in (state["previous_startup"], state["new_startup"]),
                "ButtonPoint startup changed during maintenance")
        # Refuse external changes before moving either program tree. Recheck
        # at write time as the shortcuts and registration can change again.
        self.reconcile_registration(state, rollback=True, check_only=True)
        self.reconcile_links(state, rollback=True, check_only=True)
        old = state["previous_files"]
        backup = _existing_directory(self.previous)
        active = _existing_directory(self.root)
        if backup:
            _verify_tree(self.previous, _manifest(old))
        if self.inputs is not None and old is not None:
            version = state["previous_registration"]["DisplayVersion"][0]
            target = self.root / self.inputs["previous"][version]["executable"]
            # Validate the actual shortcut target before restoring recorded
            # bytes, even if both the local receipt and journal were edited.
            with tempfile.TemporaryDirectory(dir=self.work) as folder:
                for index, saved in enumerate(state["previous_links"]):
                    if saved is not None:
                        shortcut = Path(folder) / f"previous-{index}.lnk"
                        shortcut.write_bytes(base64.b64decode(saved, validate=True))
                        shell_link(shortcut, target)
        if active and (backup or old is None):
            direct_directory(self.root)
            extras = {}
            expected = (*NATIVE_FILES, self.installed_log.name)
            if state["phase"] == "registering":
                expected += (self.installed_log.name + ".writing",)
            elif (self.root / NATIVE_FILES[1]).is_file() and _plain_mode(self.root / NATIVE_FILES[0]) is None:
                # Inno writes one generated temporary uninstaller beside the
                # new uninstall log before renaming it to unins000.exe. Retain
                # the whole verified candidate, including that incomplete file.
                temporary = [child.name for child in self.root.iterdir()
                             if re.fullmatch(r"is-[A-Za-z0-9]{5,12}\.tmp", child.name)]
                require(len(temporary) <= 1, "Multiple unfinished native uninstallers")
                expected += tuple(temporary)
            for name in expected:
                path = self.root / name
                if _plain_mode(path) is not None:
                    extras[name] = sha256(path)
            _verify_tree(self.root, _manifest(state["manifest"] | extras))
            move(self.root, self.failed)
            active = False
        if backup:
            move(self.previous, self.root)
            active = True
        if old is not None:
            require(active, "The original ButtonPoint program directory is missing")
            _verify_tree(self.root, _manifest(old))
        self.reconcile_registration(state, rollback=True)
        self.reconcile_links(state, rollback=True)
        self.reconcile_startup(state, rollback=True)
        self.archive()

    def check_uninstall(self):
        direct_directory(self.root)
        require(not _existing_directory(self.work), f"Run ButtonPoint Setup recovery first: {self.work}")
        require(self.registry.read() == self.registration(), "Unverified ButtonPoint uninstall registration")
        state = load(self.installed_log)
        require(state["version"] == self.version, "Uninstall log recorded a different ButtonPoint version")
        files = state["files"] | {self.installed_log.name: sha256(self.installed_log)}
        # The Inno uninstaller has already loaded and CRC-checked this log
        # and keeps its file handle exclusive until after its callbacks return.
        required = frozenset({
            *NATIVE_FILES[:2], self.installed_log.name, "ButtonPointMaintenance.exe",
            "buttonpoint-candidate.json", "buttonpoint-runtime-files.txt", "buttonpoint-runtime-sha256.txt",
        })
        _verify_tree(self.root, _manifest(files), locked=frozenset({NATIVE_FILES[1]}),
                     uninstall_required=required)
        for path, contents in zip(self.links(self.version), state["links"]):
            observed = link_contents(path)
            require(observed is None or observed == contents, f"ButtonPoint shortcut has been replaced: {path}")
        return state, self.owned_startup(self.executable)

    def uninstall(self):
        state, startup = self.check_uninstall()
        for path, contents in zip(self.links(self.version), state["links"]):
            if contents is not None and link_contents(path) == contents:
                path.unlink()
        if startup is not None:
            self.registry.replace_startup(startup, None)
        self.registry.write(None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "activate", "finish", "recover", "check-uninstall", "uninstall"))
    parser.add_argument("root", type=Path)
    parser.add_argument("start", type=Path)
    parser.add_argument("desktop", type=Path)
    parser.add_argument("version")
    parser.add_argument("executable")
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--desktop-icon", action="store_true")
    args = parser.parse_args()
    installation = Installation(args.root, args.start, args.desktop, args.version, args.executable)
    try:
        require(not ctypes.WinDLL("shell32").IsUserAnAdmin(), "ButtonPoint maintenance requires the intended standard Windows user")
        require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.version) and
                re.fullmatch(r"[A-Za-z0-9 ._+-]+\.exe", args.executable) and
                args.executable.endswith(f" {args.version}.exe"), "Invalid ButtonPoint candidate identity")
        require(same_path(args.root, Path(os.environ["LOCALAPPDATA"]) / "Programs/ClickPilot"), "Invalid ButtonPoint program directory")
        with maintenance_handles():
            if args.inputs is not None:
                installation.inputs = load(args.inputs / "buttonpoint-install-inputs.json")
                require(installation.inputs["executable"] == args.executable, "The candidate executable differs from Setup's identity")
            if args.action == "prepare":
                require(installation.inputs is not None, "Missing candidate transaction inputs")
                inputs = installation.inputs
                installation.prepare(args.inputs / "buttonpoint-program.zip", inputs["manifest"],
                                     inputs["previous"], args.desktop_icon)
            elif args.action == "recover" and not _existing_directory(installation.work):
                print("No pending ButtonPoint transaction.")
            else:
                getattr(installation, args.action.replace("-", "_"))()
        print(f"ButtonPoint transaction {args.action} completed.")
        return 0
    except (OSError, ValueError, KeyError, TypeError, UpgradeError, zipfile.BadZipFile) as error:
        print(f"ButtonPoint {args.action} stopped: {error}. Inspect {installation.work}.", file=sys.stderr)
        return 21


if __name__ == "__main__":
    sys.exit(main())
