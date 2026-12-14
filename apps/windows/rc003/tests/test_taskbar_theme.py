import os
import struct
import unittest
from pathlib import Path

from motedeck import resources, taskbar_theme


_ICON_DIR = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "assets" / "icons"


def _ico_png(path: Path, size: int) -> bytes:
    content = path.read_bytes()
    _reserved, image_type, count = struct.unpack_from("<HHH", content)
    if image_type != 1:
        raise AssertionError(path.name)
    for index in range(count):
        entry = struct.unpack_from("<BBBBHHII", content, 6 + 16 * index)
        width = 256 if entry[0] == 0 else entry[0]
        if width == size:
            return content[entry[7]:entry[7] + entry[6]]
    raise AssertionError(f"{path.name} has no {size}px image")


def _counts(blob: bytes):
    from PIL import Image
    import io

    image = Image.open(io.BytesIO(blob)).convert("RGBA")
    white = red = orange = opaque = 0
    corners = []
    for point in ((0, 0), (image.width - 1, 0), (0, image.height - 1), (image.width - 1, image.height - 1)):
        corners.append(image.getpixel(point)[3])
    for red_channel, green, blue, alpha in image.getdata():
        if alpha < 128:
            continue
        opaque += 1
        if red_channel > 230 and green > 230 and blue > 230:
            white += 1
        elif red_channel > 180 and green < 80 and blue < 80:
            red += 1
        elif red_channel > 180 and 60 < green < 160 and blue < 80:
            orange += 1
    return {"white": white, "red": red, "orange": orange, "opaque": opaque, "corners": corners}


class TaskbarThemeTests(unittest.TestCase):
    def test_system_theme_wins_over_the_app_theme(self):
        # AppsUseLightTheme is intentionally not consulted.
        self.assertTrue(taskbar_theme.taskbar_is_light(reader=lambda: 1))
        self.assertFalse(taskbar_theme.taskbar_is_light(reader=lambda: 0))
        self.assertTrue(taskbar_theme.taskbar_is_light(reader=lambda: None))

    def test_environment_override_is_explicit(self):
        previous = os.environ.get("CLICKPILOT_TASKBAR_LIGHT")
        try:
            os.environ["CLICKPILOT_TASKBAR_LIGHT"] = "0"
            self.assertFalse(taskbar_theme.taskbar_is_light(reader=lambda: 1))
            os.environ["CLICKPILOT_TASKBAR_LIGHT"] = "1"
            self.assertTrue(taskbar_theme.taskbar_is_light(reader=lambda: 0))
        finally:
            if previous is None:
                os.environ.pop("CLICKPILOT_TASKBAR_LIGHT", None)
            else:
                os.environ["CLICKPILOT_TASKBAR_LIGHT"] = previous

    def test_normal_icons_are_transparent_and_unbadged(self):
        for name in ("remote-mic.ico", "remote-mic-on-dark.ico", "remote-mic-recording.ico"):
            for size in (16, 24):
                counts = _counts(_ico_png(_ICON_DIR / name, size))
                self.assertEqual(counts["corners"], [0, 0, 0, 0], name)
                self.assertEqual(counts["red"], 0, name)
                self.assertEqual(counts["orange"], 0, name)
                self.assertGreater(counts["opaque"], 0, name)
        light = _counts(_ico_png(_ICON_DIR / "remote-mic.ico", 16))
        dark = _counts(_ico_png(_ICON_DIR / "remote-mic-on-dark.ico", 16))
        self.assertGreater(light["opaque"], 0)
        self.assertEqual(dark["white"], dark["opaque"])

    def test_error_and_paused_badges_keep_their_symbols_at_16_and_24(self):
        error16 = _counts(_ico_png(_ICON_DIR / "remote-mic-error.ico", 16))
        error24 = _counts(_ico_png(_ICON_DIR / "remote-mic-error.ico", 24))
        paused16 = _counts(_ico_png(_ICON_DIR / "remote-mic-paused.ico", 16))
        paused24 = _counts(_ico_png(_ICON_DIR / "remote-mic-paused.ico", 24))
        self.assertGreaterEqual(error16["white"], 7)
        self.assertGreater(error16["red"], error16["white"])
        self.assertGreaterEqual(error24["white"], 30)
        self.assertGreaterEqual(paused16["white"], 12)
        self.assertGreater(paused16["orange"], paused16["white"])
        self.assertEqual(paused16["red"], 0)
        self.assertGreater(paused24["orange"], 0)
        self.assertEqual(error16["corners"], [0, 0, 0, 0])
        approved = (_ICON_DIR / "sized" / "error-light-mid-16.png").read_bytes()
        self.assertEqual(_ico_png(_ICON_DIR / "remote-mic-error.ico", 16), approved)
        self.assertEqual(
            _ico_png(_ICON_DIR / "remote-mic-paused.ico", 24),
            (_ICON_DIR / "sized" / "paused-light-mid-24.png").read_bytes(),
        )

    def test_dark_taskbar_error_uses_the_light_figure(self):
        icon = resources.find_tray_icon("error", taskbar_is_light=False)
        self.assertEqual(icon.name, "remote-mic-error-on-dark.ico")
        counts = _counts(_ico_png(icon, 16))
        self.assertGreaterEqual(counts["white"], 7)
        self.assertGreater(counts["red"], 0)


if __name__ == "__main__":
    unittest.main()
