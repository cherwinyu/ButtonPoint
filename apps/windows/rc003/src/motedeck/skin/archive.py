"""Read untrusted skin ZIPs without extracting paths from the archive."""

from __future__ import annotations

import hashlib
import re
import stat
import struct
import unicodedata
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .contract import Contract, SkinError, THEMES


_END = struct.Struct("<4s4H2IH")
_CENTRAL = struct.Struct("<4s6H3I5H2I")
_LOCAL = struct.Struct("<4s5H3I2H")
_BLOCK = 64 * 1024
_FORBIDDEN = frozenset('<>:"\\|?*')
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$)\Z")
_JUNK = frozenset({".ds_store", "thumbs.db", "desktop.ini", "__macosx"})
_NESTED_EXTENSIONS = frozenset({
    ".zip", ".clickpilotskin", ".7z", ".rar", ".gz", ".tgz", ".tar", ".xz", ".bz2",
    ".apk", ".jar", ".deltaskin", ".osk", ".wsz", ".aseprite-extension", ".zst",
})
_NESTED_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")


@dataclass(slots=True)
class _Entry:
    path: str
    raw_name: bytes
    is_dir: bool
    flags: int
    method: int
    crc: int
    compressed: int
    size: int
    header: int
    data: int = 0


@dataclass(frozen=True, slots=True)
class ValidatedRevision:
    fingerprint: str
    hashes: dict[str, str]
    original_hashes: dict[str, str]
    palettes: dict[str, tuple[str, ...]]
    missing: tuple[str, ...]
    orphaned: tuple[str, ...]
    invisible: tuple[str, ...]
    size: int
    window_title: str = ""
    editorial: bool = False
    metadata: dict[str, str] = field(default_factory=dict)


def _fold(name: str) -> str:
    normalized = unicodedata.normalize("NFC", name)
    return unicodedata.normalize("NFC", normalized.upper().lower())


def _path(raw: bytes, flags: int) -> tuple[str, bool]:
    if not 0 < len(raw) <= 2048:
        raise SkinError("path")
    try:
        name = raw.decode("utf-8" if flags & 0x800 else "cp437")
    except UnicodeError as exc:
        raise SkinError("path") from exc
    # Do not echo control characters from the archive into the UI.
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in name):
        raise SkinError("path")
    is_dir = name.endswith("/")
    components = name.removesuffix("/").split("/")
    if len(components) > 32:
        raise SkinError("path", name)
    for part in components:
        if (
            not part or part in {".", ".."} or part.startswith(" ") or part.endswith((" ", "."))
            or _FORBIDDEN.intersection(part)
            or _RESERVED.fullmatch(_fold(part.partition(".")[0].rstrip(" ")))
        ):
            raise SkinError("path", name)
    return _fold("/".join(components)), is_dir


def _ignore(path: str) -> bool:
    return any(part in _JUNK for part in path.split("/"))


def _read_exact(stream, count: int) -> bytes:
    data = stream.read(count)
    if len(data) != count:
        raise SkinError("structure")
    return data


def _extras(extra: bytes, path: str) -> None:
    offset = 0
    while offset < len(extra):
        if offset + 4 > len(extra):
            raise SkinError("structure", path)
        field, size = struct.unpack_from("<HH", extra, offset)
        offset += 4 + size
        if offset > len(extra) or field in (0x0001, 0x756e) or (field == 0x000d and size > 12):
            raise SkinError("structure", path)


def _end_record(stream, size: int) -> tuple[int, int, int]:
    length = min(size, _END.size + 0xffff)
    stream.seek(size - length)
    tail = _read_exact(stream, length)
    offset = len(tail)
    while True:
        offset = tail.rfind(b"PK\x05\x06", 0, offset)
        if offset < 0:
            raise SkinError("structure")
        if offset + _END.size > len(tail):
            continue
        _, disk, central_disk, disk_entries, count, central_size, central, comment = _END.unpack_from(tail, offset)
        if offset + _END.size + comment == len(tail):
            break
    actual_offset = size - length + offset
    if disk or central_disk or disk_entries != count or central + central_size != actual_offset:
        raise SkinError("structure")
    return count, central, actual_offset


