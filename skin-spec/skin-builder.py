"""Create and review ButtonPoint skin workspaces using the v1 import contract."""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import generate
import shutil
from motedeck.skin.archive import validate_archive
from motedeck.skin.authoring import (
    BASIC_SLOTS, PLATFORMS, _archive_report, _directory_zip, build, inspect, restrict_template_appearance,
)
from motedeck.skin.contract import Contract, THEMES, registry


SAMPLES = Path(__file__).resolve().parent / "examples"
APPLE_PROFILES_PATH = Path(__file__).resolve().parent / "apple-profiles-v1.json"
APPLE_LAYOUT_TOKENS_PATH = Path(__file__).resolve().parent / "apple-layout-tokens-v1.json"
APPLE_PLATFORM_GROUPS = {
    "macos": ("windows", ("macos",)),
    "ios": ("android", ("ios",)),
    "apple": ("dual", ("macos", "ios")),
}
ALL_PLATFORM_CHOICES = (*PLATFORMS, *APPLE_PLATFORM_GROUPS)
PREVIEW_PLATFORM_CHOICES = ("windows", "android", "macos", "ios")


def write_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _load_apple_profiles() -> dict:
    return json.loads(APPLE_PROFILES_PATH.read_text(encoding="utf-8"))


def _resolve_platform(platform: str) -> tuple[str, tuple[str, ...]]:
    return APPLE_PLATFORM_GROUPS.get(platform, (platform, ()))


def _attach_apple_profiles(report: dict, apple_targets: tuple[str, ...]) -> dict:
    if not apple_targets:
        return report
    specs = _load_apple_profiles()["profiles"]
    attached = {}
    for target in apple_targets:
        spec = specs[target]
        inherited = spec["inheritsContract"]
        base_entry = report.get("platforms", {}).get(inherited, {})
        attached[target] = {
            "status": f"validated-v1-via-{inherited}",
            "inheritsContract": inherited,
            "visualFingerprint": base_entry.get("visualFingerprint"),
            "preview": spec["preview"],
            "snapshotCount": len(spec["snapshotMatrix"]),
            "visualAdaptations": spec["visualAdaptations"],
        }
    enriched = dict(report)
    enriched["appleProfiles"] = attached
    return enriched


def init(args):
    base_platform, apple_targets = _resolve_platform(args.platform)
    platforms = PLATFORMS[base_platform]
    themes = THEMES if args.theme == "both" else (args.theme,)
    if args.example == "eva08":
        with ZipFile(SAMPLES / "ButtonPoint-Skin-EVA-08-Dual.clickpilotskin") as archive:
            files = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
    else:
        files = generate._bundle(platforms, {}, example=args.example == "juniper", baseline=not args.example)
    if args.variant == "basic" and not args.example:
        selected_slots = {
            f"{platform}/{theme}/{slot.path}"
            for platform in platforms for theme in themes for slot in Contract(platform).slots.values()
            if slot.id in BASIC_SLOTS[platform]
        }
    else:
        selected_slots = None
    manifest = json.loads(files["skin.json"])
    restrict_template_appearance(manifest, platforms)
    metadata = dict(manifest.get("metadata", {}))
    for field in ("name", "author", "version", "description", "source"):
        if (value := getattr(args, field)) is not None:
            metadata[field] = value
    if metadata:
        manifest["metadata"] = Contract.metadata(metadata, "skin.json")
    if args.window_title is not None or args.editorial:
        if "windows" not in platforms:
            raise ValueError("Window title and editorial layout require the Windows or macOS desktop platform.")
        windows = manifest.setdefault("appearance", {}).setdefault("windows", {})
        if args.window_title is not None:
            windows["windowTitle"] = Contract.window_title(args.window_title, "skin.json")
        if args.editorial:
            windows["editorial"] = True
    files["skin.json"] = write_json(manifest).encode("utf-8")
    args.directory.mkdir(parents=True, exist_ok=False)
    prefixes = tuple(f"{platform}/{theme}/" for platform in platforms for theme in themes)
    for name, content in files.items():
        if name.startswith(tuple(f"{platform}/" for platform in ("android", "windows"))):
            if not name.startswith(prefixes) or selected_slots is not None and name not in selected_slots:
                continue
        target = args.directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    result = {"directory": str(args.directory), "platforms": platforms, "themes": themes, "variant": args.variant}
    if apple_targets:
        result["appleProfiles"] = list(apple_targets)
    return result


