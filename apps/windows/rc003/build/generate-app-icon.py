"""Pack the approved transparent tray PNGs into Windows icons.

The 16/24/32 masters are pixel-aligned artwork. This script does not redraw
the figure and does not put a white plate behind it. Sizes without an
approved file (20 and 40) are nearest-neighbor copies of the closest larger
approved size so a badge stem is not blurred away.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import struct

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter


ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
APPROVED_SIZES = (16, 24, 32, 48, 64, 128, 256)

# Output stem -> approved artwork in assets/icons/sized/.
VARIANT_BY_STEM = {
    "remote-mic": "normal-light",
    "remote-mic-on-dark": "normal-dark",
    "remote-mic-connected": "normal-light",
    "remote-mic-connected-on-dark": "normal-dark",
    "remote-mic-stopped": "normal-light",
    "remote-mic-stopped-on-dark": "normal-dark",
    "remote-mic-tray": "normal-light",
    "remote-mic-tray-on-dark": "normal-dark",
    "remote-mic-recording": "normal-light",
    "remote-mic-recording-on-dark": "normal-dark",
    "remote-mic-error": "error-light-mid",
    "remote-mic-error-on-dark": "error-dark-mid",
    "remote-mic-paused": "paused-light-mid",
    "remote-mic-paused-on-dark": "paused-dark-mid",
}


def _png_bytes(image: QImage) -> bytes:
    payload = QByteArray()
    buffer = QBuffer(payload)
    if not buffer.open(QIODevice.WriteOnly) or not image.save(buffer, "PNG"):
        raise RuntimeError("could not render application icon")
    buffer.close()
    return bytes(payload)


def _smooth_png(source: QImage, size: int) -> bytes:
    scaled = source.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.drawImage((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    painter.end()
    return _png_bytes(image)


def _render_png(source: QImage, size: int, badge: str | None = None) -> bytes:
    """Installer artwork only. Tray slots use the approved sized PNGs."""

    del badge
    return _smooth_png(source, size)


def _nearest_png(source_path: Path, size: int) -> bytes:
    source = QImage(str(source_path))
    if source.isNull():
        raise ValueError(f"invalid PNG icon: {source_path}")
    scaled = source.scaled(size, size, Qt.IgnoreAspectRatio, Qt.FastTransformation)
    return _png_bytes(scaled)


def _approved_source(png_path: Path, size: int) -> Path:
    variant = VARIANT_BY_STEM.get(png_path.stem)
    if variant is None:
        raise ValueError(f"no approved artwork for {png_path.name}")
    exact = png_path.parent / "sized" / f"{variant}-{size}.png"
    if exact.is_file():
        return exact
    larger = [item for item in APPROVED_SIZES if item >= size]
    chosen = larger[0] if larger else APPROVED_SIZES[-1]
    fallback = png_path.parent / "sized" / f"{variant}-{chosen}.png"
    if not fallback.is_file():
        raise ValueError(f"missing approved size for {variant}")
    return fallback


def _payload_for_size(png_path: Path, size: int) -> bytes:
    source = _approved_source(png_path, size)
    if source.stem.endswith(f"-{size}"):
        return source.read_bytes()
    return _nearest_png(source, size)


def _badge_mask(image: QImage) -> list[list[bool]]:
    """Red/orange badge disk, dilated so the white symbol stays put."""

    width, height = image.width(), image.height()
    seeds = [[False] * width for _ in range(height)]
    for y in range(height):
        for x in range(width):
            color = image.pixelColor(x, y)
            if color.alpha() < 128:
                continue
            red, green, blue = color.red(), color.green(), color.blue()
            if max(red, green, blue) - min(red, green, blue) > 80 and red > 160 and green < 190:
                seeds[y][x] = True
    mask = [[False] * width for _ in range(height)]
    for y in range(height):
        for x in range(width):
            if not seeds[y][x]:
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    yy, xx = y + dy, x + dx
                    if 0 <= yy < height and 0 <= xx < width:
                        mask[yy][xx] = True
    return mask


def _figure_bounds(image: QImage, mask: list[list[bool]]) -> tuple[int, int, int, int] | None:
    min_x, min_y = image.width(), image.height()
    max_x, max_y = -1, -1
    for y in range(image.height()):
        for x in range(image.width()):
            if mask[y][x]:
                continue
            if image.pixelColor(x, y).alpha() < 128:
                continue
            min_x = min(min_x, x)
            min_y = min(min_y, y)
            max_x = max(max_x, x)
            max_y = max(max_y, y)
    if max_x < min_x:
        return None
    return min_x, min_y, max_x + 1, max_y + 1


def _largest_uniform_target(src_w: int, src_h: int, canvas: int) -> tuple[int, int] | None:
    """Largest nearly-uniform growth that keeps at least one transparent pixel on each side."""

    best: tuple[int, int, int] | None = None
    for target_w in range(src_w, canvas - 1):
        for target_h in range(src_h, canvas + 1):
            if target_w > canvas - 2 or target_h > canvas:
                continue
            scale_x = target_w / src_w
            scale_y = target_h / src_h
            if scale_x <= 1 or scale_y <= 1:
                continue
            if max(scale_x, scale_y) / min(scale_x, scale_y) > 1.025:
                continue
            area = target_w * target_h
            if best is None or area > best[0]:
                best = (area, target_w, target_h)
    if best is None:
        return None
    return best[1], best[2]


def _same_pixels(left: QImage, right: QImage) -> bool:
    if left.width() != right.width() or left.height() != right.height():
        return False
    left = left.convertToFormat(QImage.Format_ARGB32)
    right = right.convertToFormat(QImage.Format_ARGB32)
    for y in range(left.height()):
        for x in range(left.width()):
            if left.pixel(x, y) != right.pixel(x, y):
                return False
    return True


def tighten_small_icon(image: QImage) -> QImage:
    """Scale the existing silhouette into spare transparent margin.

    16, 24 and 32 are handled from their own pixels. The badge disk and its
    white mark are copied back unchanged. A second call is a no-op once the
    figure already fills that budget.
    """

    if image.width() != image.height() or image.width() not in (16, 24, 32):
        return image
    source = image.convertToFormat(QImage.Format_ARGB32)
    mask = _badge_mask(source)
    bounds = _figure_bounds(source, mask)
    if bounds is None:
        return image
    left, top, right, bottom = bounds
    src_w, src_h = right - left, bottom - top
    target = _largest_uniform_target(src_w, src_h, source.width())
    if target is None:
        return image
    target_w, target_h = target
    cropped = source.copy(left, top, src_w, src_h)
    for y in range(src_h):
        for x in range(src_w):
            if mask[top + y][left + x]:
                cropped.setPixelColor(x, y, Qt.transparent)
    scaled = cropped.scaled(target_w, target_h, Qt.IgnoreAspectRatio, Qt.FastTransformation)
    out = QImage(source.size(), QImage.Format_ARGB32)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.drawImage((source.width() - target_w) // 2, (source.height() - target_h) // 2, scaled)
    painter.end()
    for y in range(source.height()):
        for x in range(source.width()):
            if mask[y][x]:
                out.setPixelColor(x, y, source.pixelColor(x, y))
    return out


def write_if_changed(path: Path, content: bytes) -> None:
    if path.is_file() and path.read_bytes() == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def build_ico(png_path: Path) -> bytes:
    source = QImage(str(png_path))
    if source.isNull():
        raise ValueError(f"invalid PNG icon: {png_path}")
    images = [(size, _payload_for_size(png_path, size)) for size in ICON_SIZES]
    offset = 6 + 16 * len(images)
    entries = []
    payloads = []
    for size, payload in images:
        dimension = 0 if size == 256 else size
        entries.append(
            struct.pack(
                "<BBBBHHII",
                dimension,
                dimension,
                0,
                0,
                1,
                32,
                len(payload),
                offset,
            )
        )
        payloads.append(payload)
        offset += len(payload)
    return b"".join((struct.pack("<HHH", 0, 1, len(images)), *entries, *payloads))


def main() -> int:
    rc003_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    icon_dir = rc003_root / "src" / "motedeck" / "assets" / "icons"
    png_path = args.source or icon_dir / "remote-mic.png"
    ico_path = args.output or icon_dir / "remote-mic.ico"
    if args.source is None and args.output is None:
        sized_dir = icon_dir / "sized"
        for path in sorted(sized_dir.glob("*.png")):
            size = int(path.stem.rsplit("-", 1)[-1])
            if size not in (16, 24, 32):
                continue
            current = QImage(str(path))
            tightened = tighten_small_icon(current)
            if not _same_pixels(current, tightened):
                write_if_changed(path, _png_bytes(tightened))
        for stem, variant in VARIANT_BY_STEM.items():
            master = icon_dir / "sized" / f"{variant}-256.png"
            write_if_changed((icon_dir / f"{stem}.png").resolve(), master.read_bytes())
            write_if_changed(
                (icon_dir / f"{stem}.ico").resolve(),
                build_ico((icon_dir / f"{stem}.png").resolve()),
            )
        wizard_path = rc003_root / "installer" / "wizard-small.png"
        write_if_changed(
            wizard_path,
            _render_png(QImage(str(icon_dir / "remote-mic.png")), 55),
        )
        return 0
    write_if_changed(ico_path.resolve(), build_ico(png_path.resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
