# Copyright (C) 2026 MoteDeck contributors
# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""Isolation for this private MoteDeck build.

Upstream unit tests keep the official config and mutex names until
``activate()`` runs. The desktop entry point turns isolation on for the
real process so this build cannot write ``%LOCALAPPDATA%\\RemoteMic`` or
take the official single-instance mutex.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path
from typing import Callable, Optional

OFFICIAL_APP_ID = "RemoteMic"
OFFICIAL_PRODUCT_ID = "RC003"
CONFIG_APP_ID = "ClickPilot"
CONFIG_PRODUCT_ID = ""
LEGACY_CONFIG_ROOT_SEGMENTS = ("MoteDeckMouseControlPrivate", "RC003")
CONFIG_MIGRATION_MARKER = ".clickpilot-private-migration-v1"
_MIGRATION_COMPLETE = b"private-config-v1\n"
_RUNTIME_FILENAMES = frozenset({"vokie-bridge.json"})
STARTUP_VALUE_NAME = "MoteDeckMouseControlPrivate"
OFFICIAL_STARTUP_VALUE_NAME = "RemoteMicRC003"
OFFICIAL_BRIDGE_MUTEX = r"Local\RemoteMicRC003_BridgeInstance"
OFFICIAL_SETTINGS_MUTEX = r"Local\RemoteMicRC003_SettingsInstance"
IMPORTED_FILENAMES = ("config.json", "key_bindings.json")

_BLE_UNKNOWN = (
    "无法确认上游官方版本是否正在占用遥控器，已拒绝启动，"
    "避免两个程序同时连接蓝牙。"
)
_BLE_BUSY = (
    "上游官方版本正在运行。本私有构建不会结束它，也不会同时连接遥控器。"
    "请先从通知区域完全退出官方版。"
)

_active = False


def is_active() -> bool:
    return _active


def activate() -> None:
    global _active
    _active = True


def deactivate() -> None:
    global _active
    _active = False


def config_root_for_base(base: str) -> Path:
    return Path(base) / CONFIG_APP_ID / CONFIG_PRODUCT_ID


def legacy_config_root_for_base(base: str) -> Path:
    return Path(base).joinpath(*LEGACY_CONFIG_ROOT_SEGMENTS)


def official_config_roots(base: str) -> tuple[Path, Path]:
    """Read-only candidates for an explicitly requested official import."""
    return Path(base) / "MoteDeck", Path(base) / OFFICIAL_APP_ID / OFFICIAL_PRODUCT_ID


def official_config_root(base: str) -> Path:
    current, legacy = official_config_roots(base)
    return current if current.is_dir() else legacy


def assert_no_links(path: Path) -> None:
    """Reject symlinks and Windows reparse points, including all ancestors.

    This is a local-data guard, not a sandbox against a same-user attacker
    concurrently replacing directory entries after the checks.
    """
    path = Path(os.path.abspath(path))
    for candidate in (*reversed(path.parents), path):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise OSError("配置路径含符号链接或重解析点，已停止操作。")


def _copy_missing_file(source: Path, destination: Path) -> None:
    assert_no_links(source)
    assert_no_links(destination)
    if destination.exists():
        if not destination.is_file():
            raise OSError("配置迁移目标类型冲突。")
        return
    before = source.stat()
    if not stat.S_ISREG(before.st_mode):
        raise OSError("配置迁移只接受普通文件。")
    data = source.read_bytes()
    after = source.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise OSError("迁移源在读取期间发生变化，请重试。")
    try:
        _publish_missing_file(destination, data)
    except FileExistsError:
        assert_no_links(destination)
        if not destination.is_file():
            raise OSError("配置迁移目标类型冲突。")


