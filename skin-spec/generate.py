"""Generate reproducible ButtonPoint v1 templates, example and compatibility inputs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, PngImagePlugin


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps/windows/rc003/src"))

from motedeck.remote_layout import button_order, hotspot_for  # noqa: E402
from motedeck.skin.contract import Contract, THEMES, registry  # noqa: E402


SPEC = registry()
PLATFORMS = {"Windows": ("windows",), "Android": ("android",), "Dual": ("windows", "android")}
REMOTE_PROFILES = {"rc003": "xiaomi-rc003", "rc001": "xiaomi-rc001", "chromecast": "chromecast-remote"}
FONT = ImageFont.load_default(size=17)
SMALL = ImageFont.load_default(size=13)

DEFAULT_LIGHT = """
F3F2EE FFFFFF E6E4DE 121212 4D4D4D 696762 161616 F8F8F4
161616 ECEBE7 A0A09E E8E6E2 E6E4DE E5E9ED 7C7670 52565A
""".split()
DEFAULT_DARK = """
121212 1C1C1C 2A2A2A F4F4F2 C8C8C4 86878A F4F4F2 121212
161616 ECEBE7 A0A09E 28282A 2A2A2A 343639 C3AC6D AEB1B6
""".split()
EXAMPLE_LIGHT = """
F2F3E7 FDFFF6 DFEBDC 18312F 3A514B 52716B 0A524D F4FFEA
103732 F1FFEB B0D8C7 E0EFE2 E3EEE4 CCE6D9 A87750 C45525
""".split()
EXAMPLE_DARK = """
102422 142C28 203B32 E1FFE7 BADBCD 849F91 B2E8B8 14362A
0C2420 E1FFE7 BADBCD 203B32 20382F 2B473D EFB273 FD8C58
""".split()


def _png(image):
    output = io.BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add(b"sRGB", b"\0")
    image.save(output, "PNG", optimize=True, pnginfo=metadata)
    return output.getvalue()


def _colors(theme, example):
    if example:
        return EXAMPLE_DARK if theme == "dark" else EXAMPLE_LIGHT
    return DEFAULT_DARK if theme == "dark" else DEFAULT_LIGHT


def _swatches(colors):
    return ["#" + value for value in colors]


def _arrow(draw, width, height, direction, color):
    points = ((8, 73), (48, 23), (88, 73), (75, 73), (48, 45), (21, 73))

    def rotate(x, y):
        return {"up": (x, y), "right": (96 - y, x), "down": (96 - x, 96 - y), "left": (y, 96 - x)}[direction]

    draw.polygon([(round(x * width / 96), round(y * height / 96)) for x, y in (rotate(x, y) for x, y in points)], fill=color)


def _icon(draw, name, ink, decoration, example):
    def line(points, width=7):
        draw.line(points, fill=ink, width=width, joint="curve")

    if name.startswith("chevron") or name in {"next", "previous"}:
        direction = {"chevron-down": "down", "chevron-up": "up", "next": "right", "previous": "left"}[name]
        _arrow(draw, 96, 96, direction, ink)
    elif name in {"device", "nav-devices", "computer"}:
        draw.rounded_rectangle((12, 15, 84, 66), 7, outline=ink, width=7)
        line([(48, 66), (48, 79)])
        line([(30, 80), (66, 80)])
    elif name in {"buttons", "nav-library", "nav-touchpad"}:
        draw.rounded_rectangle((11, 17, 85, 79), 8, outline=ink, width=7)
        if name != "nav-touchpad":
            for x in (28, 48, 68):
                for y in (37, 58):
                    draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=ink)
    elif name in {"voice", "mic"}:
        draw.rounded_rectangle((36, 12, 60, 59), 12, outline=ink, width=7)
        draw.arc((24, 25, 72, 72), 0, 180, fill=ink, width=7)
        line([(48, 73), (48, 85)])
    elif name in {"pointer", "nav-direction"}:
        line([(15, 14), (78, 48), (52, 54), (49, 80), (15, 14)])
    elif name == "settings":
        for y, x in ((24, 36), (48, 62), (72, 43)):
            line([(15, y), (81, y)])
            draw.ellipse((x - 9, y - 9, x + 9, y + 9), fill=ink)
    elif name == "link":
        for x, y in ((18, 22), (43, 46)):
            draw.rounded_rectangle((x, y, x + 35, y + 25), 11, outline=ink, width=7)
        line([(39, 58), (59, 38)])
    elif name == "refresh":
        draw.arc((16, 16, 80, 80), 10, 328, fill=ink, width=7)
        line([(60, 35), (79, 37), (78, 18)])
    elif name == "close":
        line([(21, 21), (75, 75)])
        line([(75, 21), (21, 75)])
    elif name in {"maximize", "restore", "stop"}:
        if name == "restore":
            draw.rectangle((34, 17, 80, 62), outline=ink, width=6)
            draw.rectangle((16, 34, 62, 80), fill=decoration, outline=ink, width=6)
        else:
            draw.rectangle((20, 20, 76, 76), outline=ink, width=7)
    elif name in {"plus", "minimize"}:
        line([(18, 48), (78, 48)])
        if name == "plus":
            line([(48, 18), (48, 78)])
    elif name in {"external", "send"}:
        line([(21, 75), (76, 20), (43, 20)])
        line([(76, 20), (76, 55)])
    elif name == "check":
        line([(16, 49), (39, 73), (80, 29)])
    elif name in {"move-vertical", "drag-handle"}:
        for x in (38, 57):
            for y in (24, 48, 72):
                draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=ink)
    else:
        draw.ellipse((11, 11, 85, 85), outline=ink, width=7)
        if name == "globe":
            draw.ellipse((31, 11, 65, 85), outline=ink, width=5)
            line([(14, 48), (82, 48)], 5)
        else:
            draw.arc((33, 27, 63, 53), 180, 430, fill=ink, width=6)
            draw.ellipse((44, 67, 52, 75), fill=ink)
    if example:
        draw.polygon([(79, 9), (88, 18), (79, 27), (70, 18)], fill=decoration)


def _remote(image, slot, palette, guides=False):
    width, height = image.size
    model = slot["slotId"].split("/")[-1]
    profile = REMOTE_PROFILES[model]
    draw = ImageDraw.Draw(image)
    body = (int(width * (.03 if model == "chromecast" else .24)), int(height * .015),
            int(width * (.97 if model == "chromecast" else .76)), int(height * .985))
    draw.rounded_rectangle(body, radius=int(width * .14), fill=palette[8], outline=palette[5], width=6)
    for name in button_order(profile):
        point = hotspot_for(name, profile)
        x, y = point.x * width, point.y * height
        half_w, half_h = point.width * width / 2, point.height * height / 2
        box = (max(0, x - half_w), max(0, y - half_h), min(width - 1, x + half_w), min(height - 1, y + half_h))
        draw.rounded_rectangle(box, radius=max(3, int(min(half_w, half_h) / 2)),
                               fill=palette[2], outline=palette[15] if guides else palette[5], width=4)
        text = {"volume_up": "+", "volume_down": "-", "volume_mute": "Mute", "input_source": "Input"}.get(name, name)
        if half_w > 16:
            draw.text((x, y), text.upper(), font=SMALL, fill=palette[3], anchor="mm")
        if guides:
            draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill="#f97316")
    return image


def artwork(spec, theme, example=False):
    colors = _swatches(_colors(theme, example))
    name = spec["slotId"]
    width, height = spec["sourceSizePx"]
    image = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(image)
    if name.startswith("app/"):
        # Transparent by default so importing the template preserves built-in identity artwork.
        return image
    if name == "palette":
        for index, color in enumerate(colors):
            draw.rectangle((index * 32, 0, index * 32 + 31, 31), fill=color)
    elif name.startswith("device/") and name.split("/")[1] in REMOTE_PROFILES:
        _remote(image, spec, colors)
    elif name.startswith("icons/"):
        ink = colors[9] if name.split("/")[-1] in {"device", "buttons", "voice", "pointer", "settings", "nav-devices", "nav-direction", "nav-touchpad", "nav-library"} else colors[3]
        if spec["platform"] == "android":
            if name.startswith("icons/nav-"):
                ink = colors[3]
            elif name in {"icons/computer", "icons/send", "icons/stop"}:
                ink = colors[9]
            elif name == "icons/mic":
                ink = colors[8]
        _icon(draw, name.split("/")[1], ink, colors[15], example)
    elif name.startswith("direction/arrow-"):
        _arrow(draw, width, height, name.rsplit("-", 1)[-1], colors[3])
    elif name.startswith("direction/"):
        radius = (width - 1) / 2
        if "stick-cap" in name:
            radius = 64
        center = (width - 1) / 2
        fill = colors[13] if name.endswith("pressed") else colors[1] if name.endswith("disabled") else colors[2]
        draw.ellipse((center - radius, center - radius, center + radius, center + radius),
                     fill=fill, outline=colors[15] if example else colors[5], width=5 if width <= 144 else 9)
        if example and radius > 150:
            for reduction in (26, 44, 76):
                draw.ellipse((reduction, reduction, width - 1 - reduction, height - 1 - reduction),
                             outline=colors[5], width=3)
    else:
        fill = colors[1]
        if name in {"surfaces/window-bg", "surfaces/page-bg"}:
            fill = colors[0]
        elif name.startswith("navigation/item-"):
            fill = {"normal": colors[8], "hover": colors[2], "selected": colors[13]}[name.rsplit("-", 1)[1]]
        elif name in {"surfaces/sidebar", "dock/background"}:
            fill = colors[8]
        elif name.startswith(("controls/field", "controls/combo")):
            fill = colors[12]
        elif name.endswith(("selected", "pressed", "active", "-on")):
            fill = colors[13]
        elif name.endswith("hover"):
            fill = colors[11]
        elif name.endswith("disabled") or "track" in name:
            fill = colors[2]
        if name.startswith("controls/primary"):
            fill = {"normal": colors[6], "hover": colors[11], "pressed": colors[13],
                    "disabled": colors[2]}[name.rsplit("-", 1)[1]]
        if name.startswith("controls/switch-track") and name.endswith("-off"):
            fill = colors[1]
        if name.startswith("controls/switch-track"):
            radius = height // 2
        elif name.startswith("controls/radio") or "switch-thumb" in name:
            radius = min(width, height) // 2
        else:
            radius = min(width // 2, height // 2, max(spec["sourceSlicePx"]))
        border = 0 if spec["scaleMode"] in ("crop", "stretch") else (5 if example else 3)
        draw.rounded_rectangle((0, 0, width - 1, height - 1), radius, fill=fill, outline=colors[5], width=border)
        if name.endswith("-on") and name.startswith(("controls/radio", "controls/checkbox")):
            draw.ellipse((width * .28, height * .28, width * .72, height * .72), fill=colors[6])
        if example:
            if spec["scaleMode"] == "crop":
                for x in range(-height, width, 150):
                    draw.line((x, 0, x + height, height), fill=colors[2], width=4)
            else:
                offset = min(max(8, radius // 2), width // 4, height // 4)
                draw.line((offset, height - offset, width - 1 - offset, height - offset),
                          fill=colors[15], width=max(2, min(7, height // 7)))
    return image


def _guide_text(text):
    return text.translate(str.maketrans({"×": "x", "≤": "<=", "≥": ">=", "±": "+/-", "−": "-", "·": "|"}))


def _guide_atlas(slots, platform):
    result = {}
    for start in range(0, len(slots), 9):
        block = slots[start:start + 9]
        canvas = Image.new("RGB", (1130, 58 + len(block) * 123), "#eff2ed")
        draw = ImageDraw.Draw(canvas)
        draw.text((22, 16), f"ButtonPoint | {platform.title()} skin atlas | {start // 9 + 1}", fill="#15332f", font=FONT)
        for index, spec in enumerate(block):
            y = 58 + index * 123
            image = artwork(spec, "light")
            thumb = ImageOps.contain(image, (220, 104))
            canvas.paste(thumb, (25 + (220 - thumb.width) // 2, y + (104 - thumb.height) // 2), thumb)
            draw.text((260, y), spec["relativePath"] + "   " + " x ".join(map(str, spec["sourceSizePx"])) + "px", fill="#15332f", font=FONT)
            rows = [
                spec["description"], f"Display: {spec['logicalSize']}  |  {spec['scaleMode']}",
                f"Source slice: {spec['sourceSlicePx']} px  |  Insets: {spec['capInsetsLogical']}",
                f"Anchor: {spec['anchor']}", f"Safe area: {spec['safeArea']}",
            ]
            for inner, line in enumerate(rows):
                draw.text((260, y + 26 + inner * 15), _guide_text(line), fill="#335249", font=SMALL)
            draw.line((20, y + 115, 1110, y + 115), fill="#a5bdb0")
        filename = f"guides/{platform}-map{('-' + str(start // 9 + 1)) if start else ''}.png"
        result[filename] = _png(canvas)
    return result


def _screen_guides(platforms):
    # Pages use numbered callouts rather than scale; the per-slot atlas supplies
    # the physical and logical dimensions for each referenced path.
    screens = {
        "windows": {
            "devices": ("surfaces/titlebar", "surfaces/sidebar", "device/hero-bg", "device/rc003", "surfaces/card"),
            "mapping": ("surfaces/titlebar", "navigation/item-selected", "mapping/chip-selected", "device/rc003", "mapping/card-normal"),
            "voice": ("surfaces/titlebar", "navigation/item-selected", "surfaces/card", "surfaces/settings-row", "voice/page-meter-bg"),
            "pointer": ("surfaces/titlebar", "navigation/item-selected", "surfaces/preview", "surfaces/settings-row", "controls/slider-track"),
            "settings": ("surfaces/titlebar", "navigation/item-selected", "surfaces/card", "controls/combo", "controls/button-normal"),
            "phone": ("surfaces/phone-panel", "controls/checkbox-off", "surfaces/phone-list", "controls/list-selected", "controls/primary-normal"),
            "tray": ("surfaces/menu", "menu/item-normal", "menu/item-hover"),
            "voice-overlays": ("voice/mode-bg", "voice/level-bg"),
        },
        "android": {
            "direction": ("surfaces/header", "dock/tab-selected", "direction/ring-normal", "direction/stick-cap-normal", "dock/voice-normal"),
            "touchpad": ("surfaces/header", "dock/tab-selected", "touchpad/surface", "controls/key-normal", "dock/send-normal"),
            "library": ("surfaces/header", "dock/tab-selected", "surfaces/library-group", "controls/key-normal", "dock/voice-normal"),
            "devices": ("surfaces/header", "dock/tab-selected", "surfaces/device-card-selected", "controls/field-normal", "dock/connect-normal"),
            "appearance-open": ("surfaces/header", "dock/tab-selected", "surfaces/panel", "controls/radio-on", "controls/list-selected"),
        },
    }
    boxes = {
        "windows": ((0, 0, 445, 37), (0, 41, 100, 238), (105, 41, 445, 104),
                    (105, 108, 265, 238), (269, 108, 445, 238)),
        "android": ((0, 0, 160, 36), (0, 40, 160, 70), (0, 74, 160, 171),
                    (0, 175, 160, 202), (0, 206, 160, 238)),
    }
    result = {}
    for platform in platforms:
        for page, ids in screens[platform].items():
            image = Image.new("RGB", (900, 335), "#eff2ed")
            draw = ImageDraw.Draw(image)
            draw.text((20, 20), f"{platform.title()} | {page.replace('-', ' ').title()} | location diagram", font=FONT, fill="#15332f")
            regions = boxes[platform]
            if page == "phone":
                regions = ((0, 0, 445, 238), (15, 12, 425, 43), (15, 53, 425, 186), (25, 85, 413, 115), (15, 192, 210, 227))
            elif page == "tray":
                regions = ((0, 0, 260, 238), (8, 30, 252, 70), (8, 74, 252, 114))
            elif page == "voice-overlays":
                regions = ((0, 110, 210, 157), (0, 169, 210, 216))
            for index, (slot, box) in enumerate(zip(ids, regions), 1):
                left, top, right, bottom = (value + (20 if i % 2 == 0 else 65) for i, value in enumerate(box))
                draw.rounded_rectangle((left, top, right, bottom), 6, outline="#335249", width=2)
                draw.text((left + 5, top + 4), str(index), font=SMALL, fill="#15332f")
                draw.text((495, 65 + (index - 1) * 28), f"{index}. {slot}.png", font=SMALL, fill="#15332f")
            result[f"guides/{platform}-page-{page}.png"] = _png(image)
    return result


def _diagrams(platforms):
    colors = _swatches(DEFAULT_LIGHT)
    images = {}
    chart = Image.new("RGB", (960, 460), "#eff2ed")
    draw = ImageDraw.Draw(chart)
    draw.text((25, 16), "ButtonPoint | Palette cells (32 x 32 px in palette.png)", fill="#15332f", font=FONT)
    for index, role in enumerate(SPEC["palette"]["roles"]):
        x, y = 20 + 235 * (index % 4), 56 + 96 * (index // 4)
        draw.rectangle((x, y, x + 53, y + 53), fill=colors[index], outline="#66756d", width=1)
        draw.text((x + 61, y + 20), f"{index + 1}. {role}", fill="#15332f", font=SMALL)
    images["guides/palette-guide.png"] = _png(chart)

    diagram = Image.new("RGB", (820, 330), "#eff2ed")
    draw = ImageDraw.Draw(diagram)
    draw.text((25, 18), "Nine-slice | source pixels to target logical insets", fill="#15332f", font=FONT)
    for offset, width, caption in ((35, 250, "Source 256x120 px | 32 px slices"), (370, 400, "Control width varies | 8 logical px caps")):
        x, y, cap = offset, 90, 45
        draw.rounded_rectangle((x, y, x + width, y + 156), radius=cap, fill="#d1e4dc", outline="#315b56", width=3)
        for line in (x + cap, x + width - cap):
            draw.line((line, y, line, y + 156), fill="#986338", width=3)
        for line in (y + cap, y + 156 - cap):
            draw.line((x, line, x + width, line), fill="#986338", width=3)
        draw.text((x, 260), caption, fill="#15332f", font=SMALL)
    images["guides/nine-slice.png"] = _png(diagram)
    if "windows" in platforms:
        for slot in SPEC["slots"]:
            model = slot["slotId"].split("/")[-1]
            if slot["platform"] == "windows" and model in REMOTE_PROFILES:
                guide = Image.new("RGBA", tuple(slot["sourceSizePx"]), "#eff2ed")
                images[f"guides/hotspots-{model}.png"] = _png(_remote(guide, slot, colors, guides=True))
    if "android" in platforms:
        guide = Image.new("RGB", (660, 640), "#eff2ed")
        draw = ImageDraw.Draw(guide)
        draw.text((26, 20), "Direction ring | anchors and visual margins", fill="#15332f", font=FONT)
        cx, cy, radius = 330, 325, 235
        draw.ellipse((cx-radius, cy-radius, cx+radius, cy+radius), outline="#315b56", width=3)
        well = radius * 96 / 296
        draw.ellipse((cx-well, cy-well, cx+well, cy+well), outline="#986338", width=3)
        arrow_radius = 2 * radius * .33
        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            x, y = cx + dx * arrow_radius, cy + dy * arrow_radius
            draw.line((cx, cy, x, y), fill="#66756d", width=2)
            draw.rectangle((x-19, y-14, x+19, y+14), outline="#986338", width=3)
        draw.text((30, 594), "S up to 296dp | well clamp(0.335 x S, 76dp, 96dp) | arrow centers +/-0.33 x S", fill="#15332f", font=SMALL)
        images["guides/android-anchors.png"] = _png(guide)
    return images


def _manifest(contracts=None, version=None):
    return json.dumps({
        "format": SPEC["format"], "formatVersion": SPEC["formatVersion"] if version is None else version,
        "assetContract": SPEC["assetContract"] if contracts is None else contracts,
        "templateRevision": SPEC["templateRevision"],
    }, separators=(",", ":")).encode("ascii")


def _zip(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    items = entries.items() if isinstance(entries, dict) else entries
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, data in items:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = ((0o40755 << 16) | 0x10) if name.endswith("/") else 0o100644 << 16
            if isinstance(data, tuple):
                info.external_attr, data = data
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def _bundle(platforms, cache, example=False, baseline=False):
    entries = {
        "skin.json": _manifest(),
        "README.txt": (ROOT / "skin-spec/author-guide.txt").read_bytes(),
        "LICENSE.txt": (ROOT / "LICENSE.md").read_bytes(),
    }
    with (ROOT / "skin-spec/coverage-v1.tsv").open(encoding="utf-8", newline="") as stream:
        locations = {(row["platform"], row["file"]): (row["consumer"], row["local region"])
                     for row in csv.DictReader(stream, delimiter="\t")}
    catalog = ["platform\tfile\toriginal_px\tdisplay\tmode\tsource_slice_px\tlogical_insets\tanchor\tsafe_area\ttext_padding\tstates\tstate_base\tsemantic_policy\tdescription\tconsumer\ton_screen_location"]
    for platform in platforms:
        slots = [spec for spec in SPEC["slots"] if spec["platform"] == platform]
        for slot in slots:
            for theme in THEMES:
                key = (platform, theme, slot["slotId"], example, baseline)
                if key not in cache:
                    if baseline and slot["slotId"] != "palette":
                        cache[key] = _png(Image.new("RGBA", tuple(slot["sourceSizePx"])))
                    else:
                        cache[key] = _png(artwork(slot, theme, example))
                directory = f"{platform}/{theme}"
                if baseline and slot["slotId"] == "palette":
                    directory = f"guides/optional-palettes/{directory}"
                entries[f"{directory}/{slot['relativePath']}"] = cache[key]
            values = tuple(str(slot[k]) for k in (
                "platform", "relativePath", "sourceSizePx", "logicalSize", "scaleMode",
                "sourceSlicePx", "capInsetsLogical", "anchor", "safeArea", "textPadding",
                "supportedStates", "stateFallback", "semanticOverlayPolicy", "description",
            ))
            catalog.append("\t".join((*values, *locations[(platform, slot["relativePath"])])))
        entries.update(_guide_atlas(slots, platform))
    entries.update(_diagrams(platforms))
    entries.update(_screen_guides(platforms))
    if baseline and "windows" in platforms:
        path = ROOT / "Resources/RC003-remote-photo.png"
        with Image.open(path) as photo:
            source = next(s for s in SPEC["slots"] if s["slotId"] == "device/rc003")
            fitted = photo.convert("RGBA").resize(tuple(source["sourceSizePx"]), Image.Resampling.LANCZOS)
            entries["guides/approved-photo-starter/rc003.png"] = _png(fitted)
    entries["guides/slots.tsv"] = ("\n".join(catalog) + "\n").encode("utf-8-sig")
    return entries


def bundles(output, bundled=False):
    cache = {}
    for label, platforms in PLATFORMS.items():
        name = f"ButtonPoint-Skin-Template-{label}.zip"
        target = output / name
        _zip(target, _bundle(platforms, cache, baseline=True))
        if bundled and label != "Dual":
            package = ROOT / "skin-spec/bundled" / name
            package.parent.mkdir(parents=True, exist_ok=True)
            package.write_bytes(target.read_bytes())
    _zip(output / "ButtonPoint-Skin-Example-Juniper.clickpilotskin", _bundle(("windows", "android"), cache, example=True))


def stress_bundle(output):
    entries = {"skin.json": _manifest()}
    for spec in SPEC["slots"]:
        for theme in THEMES:
            slot_id = spec["slotId"]
            if slot_id == "palette":
                image = artwork(spec, theme, example=True)
            else:
                width, height = spec["sourceSizePx"]
                image = Image.new("RGBA", (width, height), "#ffffff00")
                if not slot_id.startswith(("icons/", "device/", "direction/arrow-")):
                    draw = ImageDraw.Draw(image)
                    for x in range(6, width - 6, 20):
                        draw.rectangle((x, 6, min(x + 9, width - 7), height - 7), fill="#fc00d7e0")
                    for y in range(14, height - 6, 31):
                        draw.line((6, y, width - 7, y), fill="#000000", width=3)
            entries[f"{spec['platform']}/{theme}/{spec['relativePath']}"] = _png(image)
    _zip(output / "ButtonPoint-Skin-QA-Stress.clickpilotskin", entries)


def _write_sums(output):
    lines = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}"
        for path in sorted(output.iterdir()) if path.is_file() and path.name != "SHA256SUMS.txt"
    ]
    (output / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")


def fixtures(output, bundles_dir):
    """Permanent v1 input corpus shared by the Windows and Android tests."""
    if output.exists() and any(output.iterdir()):
        raise ValueError("Generate fixtures into a fresh directory; the v1 compatibility corpus is fixed.")
    output.mkdir(parents=True, exist_ok=True)
    windows = "windows/light/controls/button-normal.png"
    android = "android/light/controls/key-normal.png"
    png_windows = _png(artwork(next(s for s in SPEC["slots"] if s["platform"] == "windows" and s["relativePath"] == "controls/button-normal.png"), "light"))
    png_android = _png(artwork(next(s for s in SPEC["slots"] if s["platform"] == "android" and s["relativePath"] == "controls/key-normal.png"), "light"))
    minimal = {"skin.json": _manifest(), windows: png_windows, android: png_android}
    results = []

    def add(name, entries, win, andr=None):
        _zip(output / name, entries)
        results.append({"file": name, "windows": win, "android": win if andr is None else andr})

    for label, platforms in PLATFORMS.items():
        name = f"v1-complete-{label.lower()}.zip"
        (output / name).write_bytes((bundles_dir / f"ButtonPoint-Skin-Template-{label}.zip").read_bytes())
        results.append({"file": name, **{p: "ok" if p in platforms else "no-assets" for p in ("windows", "android")}})
    add("v1-minimal.clickpilotskin", minimal, "ok")
    add("v1-optional-missing.zip", {**minimal, "windows/dark/controls/button-pressed.png": png_windows}, "ok")
    add("v1-reordered.zip", list(reversed(list(minimal.items()))), "ok")
    add("v1-extra.zip", {**minimal, "ignored.txt": b"notes", "__MACOSX/metadata": b"junk"}, "ok")
    add("v1-wrapper.zip", {"新皮肤/": b"", **{f"新皮肤/{k}": v for k, v in minimal.items()}, "Thumbs.db": b"x"}, "ok")
    add("v1-missing-manifest.zip", {windows: png_windows}, "manifest")
    add("v1-bad-json.zip", {**minimal, "skin.json": b"{"}, "manifest")
    add("v1-duplicate-json-key.zip", {**minimal, "skin.json": _manifest().replace(b'"formatVersion":1', b'"formatVersion":2,"formatVersion":1')}, "manifest")
    add("v1-future-format.zip", {**minimal, "skin.json": _manifest(version=2)}, "version")
    add("v1-future-windows.zip", {**minimal, "skin.json": _manifest({"windows": 2, "android": 1})}, "version", "ok")
    add("v1-future-android.zip", {**minimal, "skin.json": _manifest({"windows": 1, "android": 2})}, "ok", "version")
    add("v1-empty-directories.zip", {"skin.json": _manifest(), "windows/": b"", "android/": b""}, "no-assets")
    add("v1-unknown-assets.zip", {"skin.json": _manifest(), "preview.png": png_windows}, "no-assets")
    add("v1-orphan-states.zip", {
        "skin.json": _manifest(), windows.replace("normal", "pressed"): png_windows,
        android.replace("normal", "pressed"): png_android,
    }, "no-assets")
    add("v1-damaged-image.zip", {**minimal, windows: b"not a PNG", android: b"not a PNG"}, "png")
    wrong_size = _png(Image.new("RGBA", (2, 2), "blue"))
    add("v1-wrong-image-size.zip", {**minimal, windows: wrong_size, android: wrong_size}, "dimensions")
    from struct import pack
    from zlib import crc32
    actl = b"acTL" + pack(">II", 2, 0)
    chunk = pack(">I", 8) + actl + pack(">I", crc32(actl))
    add("v1-animated-image.zip", {
        **minimal, windows: png_windows[:33] + chunk + png_windows[33:],
        android: png_android[:33] + chunk + png_android[33:],
    }, "png")
    def png_chunk(kind, payload):
        content = kind + payload
        return pack(">I", len(payload)) + content + pack(">I", crc32(content))

    def malformed_color_png(size, *, indexed):
        from zlib import compress

        width, height = size
        header = png_chunk(b"IHDR", pack(">IIBBBBB", width, height, 8, 3 if indexed else 2, 0, 0, 0))
        if indexed:
            rendering = png_chunk(b"PLTE", b"\0\0\0")
            samples = (b"\0" + b"\x01" * width) * height
        else:
            rendering = png_chunk(b"tRNS", pack(">HHH", 256, 0, 0))
            samples = bytes((1 + width * 3) * height)
        return b"\x89PNG\r\n\x1a\n" + header + rendering + png_chunk(b"IDAT", compress(samples)) + png_chunk(b"IEND", b"")

    for name, indexed in (("v1-bad-palette-index.zip", True), ("v1-bad-rgb-transparency.zip", False)):
        add(name, {
            **minimal, windows: malformed_color_png((256, 120), indexed=indexed),
            android: malformed_color_png((256, 208), indexed=indexed),
        }, "png")
    add("v1-transparent-icons.zip", {
        **minimal,
        "windows/light/icons/close.png": _png(Image.new("RGBA", (96, 96), "#ff440000")),
        "android/light/icons/stop.png": _png(Image.new("RGBA", (96, 96), "#ff440000")),
    }, "ok")
    add("v1-transparent-palette.zip", {
        **minimal,
        **{f"{p}/light/palette.png": _png(Image.new("RGBA", (512, 32))) for p in ("windows", "android")},
    }, "palette")
    add("v1-low-contrast-palette.zip", {
        **minimal,
        **{f"{p}/light/palette.png": _png(Image.new("RGB", (512, 32), "white")) for p in ("windows", "android")},
    }, "palette")
    add("v1-case-conflict.zip", {**minimal, windows.upper(): png_windows}, "path")
    # Python's ZIP writer warns about this deliberately invalid fixture.
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        add("v1-duplicate-entry.zip", [*minimal.items(), (windows, png_windows)], "path")
    add("v1-nfc-conflict.zip", {**minimal, "café.txt": b"x", "cafe\u0301.txt": b"y"}, "path")
    add("v1-file-directory-conflict.zip", {**minimal, "file": b"x", "file/child": b"y"}, "path")
    add("v1-two-roots.zip", {**minimal, "another/skin.json": _manifest()}, "manifest")
    add("v1-deep-wrapper.zip", {f"first/second/{k}": v for k, v in minimal.items()}, "manifest")
    add("v1-invalid-segment.zip", {**minimal, "reference/../note.txt": b""}, "path")
    add("v1-rooted-path.zip", {**minimal, "/reference.txt": b""}, "path")
    add("v1-dos-name.zip", {**minimal, "reference/LPT1.txt": b""}, "path")
    add("v1-dos-stream.zip", {**minimal, "reference/readme.txt:stream": b""}, "path")
    add("v1-link-entry.zip", {**minimal, "link": (0o120777 << 16, b"reference.txt")}, "path")
    add("v1-nested-entry.zip", {**minimal, "nested.zip": b""}, "nested")
    add("v1-inflation-budget.zip", {**minimal, "notes.txt": bytes(2 * 1024 * 1024)}, "budget")
    add("v1-entry-budget.zip", {**minimal, **{f"notes/{n}": b"-" for n in range(1024)}}, "budget")
    add("v1-crc.zip", minimal, "crc")
    r = output / "v1-crc.zip"
    data = bytearray(r.read_bytes())
    local = data.index(b"PK\x03\x04")
    central = data.index(b"PK\x01\x02")
    data[local + 14] ^= 1
    data[central + 16] ^= 1
    r.write_bytes(data)
    (output / "index.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")


def verify_archives(output):
    from motedeck.skin.archive import validate_archive

    packages = [*output.glob("ButtonPoint-Skin-Template-*.zip"), *output.glob("ButtonPoint-Skin-*.clickpilotskin")]
    for package in packages:
        with zipfile.ZipFile(package) as archive:
            names = set(archive.namelist())
        for platform in ("windows", "android"):
            if not any(name.startswith(f"{platform}/") for name in names):
                continue
            with tempfile.TemporaryDirectory() as stage:
                verified = validate_archive(package, Path(stage), Contract(platform))
                is_template = package.name.startswith("ButtonPoint-Skin-Template-")
                expected_palettes = set() if is_template else set(THEMES)
                if verified.missing or verified.orphaned or set(verified.palettes) != expected_palettes:
                    raise ValueError(f"{package.name}: incomplete {platform} template")
                if is_template and set(verified.hashes) != set(verified.invisible):
                    raise ValueError(f"{package.name}: artwork unexpectedly overrides the default rendering")
                print(f"{package.name} {platform}: {len(verified.hashes)} PNGs, {verified.fingerprint}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bundled", action="store_true", help="Update the application-bundled offline templates.")
    parser.add_argument("--fixtures", type=Path, help="Write the permanent v1 compatibility corpus here.")
    parser.add_argument("--verify", action="store_true", help="Check every produced archive through the runtime importer.")
    parser.add_argument("--qa", action="store_true", help="Also write a high-contrast, alpha-heavy QA skin.")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    bundles(args.out, args.bundled)
    if args.fixtures:
        fixtures(args.fixtures, args.out)
    if args.qa:
        stress_bundle(args.out)
    if args.verify:
        verify_archives(args.out)
    _write_sums(args.out)


if __name__ == "__main__":
    main()
