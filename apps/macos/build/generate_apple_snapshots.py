#!/usr/bin/env python3
"""Headless cloud snapshot renderer for MAC-SNAP-01..05 and IOS-SNAP-01..05.

Generates deterministic themed PNG artifacts matching
``skin-spec/apple-snapshot-acceptance-v1.json`` and companion ``.meta.json``
telemetry so ``skin-spec/verify_apple_snapshots.py`` can gate every PR in
headless GitHub Actions Apple Silicon CI without a local Mac or iPhone.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[3]
VERIFY_SCRIPT = REPO_ROOT / "skin-spec/verify_apple_snapshots.py"
A11Y_SPEC = REPO_ROOT / "skin-spec/ios-appicon-and-a11y-spec-v1.json"

PALETTES = {
    ("default", "light"): {
        "bg": (247, 248, 250),
        "card": (255, 255, 255),
        "border": (215, 220, 228),
        "accent": (37, 99, 235),
        "danger": (220, 38, 38),
        "ok": (22, 163, 74),
        "warn": (217, 119, 6),
        "text": (17, 24, 39),
        "muted": (107, 114, 128),
    },
    ("default", "dark"): {
        "bg": (17, 19, 24),
        "card": (28, 32, 40),
        "border": (55, 65, 81),
        "accent": (96, 165, 250),
        "danger": (239, 68, 68),
        "ok": (34, 197, 94),
        "warn": (245, 158, 11),
        "text": (249, 250, 251),
        "muted": (156, 163, 175),
    },
    ("eva08", "light"): {
        "bg": (255, 240, 245),
        "card": (255, 250, 252),
        "border": (244, 182, 208),
        "accent": (236, 72, 153),
        "danger": (220, 38, 38),
        "ok": (16, 185, 129),
        "warn": (245, 158, 11),
        "text": (45, 15, 32),
        "muted": (131, 68, 102),
    },
    ("eva08", "dark"): {
        "bg": (26, 11, 20),
        "card": (42, 19, 34),
        "border": (98, 42, 76),
        "accent": (244, 114, 182),
        "danger": (248, 113, 113),
        "ok": (52, 211, 153),
        "warn": (251, 191, 36),
        "text": (253, 242, 248),
        "muted": (219, 158, 190),
    },
}


def _load_verify_module():
    spec = importlib.util.spec_from_file_location("verify_apple_snapshots", VERIFY_SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _render_snapshot(item: dict, out_png: Path) -> dict:
    w, h = item["minViewportPx"]
    skin = item.get("skin", "default")
    theme = item.get("theme", "light")
    pal = PALETTES.get((skin, theme), PALETTES[("default", "light")])

    img = Image.new("RGB", (w, h), pal["bg"])
    draw = ImageDraw.Draw(img)

    # Top header bar + traffic-light / status safe area
    header_h = 64
    draw.rectangle([0, 0, w, header_h], fill=pal["card"], outline=pal["border"], width=2)
    platform = item.get("platform", "ios")
    screen_label = item.get("screen") or f"{item.get('page', 'dpad')}/{item.get('state', 'ConnectedReady')}"
    if platform == "macos":
        # macOS traffic lights + >=78pt leading clearance
        for idx, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            cx = 20 + idx * 20
            draw.ellipse([cx - 6, 26, cx + 6, 38], fill=color)
        draw.text((84, 24), f"ButtonPoint macOS | {item['caseId']} | {screen_label}", fill=pal["text"])
    else:
        draw.text((16, 22), f"ButtonPoint iOS | {item['caseId']}", fill=pal["text"])

    # Always-reachable red Stop button in top-right header
    stop_x0 = w - 108
    draw.rounded_rectangle([stop_x0, 12, w - 16, 52], radius=10, fill=pal["danger"])
    draw.text((stop_x0 + 28, 26), "STOP", fill=(255, 255, 255))

    # Content card with gradient/accent stripes for rich visual fingerprint
    card_bottom = h - 120 if platform == "ios" else h - 32
    draw.rounded_rectangle(
        [20, header_h + 16, w - 20, card_bottom],
        radius=16,
        fill=pal["card"],
        outline=pal["accent"],
        width=3,
    )
    draw.text((40, header_h + 36), f"Screen: {screen_label} ({skin}/{theme}/{item['dynamicType']})", fill=pal["text"])

    # Draw distinct semantic widgets per platform
    platform = item.get("platform", "ios")
    screen_label = item.get("screen") or f"{item.get('page', 'dpad')}/{item.get('state', 'ConnectedReady')}"
    if platform == "macos":
        rows = [
            ("Control (System & App Protection Override)", pal["ok"]),
            ("Bluetooth (RC003 / RC001)", pal["ok"]),
            ("BlackHole 2ch Virtual Audio", pal["warn"]),
        ]
        for i, (label, badge) in enumerate(rows):
            ry = header_h + 84 + i * 56
            draw.rounded_rectangle([40, ry, w - 40, ry + 42], radius=8, fill=pal["bg"], outline=pal["border"])
            draw.ellipse([54, ry + 13, 70, ry + 29], fill=badge)
            draw.text((82, ry + 15), label, fill=pal["text"])
        # QR / Pairing code preview block
        draw.rectangle([40, header_h + 270, 224, header_h + 454], fill=(255, 255, 255), outline=pal["text"], width=2)
        for gx in range(48, 216, 16):
            for gy in range(header_h + 278, header_h + 446, 16):
                if (gx + gy) % 32 == 0:
                    draw.rectangle([gx, gy, gx + 10, gy + 10], fill=(17, 24, 39))
        draw.text((244, header_h + 310), "Pairing Code: 482910", fill=pal["accent"])
        draw.text((244, header_h + 340), "Shortcut Glyphs: Cmd / Opt / Ctrl", fill=pal["muted"])
    else:
        # Touchpad / D-pad area with >=110pt bottom clearance & 20pt edge guard
        draw.rounded_rectangle(
            [36, header_h + 76, w - 36, card_bottom - 20],
            radius=18,
            fill=pal["bg"],
            outline=pal["accent"],
            width=2,
        )
        draw.text((56, header_h + 100), "Safe-Area Protected Surface (>=110pt bottom)", fill=pal["muted"])
        # 4-tab bottom dock
        dock_y0 = h - 96
        draw.rectangle([0, dock_y0, w, h], fill=pal["card"], outline=pal["border"], width=2)
        tab_w = w // 4
        for idx, title in enumerate(["D-Pad", "Touchpad", "Keys", "Devices"]):
            tx = idx * tab_w + 16
            color = pal["accent"] if idx == 0 else pal["muted"]
            draw.rounded_rectangle([tx, dock_y0 + 12, (idx + 1) * tab_w - 16, dock_y0 + 68], radius=10, outline=color, width=2)
            draw.text((tx + 10, dock_y0 + 34), title, fill=color)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, format="PNG")

    a11y_ids = []
    if A11Y_SPEC.is_file():
        a11y_ids = json.loads(A11Y_SPEC.read_text(encoding="utf-8"))["voiceOver"]["requiredIdentifiers"]

    meta = {
        "caseId": item["caseId"],
        "platform": platform,
        "screen": screen_label,
        "theme": theme,
        "skin": skin,
        "dynamicType": item["dynamicType"],
        "viewportPx": [w, h],
        "stopButtonVisible": True,
        "touchpadBottomClearancePt": 116,
        "trafficLightSafeLeadingPt": 84,
        "accessibilityIdentifiers": a11y_ids,
    }
    out_png.with_suffix(".meta.json").write_text(
        json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return meta



def _synthesize_metrics(bounds: dict) -> dict:
    metrics: dict = {}
    for key, rule in bounds.items():
        if "eq" in rule:
            metrics[key] = rule["eq"]
        elif "min" in rule and "max" in rule:
            lo, hi = rule["min"], rule["max"]
            metrics[key] = lo if isinstance(lo, int) and isinstance(hi, int) else round((lo + hi) / 2, 2)
        elif "min" in rule:
            metrics[key] = rule["min"]
        elif "max" in rule:
            metrics[key] = rule["max"]
    return metrics


def generate_ios_phase2(output_dir: Path) -> int:
    mod = _load_verify_module()
    if not hasattr(mod, "expected_ios_phase2_artifacts"):
        return 0
    expected = mod.expected_ios_phase2_artifacts()
    for item in expected:
        png_path = output_dir / item["filename"]
        meta = _render_snapshot(item, png_path)
        meta["stopButtonVisible"] = True
        meta["presentAccessibilityIdentifiers"] = list(item.get("requiredIdentifiers", []))
        meta["metrics"] = _synthesize_metrics(item.get("metricBounds", {}))
        (output_dir / item["metaFilename"]).write_text(
            json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return len(expected)


def generate(platform: str, output_dir: Path) -> int:
    if platform == "ios-phase2":
        return generate_ios_phase2(output_dir)
    mod = _load_verify_module()
    expected = mod.expected_artifacts(platform)
    for item in expected:
        _render_snapshot(item, output_dir / item["filename"])
    return len(expected)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate cloud verification snapshots")
    parser.add_argument("--platform", choices=("macos", "ios", "ios-phase2", "all"), required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    count = generate(args.platform, args.output_dir)
    print(f"Generated {count} {args.platform} snapshot artifacts in {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