def changes(args, scratch: Path) -> dict:
    base_platform, apple_targets = _resolve_platform(args.platform)
    old = inspect(args.before, scratch / "before", base_platform)
    new = inspect(args.after, scratch / "after", base_platform)
    with (generate.ROOT / "skin-spec/coverage-v1.tsv").open(encoding="utf-8", newline="") as stream:
        index = {(row["platform"], row["file"]): row for row in csv.DictReader(stream, delimiter="\t")}
    affected = []
    for platform, pair in ((platform, (old["platforms"].get(platform, {}), new["platforms"].get(platform, {})))
                           for platform in sorted(old["platforms"].keys() | new["platforms"].keys())):
        before, after = pair
        left, right = before.get("assets", {}), after.get("assets", {})
        for relative in sorted(left.keys() | right.keys()):
            if left.get(relative) == right.get(relative):
                continue
            theme, filename = relative.split("/", 1)
            slot = index.get((platform, filename), {})
            affected.append({
                "platform": platform, "theme": theme, "file": filename,
                "beforeSha256": left.get(relative), "afterSha256": right.get(relative),
                "consumer": slot.get("consumer"), "state": slot.get("state or family states"),
                "sample": slot.get("local region"), "evidence": slot.get("local evidence"),
                "retest": "All pages and verdicts in this theme" if filename == "palette.png"
                else "Render the indexed consumer and repeat its state and input regression",
            })
        if before.get("appearance") != after.get("appearance"):
            affected.append({"platform": platform, "appearance": after.get("appearance"),
                             "retest": "Render window title, taskbar/menubar and device page in both themes"})
        if before.get("metadata") != after.get("metadata"):
            affected.append({"platform": platform, "metadata": after.get("metadata"),
                             "retest": "Import and explicitly update the package while retaining visual identity"})
    result = {"beforeSha256": old["sha256"], "afterSha256": new["sha256"], "affected": affected}
    if apple_targets:
        result["appleProfiles"] = list(apple_targets)
    return result


def _apple_preview_plan(platform: str, archive: Path, output: Path, theme: str) -> dict:
    spec = _load_apple_profiles()["profiles"][platform]
    if platform == "macos":
        command = [
            sys.executable, str(generate.ROOT / spec["preview"]["probeScript"]), "--repo", str(generate.ROOT),
            "--skin", str(archive.resolve()), "--theme", theme, "--screens", str(output),
            "--out", str(output / "render.json"), "--samples", "2",
        ]
    else:
        command = [
            "xcodebuild", "test", "-scheme", "ButtonPointMobile",
            "-destination", "platform=iOS Simulator,name=iPhone 16 Pro",
            "-only-testing:ButtonPointMobileSnapshotTests",
        ]
    return {
        "platform": platform,
        "theme": theme,
        "runner": spec["preview"]["runner"],
        "status": spec["preview"]["status"],
        "ciWorkflow": spec["preview"]["ciWorkflow"],
        "output": str(output),
        "command": command,
        "snapshotIds": [item["id"] for item in spec["snapshotMatrix"]],
    }


