"""Draw ButtonPoint's original geometric icon masters without external artwork."""

from pathlib import Path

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


def main() -> None:
    for status in ("normal", "error", "paused"):
        for dark in (False, True):
            theme = "dark" if dark else "light"
            variant = f"normal-{theme}" if status == "normal" else f"{status}-{theme}-mid"
            for size in SIZES:
                draw_icon(size, dark, status).save(OUTPUT / f"{variant}-{size}.png")


if __name__ == "__main__":
    main()
