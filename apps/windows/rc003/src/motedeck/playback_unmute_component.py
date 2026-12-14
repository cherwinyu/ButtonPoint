"""Offline playback-unmute component: source, manifest, and audited DLL.

End-user launch never downloads or compiles this file. A maintainer rebuilds
it with ``build/rebuild-playback-unmute-sink.py``. The loader accepts only an
absolute path and asks Windows to resolve dependencies from System32.
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

COMPONENT_DLL = "playback_unmute_sink.dll"
COMPONENT_MANIFEST = "playback_unmute_sink.manifest.json"
COMPONENT_SOURCE = "playback_unmute_sink.c"
ABI_VERSION = 1
POINTER_WIDTH = 8
MACHINE_AMD64 = 0x8664
PE32_PLUS = 0x20B
# LOAD_LIBRARY_SEARCH_SYSTEM32. Do not add the DLL directory or the process
# current directory: the component imports KERNEL32.dll only.
LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800
REQUIRED_EXPORTS = frozenset({
    "playback_unmute_sink_abi_version",
    "playback_unmute_sink_pointer_width",
    "playback_unmute_note_mute",
    "playback_unmute_note_dead",
    "playback_unmute_table_create",
    "playback_unmute_table_slot",
    "playback_unmute_table_set_generation",
    "playback_unmute_table_clear_generation",
    "playback_unmute_table_take_pending",
    "playback_unmute_table_take_dead",
    "playback_unmute_table_destroy",
})
ALLOWED_IMPORTS = frozenset({"kernel32.dll"})
ALLOWED_DELAY_IMPORTS = frozenset()


@dataclass(frozen=True)
class ComponentReport:
    ok: bool
    reason: str
    detail: str
    dll_path: Optional[Path] = None

    @property
    def loadable(self) -> bool:
        return bool(self.ok and sys.platform == "win32" and self.dll_path is not None)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def component_directories(package: Path, meipass: str = "") -> tuple[Path, ...]:
    """Known component directories. The process current directory is not one."""

    directories = []
    if meipass:
        directories.append(Path(meipass) / "motedeck")
    directories.append(package)
    if package.name == "motedeck" and package.parent.name == "src":
        product = package.parent.parent
        directories.append(product / "build" / "cython-stage" / "src" / "motedeck")
        directories.append(product / "build")
    return tuple(directories)


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _sections(data: bytes, pe: int, size_optional: int) -> list[tuple[int, int, int, int]]:
    count = _u16(data, pe + 6)
    start = pe + 24 + size_optional
    sections = []
    for index in range(count):
        base = start + index * 40
        if base + 40 > len(data):
            raise ValueError("section header exceeds the file")
        virtual_size = _u32(data, base + 8)
        virtual_address = _u32(data, base + 12)
        raw_size = _u32(data, base + 16)
        raw_pointer = _u32(data, base + 20)
        sections.append((virtual_address, virtual_size, raw_pointer, raw_size))
    return sections


def _rva_to_offset(sections, rva: int, size: int) -> int:
    for virtual_address, virtual_size, raw_pointer, raw_size in sections:
        span = max(virtual_size, raw_size)
        if virtual_address <= rva < virtual_address + span:
            offset = raw_pointer + (rva - virtual_address)
            if offset < 0 or offset + size > raw_pointer + raw_size:
                raise ValueError("rva is outside section raw data")
            return offset
    raise ValueError("rva is not in any section")


def _cstring(data: bytes, offset: int) -> str:
    end = data.find(b"\x00", offset, offset + 260)
    if end < 0:
        raise ValueError("unterminated name")
    return data[offset:end].decode("ascii")


def inspect_pe(data: bytes) -> dict:
    """Read the PE facts the component policy needs. This does not load the DLL."""

    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("not a PE file")
    pe = _u32(data, 0x3C)
    if pe <= 0 or pe + 24 > len(data) or data[pe:pe + 4] != b"PE\x00\x00":
        raise ValueError("missing PE signature")
    machine = _u16(data, pe + 4)
    size_optional = _u16(data, pe + 20)
    optional = pe + 24
    if optional + size_optional > len(data) or size_optional < 112:
        raise ValueError("optional header is truncated")
    magic = _u16(data, optional)
    number = _u32(data, optional + 108)
    directories = []
    for index in range(min(number, 16)):
        slot = optional + 112 + index * 8
        if slot + 8 > optional + size_optional:
            break
        directories.append((_u32(data, slot), _u32(data, slot + 4)))
    while len(directories) < 16:
        directories.append((0, 0))
    sections = _sections(data, pe, size_optional)
    exports = _export_names(data, sections, directories[0])
    imports = _import_dlls(data, sections, directories[1])
    delay_imports = _delay_dlls(data, sections, directories[13])
    return {
        "machine": machine,
        "magic": magic,
        "exports": exports,
        "imports": imports,
        "delay_imports": delay_imports,
        "dll_name": _dll_export_name(data, sections, directories[0]),
    }


def _export_names(data: bytes, sections, directory: tuple[int, int]) -> list[str]:
    rva, size = directory
    if rva == 0 or size < 40:
        return []
    offset = _rva_to_offset(sections, rva, 40)
    count = _u32(data, offset + 24)
    names_rva = _u32(data, offset + 32)
    names = []
    for index in range(count):
        name_rva = _u32(data, _rva_to_offset(sections, names_rva + index * 4, 4))
        names.append(_cstring(data, _rva_to_offset(sections, name_rva, 1)))
    return names


def _dll_export_name(data: bytes, sections, directory: tuple[int, int]) -> str:
    rva, size = directory
    if rva == 0 or size < 40:
        return ""
    offset = _rva_to_offset(sections, rva, 40)
    name_rva = _u32(data, offset + 12)
    return _cstring(data, _rva_to_offset(sections, name_rva, 1))


def _import_dlls(data: bytes, sections, directory: tuple[int, int]) -> list[str]:
    rva, size = directory
    if rva == 0 or size == 0:
        return []
    names = []
    cursor = _rva_to_offset(sections, rva, 20)
    while True:
        if cursor + 20 > len(data):
            raise ValueError("import directory exceeds the file")
        name_rva = _u32(data, cursor + 12)
        if name_rva == 0 and data[cursor:cursor + 20] == b"\x00" * 20:
            break
        names.append(_cstring(data, _rva_to_offset(sections, name_rva, 1)))
        cursor += 20
    return names


def _delay_dlls(data: bytes, sections, directory: tuple[int, int]) -> list[str]:
    rva, size = directory
    if rva == 0 or size == 0:
        return []
    names = []
    cursor = _rva_to_offset(sections, rva, 32)
    while True:
        if cursor + 32 > len(data):
            raise ValueError("delay import directory exceeds the file")
        if data[cursor:cursor + 32] == b"\x00" * 32:
            break
        name_rva = _u32(data, cursor + 4)
        names.append(_cstring(data, _rva_to_offset(sections, name_rva, 1)))
        cursor += 32
    return names


def policy_failures(info: dict, manifest: dict) -> list[str]:
    failures = []
    if info.get("machine") != MACHINE_AMD64 or info.get("magic") != PE32_PLUS:
        failures.append("arch")
    if manifest.get("abi_version") != ABI_VERSION or manifest.get("pointer_width") != POINTER_WIDTH:
        failures.append("abi")
    exports = set(info.get("exports") or [])
    if not REQUIRED_EXPORTS.issubset(exports):
        failures.append("export")
    imports = {name.casefold() for name in info.get("imports") or []}
    if not imports or not imports.issubset(ALLOWED_IMPORTS):
        failures.append("import")
    delay = {name.casefold() for name in info.get("delay_imports") or []}
    if not delay.issubset(ALLOWED_DELAY_IMPORTS) or delay:
        failures.append("delay_import")
    if info.get("dll_name", "").casefold() != COMPONENT_DLL.casefold():
        failures.append("export")
    return failures


def _read_manifest(path: Path) -> tuple[Optional[dict], str]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "manifest"
    if not isinstance(value, dict):
        return None, "manifest"
    return value, ""


def evaluate_directory(directory: Path) -> ComponentReport:
    dll = directory / COMPONENT_DLL
    manifest_path = directory / COMPONENT_MANIFEST
    source = directory / COMPONENT_SOURCE
    if not dll.is_file() or not manifest_path.is_file() or not source.is_file():
        return ComponentReport(False, "missing", f"component files are incomplete in {directory.name}")
    manifest, reason = _read_manifest(manifest_path)
    if manifest is None:
        return ComponentReport(False, reason, "component manifest is unreadable", dll)
    try:
        dll_hash = sha256_file(dll)
        source_hash = sha256_file(source)
    except OSError as exc:
        return ComponentReport(False, "missing", exc.__class__.__name__, dll)
    if dll_hash != manifest.get("dll_sha256"):
        return ComponentReport(False, "tampered", "dll sha256 does not match the manifest", dll)
    if source_hash != manifest.get("source_sha256"):
        return ComponentReport(False, "source_mismatch", "source sha256 does not match the manifest", dll)
    try:
        info = inspect_pe(dll.read_bytes())
    except (ValueError, struct.error) as exc:
        return ComponentReport(False, "pe", str(exc), dll)
    failures = policy_failures(info, manifest)
    if failures:
        return ComponentReport(False, failures[0], "component PE policy rejected the dll", dll)
    return ComponentReport(True, "ok", "component verified", dll.resolve())


def describe_capability(package: Optional[Path] = None) -> ComponentReport:
    """Assess the first existing component directory and do not skip a bad file."""

    if package is None:
        package = Path(__file__).resolve().parent
    meipass = getattr(sys, "_MEIPASS", "")
    seen = False
    for directory in component_directories(package, meipass):
        if not (directory / COMPONENT_DLL).is_file() and not (directory / COMPONENT_MANIFEST).is_file():
            continue
        seen = True
        return evaluate_directory(directory)
    if not seen:
        return ComponentReport(False, "missing", "playback unmute component is not installed")
    return ComponentReport(False, "missing", "playback unmute component is not installed")


def health_text(report: Optional[ComponentReport] = None) -> str:
    """Preference, component health, and per-attempt result are different facts."""

    current = report if report is not None else describe_capability()
    if current.ok and current.loadable:
        return (
            "组件已核对且可以加载。开关只保存偏好；这一次有没有恢复播放，"
            "要看按住热键发出之后的结果。"
        )
    if current.ok:
        return (
            "组件已核对，当前环境没有加载它。开关只保存偏好，"
            "不表示已经恢复播放。"
        )
    return (
        "组件缺失或校验失败，不会恢复播放。开关只保存偏好，"
        "不表示功能可用。"
    )


def open_library(path: Path):
    """Load one verified DLL by absolute path, with System32 dependency search."""

    absolute = Path(path)
    if not absolute.is_absolute():
        raise OSError("playback unmute sink path must be absolute")
    report = evaluate_directory(absolute.parent)
    if not report.ok or report.dll_path is None or report.dll_path != absolute.resolve():
        raise OSError(report.detail or report.reason)
    if sys.platform != "win32":
        raise OSError("playback unmute sink is not loadable on this host")
    import ctypes
    return ctypes.WinDLL(str(absolute), winmode=LOAD_LIBRARY_SEARCH_SYSTEM32)