def _central_directory(stream, size: int, budget: dict) -> list[_Entry]:
    count, central, central_end = _end_record(stream, size)
    if count > budget["entries"]:
        raise SkinError("budget")
    stream.seek(central)
    entries = {}
    ancestors = set()
    total = 0
    for _ in range(count):
        fields = _CENTRAL.unpack(_read_exact(stream, _CENTRAL.size))
        (
            signature, made, _need, flags, method, _time, _date, crc, compressed, length,
            name_len, extra_len, comment_len, disk, _internal, external, header,
        ) = fields
        if (
            signature != b"PK\x01\x02" or disk or flags & ~0x080e or method not in {0, 8}
            or (method == 0 and (flags & 0x06 or compressed != length))
            or header >= central or compressed > central
        ):
            raise SkinError("structure")
        if not 0 < name_len <= 2048:
            raise SkinError("path")
        raw = _read_exact(stream, name_len)
        path, directory = _path(raw, flags)
        _extras(_read_exact(stream, extra_len), path)
        _read_exact(stream, comment_len)
        unix_type = stat.S_IFMT(external >> 16) if made >> 8 == 3 else 0
        supported = stat.S_IFDIR if directory else stat.S_IFREG
        dos_directory = external & 0x10
        reparse = external & 0x400
        if unix_type not in (0, supported) or reparse or (dos_directory and not directory):
            raise SkinError("path", path)
        if directory and length:
            raise SkinError("structure", path)
        if path in entries or (not directory and path in ancestors):
            raise SkinError("path", path)
        parent = path
        while "/" in parent:
            parent = parent.rsplit("/", 1)[0]
            if parent in entries and not entries[parent].is_dir:
                raise SkinError("path", path)
            ancestors.add(parent)
        total += length
        if total > budget["totalBytes"] or length > max(1, compressed) * budget["ratio"]:
            raise SkinError("budget", path)
        entries[path] = _Entry(path, raw, directory, flags, method, crc, compressed, length, header)
    if stream.tell() != central_end:
        raise SkinError("structure")
    _check_local_records(stream, list(entries.values()), central)
    return list(entries.values())


def _check_local_records(stream, entries: list[_Entry], central: int):
    expected_offset = 0
    for entry in sorted(entries, key=lambda item: item.header):
        if entry.header != expected_offset:
            raise SkinError("structure", entry.path)
        stream.seek(entry.header)
        signature, _need, flags, method, _, _, crc, compressed, size, name_len, extra_len = _LOCAL.unpack(
            _read_exact(stream, _LOCAL.size)
        )
        values = (entry.crc, entry.compressed, entry.size)
        local_values = (crc, compressed, size)
        descriptor = bool(entry.flags & 8)
        if (
            signature != b"PK\x03\x04" or flags != entry.flags or method != entry.method
            or name_len != len(entry.raw_name) or _read_exact(stream, name_len) != entry.raw_name
            or (local_values != values and (not descriptor or local_values != (0, 0, 0)))
        ):
            raise SkinError("structure", entry.path)
        _extras(_read_exact(stream, extra_len), entry.path)
        entry.data = stream.tell()
        expected_offset = entry.data + entry.compressed
        if expected_offset > central:
            raise SkinError("structure", entry.path)
        if descriptor:
            stream.seek(expected_offset)
            first = _read_exact(stream, 4)
            data = _read_exact(stream, 12) if first == b"PK\x07\x08" else first + _read_exact(stream, 8)
            if struct.unpack("<3I", data) != values:
                raise SkinError("structure", entry.path)
            expected_offset = stream.tell()
    if expected_offset != central:
        raise SkinError("structure")


def _stream_entry(stream, entry: _Entry, limit: int, retain: bool) -> bytes:
    stream.seek(entry.data)
    length = 0
    crc = 0
    result = bytearray()

    def consume(block):
        nonlocal length, crc
        length += len(block)
        if length > entry.size or length > limit:
            raise SkinError("budget", entry.path)
        crc = zlib.crc32(block, crc)
        if retain:
            result.extend(block)
        elif len(result) < 8:
            result.extend(block[:8 - len(result)])

    remaining = entry.compressed
    inflater = zlib.decompressobj(-15) if entry.method == 8 else None
    try:
        while remaining:
            block = _read_exact(stream, min(_BLOCK, remaining))
            remaining -= len(block)
            if inflater is None:
                consume(block)
                continue
            while block:
                consume(inflater.decompress(block, _BLOCK))
                if inflater.unused_data:
                    raise SkinError("structure", entry.path)
                block = inflater.unconsumed_tail
        if inflater is not None:
            while not inflater.eof:
                block = inflater.decompress(b"", _BLOCK)
                if not block:
                    raise SkinError("structure", entry.path)
                consume(block)
    except zlib.error as exc:
        raise SkinError("structure", entry.path) from exc
    if length != entry.size or crc != entry.crc:
        raise SkinError("crc", entry.path)
    return bytes(result)


