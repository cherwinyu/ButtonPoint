"""Private immutable revisions, durable catalogue, and native synchronization."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..atomic_files import _replace_with_retry, resolve_real_path, unlink_quietly
from .archive import ValidatedRevision, validate_archive
from .contract import Contract, SkinError, THEMES, strict_json


EVA08_ID = "99c0af46475654c982ba27a46b9b322c"
EVA08_NAME = "EVA 08"
EVA08_ARCHIVE = "ButtonPoint-Skin-EVA-08.clickpilotskin"
ASUKA_ID = "ad576431347e45d487ced82107ce5683"
ASUKA_NAME = "Asuka EVA-02"
ASUKA_ARCHIVE = "ButtonPoint-Skin-Asuka-EVA02.clickpilotskin"
# Built-in skins: fixed identity, protected from rename/delete/overwrite by imports.
BUILTIN_SKINS = {
    EVA08_ID: (EVA08_NAME, EVA08_ARCHIVE),
    ASUKA_ID: (ASUKA_NAME, ASUKA_ARCHIVE),
}


_ID = re.compile(r"[0-9a-f]{32}\Z")
_REV = re.compile(r"[0-9a-f]{64}\Z")
_COLOR = re.compile(r"#[0-9a-f]{6}\Z")
_VALID_THEMES = ("system", *THEMES)
_DEFAULT_GENERATION = "0" * 32
_CATALOGUE_LIMIT = 128 * 1024
_REVISION_LIMIT = 128 * 1024
_STAGING_MAX_AGE = 24 * 60 * 60
_NATIVE_SLOTS = {"mode": "voice/mode-bg.png", "level": "voice/level-bg.png"}


class SkinSwitchDeferred(Exception):
    """A new input hold began before the native preview could be published."""


@dataclass(frozen=True, slots=True)
class SkinSnapshot:
    skin_id: str = ""
    revision: str = ""
    generation: str = _DEFAULT_GENERATION
    directory: Path | None = None
    hashes: dict[str, str] | None = None
    palettes: dict[str, tuple[str, ...]] | None = None
    missing: tuple[str, ...] = ()
    orphaned: tuple[str, ...] = ()
    invisible: tuple[str, ...] = ()
    window_title: str = ""
    editorial: bool = False


@dataclass(slots=True)
class PreparedImport:
    directory: Path
    result: ValidatedRevision
    name: str

    def close(self):
        if self.directory.is_dir() and not self.directory.is_symlink():
            shutil.rmtree(self.directory, ignore_errors=True)


def _plain_name(value: str) -> str:
    cleaned = "".join(
        char for char in unicodedata.normalize("NFC", value)
        if unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
    ).strip()[:80]
    return cleaned or "ButtonPoint Skin"


def revision_metadata(skin: dict, revision: str) -> dict:
    if revision == skin.get("current"):
        return skin.get("metadata", {})
    return skin.get("revisionMetadata", {}).get(revision, {})


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _bounded_read(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise SkinError("installed", path.name)
    return data


def _write_json(path: Path, value: dict, *, may_publish: Callable[[], bool] | None = None) -> None:
    """Write beside the destination. A rename failure leaves the old file intact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temp = tempfile.mkstemp(prefix=f".{path.name}-", suffix=".tmp", dir=path.parent)
    temporary = Path(raw_temp)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if may_publish is not None and not may_publish():
            raise SkinSwitchDeferred()
        _replace_with_retry(temporary, path)
        _sync_directory(path.parent)
    finally:
        unlink_quietly(temporary)


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _read_json(path: Path, limit=_CATALOGUE_LIMIT) -> dict:
    value = strict_json(_bounded_read(path, limit), path.name)
    if not isinstance(value, dict):
        raise SkinError("installed", path.name)
    return value


def _visual_reference(descriptor: dict) -> tuple[str, str] | None:
    identity = descriptor.get("skinId")
    revision = descriptor.get("revision")
    if isinstance(identity, str) and _ID.fullmatch(identity) and isinstance(revision, str) and _REV.fullmatch(revision):
        return identity, revision
    return None


