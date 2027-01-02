"""Executable cloud-CI verifier for ButtonPoint macOS and iOS UI snapshot artifacts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image


SPEC_PATH = Path(__file__).resolve().parent / "apple-snapshot-acceptance-v1.json"
IOS_PHASE2_SPEC_PATH = Path(__file__).resolve().parent / "ios-phase2-simulator-acceptance-v1.json"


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


def expected_ios_phase2_artifacts(spec: dict | None = None) -> list[dict]:
    data = spec or load_spec(IOS_PHASE2_SPEC_PATH)
    items: list[dict] = []
    for case in data["cases"]:
        for theme in case["themes"]:
            for skin in case["skins"]:
                stem = f"{case['id']}__{case['device']}__{theme}__{case['dynamicType']}__{skin}"
                items.append({
                    "platform": "ios",
                    "caseId": case["id"],
                    "screen": f"{case['page']}:{case['state']}",
                    "category": case["category"],
                    "page": case["page"],
                    "state": case["state"],
                    "device": case["device"],
                    "theme": theme,
                    "dynamicType": case["dynamicType"],
                    "skin": skin,
                    "filename": f"{stem}.png",
                    "metaFilename": f"{stem}.meta.json",
                    "minViewportPx": case["minViewportPx"],
                    "requiredIdentifiers": case["requiredIdentifiers"],
                    "metricBounds": case["metricBounds"],
                })
    return items


def _check_metric_bounds(meta_name: str, metrics: dict, bounds: dict) -> list[str]:
    errors: list[str] = []
    for key, rule in bounds.items():
        if key not in metrics:
            errors.append(f"{meta_name}: missing metric '{key}'")
            continue
        actual = metrics[key]
        if "eq" in rule and actual != rule["eq"]:
            errors.append(f"{meta_name}: metric '{key}'={actual!r} != {rule['eq']!r}")
        if "min" in rule and (not isinstance(actual, (int, float)) or actual < rule["min"]):
            errors.append(f"{meta_name}: metric '{key}'={actual!r} < min {rule['min']!r}")
        if "max" in rule and (not isinstance(actual, (int, float)) or actual > rule["max"]):
            errors.append(f"{meta_name}: metric '{key}'={actual!r} > max {rule['max']!r}")
    return errors


def verify_ios_phase2_directory(directory: Path, spec: dict | None = None) -> dict:
    data = spec or load_spec(IOS_PHASE2_SPEC_PATH)
    min_colors = load_spec()["pixelValidation"]["minUniqueColors"]
    expected = expected_ios_phase2_artifacts(data)
    missing: list[str] = []
    failures: list[str] = []
    verified: list[str] = []

    for item in expected:
        png = directory / item["filename"]
        meta_path = directory / item["metaFilename"]
        if not png.is_file():
            missing.append(item["filename"])
        if not meta_path.is_file():
            missing.append(item["metaFilename"])
        if not png.is_file() or not meta_path.is_file():
            continue

        min_w, min_h = item["minViewportPx"]
        errs = _check_png(png, min_w, min_h, min_colors)
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{meta_path.name}: invalid JSON ({exc})")
            meta = None

        if isinstance(meta, dict):
            if meta.get("stopButtonVisible") is not True:
                errs.append(f"{meta_path.name}: stopButtonVisible must be true")
            present = set(meta.get("presentAccessibilityIdentifiers", []))
            missing_ids = [aid for aid in item["requiredIdentifiers"] if aid not in present]
            if missing_ids:
                errs.append(f"{meta_path.name}: missing accessibilityIdentifiers {missing_ids}")
            errs.extend(_check_metric_bounds(meta_path.name, meta.get("metrics", {}), item["metricBounds"]))

        if errs:
            failures.extend(errs)
        else:
            verified.append(item["filename"])

    return {
        "platform": "ios-phase2",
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
    parser.add_argument("--list-ios-phase2", action="store_true", help="Print Phase 2 iOS Simulator acceptance matrix")
    parser.add_argument("--check-ios-phase2-dir", type=Path, help="Verify Phase 2 iOS Simulator PNG + meta.json artifacts")
    args = parser.parse_args()

    if args.list:
        print(json.dumps(expected_artifacts(args.platform), ensure_ascii=False, indent=2))
        return 0
    if args.list_ios_phase2:
        print(json.dumps(expected_ios_phase2_artifacts(), ensure_ascii=False, indent=2))
        return 0
    if args.check_dir is not None:
        report = verify_directory(args.check_dir, args.platform)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 1
    if args.check_ios_phase2_dir is not None:
        report = verify_ios_phase2_directory(args.check_ios_phase2_dir)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 1
    parser.error("Specify --list, --check-dir, --list-ios-phase2, or --check-ios-phase2-dir")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