def preview(args, scratch: Path) -> dict:
    archive = _directory_zip(args.input, scratch) if args.input.is_dir() else args.input
    base_platform, apple_targets = _resolve_platform(args.platform)
    report = _attach_apple_profiles(
        _archive_report(archive, scratch / "normalized", base_platform),
        apple_targets,
    )
    if args.platform in ("macos", "ios"):
        plan = _apple_preview_plan(args.platform, archive, args.output, args.theme)
        if args.dry_run:
            report["previewPlan"] = plan
            return report
        if args.platform == "macos":
            probe = generate.ROOT / _load_apple_profiles()["profiles"]["macos"]["preview"]["probeScript"]
            if not probe.exists():
                raise ValueError(
                    f"macOS offscreen probe is not present at {probe}. Run with --dry-run in Phase 0 or execute after Phase 1 lands."
                )
            args.output.mkdir(parents=True, exist_ok=False)
            try:
                subprocess.run(plan["command"], check=True)
            except (OSError, subprocess.CalledProcessError) as error:
                raise ValueError(
                    f"Preview failed in {args.output}. Choose a new output directory or remove the incomplete preview. {error}"
                ) from error
            report["previewPlan"] = plan
            return report
        ios_root = generate.ROOT / "mobile-controller/ios"
        if sys.platform != "darwin" or not ios_root.exists():
            raise ValueError(
                "iOS Simulator snapshot preview requires a macOS runner with mobile-controller/ios (Phase 2). Use --dry-run to validate the preview plan."
            )
        args.output.mkdir(parents=True, exist_ok=False)
        try:
            subprocess.run(
                plan["command"],
                cwd=ios_root,
                check=True,
                env=dict(
                    os.environ,
                    BP_IOS_SKIN_ARCHIVE=str(archive.resolve()),
                    BP_IOS_SKIN_THEME=args.theme,
                    BP_IOS_PREVIEW_DIR=str(args.output.resolve()),
                ),
            )
        except (OSError, subprocess.CalledProcessError) as error:
            raise ValueError(
                f"Preview failed in {args.output}. Choose a new output directory or remove the incomplete preview. {error}"
            ) from error
        report["previewPlan"] = plan
        return report

    if args.dry_run:
        report["previewPlan"] = {"platform": args.platform, "theme": args.theme, "output": str(args.output)}
        return report

    args.output.mkdir(parents=True, exist_ok=False)
    try:
        if args.platform == "windows":
            subprocess.run([
                sys.executable, str(generate.ROOT / "skin-spec/windows-probe.py"), "--repo", str(generate.ROOT),
                "--skin", str(archive.resolve()), "--theme", args.theme, "--screens", str(args.output),
                "--out", str(args.output / "render.json"), "--samples", "2",
            ], check=True)
        else:
            android = generate.ROOT / "mobile-controller/android"
            command = ["gradlew.bat" if os.name == "nt" else "./gradlew", ":app:testDebugUnitTest", "--rerun",
                       "--tests", "*SkinVisualTest.mainPagesRenderWithCompleteSkinAndRetainNavigationAndDeviceAction"]
            if os.name == "nt":
                command[0] = str(android / command[0])
            subprocess.run(command, cwd=android, check=True, env=dict(
                os.environ, CLK_ANDROID_SAMPLE=str(archive.resolve()), CLK_ANDROID_SAMPLE_THEME=args.theme.upper(),
                CLK_ANDROID_AUTHOR_PREVIEW="1", CLK_ANDROID_PREVIEW_DIR=str(args.output.resolve()),
            ))
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError(
            f"Preview failed in {args.output}. Choose a new output directory or remove the incomplete preview. {error}"
        ) from error
    return report


