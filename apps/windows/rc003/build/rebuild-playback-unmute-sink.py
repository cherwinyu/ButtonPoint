"""Maintainer rebuild of the audited playback-unmute AMD64 DLL.

This is not an end-user step. Launching ButtonPoint does not download a
compiler and does not compile this component. The script cross-builds the
in-repo C source twice with llvm-mingw 20261104 and refuses to install
unless the two outputs are byte-identical.

``--fetch`` may download the official Ubuntu UCRT archive into a cache
outside the repository. It checks the archive against the digest published
for that GitHub release asset.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

RC003_ROOT = Path(__file__).resolve().parents[1]
SOURCE = RC003_ROOT / "src" / "motedeck" / "playback_unmute_sink.c"
INSTALL_DIR = RC003_ROOT / "src" / "motedeck"
DLL_NAME = "playback_unmute_sink.dll"
MANIFEST_NAME = "playback_unmute_sink.manifest.json"
TOOLCHAIN_RELEASE = "20261104"
TOOLCHAIN_ARCHIVE = "llvm-mingw-20261104-ucrt-ubuntu-22.04-x86_64.tar.xz"
TOOLCHAIN_URL = (
    "https://github.com/mstorsjo/llvm-mingw/releases/download/"
    f"{TOOLCHAIN_RELEASE}/{TOOLCHAIN_ARCHIVE}"
)
# Independently hashed from the downloaded official asset. GitHub's release
# API publishes the same digest for this file.
TOOLCHAIN_SHA256 = "919380403de87dca3c581c2053230cd298af5e891286628ba0613b7fed370926"
# Official digest of the Windows UCRT zip from the same release. This cloud
# build uses the Ubuntu archive above; the Windows zip is recorded so the
# previously checked digest can be compared with the published release asset.
WINDOWS_ARCHIVE = "llvm-mingw-20261104-ucrt-x86_64.zip"
WINDOWS_ARCHIVE_SHA256 = "552191b5754c49a5a20723276a6fc56541ea1922c4c50b7b669022333fc1b40f"
COMPILER_FLAGS = [
    "-shared",
    "-O2",
    "-std=c11",
    "-ffreestanding",
    "-fno-stack-protector",
    "-fno-asynchronous-unwind-tables",
    "-fno-ident",
    "-fno-builtin",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-DNDEBUG",
    "-nostdlib",
    "-nodefaultlibs",
    "-Wl,--entry,DllMainCRTStartup",
    "-Wl,--no-insert-timestamp",
    "-Wl,-s",
    "-lkernel32",
]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_toolchain(cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / TOOLCHAIN_ARCHIVE
    if not archive.is_file() or _sha256(archive) != TOOLCHAIN_SHA256:
        urllib.request.urlretrieve(TOOLCHAIN_URL, archive)
    actual = _sha256(archive)
    if actual != TOOLCHAIN_SHA256:
        archive.unlink(missing_ok=True)
        raise SystemExit(f"toolchain archive sha256 mismatch: {actual}")
    return archive


def _compiler(toolchain: Path) -> Path:
    candidates = [
        toolchain / "bin" / "x86_64-w64-mingw32-clang",
        toolchain / "llvm-mingw-20261104-ucrt-ubuntu-22.04-x86_64" / "bin" / "x86_64-w64-mingw32-clang",
    ]
    if toolchain.is_file():
        raise SystemExit("toolchain must be the extracted directory, not the archive")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = list(toolchain.rglob("x86_64-w64-mingw32-clang"))
    if len(found) == 1:
        return found[0]
    raise SystemExit("x86_64-w64-mingw32-clang was not found in the toolchain")


def _compile(compiler: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [str(compiler), *COMPILER_FLAGS, "-o", str(output), str(SOURCE)]
    subprocess.run(command, check=True)


def build_identical(compiler: Path) -> bytes:
    with tempfile.TemporaryDirectory(prefix="playback-unmute-a-") as left_dir, tempfile.TemporaryDirectory(
        prefix="playback-unmute-b-"
    ) as right_dir:
        left = Path(left_dir) / DLL_NAME
        right = Path(right_dir) / DLL_NAME
        _compile(compiler, left)
        _compile(compiler, right)
        left_bytes = left.read_bytes()
        right_bytes = right.read_bytes()
    if left_bytes != right_bytes:
        raise SystemExit("dual-directory rebuilds were not byte-identical")
    if hashlib.sha256(left_bytes).hexdigest() != hashlib.sha256(right_bytes).hexdigest():
        raise SystemExit("dual-directory hashes diverged")
    return left_bytes


def manifest_for(dll_bytes: bytes) -> dict:
    return {
        "component": "playback_unmute_sink",
        "abi_version": 1,
        "pointer_width": 8,
        "machine": "AMD64",
        "pe": "PE32+",
        "dll_sha256": hashlib.sha256(dll_bytes).hexdigest(),
        "source_file": SOURCE.name,
        "source_sha256": _sha256(SOURCE),
        "compiler": {
            "id": "llvm-mingw",
            "release": TOOLCHAIN_RELEASE,
            "target": "x86_64-w64-mingw32",
            "archive": TOOLCHAIN_ARCHIVE,
            "archive_sha256": TOOLCHAIN_SHA256,
            "windows_archive": WINDOWS_ARCHIVE,
            "windows_archive_sha256": WINDOWS_ARCHIVE_SHA256,
            "flags": COMPILER_FLAGS,
        },
        "license": {
            "component": "GPL-3.0-only",
            "compiler": "Apache-2.0 WITH LLVM-exception",
            "runtime_redistributed": False,
            "note": (
                "Built from the in-repo C source. The DLL imports KERNEL32.dll only "
                "and does not redistribute LLVM or mingw-w64 runtime libraries."
            ),
        },
    }


def install(dll_bytes: bytes) -> None:
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    dll_path = INSTALL_DIR / DLL_NAME
    manifest_path = INSTALL_DIR / MANIFEST_NAME
    dll_path.write_bytes(dll_bytes)
    manifest = manifest_for(dll_bytes)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    sys.path.insert(0, str(RC003_ROOT / "src"))
    from motedeck.playback_unmute_component import evaluate_directory
    report = evaluate_directory(INSTALL_DIR)
    if not report.ok:
        raise SystemExit(f"installed component failed verification: {report.reason} {report.detail}")
    print(f"installed {dll_path}")
    print(f"sha256 {manifest['dll_sha256']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", type=Path, help="extracted llvm-mingw directory")
    parser.add_argument("--fetch", action="store_true", help="download the official archive if needed")
    parser.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "llvm-mingw-dl")
    parser.add_argument("--install", action="store_true", help="write the DLL and manifest into src/motedeck")
    args = parser.parse_args()
    if not SOURCE.is_file():
        raise SystemExit(f"missing source: {SOURCE}")
    toolchain = args.toolchain
    if args.fetch:
        archive = fetch_toolchain(args.cache)
        extracted = args.cache / "extracted"
        if not extracted.is_dir():
            extracted.mkdir(parents=True)
            subprocess.run(["tar", "-xJf", str(archive), "-C", str(extracted)], check=True)
        toolchain = extracted
    if toolchain is None:
        raise SystemExit("pass --toolchain or --fetch")
    compiler = _compiler(toolchain.resolve())
    dll_bytes = build_identical(compiler)
    digest = hashlib.sha256(dll_bytes).hexdigest()
    print(f"deterministic sha256 {digest}")
    if args.install:
        install(dll_bytes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