def validate_archive(archive: Path, destination: Path, contract: Contract) -> ValidatedRevision:
    """Validate the full ZIP and write only normalized local PNGs into private staging."""
    if archive.suffix.lower() not in {".zip", ".clickpilotskin"}:
        raise SkinError("archive", archive.name)
    try:
        stream = archive.open("rb")
    except OSError as exc:
        raise SkinError("archive", archive.name) from exc
    with stream:
        stream.seek(0, 2)
        size = stream.tell()
        if size > contract.budget["archiveBytes"]:
            raise SkinError("budget", archive.name)
        entries = _central_directory(stream, size, contract.budget)
        return _read_package(stream, entries, destination, contract)


def _read_package(stream, entries: list[_Entry], destination: Path, contract: Contract) -> ValidatedRevision:
    manifests = [entry for entry in entries if not _ignore(entry.path) and entry.path.split("/")[-1] == "skin.json"]
    if len(manifests) != 1 or manifests[0].is_dir or manifests[0].path.count("/") > 1:
        raise SkinError("manifest")
    manifest = manifests[0]
    root = manifest.path.removesuffix("skin.json")
    for entry in entries:
        if root and not (
            _ignore(entry.path) or entry.path.startswith(root) or (entry.is_dir and entry.path == root[:-1])
        ):
            raise SkinError("structure", entry.path)
    if manifest.size > contract.budget["jsonBytes"]:
        raise SkinError("budget", manifest.path)
    title, editorial, metadata = contract.manifest(
        _stream_entry(stream, manifest, contract.budget["jsonBytes"], retain=True), manifest.path,
    )

    allowed = {
        f"{root}{contract.platform}/{theme}/{slot.path}": (f"{theme}/{slot.path}", slot)
        for theme in THEMES for slot in contract.slots.values()
    }
    present = {entry.path for entry in entries if not entry.is_dir}
    decoded_bytes = 0
    installed_bytes = 0
    hashes = {}
    originals = {}
    palettes = {}
    orphaned = []
    invisible = []
    for entry in entries:
        if entry is manifest:
            continue
        known = None if entry.is_dir else allowed.get(entry.path)
        if not entry.is_dir and PurePosixPath(entry.path).suffix in _NESTED_EXTENSIONS:
            raise SkinError("nested", entry.path)
        max_bytes = contract.budget["pngBytes"] if known else contract.budget["totalBytes"]
        if entry.size > max_bytes:
            raise SkinError("budget", entry.path)
        data = _stream_entry(stream, entry, max_bytes, retain=known is not None)
        if data.startswith(_NESTED_MAGIC):
            raise SkinError("nested", entry.path)
        if known is None:
            continue
        relative_path, slot = known
        theme = relative_path.split("/", 1)[0]
        decoded_bytes += 4 * slot.size[0] * slot.size[1]
        if decoded_bytes > contract.budget["decodedBytes"]:
            raise SkinError("budget", entry.path)
        normalized, palette, visible = contract.normalize_png(data, slot, entry.path)
        if slot.fallback and f"{root}{contract.platform}/{theme}/{slot.fallback}" not in present:
            orphaned.append(relative_path)
            continue
        target = destination / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(normalized)
            output.flush()
        hashes[relative_path] = hashlib.sha256(normalized).hexdigest()
        originals[relative_path] = hashlib.sha256(data).hexdigest()
        installed_bytes += len(normalized)
        if not visible:
            invisible.append(relative_path)
        if palette:
            palettes[theme] = palette
    if not hashes and not title:
        raise SkinError("no-assets", contract.platform)
    missing = tuple(sorted(
        f"{theme}/{slot.path}"
        for theme in THEMES for slot in contract.slots.values()
        if slot.mode != "palette" and not slot.optional and f"{theme}/{slot.path}" not in hashes
    ))
    return ValidatedRevision(
        contract.fingerprint(originals, title, editorial), hashes, originals, palettes, missing, tuple(sorted(orphaned)),
        tuple(sorted(invisible)), installed_bytes, title, editorial, metadata,
    )
