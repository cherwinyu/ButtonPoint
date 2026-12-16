"""Build and validate files from an author workspace without changing the skin library."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import stat
import sys
import uuid
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .archive import validate_archive
from .contract import Contract, REGISTRY_PATH, SkinError, THEMES, registry, strict_json

PLATFORMS = {"windows": ("windows",), "android": ("android",), "dual": ("windows", "android")}
BASIC_SLOTS = {
    "windows": {"surfaces/titlebar", "surfaces/sidebar", "app/title", "controls/button-normal"},
    "android": {"surfaces/header", "surfaces/device-card-normal", "touchpad/surface", "dock/background"},
}
HELP_FILES = {"skin.json", "README.txt", "LICENSE.txt", "ARTWORK-NOTES.txt"}


def write_zip(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "w") as archive:
        for name, content in entries:
            info = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=6)


def _directory_zip(directory: Path, scratch: Path) -> Path:
    allowed = {
        f"{platform}/{theme}/{name}"
        for platform in ("windows", "android") for theme in THEMES for name in Contract(platform).slots
    }
    if directory.is_symlink() or directory.is_junction():
        raise ValueError("Use a regular workspace directory.")
    sizes = registry()["budgets"]
    files = []
    total = 0
    for root, directories, names in directory.walk(follow_symlinks=False):
        for parent in directories:
            item = root / parent
            if item.is_symlink() or item.is_junction():
                raise ValueError(f"{item.relative_to(directory)}: use a regular directory.")
        for name in names:
            file = root / name
            relative = file.relative_to(directory).as_posix()
            info = file.lstat()
            if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError(f"{relative}: use a regular file.")
            if relative not in HELP_FILES and not relative.startswith("guides/") and relative not in allowed:
                raise ValueError(f"{relative}: use a registered slot path from guides/slots.tsv or remove this file.")
            total += info.st_size
            if total > sizes["totalBytes"] or len(files) >= sizes["entries"]:
                raise SkinError("budget", relative)
            files.append((relative, file))
    if not any(name == "skin.json" for name, _ in files):
        raise SkinError("manifest", "skin.json")
    draft = scratch / "workspace.clickpilotskin"
    write_zip(draft, ((name, file.read_bytes()) for name, file in sorted(files)))
    return draft


def _archive_report(archive: Path, scratch: Path, platform: str) -> dict:
    sizes = registry()["budgets"]
    if archive.stat().st_size > sizes["archiveBytes"]:
        raise SkinError("budget", archive.name)
    with ZipFile(archive) as source:
        files = {item.filename: item for item in source.infolist() if not item.is_dir()}
        root = next((name.removesuffix("skin.json") for name in files
                     if name == "skin.json" or name.count("/") == 1 and name.endswith("/skin.json")), "")
        manifest_info = files.get(root + "skin.json")
        if manifest_info is None or manifest_info.file_size > sizes["jsonBytes"]:
            raise SkinError("manifest", "skin.json")
        try:
            with source.open(manifest_info) as stream:
                manifest = strict_json(stream.read(sizes["jsonBytes"] + 1), "skin.json")
        except (RuntimeError, zlib.error) as error:
            raise SkinError("archive", "skin.json") from error
    if not isinstance(manifest, dict):
        raise SkinError("manifest", "skin.json")
    discovered = {
        candidate for candidate in ("windows", "android")
        if any(name.casefold().startswith(root.casefold() + candidate + "/") for name in files)
    }
    appearance = manifest.get("appearance")
    if isinstance(appearance, dict) and "windows" in appearance:
        discovered.add("windows")
    requested = discovered if platform == "auto" else set(PLATFORMS[platform])
    if not requested:
        requested = {"windows"}
    for candidate in sorted(requested):
        # Each invocation gets a fresh target even when comparing two archives.
        (scratch / candidate).mkdir(parents=True, exist_ok=False)
    coverage = {
        candidate: {"status": "discovered-not-validated"}
        for candidate in discovered - requested
    }
    for candidate in sorted(requested):
        result = validate_archive(archive, scratch / candidate, Contract(candidate))
        themes = {}
        for theme in THEMES:
            prefix = theme + "/"
            themes[theme] = {
                "effective": sorted(key for key in result.hashes if key.startswith(prefix) and key not in result.invisible),
                "transparent": [key for key in result.invisible if key.startswith(prefix)],
                "missing": [key for key in result.missing if key.startswith(prefix)],
                "orphaned": [key for key in result.orphaned if key.startswith(prefix)],
                "palette": theme in result.palettes,
            }
        coverage[candidate] = {
            "status": "validated-v1",
            "visualFingerprint": result.fingerprint,
            "assets": result.original_hashes,
            "themes": themes,
            "metadata": result.metadata,
        }
        if candidate == "windows":
            coverage[candidate]["appearance"] = {"windowTitle": result.window_title, "editorial": result.editorial}
    with archive.open("rb") as data:
        digest = hashlib.file_digest(data, "sha256").hexdigest()
    return {"sha256": digest, "platforms": coverage}


def inspect(path: Path, scratch: Path, platform: str) -> dict:
    archive = _directory_zip(path, scratch) if path.is_dir() else path
    return _archive_report(archive, scratch / "normalized", platform)


def build(source: Path, output: Path, scratch: Path, platform: str) -> dict:
    if not source.is_dir() or output.resolve().is_relative_to(source.resolve()):
        raise ValueError("Build from an author workspace and save the archive outside that workspace.")
    archive = _directory_zip(source, scratch)
    report = _archive_report(archive, scratch / "normalized", platform)
    _publish(archive, output)
    return report


def edit_archive(source: Path, output: Path, options: dict, scratch: Path) -> dict:
    limit = registry()["budgets"]["archiveBytes"]
    snapshot = scratch / "source-snapshot.zip"
    scratch.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as incoming, snapshot.open("xb") as saved:
        remaining = limit
        while chunk := incoming.read(min(1024 * 1024, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise SkinError("budget", source.name)
            saved.write(chunk)
    original = _archive_report(snapshot, scratch / "original", "auto")
    with ZipFile(snapshot) as archive:
        files = [info for info in archive.infolist() if not info.is_dir()]
        root = next(info for info in files
                    if info.filename == "skin.json"
                    or info.filename.count("/") == 1 and info.filename.endswith("/skin.json"))
        manifest = strict_json(archive.read(root), root.filename)
        if options["replaceMetadata"]:
            manifest.pop("metadata", None)
            if metadata := Contract.metadata(options["metadata"], root.filename):
                manifest["metadata"] = metadata
        if options["replaceWindows"]:
            if "windows" not in original["platforms"]:
                raise ValueError("Windows title and page layout require a Windows skin.")
            appearance = manifest.get("appearance", {})
            appearance.pop("windows", None)
            override = _windows_appearance(options, root.filename)
            if override:
                appearance["windows"] = override
            if appearance:
                manifest["appearance"] = appearance
            else:
                manifest.pop("appearance", None)
        manifest_bytes = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        draft = scratch / "edited.zip"
        write_zip(draft, ((info.filename, manifest_bytes if info is root else archive.read(info)) for info in files))
    report = _archive_report(draft, scratch / "edited", "auto")
    _publish(draft, output)
    return report


def _publish(archive: Path, output: Path):
    if output.suffix.lower() not in (".zip", ".clickpilotskin"):
        raise ValueError("Use a .zip or .clickpilotskin output filename.")
    if output.exists():
        raise ValueError("Choose a new output filename. This file already exists.")
    output.parent.mkdir(parents=True, exist_ok=True)
    # tempfile retries permission errors on Windows when the directory looks writable,
    # including write-protected FAT volumes. A private, exclusively created directory
    # needs only one attempt and preserves the original error for the user.
    local = output.parent / f".skin-build-{uuid.uuid4().hex}"
    local.mkdir(mode=0o700)
    try:
        staged = local / output.name
        staged.write_bytes(archive.read_bytes())
        try:
            if os.name == "nt":
                # On Windows rename is same-volume here and fails if the target exists.
                # It does not require the destination filesystem to support hard links.
                staged.rename(output)
            else:
                os.link(staged, output)
        except FileExistsError as error:
            raise ValueError("Choose a new output filename. This file already exists.") from error
        except OSError as error:
            if os.name != "nt" and error.errno in (errno.ENOTSUP, errno.EPERM):
                raise ValueError("Save to a volume that supports publishing a new file without overwriting.") from error
            raise
    finally:
        shutil.rmtree(local)


def author_asset(name: str, folder: str) -> Path:
    resource = REGISTRY_PATH.with_name(name)
    if resource.is_file():
        return resource
    if not getattr(sys, "frozen", False):
        for ancestor in REGISTRY_PATH.parents:
            spec = ancestor / "skin-spec"
            if (spec / "generate.py").is_file():
                source = spec / folder / name
                if source.is_file():
                    return source
                break
    raise SkinError("archive", name)


def has_example_template() -> bool:
    try:
        author_asset("ButtonPoint-Skin-EVA-08-Dual.clickpilotskin", "examples")
    except SkinError:
        return False
    return True


def restrict_template_appearance(manifest: dict, platforms: tuple[str, ...]) -> None:
    if "windows" not in platforms:
        manifest.pop("appearance", None)


def _windows_appearance(options: dict, path: str) -> dict:
    title = Contract.window_title(options["windowTitle"], path)
    result = {"windowTitle": title} if title else {}
    if options["editorial"]:
        result["editorial"] = True
    return result


def export_template(output: Path, options: dict, scratch: Path) -> dict:
    platforms = PLATFORMS[options["platform"]]
    themes = THEMES if options["theme"] == "both" else (options["theme"],)
    if any(theme not in THEMES for theme in themes):
        raise ValueError("Choose light, dark, or both themes.")
    example = options["example"] == "eva08"
    if example:
        samples = [author_asset("ButtonPoint-Skin-EVA-08-Dual.clickpilotskin", "examples")]
    else:
        samples = [
            author_asset(f"ButtonPoint-Skin-Template-{platform.title()}.zip", "bundled")
            for platform in platforms
        ]
    selected = {
        f"{platform}/{theme}/{slot.path}"
        for platform in platforms for theme in themes for slot in Contract(platform).slots.values()
        if example or options["variant"] == "complete" or slot.id in BASIC_SLOTS[platform]
    }
    entries = {}
    atlas = []
    for sample in samples:
        with ZipFile(sample) as source:
            for item in source.infolist():
                name = item.filename
                if item.is_dir() or name in entries:
                    continue
                if name == "guides/slots.tsv":
                    lines = source.read(name).decode("utf-8-sig").splitlines()
                    atlas.extend(lines[1:] if atlas else lines)
                elif name in HELP_FILES or name.startswith("guides/") or name in selected:
                    entries[name] = source.read(name)
    if atlas:
        entries["guides/slots.tsv"] = ("\n".join(atlas) + "\n").encode("utf-8-sig")
    manifest = strict_json(entries["skin.json"], "skin.json")
    restrict_template_appearance(manifest, platforms)
    manifest["metadata"] = Contract.metadata(options["metadata"], "skin.json")
    if "windows" in platforms and (override := _windows_appearance(options, "skin.json")):
        manifest["appearance"] = {"windows": override}
    entries["skin.json"] = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    archive = scratch / "template.zip"
    write_zip(archive, sorted(entries.items()))
    report = _archive_report(archive, scratch / "normalized", options["platform"])
    _publish(archive, output)
    return report