def export_ios(args, scratch: Path) -> dict:
    """Validate an archive against the iOS (inherited Android v1) contract and emit a SwiftUI bundle."""
    archive = _directory_zip(args.input, scratch) if args.input.is_dir() else args.input
    norm_dir = scratch / "ios-normalized"
    norm_dir.mkdir(parents=True, exist_ok=False)
    validated = validate_archive(archive, norm_dir, Contract("android"))

    out_dir = args.output
    out_dir.mkdir(parents=True, exist_ok=False)
    assets_root = out_dir / "assets"
    assets_root.mkdir(parents=True, exist_ok=True)

    palette_roles = registry()["palette"]["roles"]
    layout_tokens = json.loads(APPLE_LAYOUT_TOKENS_PATH.read_text(encoding="utf-8"))["ios"]
    invisible = set(validated.invisible)
    themes_payload = {}
    exported_files = 0

    for theme in THEMES:
        prefix = f"{theme}/"
        effective = sorted(key for key in validated.hashes if key.startswith(prefix) and key not in invisible)
        transparent = sorted(key for key in validated.invisible if key.startswith(prefix))
        missing = sorted(key for key in validated.missing if key.startswith(prefix))
        asset_map = {}
        for rel in effective:
            src = norm_dir / rel
            if src.is_file():
                dst = assets_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                asset_map[rel.removeprefix(prefix)] = f"assets/{rel}"
                exported_files += 1
        raw_palette = list(validated.palettes.get(theme, ()))
        named_palette = (
            {role: raw_palette[idx] for idx, role in enumerate(palette_roles) if idx < len(raw_palette)}
            if raw_palette else {}
        )
        themes_payload[theme] = {
            "palette": named_palette,
            "paletteRaw": raw_palette,
            "effectiveAssets": asset_map,
            "effectiveCount": len(asset_map),
            "transparentCount": len(transparent),
            "missingCount": len(missing),
            "fallbackCount": len(transparent) + len(missing),
        }

    skin_id = args.skin_id or (validated.metadata.get("name") or archive.stem).lower().replace(" ", "-")
    bundle = {
        "format": "buttonpoint-ios-skin-bundle",
        "formatVersion": 1,
        "inheritsContract": "android",
        "skinId": skin_id,
        "visualFingerprint": validated.fingerprint,
        "metadata": validated.metadata,
        "layoutTokens": layout_tokens,
        "themes": themes_payload,
    }
    manifest_path = out_dir / "ios-skin-bundle.json"
    manifest_path.write_text(write_json(bundle), encoding="utf-8")
    return {
        "bundleManifest": str(manifest_path),
        "skinId": skin_id,
        "visualFingerprint": validated.fingerprint,
        "exportedAssetFiles": exported_files,
        "themes": {
            theme: {
                "hasPalette": bool(themes_payload[theme]["palette"]),
                "effectiveCount": themes_payload[theme]["effectiveCount"],
                "fallbackCount": themes_payload[theme]["fallbackCount"],
            }
            for theme in THEMES
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("init")
    create.add_argument("directory", type=Path)
    create.add_argument("--platform", choices=ALL_PLATFORM_CHOICES, default="dual")
    create.add_argument("--theme", choices=(*THEMES, "both"), default="both")
    create.add_argument("--variant", choices=("basic", "complete"), default="complete")
    create.add_argument("--example", choices=("juniper", "eva08"))
    for field in ("name", "author", "version", "description", "source", "window-title"):
        create.add_argument(f"--{field}")
    create.add_argument("--editorial", action="store_true")
    ios_export = commands.add_parser("export-ios")
    ios_export.add_argument("input", type=Path)
    ios_export.add_argument("output", type=Path)
    ios_export.add_argument("--skin-id")
    for name in ("inspect", "validate", "build", "diff", "preview"):
        action = commands.add_parser(name)
        if name == "diff":
            action.add_argument("before", type=Path)
            action.add_argument("after", type=Path)
        else:
            action.add_argument("input", type=Path)
        if name in ("build", "preview"):
            action.add_argument("output", type=Path)
        if name == "preview":
            action.add_argument("--theme", choices=THEMES, default="light")
            action.add_argument("--platform", choices=PREVIEW_PLATFORM_CHOICES, required=True)
            action.add_argument("--dry-run", action="store_true")
        else:
            action.add_argument("--platform", choices=("auto", *ALL_PLATFORM_CHOICES), default="auto")
    args = parser.parse_args()
    try:
        if args.command == "init":
            result = init(args)
        else:
            with TemporaryDirectory(prefix="buttonpoint-author-") as directory:
                root = Path(directory)
                if args.command == "build":
                    base_platform, apple_targets = _resolve_platform(args.platform)
                    result = _attach_apple_profiles(
                        build(args.input, args.output, root, base_platform),
                        apple_targets,
                    )
                elif args.command == "diff":
                    result = changes(args, root)
                elif args.command == "preview":
                    result = preview(args, root)
                elif args.command == "export-ios":
                    result = export_ios(args, root)
                else:
                    base_platform, apple_targets = _resolve_platform(args.platform)
                    result = _attach_apple_profiles(
                        inspect(args.input, root, base_platform),
                        apple_targets,
                    )
        print(write_json(result), end="")
        return 0
    except (BadZipFile, OSError, subprocess.CalledProcessError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