def _publish_missing_file(destination: Path, data: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    assert_no_links(destination.parent)
    fd, temporary_name = tempfile.mkstemp(prefix=".buttonpoint-copy-", dir=destination.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        assert_no_links(destination)
        # Publish only a fully written file, without overriding another writer.
        os.link(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _verify_migration_marker(marker: Path) -> None:
    assert_no_links(marker)
    if not marker.is_file():
        raise OSError("配置迁移标记类型错误。")
    # Older versions used a text stream and wrote CRLF on Windows.
    with marker.open("rb") as stream:
        data = stream.read(len(_MIGRATION_COMPLETE) + 2)
    if data not in (_MIGRATION_COMPLETE, b"private-config-v1\r\n"):
        raise OSError("配置迁移标记内容不完整，已停止迁移。")


def migrate_private_config(base: str) -> Path:
    """Copy only the old private tree, retaining it for rollback/retry.

    Errors propagate: callers must not start with partially migrated settings.
    Completion is recorded only after every eligible entry succeeds. A failed
    pass can safely retry because publication never overwrites existing files.
    """
    root = config_root_for_base(base)
    old = legacy_config_root_for_base(base)
    assert_no_links(root)
    assert_no_links(old)
    marker = root / CONFIG_MIGRATION_MARKER
    assert_no_links(marker)
    if marker.exists():
        _verify_migration_marker(marker)
        return root
    if not old.exists():
        return root
    if not old.is_dir():
        raise OSError("旧私有配置路径不是目录。")

    def copy_tree(source: Path, destination: Path) -> None:
        assert_no_links(source)
        assert_no_links(destination)
        destination.mkdir(parents=True, exist_ok=True)
        for child in sorted(source.iterdir()):
            assert_no_links(child)
            target = destination / child.name
            if child.name in _RUNTIME_FILENAMES or child.name == CONFIG_MIGRATION_MARKER:
                continue
            if child.is_dir():
                copy_tree(child, target)
            else:
                _copy_missing_file(child, target)

    copy_tree(old, root)
    try:
        _publish_missing_file(marker, _MIGRATION_COMPLETE)
    except FileExistsError:
        # Both callers completed the copy. Accept the winning marker only if
        # it is readable and contains the complete record.
        _verify_migration_marker(marker)
    return root


def official_ble_block_reason(probe: Callable[[], bool]) -> Optional[str]:
    """Return a user-facing refusal, or None when the bridge may start.

    A probe that cannot prove the official app is absent fails closed.
    """

    if not is_active():
        return None
    try:
        running = bool(probe())
    except OSError:
        return _BLE_UNKNOWN
    except Exception as exc:
        if exc.__class__.__name__ != "SingleInstanceUnavailableError":
            raise
        return _BLE_UNKNOWN
    if running:
        return _BLE_BUSY
    return None


def import_official_config(official_root: Path, private_root: Path) -> list[str]:
    """Copy official JSON into the private root. Never writes ``official_root``."""

    official_root = Path(official_root)
    private_root = Path(private_root)
    assert_no_links(official_root)
    assert_no_links(private_root)
    if official_root.resolve() == private_root.resolve():
        raise ValueError("官方配置目录和私有目录不能是同一路径。")
    private_root.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for name in IMPORTED_FILENAMES:
        source = official_root / name
        assert_no_links(source)
        if not source.is_file():
            continue
        data = source.read_bytes()
        if official_root.joinpath(name).read_bytes() != data:
            raise OSError("官方配置在读取过程中发生了变化，已中止导入。")
        destination = private_root / name
        _replace_with_backup(destination, data)
        if source.read_bytes() != data:
            raise OSError("导入改动了官方配置，这是不允许的。")
        copied.append(name)
    if not copied:
        raise FileNotFoundError("官方配置目录里没有可导入的 config.json 或 key_bindings.json。")
    return copied


def _replace_with_backup(path: Path, data: bytes) -> None:
    assert_no_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = Path(str(path) + ".bak")
        temporary_backup = Path(str(backup) + ".tmp")
        assert_no_links(backup)
        assert_no_links(temporary_backup)
        temporary_backup.write_bytes(path.read_bytes())
        os.replace(temporary_backup, backup)
    temporary = Path(str(path) + ".tmp")
    assert_no_links(temporary)
    temporary.write_bytes(data)
    os.replace(temporary, path)
