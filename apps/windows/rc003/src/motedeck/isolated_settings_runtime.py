"""Preflight and scope the source-only settings window's test environment."""

from __future__ import annotations

import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import dev_session
from .private_profile import assert_no_links


def checked_root() -> Path:
    root = dev_session.isolated_root()
    source = Path(os.path.abspath(dev_session.__file__))
    try:
        assert_no_links(source)
        assert_no_links(root)
    except OSError as error:
        raise ValueError("无法确认隔离测试目录未被重定向，拒绝启动。") from error
    return root


def validate_request(args: list[str]) -> None:
    inherited = os.environ.get(dev_session.ISOLATED_ENV)
    if inherited not in (None, "1"):
        raise ValueError("隔离测试环境标记无效，拒绝启动。")
    if inherited == "1" or dev_session.ISOLATED_FLAG in args:
        checked_root()


@contextmanager
def settings_environment():
    root = checked_root()
    root.mkdir(parents=True, exist_ok=True)
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                # On Windows DirEntry.stat does not populate st_nlink.
                info = os.stat(entry.path, follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise ValueError("隔离测试数据含符号链接或重解析点，拒绝启动。")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))
                elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("隔离测试数据含非独占的普通文件，拒绝启动。")
    temporary = root / "tmp"
    temporary.mkdir(exist_ok=True)
    scoped = {
        "TEMP": str(temporary),
        "TMP": str(temporary),
        "TMPDIR": str(temporary),
        "QML_DISABLE_DISK_CACHE": "1",
        "RC003_DISABLE_LIVE_INPUT": "1",
    }
    before = {key: os.environ.get(key) for key in scoped}
    old_tempdir = tempfile.tempdir
    try:
        os.environ.update(scoped)
        tempfile.tempdir = str(temporary)
        yield
    finally:
        tempfile.tempdir = old_tempdir
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
