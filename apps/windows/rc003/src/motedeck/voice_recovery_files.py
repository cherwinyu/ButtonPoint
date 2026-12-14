"""Four exclusive PCM recovery slots shared by the writer and expiry sweep."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import time
import struct


MAX_PENDING = 4


def _slots(first):
    yield first
    for index in range(2, MAX_PENDING + 1):
        yield first.with_stem(f"{first.stem}-{index}")


def _reparse(info):
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _safe_directory(path):
    info = path.lstat()
    return stat.S_ISDIR(info.st_mode) and not _reparse(info)


class Reservation:
    def __init__(self, path, handle, lockfile):
        self.path, self.handle, self.lockfile = path, handle, lockfile

    def close(self):
        if self.handle is not None:
            os.close(self.handle)
            self.handle = None
            if os.name != "nt":
                self.lockfile.unlink(missing_ok=True)


def _claim(path):
    lockfile = path.with_suffix(".lock")
    try:
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_TEMPORARY", 0)
        handle = os.open(lockfile, flags, 0o600)
    except (FileExistsError, PermissionError):
        return None
    return Reservation(path, handle, lockfile)


def reserve(first):
    first.parent.mkdir(parents=True, exist_ok=True)
    if not _safe_directory(first.parent):
        return None
    for path in _slots(first):
        if os.path.lexists(path) or os.path.lexists(path.with_suffix(".wav.part")):
            continue
        claim = _claim(path)
        if claim:
            if not os.path.lexists(path) and not os.path.lexists(path.with_suffix(".wav.part")):
                return claim
            claim.close()
    return None


def _expired_file(path, cutoff):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and not _reparse(info) and info.st_mtime <= cutoff


def _is_recovery_wav(path):
    # Every writer, including the original one, emits this exact 44-byte
    # header. Never traverse chunks supplied by an unrelated or broken file.
    with path.open("rb") as stream:
        header = stream.read(44)
        size = os.fstat(stream.fileno()).st_size
    payload = size - 44
    if not 0 < payload <= 120 * 32000 or payload % 2:
        return False
    return header == struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", size - 8, b"WAVE",
                                 b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", payload)


def expire_recordings(first: Path, minutes: int, logger, *, now=None) -> int:
    """Sweep only the four managed names, holding the same writer lock to unlink."""
    cutoff = (time.time() if now is None else now) - minutes * 60
    removed = 0
    try:
        if not _safe_directory(first.parent):
            return 0
    except FileNotFoundError:
        return 0
    except OSError as exc:
        logger.warning("voice_cache expiry_directory_unavailable: %s", exc)
        return 0
    for path in _slots(first):
        part = path.with_suffix(".wav.part")
        try:
            if not (_expired_file(path, cutoff) or _expired_file(part, cutoff)):
                continue
            claim = _claim(path)
            if not claim:
                continue
            try:
                for candidate in (path, part):
                    if _expired_file(candidate, cutoff) and (candidate == part or _is_recovery_wav(path)):
                        candidate.unlink()
                        removed += 1
                        logger.info("voice_cache expired file=%s retention_minutes=%d", candidate.name, minutes)
            finally:
                claim.close()
        except OSError as exc:
            logger.warning("voice_cache expiry_deferred file=%s error=%s", path.name, exc)
    return removed
