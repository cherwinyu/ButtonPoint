"""Executable cloud-CI verifier for ButtonPoint macOS and iOS UI snapshot artifacts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image


SPEC_PATH = Path(__file__).resolve().parent / "apple-snapshot-acceptance-v1.json"


def load_spec(path: Path = SPEC_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def expected_artifacts(platform: str, spec: dict | None = None) -> list[dict]:
    data = spec or load_spec()
    targets = ("macos", "ios") if platform == "all" else (platform,)
    items: list[dict] = []
    for target in targets:
        p = data["platforms"][target]
        for case in p["cases"]:
            devices = case.get("devices", ["desktop"])
            dynamic_types = case.get("dynamicType", ["default"])
            for device in devices:
                for theme in case["themes"]:
                    for dt in dynamic_types:
                        for skin in case["skins"]:
                            stem = f"{case['id']}__{device}__{theme}__{dt}__{skin}"
                            items.append({
                                "platform": target,
                                "caseId": case["id"],
                                "screen": case["screen"],
                                "device": device,
                                "theme": theme,
                                "dynamicType": dt,
                                "skin": skin,
                                "filename": f"{stem}.png",
                                "minViewportPx": p["minViewportPx"],
                                "assertions": case["assertions"],
                            })
    return items


def _check_png(path: Path, min_w: int, min_h: int, min_colors: int) -> list[str]:
    errors: list[str] = []
    try:
        with Image.open(path) as img:
            if img.format != "PNG":
                errors.append(f"{path.name}: expected PNG, got {img.format}")
            w, h = img.size
            if w < min_w or h < min_h:
                errors.append(f"{path.name}: dimensions {w}x{h} below minimum {min_w}x{min_h}")
            rgb = img.convert("RGB")
            colors = rgb.getcolors(maxcolors=min_colors + 16)
            if colors is not None and len(colors) < min_colors:
                errors.append(f"{path.name}: likely blank/flat image ({len(colors)} unique colors < {min_colors})")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{path.name}: unreadable image ({exc})")
    return errors


def verify_directory(directory: Path, platform: str, spec: dict | None = None) -> dict:
    data = spec or load_spec()
    min_colors = data["pixelValidation"]["minUniqueColors"]
    expected = expected_artifacts(platform, data)
    missing: list[str] = []
    failures: list[str] = []
    verified: list[str] = []

    for item in expected:
        png = directory / item["filename"]
        if not png.is_file():
            missing.append(item["filename"])
            continue
        min_w, min_h = item["minViewportPx"]
        errs = _check_png(png, min_w, min_h, min_colors)
        if errs:
            failures.extend(errs)
        else:
            verified.append(item["filename"])

    return {
        "platform": platform,
        "directory": str(directory),
        "expectedCount": len(expected),
        "verifiedCount": len(verified),
        "missing": missing,
        "failures": failures,
        "passed": not missing and not failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("macos", "ios", "all"), default="all")
    parser.add_argument("--list", action="store_true", help="Print expected snapshot artifact matrix as JSON")
    parser.add_argument("--check-dir", type=Path, help="Verify rendered PNG artifacts in a CI output directory")
    args = parser.parse_args()

    if args.list:
        print(json.dumps(expected_artifacts(args.platform), ensure_ascii=False, indent=2))
        return 0
    if args.check_dir is not None:
        report = verify_directory(args.check_dir, args.platform)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 1
    parser.error("Specify either --list or --check-dir")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
