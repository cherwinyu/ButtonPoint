"""Retired generator for ButtonPoint's earlier geometric icon masters.

The default application, tray, brand and installer icons are the chair
silhouette masters committed in ``src/motedeck/assets/icons/sized``. This
script is kept only as the record of how the retired geometric artwork was
drawn. It is not called by any build or check, it never writes into the
committed icon directory, and it writes the geometric masters only to a
separate directory given with ``--output``.
"""

import argparse
from pathlib import Path
import sys

from PIL import Image, ImageDraw


SIZES = (16, 24, 32, 48, 64, 128, 256)
OUTPUT = Path(__file__).resolve().parents[1] / "src/motedeck/assets/icons/sized"


def draw_icon(size: int, dark: bool, status: str) -> Image.Image:
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    foreground = "#ffffff" if dark else "#17456c"

    def bounds(x0: int, y0: int, x1: int, y1: int) -> tuple[int, ...]:
        return tuple(round(value * size / 32) for value in (x0, y0, x1, y1))

    # Geometric direction indicator with a transparent inset.
    draw.polygon(
        [(round(x * size / 32), round(y * size / 32))
         for x, y in ((3, 15), (28, 3), (20, 27), (14, 19))],
        fill=foreground,
    )
    draw.line(bounds(14, 17, 22, 9), fill=(0, 0, 0, 0), width=max(1, size // 12))
    if status == "error":
        draw.rounded_rectangle(bounds(13, 12, 29, 29), radius=max(1, size // 8), fill="#e33738")
        draw.rectangle(bounds(19, 14, 23, 22), fill="white")
        draw.rectangle(bounds(19, 25, 23, 27), fill="white")
    elif status == "paused":
        draw.rounded_rectangle(bounds(12, 12, 29, 29), radius=max(1, size // 8), fill="#df6a20")
        draw.rectangle(bounds(16, 15, 18, 25), fill="white")
        draw.rectangle(bounds(23, 15, 25, 25), fill="white")
    return image


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--output",
        type=Path,
        help="separate directory that receives the retired geometric masters",
    )
    args = parser.parse_args(argv)
    if args.output is None:
        print(
            "refusing to redraw icons: the committed default icons are the "
            "chair silhouette masters; pass --output with a separate directory "
            "to export the retired geometric artwork",
            file=sys.stderr,
        )
        return 2
    output = args.output.resolve()
    committed = OUTPUT.resolve()
    if output == committed or committed in output.parents:
        print(
            f"refusing to overwrite the committed chair silhouette masters in {committed}",
            file=sys.stderr,
        )
        return 2
    output.mkdir(parents=True, exist_ok=True)
    for status in ("normal", "error", "paused"):
        for dark in (False, True):
            theme = "dark" if dark else "light"
            variant = f"normal-{theme}" if status == "normal" else f"{status}-{theme}-mid"
            for size in SIZES:
                draw_icon(size, dark, status).save(output / f"{variant}-{size}.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
