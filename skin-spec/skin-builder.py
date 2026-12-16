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
from motedeck.skin.authoring import (
    BASIC_SLOTS, PLATFORMS, _archive_report, _directory_zip, build, inspect, restrict_template_appearance,
)
from motedeck.skin.contract import Contract, THEMES


SAMPLES = Path(__file__).resolve().parent / "examples"


def write_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def init(args):
    platforms = PLATFORMS[args.platform]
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
            raise ValueError("Window title and editorial layout require the Windows platform.")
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
    return {"directory": str(args.directory), "platforms": platforms, "themes": themes, "variant": args.variant}


def changes(args, scratch: Path) -> dict:
    old = inspect(args.before, scratch / "before", args.platform)
    new = inspect(args.after, scratch / "after", args.platform)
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
                             "retest": "Render window title, taskbar and device page in both themes"})
        if before.get("metadata") != after.get("metadata"):
            affected.append({"platform": platform, "metadata": after.get("metadata"),
                             "retest": "Import and explicitly update the package while retaining visual identity"})
    return {"beforeSha256": old["sha256"], "afterSha256": new["sha256"], "affected": affected}


def preview(args, scratch: Path) -> dict:
    archive = _directory_zip(args.input, scratch) if args.input.is_dir() else args.input
    report = _archive_report(archive, scratch / "normalized", args.platform)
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("init")
    create.add_argument("directory", type=Path)
    create.add_argument("--platform", choices=PLATFORMS, default="dual")
    create.add_argument("--theme", choices=(*THEMES, "both"), default="both")
    create.add_argument("--variant", choices=("basic", "complete"), default="complete")
    create.add_argument("--example", choices=("juniper", "eva08"))
    for field in ("name", "author", "version", "description", "source", "window-title"):
        create.add_argument(f"--{field}")
    create.add_argument("--editorial", action="store_true")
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
            action.add_argument("--platform", choices=("windows", "android"), required=True)
        else:
            action.add_argument("--platform", choices=("auto", *PLATFORMS), default="auto")
    args = parser.parse_args()
    try:
        if args.command == "init":
            result = init(args)
        else:
            with TemporaryDirectory(prefix="buttonpoint-author-") as directory:
                root = Path(directory)
                if args.command == "build":
                    result = build(args.input, args.output, root, args.platform)
                elif args.command == "diff":
                    result = changes(args, root)
                elif args.command == "preview":
                    result = preview(args, root)
                else:
                    result = inspect(args.input, root, args.platform)
        print(write_json(result), end="")
        return 0
    except (BadZipFile, OSError, subprocess.CalledProcessError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
