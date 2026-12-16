"""Per-user advisory instance locks. Lock files are never unlinked while live."""

from __future__ import annotations
import hashlib
import os
from pathlib import Path
import stat


def runtime_dir():
    base = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/clickpilot-{os.getuid()}"))
    if not base.is_absolute():
        raise OSError("XDG_RUNTIME_DIR must be absolute")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = base.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError("unsafe runtime directory")
    target = base / "clickpilot"
    target.mkdir(mode=0o700, exist_ok=True)
    st = target.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError("unsafe ButtonPoint runtime directory")
    return target


def _open(name):
    import fcntl

    path = runtime_dir() / (hashlib.sha256(name.encode()).hexdigest() + ".lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        os.close(fd)
        raise PermissionError("unsafe instance lock")
    if fd < 3:
        duplicate = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)
        os.close(fd)
        fd = duplicate
    return fd


def create(name):
    import fcntl
    from .single_instance import MutexCreationResult

    fd = _open(name)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return MutexCreationResult(fd, 183)
    except BaseException:
        os.close(fd)
        raise
    return MutexCreationResult(fd, 0)


def query(name):
    import fcntl
    from .single_instance import MutexOpenResult

    fd = _open(name)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return MutexOpenResult(fd, 0)
    except BaseException:
        os.close(fd)
        raise
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
    return MutexOpenResult(0, 2)


def release(fd):
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_UN)
    return True


def close(fd):
    os.close(fd)
    return True
