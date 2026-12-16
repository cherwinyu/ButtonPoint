"""Canonical v1 skin manifest, PNG and palette validation."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import unicodedata
import zlib
from dataclasses import dataclass
from pathlib import Path


REGISTRY_PATH = Path(__file__).resolve().parents[1] / "assets" / "skin-spec" / "registry-v1.json"
THEMES = ("light", "dark")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_MESSAGES = {
    "archive": ("Choose a readable ZIP or .clickpilotskin file.", "请选择可读取的 ZIP 或 .clickpilotskin 文件。"),
    "structure": ("Recompress the template as a standard ZIP.", "请将模板重新压缩为标准 ZIP。"),
    "path": ("Fix this path or remove the conflicting entry.", "请修正路径或移除冲突的条目。"),
    "budget": ("Remove unnecessary files or reduce the file size.", "请移除不需要的文件或缩小文件体积。"),
    "nested": ("Remove the archive inside this ZIP.", "请移除 ZIP 内的压缩包。"),
    "crc": ("Re-export the damaged file and recompress the template.", "请重新导出损坏的文件，然后重新压缩模板。"),
    "manifest": ("Restore the original skin.json from the official template.", "请从官方模板恢复原始 skin.json。"),
    "version": ("Use an official template compatible with this ButtonPoint version.", "请使用与当前 ButtonPoint 版本兼容的官方模板。"),
    "no-assets": ("Include at least one base image or valid palette for this platform.", "请加入至少一张本平台的基础图片或有效色卡。"),
    "png": ("Export a static PNG at the original template dimensions.", "请按模板原有画布尺寸导出静态 PNG。"),
    "dimensions": ("Keep the original template canvas size.", "请保留模板原有画布尺寸。"),
    "palette": ("Fix the indicated palette cells using opaque, solid colors with sufficient contrast.", "请将所指色格改为不透明纯色，并确保对比度达标。"),
    "storage": ("Check free space and permissions in ButtonPoint's data folder, then retry.", "请检查 ButtonPoint 数据目录的可用空间和权限，然后重试。"),
    "installed": ("The installed revision is damaged. Import the original ZIP again.", "已安装的资源版本损坏。请重新导入原 ZIP。"),
    "in-use": ("Switch to another skin before removing this one.", "请先切换到其他皮肤，再删除此皮肤。"),
    "visual": ("This skin could not be drawn. Reimport its ZIP or choose another skin.",
               "此皮肤无法正常绘制。请重新导入 ZIP 或选择其他皮肤。"),
    "sync": ("The voice popup did not confirm the change. Retry when the bridge is responsive.", "语音浮层未确认外观切换。请在桥接响应后重试。"),
}


class SkinError(ValueError):
    def __init__(self, code: str, path: str = "", detail: str = ""):
        self.code = code
        self.path = path
        self.detail = detail
        super().__init__(self.display("en"))

    def display(self, language: str) -> str:
        message = _MESSAGES[self.code][language.lower().startswith("zh")]
        return " · ".join(str(part) for part in (message, self.path, self.detail) if part)


@dataclass(frozen=True, slots=True)
class Slot:
    id: str
    path: str
    size: tuple[int, int]
    mode: str
    source_slice: tuple[int, int, int, int]
    insets: tuple[int, int, int, int]
    minimum_size: tuple[int, int]
    fallback: str | None
    optional: bool = False


def registry() -> dict:
    # Small trusted build input. Each consumer captures it once.
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


class Contract:
    def __init__(self, platform: str):
        spec = registry()
        self.format = spec["format"]
        self.version = spec["formatVersion"]
        self.platform = platform
        self.revision = spec["assetContract"][platform]
        self.budget = spec["budgets"]
        self.palette = spec["palette"]
        slots = [
            Slot(
                row["slotId"], row["relativePath"], tuple(row["sourceSizePx"]),
                row["scaleMode"], tuple(row["sourceSlicePx"]), tuple(row["capInsetsLogical"]),
                tuple(row["minimumDisplaySize"]), row["stateFallback"], row.get("optional", False),
            )
            for row in spec["slots"] if row["platform"] == platform
        ]
        self.slots = {slot.path: slot for slot in slots}
        self.by_id = {slot.id: slot for slot in slots}

    def manifest(self, data: bytes, path: str) -> tuple[str, bool, dict[str, str]]:
        manifest = strict_json(data, path)
        if not isinstance(manifest, dict) or manifest.get("format") != self.format:
            raise SkinError("manifest", path)
        version = manifest.get("formatVersion")
        template = manifest.get("templateRevision")
        revisions = manifest.get("assetContract")
        if (
            type(version) is not int or type(template) is not int or template < 1
            or not isinstance(revisions, dict)
            or any(type(revision) is not int or revision < 1 for revision in revisions.values())
        ):
            raise SkinError("manifest", path)
        if version != self.version or revisions.get(self.platform) != self.revision:
            raise SkinError("version", path)
        metadata = self.metadata(manifest.get("metadata", {}), path)
        if self.platform != "windows" or "appearance" not in manifest:
            return "", False, metadata
        appearance = manifest["appearance"]
        if not isinstance(appearance, dict) or not isinstance(appearance.get("windows", {}), dict):
            raise SkinError("manifest", path, "appearance.windows")
        windows = appearance.get("windows", {})
        return (
            self.window_title(windows.get("windowTitle", ""), path),
            self.editorial(windows.get("editorial", False), path),
            metadata,
        )

    @staticmethod
    def metadata(value, path: str, error: str = "manifest") -> dict[str, str]:
        limits = {"name": 80, "author": 80, "version": 32, "description": 280, "source": 160}
        if not isinstance(value, dict):
            raise SkinError(error, path, "metadata")
        result = {}
        for key, text in value.items():
            if (
                key not in limits or not isinstance(text, str) or not text or text != text.strip()
                or "<" in text or ">" in text
                or any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in text)
            ):
                raise SkinError(error, path, f"metadata.{key}")
            normalized = unicodedata.normalize("NFC", text)
            if len(normalized) > limits[key]:
                raise SkinError(error, path, f"metadata.{key}")
            result[key] = normalized
        return result

    @staticmethod
    def editorial(value, path: str, error: str = "manifest") -> bool:
        if type(value) is not bool:
            raise SkinError(error, path, "appearance.windows.editorial")
        return value

    @staticmethod
    def window_title(value, path: str, error: str = "manifest") -> str:
        if (
            not isinstance(value, str) or len(value) > 80 or value != value.strip()
            or any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in value)
        ):
            raise SkinError(error, path, "appearance.windows.windowTitle")
        return unicodedata.normalize("NFC", value)

    def fingerprint(self, hashes: dict[str, str], window_title: str = "", editorial: bool = False) -> str:
        digest = hashlib.sha256(f"clickpilot-skin-v1\n{self.platform}\n{self.revision}\n".encode("ascii"))
        for path, png_sha in sorted(hashes.items()):
            digest.update(f"{path}\t{png_sha}\n".encode("ascii"))
        if window_title:
            digest.update(f"window-title\t{window_title}\n".encode("utf-8"))
        if editorial:
            digest.update(b"editorial-device-page\ttrue\n")
        return digest.hexdigest()

    def validate_png(self, data: bytes, slot: Slot, path: str) -> tuple[bytes, tuple[str, ...]]:
        normalized, palette, _ = self.normalize_png(data, slot, path)
        return normalized, palette

    def normalize_png(self, data: bytes, slot: Slot, path: str) -> tuple[bytes, tuple[str, ...], bool]:
        """Return a new static RGBA PNG and the optional validated palette."""
        from PIL import Image

        pixels_only = _png_for_decode(data, slot, path, self.budget)
        try:
            with Image.open(io.BytesIO(pixels_only), formats=("PNG",)) as image:
                with image.convert("RGBA") as rgba:
                    rgba.info.clear()
                    palette = self._read_palette(rgba, path) if slot.mode == "palette" else ()
                    visible = bool(rgba.getbbox())
                    out = io.BytesIO()
                    rgba.save(out, "PNG", compress_level=3)
        except (OSError, SyntaxError, ValueError) as exc:
            if isinstance(exc, SkinError):
                raise
            raise SkinError("png", path) from exc
        return out.getvalue(), palette, visible

    def _read_palette(self, image, path: str) -> tuple[str, ...]:
        cells = []
        for index, role in enumerate(self.palette["roles"]):
            left = index * 32
            sample = image.getpixel((left, 0))
            crop = image.crop((left, 0, left + 32, 32))
            if sample[3] != 255 or any(low != high for low, high in crop.getextrema()):
                raise SkinError("palette", path, f"#{index + 1} {role}")
            cells.append(sample[:3])
        for pair_group, threshold in (("textPairs", 4.5), ("boundaryPairs", 3.0)):
            for first_index, second_index in self.palette[pair_group]:
                ratio = _contrast(cells[first_index], cells[second_index])
                if ratio < threshold:
                    raise SkinError(
                        "palette", path,
                        f"#{first_index + 1} + #{second_index + 1}: {ratio:.2f}:1 < {threshold}:1",
                    )
        return tuple("#%02x%02x%02x" % color for color in cells)


def strict_json(data: bytes, path: str):
    def pairs(entries):
        obj = dict(entries)
        if len(obj) != len(entries):
            raise ValueError("duplicate key")
        return obj

    def reject_constant(value):
        raise ValueError(value)

    def check_depth(value, depth=0):
        if depth > 16:
            raise ValueError("nesting")
        if isinstance(value, dict):
            for element in value.values():
                check_depth(element, depth + 1)
        if isinstance(value, list):
            for element in value:
                check_depth(element, depth + 1)
    try:
        value = json.loads(
            data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject_constant,
        )
        check_depth(value)
        return value
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise SkinError("manifest", path) from exc


def _contrast(first, second):
    def luminance(color):
        linear = []
        for component in color:
            component /= 255
            linear.append(component / 12.92 if component <= 0.04045 else ((component + 0.055) / 1.055) ** 2.4)
        return sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _png_for_decode(data: bytes, slot: Slot, path: str, budget: dict) -> bytes:
    if len(data) > budget["pngBytes"]:
        raise SkinError("budget", path)
    if len(data) < 45 or data[:8] != PNG_SIGNATURE or data[8:16] != b"\0\0\0\rIHDR":
        raise SkinError("png", path)
    width, height, bits, kind, compression, filtering, interlaced = struct.unpack_from(">IIBBBBB", data, 16)
    if not (0 < width <= budget["pngEdge"] and 0 < height <= budget["pngEdge"] and width * height <= budget["pngPixels"]):
        raise SkinError("budget", path)
    if (width, height) != slot.size:
        required_w, required_h = slot.size
        raise SkinError("dimensions", path, f"{width}×{height} px → {required_w}×{required_h} px")
    admissible = {2: (8, 16), 3: (1, 2, 4, 8), 6: (8, 16)}
    if bits not in admissible.get(kind, ()) or compression or filtering or interlaced not in (0, 1):
        raise SkinError("png", path)
    filtered = bytearray(PNG_SIGNATURE)
    idat = bytearray()
    seen = set()
    end_idat = False
    offset = len(PNG_SIGNATURE)
    view = memoryview(data)
    chunks = 0
    while offset + 12 <= len(data):
        chunks += 1
        if chunks > 8192:
            raise SkinError("budget", path)
        size, name = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + size
        if end > len(data) or not all(65 <= b <= 90 or 97 <= b <= 122 for b in name) or 97 <= name[2] <= 122:
            raise SkinError("png", path)
        body = view[offset + 8:end - 4]
        if zlib.crc32(view[offset + 4:end - 4]) != struct.unpack_from(">I", data, end - 4)[0]:
            raise SkinError("crc", path)
        if name in (b"acTL", b"fcTL", b"fdAT"):
            raise SkinError("png", path, "APNG")
        if name != b"IDAT" and b"IDAT" in seen:
            end_idat = True
        if name == b"IDAT":
            if end_idat or (kind == 3 and b"PLTE" not in seen):
                raise SkinError("png", path)
            idat.extend(body)
        elif name == b"PLTE":
            if (
                name in seen or b"IDAT" in seen or b"tRNS" in seen
                or not 3 <= size <= 768 or size % 3 or (kind == 3 and size // 3 > 1 << bits)
            ):
                raise SkinError("png", path)
            palette_entries = size // 3
        elif name == b"tRNS":
            if (
                name in seen or b"IDAT" in seen or kind == 6
                or (kind == 2 and size != 6)
                or (kind == 3 and (b"PLTE" not in seen or not 1 <= size <= palette_entries))
            ):
                raise SkinError("png", path)
            if kind == 2 and any(sample >= 1 << bits for sample in struct.unpack(">HHH", body)):
                raise SkinError("png", path)
        elif name == b"IHDR":
            if offset != 8:
                raise SkinError("png", path)
        elif name == b"IEND":
            if size or end != len(data) or not idat:
                raise SkinError("png", path)
        elif name[0] < 97:
            raise SkinError("png", path)
        if name in (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"):
            # Pixel data uses the v1 sRGB convention. Discard profiles, text,
            # EXIF and unknown ancillary data before the platform decoder.
            filtered.extend(view[offset:end])
        seen.add(name)
        offset = end
        if name == b"IEND":
            break
    if b"IEND" not in seen:
        raise SkinError("png", path)
    _check_scanlines(
        idat, width, height, bits * {2: 3, 3: 1, 6: 4}[kind], interlaced, path,
        palette_entries if kind == 3 else None,
    )
    return bytes(filtered)


_ADAM7_PASSES = (
    (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
    (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2),
)
_NON_INTERLACED_PASS = ((0, 0, 1, 1),)


def _check_scanlines(idat, width, height, bits_per_pixel, interlaced, path, palette_entries):
    passes = _ADAM7_PASSES if interlaced else _NON_INTERLACED_PASS
    rows = []
    for x, y, x_step, y_step in passes:
        columns = (width - x + x_step - 1) // x_step
        count = (height - y + y_step - 1) // y_step
        if columns > 0 and count > 0:
            rows.append((columns, (columns * bits_per_pixel + 7) // 8 + 1, count))
    expected = sum(stride * count for _, stride, count in rows)
    decoder = zlib.decompressobj()
    try:
        expanded = decoder.decompress(idat, expected + 1)
    except zlib.error as exc:
        raise SkinError("png", path) from exc
    if len(expanded) != expected or not decoder.eof or decoder.unused_data:
        raise SkinError("png", path)
    offset = 0
    for columns, stride, count in rows:
        section_end = offset + stride * count
        if any(filter_type > 4 for filter_type in expanded[offset:section_end:stride]):
            raise SkinError("png", path)
        if palette_entries is not None and palette_entries != 1 << bits_per_pixel:
            _check_indices(memoryview(expanded)[offset:section_end], columns, stride, bits_per_pixel, palette_entries, path)
        offset = section_end


def _check_indices(rows, columns: int, stride: int, bits: int, palette_entries: int, path: str):
    prior_row = bytes(stride - 1)
    for offset in range(0, len(rows), stride):
        kind = rows[offset]
        row = bytearray(rows[offset + 1:offset + stride])
        if kind:
            for index, value in enumerate(row):
                left = row[index - 1] if index else 0
                up = prior_row[index]
                upper_left = prior_row[index - 1] if index else 0
                if kind == 1:
                    predictor = left
                elif kind == 2:
                    predictor = up
                elif kind == 3:
                    predictor = (left + up) // 2
                else:
                    predicted = left + up - upper_left
                    predictor = min((left, up, upper_left), key=lambda x: abs(predicted - x))
                row[index] = (value + predictor) & 255
        mask = (1 << bits) - 1
        for column in range(columns):
            bit_index = column * bits
            color_index = (row[bit_index // 8] >> (8 - bits - bit_index % 8)) & mask
            if color_index >= palette_entries:
                raise SkinError("png", path)
        prior_row = row