class SkinStore:
    def __init__(self, root: Path, *, native_timeout: float = 4.0):
        root = root.absolute()
        self.root = resolve_real_path(root.parent) / root.name
        self.contract = Contract("windows")
        self.native_timeout = native_timeout
        # Keep the previous published revision for asynchronous visual readers.
        self._previous_visual: tuple[str, str] | None = None
        self._failed_visual: tuple[str, str] | None = None

    @property
    def state_path(self) -> Path:
        return self.root / "catalogue.json"

    @property
    def active_path(self) -> Path:
        return self.root / "native-active.json"

    @property
    def selection_path(self) -> Path:
        return self.root / "selection.json"

    @property
    def request_path(self) -> Path:
        return self.root / "native-request.json"

    @contextlib.contextmanager
    def _exclusive(self):
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.resolve() != self.root:
            raise SkinError("storage", "skins-v1")
        with (self.root / ".writer-lock").open("a+b") as stream:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise SkinError("storage", "skins-v1") from exc
                try:
                    yield
                finally:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def _read_state(self, path: Path | None = None) -> dict:
        path = path or self.state_path
        try:
            state = _read_json(path)
        except FileNotFoundError:
            if path != self.state_path:
                raise
            return {"version": 1, "theme": "", "skins": {}}
        if state.get("version") != 1 or state.get("theme", "") not in ("", *_VALID_THEMES):
            raise SkinError("installed", self.state_path.name)
        skins = state.get("skins")
        if not isinstance(skins, dict) or self._import_count(skins) > self.contract.budget["installedSkins"]:
            raise SkinError("installed", self.state_path.name)
        for skin_id, skin in skins.items():
            if not (
                _ID.fullmatch(skin_id) and isinstance(skin, dict)
                and isinstance(skin.get("name"), str) and skin["name"] == _plain_name(skin["name"])
                and isinstance(skin.get("current"), str) and _REV.fullmatch(skin["current"])
                and "previous" in skin
                and (skin["previous"] is None or isinstance(skin["previous"], str) and _REV.fullmatch(skin["previous"]))
            ):
                raise SkinError("installed", self.state_path.name)
            if "metadata" in skin:
                skin["metadata"] = self.contract.metadata(skin["metadata"], self.state_path.name, "installed")
            older = skin.get("revisionMetadata", {})
            if (not isinstance(older, dict) or len(older) > 2
                    or any(not _REV.fullmatch(revision) or revision == skin["current"] for revision in older)):
                raise SkinError("installed", self.state_path.name)
            if older:
                skin["revisionMetadata"] = {
                    revision: self.contract.metadata(value, self.state_path.name, "installed")
                    for revision, value in older.items()
                }
        return state

    @staticmethod
    def _import_count(skins: dict) -> int:
        return sum(1 for identity in skins if identity not in BUILTIN_SKINS)

    def _save_state(self, state: dict) -> None:
        backup = self.root / "catalogue-previous.json"
        _write_json(backup, self._read_state())
        _write_json(self.state_path, state)

    def _recover_catalogue(self) -> dict:
        with self._exclusive():
            try:
                return self._read_state()
            except (SkinError, OSError):
                pass
            try:
                recovered = self._read_state(self.root / "catalogue-previous.json")
            except (SkinError, OSError):
                recovered = {"version": 1, "theme": "", "skins": {}}
            if self.state_path.exists():
                quarantine = self.root / f"catalogue-damaged-{uuid.uuid4().hex}.json"
                _replace_with_retry(self.state_path, quarantine)
            _write_json(self.state_path, recovered)
            return recovered

    def _active(self) -> tuple[str, str, str]:
        try:
            state = _read_json(self.selection_path)
        except FileNotFoundError:
            return "", "", _DEFAULT_GENERATION
        identity = state.get("skinId")
        revision = state.get("revision")
        generation = state.get("generation")
        if not (
            isinstance(identity, str) and isinstance(revision, str) and isinstance(generation, str)
            and _ID.fullmatch(generation)
            and (not identity and not revision or _ID.fullmatch(identity) and _REV.fullmatch(revision))
        ):
            raise SkinError("installed", self.selection_path.name)
        return identity, revision, generation

    def _revision_path(self, identity: str, revision: str) -> Path:
        if not _ID.fullmatch(identity) or not _REV.fullmatch(revision):
            raise SkinError("installed")
        return self.root / "versions" / identity / revision

    def _snapshot(self, identity: str, revision: str, generation: str) -> SkinSnapshot:
        if not identity:
            return SkinSnapshot(generation=generation)
        root = self._revision_path(identity, revision)
        if root.resolve() != root:
            raise SkinError("installed")
        meta = _read_json(root / "revision.json", _REVISION_LIMIT)
        title = self.contract.window_title(meta.get("windowTitle", ""), "revision.json", "installed")
        editorial = self.contract.editorial(meta.get("editorial", False), "revision.json", "installed")
        hashes = meta.get("hashes")
        original_hashes = meta.get("originalHashes")
        theme_palettes = meta.get("palettes")
        allowed = {f"{theme}/{slot}" for theme in THEMES for slot in self.contract.slots}
        if not (
            isinstance(hashes, dict) and len(hashes) <= len(allowed) and (bool(hashes) or bool(title))
            and set(hashes) <= allowed and isinstance(original_hashes, dict) and hashes.keys() == original_hashes.keys()
            and all(isinstance(digest, str) and _REV.fullmatch(digest) for digest in (
                *hashes.values(), *original_hashes.values(),
            ))
            and self.contract.fingerprint(original_hashes, title, editorial) == revision
            and isinstance(theme_palettes, dict) and theme_palettes.keys() <= set(THEMES)
        ):
            raise SkinError("installed")
        palettes = {}
        for theme, values in theme_palettes.items():
            if not (
                f"{theme}/palette.png" in hashes and isinstance(values, list) and len(values) == 16
                and all(isinstance(color, str) and _COLOR.fullmatch(color) for color in values)
            ):
                raise SkinError("installed", f"{theme}/palette.png")
            palettes[theme] = tuple(values)
        total = 0
        for relative, digest in hashes.items():
            path = root / relative
            if path.resolve() != path:
                raise SkinError("installed", relative)
            slot = self.contract.slots[relative.split("/", 1)[1]]
            limit = slot.size[0] * slot.size[1] * 4 + 1024 * 1024
            try:
                data = _bounded_read(path, limit)
            except OSError as exc:
                raise SkinError("installed", relative) from exc
            total += len(data)
            if total > self.contract.budget["installedBytes"] or _hash(data) != digest:
                raise SkinError("installed", relative)
        missing = tuple(sorted(
            f"{theme}/{slot.path}"
            for theme in THEMES for slot in self.contract.slots.values()
            if slot.mode != "palette" and not slot.optional and f"{theme}/{slot.path}" not in hashes
        ))
        orphaned = meta.get("orphaned", [])
        if not isinstance(orphaned, list) or any(not isinstance(p, str) or p not in allowed for p in orphaned):
            raise SkinError("installed")
        invisible = meta.get("invisible", [])
        if not isinstance(invisible, list) or any(not isinstance(p, str) or p not in hashes for p in invisible):
            raise SkinError("installed")
        return SkinSnapshot(
            identity, revision, generation, root, hashes, palettes, missing, tuple(orphaned), tuple(invisible),
            title, editorial,
        )

    def start(self) -> tuple[SkinSnapshot, dict, SkinError | None]:
        """Read the active selection. A missing/damaged revision restores the built-in skin."""
        error = None
        try:
            state = self._read_state()
        except (SkinError, OSError):
            error = SkinError("installed", self.state_path.name)
            try:
                state = self._recover_catalogue()
            except (SkinError, OSError):
                state = {"version": 1, "theme": "", "skins": {}}
        try:
            skin_id, revision, generation = self._active()
            if skin_id and skin_id not in state["skins"]:
                raise SkinError("installed", self.selection_path.name)
            snapshot = self._snapshot(skin_id, revision, generation)
        except (SkinError, OSError) as exc:
            error = exc if isinstance(exc, SkinError) else SkinError("installed")
            snapshot = SkinSnapshot(generation=uuid.uuid4().hex)
            try:
                with self._exclusive():
                    descriptor = self._descriptor(snapshot)
                    _write_json(self.selection_path, descriptor)
                    _write_json(self.active_path, descriptor)
                    unlink_quietly(self.request_path)
                    _write_json(self.root / "recovery.json", {"code": error.code, "path": error.path})
            except (SkinError, OSError):
                pass
        # Native consumers keep decoded images in memory and reference current
        # and pending descriptors only. The desktop is a single-instance app.
        if self.root.is_dir() and error is None:
            try:
                with self._exclusive():
                    try:
                        active = _read_json(self.active_path)
                    except (OSError, SkinError):
                        active = None
                    committed = self._descriptor(snapshot)
                    if active != committed and (self.active_path.exists() or snapshot.skin_id):
                        _write_json(self.active_path, committed)
                    unlink_quietly(self.request_path)
                    self._collect(state, snapshot)
            except (SkinError, OSError):
                pass
        return snapshot, state, error

    def prepare(self, archive: Path) -> PreparedImport:
        staging = self.root / ".staging"
        with self._exclusive():
            staging.mkdir(exist_ok=True)
            if staging.resolve() != staging:
                raise SkinError("storage")
            directory = Path(tempfile.mkdtemp(prefix="import-", dir=staging))
        try:
            result = validate_archive(archive, directory, self.contract)
            return PreparedImport(directory, result, _plain_name(result.metadata.get("name", archive.stem)))
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise

    def choices(self, prepared: PreparedImport) -> tuple[str | None, str | None]:
        skins = self._read_state()["skins"]
        duplicate = None
        revision_match = None
        for identity, skin in skins.items():
            if skin["current"] == prepared.result.fingerprint:
                if (skin.get("metadata", {}) == prepared.result.metadata
                        and self._usable_revision(identity, skin["current"])):
                    duplicate = identity
                    break
                if identity not in BUILTIN_SKINS:
                    revision_match = identity
        same_name = next((
            identity for identity, skin in skins.items()
            if identity not in BUILTIN_SKINS and skin["name"].casefold() == prepared.name.casefold()
        ), None)
        return duplicate, revision_match or same_name

    def _usable_revision(self, identity: str, revision: str) -> bool:
        try:
            self._snapshot(identity, revision, _DEFAULT_GENERATION)
        except (OSError, SkinError):
            return False
        return True

    def install(self, prepared: PreparedImport, update: str = "") -> tuple[str, dict]:
        return self._install(prepared, update, builtin=False)

    def install_eva08(self, archive: Path) -> None:
        self.install_builtin(EVA08_ID, archive)

    def install_builtin(self, identity: str, archive: Path) -> None:
        if identity not in BUILTIN_SKINS:
            raise SkinError("installed")
        self._install(self.prepare(archive), identity, builtin=True)

    def _install(self, prepared: PreparedImport, update: str, *, builtin: bool) -> tuple[str, dict]:
        try:
            if update in BUILTIN_SKINS and not builtin:
                raise SkinError("installed")
            with self._exclusive():
                state = self._read_state()
                skins = state["skins"]
                identity = update or uuid.uuid4().hex
                previous = skins.get(identity)
                if update and previous is None and not builtin:
                    raise SkinError("installed")
                result = prepared.result
                fingerprint = result.fingerprint
                usable = self._usable_revision(identity, fingerprint)
                if (previous and fingerprint == previous["current"] and usable
                        and result.metadata == previous.get("metadata", {})):
                    return identity, state
                if not builtin and not previous and self._import_count(skins) >= self.contract.budget["installedSkins"]:
                    raise SkinError("budget")
                destination = self._revision_path(identity, fingerprint)
                if not usable:
                    if not builtin and self._disk_bytes() + result.size > self.contract.budget["installedBytes"]:
                        raise SkinError("budget")
                    _write_json(prepared.directory / "revision.json", {
                        "hashes": result.hashes, "originalHashes": result.original_hashes,
                        "palettes": result.palettes, "orphaned": result.orphaned, "invisible": result.invisible,
                        "windowTitle": result.window_title,
                        "editorial": result.editorial,
                    })
                    for relative in result.hashes:
                        with (prepared.directory / relative).open("r+b") as stream:
                            os.fsync(stream.fileno())
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if destination.parent.resolve() != destination.parent:
                        raise SkinError("storage")
                    displaced = None
                    if destination.exists():
                        if destination.resolve() != destination or not destination.is_dir():
                            raise SkinError("storage")
                        displaced = prepared.directory.with_name(f"damaged-{uuid.uuid4().hex}")
                        _replace_with_retry(destination, displaced)
                    try:
                        _replace_with_retry(prepared.directory, destination)
                    except OSError:
                        if displaced is not None:
                            _replace_with_retry(displaced, destination)
                        raise
                    if displaced is not None:
                        shutil.rmtree(displaced, ignore_errors=True)
                    _sync_directory(destination.parent)
                previous_revision = None
                old_metadata = {}
                active = self._current_reference()
                if previous and not builtin:
                    previous_revision = (
                        previous["previous"] if previous["current"] == fingerprint else previous["current"]
                    )
                    for revision in {previous_revision, active.revision if active.skin_id == identity else None}:
                        if revision and revision != fingerprint and (value := revision_metadata(previous, revision)):
                            old_metadata[revision] = value
                skins[identity] = {
                    "name": BUILTIN_SKINS[identity][0] if builtin else previous["name"] if previous else prepared.name,
                    "current": fingerprint,
                    "previous": previous_revision,
                }
                if result.metadata:
                    skins[identity]["metadata"] = result.metadata
                if old_metadata:
                    skins[identity]["revisionMetadata"] = old_metadata
                self._save_state(state)
                self._try_collect(state, active)
                return identity, state
        finally:
            prepared.close()

    def set_theme(self, theme: str) -> dict:
        if theme not in _VALID_THEMES:
            raise ValueError(theme)
        with self._exclusive():
            state = self._read_state()
            state["theme"] = theme
            self._save_state(state)
            return state

    def rename(self, identity: str, name: str) -> dict:
        with self._exclusive():
            state = self._read_state()
            if identity in BUILTIN_SKINS or identity not in state["skins"]:
                raise SkinError("installed")
            state["skins"][identity]["name"] = _plain_name(name)
            self._save_state(state)
            return state

    def delete(self, identity: str) -> dict:
        with self._exclusive():
            state = self._read_state()
            active = self._current_reference()
            if identity == "" or identity in BUILTIN_SKINS or identity == active.skin_id:
                raise SkinError("in-use")
            if state["skins"].pop(identity, None) is not None:
                self._save_state(state)
                self._try_collect(state, active)
            return state

    def _current_reference(self) -> SkinSnapshot:
        return SkinSnapshot(*self._active())

    def apply(
        self, identity: str, *, rollback=False, prepare: Callable[[SkinSnapshot], None] | None = None,
        defer_commit=False, may_publish: Callable[[], bool] | None = None,
    ) -> tuple[SkinSnapshot, dict]:
        with self._exclusive():
            try:
                state = self._read_state()
            except (OSError, SkinError):
                if identity:
                    raise
                state = {"version": 1, "theme": "", "skins": {}}
            skin = state["skins"].get(identity)
            revision = ""
            if identity:
                if skin is None or rollback and skin["previous"] is None:
                    raise SkinError("installed")
                revision = skin["previous"] if rollback else skin["current"]
            snapshot = self._snapshot(identity, revision, uuid.uuid4().hex)
            if prepare is not None:
                prepare(snapshot)
            self._activate(snapshot, defer_commit=defer_commit, may_publish=may_publish)
            return snapshot, state

    def confirm_generation(self, generation: str) -> None:
        from .native_assets import _current_descriptor, producer_stamp

        with self._exclusive():
            pending = _read_json(self.active_path)
            if pending.get("generation") != generation:
                raise SkinError("sync")
            effective = _current_descriptor(self.root)
            if effective is None or effective.get("generation") != generation:
                # A held input can outlast the initial preview lease. Reissue
                # the same verified descriptor and await the live bridge again.
                pending["producer"] = producer_stamp()
                _write_json(self.active_path, pending)
            self._await_native(generation, "applied")
            previous = self._current_reference()
            _write_json(self.selection_path, {k: v for k, v in pending.items() if k != "producer"})
            self._previous_visual = (previous.skin_id, previous.revision) if previous.skin_id else None
            self._failed_visual = None

    def apply_snapshot(
        self, previous: SkinSnapshot, *, prepare: Callable[[SkinSnapshot], None] | None = None,
    ) -> tuple[SkinSnapshot, dict]:
        """Restore precisely the previously displayed revision after a render failure."""
        with self._exclusive():
            state = self._read_state()
            if previous.skin_id and previous.skin_id not in state["skins"]:
                raise SkinError("installed")
            snapshot = self._snapshot(previous.skin_id, previous.revision, uuid.uuid4().hex)
            if prepare is not None:
                prepare(snapshot)
            try:
                rejected = _read_json(self.active_path)
            except (OSError, SkinError):
                rejected = {}
            self._activate(snapshot)
            self._failed_visual = _visual_reference(rejected)
            return snapshot, state

    def _descriptor(self, snapshot: SkinSnapshot) -> dict:
        assets = {}
        if snapshot.directory:
            for theme in THEMES:
                entries = {}
                for key, slot_path in _NATIVE_SLOTS.items():
                    relative = f"{theme}/{slot_path}"
                    digest = (snapshot.hashes or {}).get(relative)
                    if digest is not None and relative not in snapshot.invisible:
                        slot = self.contract.slots[slot_path]
                        entries[key] = {
                            "path": (snapshot.directory / relative).relative_to(self.root).as_posix(),
                            "sha256": digest, "slice": slot.source_slice, "insets": slot.insets,
                        }
                assets[theme] = entries
        return {
            "generation": snapshot.generation, "skinId": snapshot.skin_id,
            "revision": snapshot.revision, "assets": assets,
        }

    def _activate(self, target: SkinSnapshot, *, defer_commit=False, may_publish=None) -> None:
        from .native_assets import producer_stamp

        try:
            old = _read_json(self.selection_path)
            old_ref = self._current_reference()
        except (OSError, SkinError):
            old_ref = SkinSnapshot()
            old = self._descriptor(old_ref)
        descriptor = self._descriptor(target)
        preparing = {**descriptor, "producer": producer_stamp()}
        _write_json(self.request_path, preparing)
        committed = False
        try:
            # Preserve the old active file until all running bridges confirm
            # they can draw the new assets. Discover bridges that join meanwhile.
            self._await_native(target.generation, "ready")
            _write_json(self.active_path, preparing, may_publish=may_publish)
            committed = True
            self._await_native(target.generation, "applied")
            if not defer_commit:
                _write_json(self.selection_path, descriptor)
        except (OSError, SkinError):
            if target.skin_id:
                self._failed_visual = target.skin_id, target.revision
            if committed:
                _write_json(self.active_path, old)
            raise
        finally:
            unlink_quietly(self.request_path)
        if not defer_commit:
            self._previous_visual = (old_ref.skin_id, old_ref.revision) if old_ref.skin_id else None
            self._failed_visual = None

    def _await_native(self, generation: str, field: str):
        deadline = time.monotonic() + self.native_timeout
        clients = self.root / "native-consumers"
        pending = set()
        while True:
            now = time.time()
            observed = set()
            for path in clients.glob("*.json"):
                try:
                    seen = _read_json(path, 2048)
                except (OSError, SkinError):
                    continue
                updated = seen.get("updated")
                if not isinstance(updated, (int, float)) or not -1 <= now - updated <= 3:
                    if path in pending:
                        observed.add(path)
                    continue
                if seen.get("failed") == generation:
                    raise SkinError("sync")
                if seen.get(field) != generation:
                    observed.add(path)
            pending = observed
            if not pending:
                return
            if time.monotonic() >= deadline:
                raise SkinError("sync")
            time.sleep(0.05)

    def _disk_bytes(self) -> int:
        versions = self.root / "versions"
        total = 0
        if versions.resolve() != versions:
            raise SkinError("storage")
        for path in versions.rglob("*.png"):
            if path.resolve() != path:
                raise SkinError("storage")
            if path.relative_to(versions).parts[0] not in BUILTIN_SKINS:
                total += path.stat().st_size
        return total

    def _try_collect(self, state: dict, active: SkinSnapshot):
        try:
            self._collect(state, active)
        except OSError:
            # The new catalogue is already durable. Retry cleanup next start.
            pass

    def _collect(self, state: dict, active: SkinSnapshot):
        keep = {self._previous_visual, self._failed_visual, (active.skin_id, active.revision)}
        for path in (self.active_path, self.request_path):
            try:
                descriptor = _read_json(path)
            except FileNotFoundError:
                continue
            except SkinError:
                # An unreadable reference is a reason to defer collection.
                return
            reference = _visual_reference(descriptor)
            if reference is not None:
                keep.add(reference)
            elif (descriptor.get("skinId"), descriptor.get("revision")) != ("", ""):
                return
        for identity, skin in state["skins"].items():
            keep.update((identity, rev) for rev in (skin["current"], skin["previous"]) if rev)
        versions = self.root / "versions"
        if versions.resolve() != versions or not versions.is_dir():
            return
        for path in versions.iterdir():
            if not _ID.fullmatch(path.name) or not path.is_dir() or path.resolve() != path:
                continue
            for revision in path.iterdir():
                if (
                    _REV.fullmatch(revision.name) and revision.is_dir() and revision.resolve() == revision
                    and (path.name, revision.name) not in keep
                ):
                    shutil.rmtree(revision, ignore_errors=True)
            try:
                path.rmdir()
            except OSError:
                pass
        staging = self.root / ".staging"
        if staging.resolve() != staging:
            return
        for path in staging.iterdir() if staging.is_dir() else ():
            if not path.name.startswith(("import-", "damaged-")):
                continue
            if path.is_dir() and path.resolve() == path and time.time() - path.stat().st_mtime > _STAGING_MAX_AGE:
                shutil.rmtree(path, ignore_errors=True)
