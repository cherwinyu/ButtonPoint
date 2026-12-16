"""Verified directory swaps for an installer that already holds its maintenance lock.

The caller supplies trusted, complete SHA-256 maps for both runtime generations.
These trees contain program files only. Registration, shortcuts, user data, and
final disposition of the retained previous generation belong to the caller.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
from collections.abc import Mapping
from enum import Enum
from pathlib import Path


class UpgradeError(RuntimeError):
    """An unverified tree or filesystem failure prevented activation."""


class UpgradeResult(Enum):
    ACTIVATED = "activated"
    ALREADY_ACTIVE = "already_active"
    RESTORED_PREVIOUS = "restored_previous"


_DIGEST = re.compile(r"[0-9a-fA-F]{64}\Z")
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{number}" for prefix in ("COM", "LPT") for number in "0123456789¹²³"
}


def _plain_mode(path: Path) -> int | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise UpgradeError(f"Redirected path: {path}")
    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise UpgradeError(f"Hard-linked file: {path}")
    return info.st_mode


def _existing_directory(path: Path) -> bool:
    mode = _plain_mode(path)
    if mode is None:
        return False
    if not stat.S_ISDIR(mode):
        raise UpgradeError(f"Expected a directory: {path}")
    return True


def _manifest(values: Mapping[str, str]) -> tuple[dict[str, str], set[str]]:
    if not values:
        raise UpgradeError("The runtime manifest is empty")
    files: dict[str, str] = {}
    directories: set[str] = set()
    spelling: dict[str, str] = {}
    for relative, digest in values.items():
        if not isinstance(relative, str) or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise UpgradeError("Invalid runtime manifest entry")
        parts = relative.split("/")
        if any(
            not part or part.endswith((".", " "))
            or any(ord(char) < 32 or char in '\\:<>"|?*' for char in part)
            or part.split(".", 1)[0].upper() in _RESERVED
            for part in parts
        ):
            raise UpgradeError(f"Invalid runtime manifest path: {relative!r}")
        for end in range(1, len(parts) + 1):
            path = "/".join(parts[:end])
            prior = spelling.setdefault(path.casefold(), path)
            if prior != path:
                raise UpgradeError(f"Case-colliding runtime manifest path: {relative!r}")
            if end < len(parts):
                directories.add(path)
        files[relative] = digest.lower()
    if files.keys() & directories:
        raise UpgradeError("The runtime manifest uses the same path for a file and a directory")
    return files, directories


def _verify_tree(
    root: Path, manifest: tuple[dict[str, str], set[str]], *, locked: frozenset[str] = frozenset(),
    uninstall_required: frozenset[str] | None = None,
) -> None:
    files, directories = manifest
    uninstall_names = (
        {name.casefold(): name for name in files.keys() | directories}
        if uninstall_required is not None else None
    )
    seen: set[str] = set()
    pending = [root]
    while pending:
        for child in pending.pop().iterdir():
            relative = child.relative_to(root).as_posix()
            mode = _plain_mode(child)
            if uninstall_names is not None:
                # Inno deletes by exact path, with Windows case-insensitive matching.
                owned = uninstall_names.get(relative.casefold())
                if owned is None:
                    continue
                relative = owned
            if mode is not None and stat.S_ISDIR(mode) and relative in directories:
                pending.append(child)
                continue
            if mode is None or not stat.S_ISREG(mode) or relative not in files:
                raise UpgradeError(f"Unexpected runtime entry: {relative}")
            if relative not in locked:
                with child.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != files[relative]:
                    raise UpgradeError(f"Runtime digest mismatch: {relative}")
            seen.add(relative)
    required = files.keys() if uninstall_required is None else uninstall_required
    if missing := required - seen:
        raise UpgradeError(f"Missing runtime entry: {min(missing)}")


def stage_runtime(source: Path, staged: Path, new_files: Mapping[str, str]) -> None:
    """Copy a verified candidate to a fresh staging directory under maintenance lock."""
    source, staged = (Path(os.path.abspath(path)) for path in (source, staged))
    if source == staged or source in staged.parents or staged in source.parents:
        raise UpgradeError("Source and staging directories must be disjoint")
    manifest = _manifest(new_files)
    try:
        for parent in (*reversed(source.parents), *reversed(staged.parents)):
            if not _existing_directory(parent):
                raise UpgradeError(f"Missing runtime parent: {parent}")
        if not _existing_directory(source) or _existing_directory(staged):
            raise UpgradeError("Runtime staging requires a source and an absent destination")
        _verify_tree(source, manifest)
        staged.mkdir()
        for relative in manifest[0]:
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with (source / relative).open("rb") as original, target.open("xb") as copy:
                shutil.copyfileobj(original, copy)
                copy.flush()
                os.fsync(copy.fileno())
        _verify_tree(staged, manifest)
    except OSError as exc:
        raise UpgradeError(f"Runtime staging could not complete: {exc}") from exc


def activate_runtime(
    current: Path,
    staged: Path,
    previous: Path,
    old_files: Mapping[str, str],
    new_files: Mapping[str, str],
) -> UpgradeResult:
    """Activate a verified staged tree, or restore the preceding verified tree.

    All three roots must be distinct siblings. Hold the product's maintenance
    lock across all callers and keep the three paths under installer control.
    An interruption between the two renames is recovered conservatively by
    restoring the previous tree; call again to retry activation. The previous
    tree is retained after success for the caller's broader transaction.
    """
    current, staged, previous = (Path(os.path.abspath(path)) for path in (current, staged, previous))
    paths = (current, staged, previous)
    if any(path.parent != current.parent for path in paths) or len({path.name.casefold() for path in paths}) != 3:
        raise UpgradeError("Runtime directories must be distinct siblings")
    old = _manifest(old_files)
    new = _manifest(new_files)
    try:
        for parent in reversed(current.parents):
            if not _existing_directory(parent):
                raise UpgradeError(f"Missing runtime parent: {parent}")
        state = tuple(_existing_directory(path) for path in paths)
        if state == (True, False, True):
            _verify_tree(previous, old)
            _verify_tree(current, new)
            return UpgradeResult.ALREADY_ACTIVE
        if state == (False, True, True):
            _verify_tree(previous, old)
            previous.rename(current)
            return UpgradeResult.RESTORED_PREVIOUS
        if state != (True, True, False):
            raise UpgradeError("Unexpected runtime swap state; all directories were preserved")
        _verify_tree(current, old)
        _verify_tree(staged, new)
        current.rename(previous)
        try:
            staged.rename(current)
        except OSError as failure:
            try:
                if _existing_directory(current):
                    raise UpgradeError("The runtime destination is no longer empty")
                _verify_tree(previous, old)
                previous.rename(current)
            except (OSError, UpgradeError) as rollback:
                raise UpgradeError(f"Activation failed; recovery required: {rollback}") from failure
            raise UpgradeError("Activation failed; the previous runtime was restored") from failure
        return UpgradeResult.ACTIVATED
    except OSError as exc:
        raise UpgradeError(f"Windows runtime swap could not proceed: {exc}") from exc
