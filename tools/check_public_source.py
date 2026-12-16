"""Verify distribution evidence against the files in a public checkout."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
RECEIPT = ".buttonpoint-public-distribution.json"
ANDROID_INPUTS = (
    "mobile-controller/android/app/src",
    "apps/windows/rc003/src/motedeck/mobile_controller/shared",
    "skin-spec/bundled",
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify(root: Path) -> int:
    receipt_path = root / RECEIPT
    if receipt_path.resolve() != receipt_path or not receipt_path.is_file():
        raise ValueError("public distribution receipt is missing or redirected")
    receipt = json.loads(receipt_path.read_bytes())
    if receipt["format"] != 1 or receipt["status"] != "passed":
        raise ValueError("strict distribution review has not passed")
    files = receipt["files"]
    extras = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "--others", "--exclude-standard"]
    )
    if extras:
        raise ValueError("untracked files differ from the reviewed public manifest")
    ignored_sources = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "--others", "--ignored",
         "--exclude-standard", "--", *ANDROID_INPUTS]
    )
    if ignored_sources:
        raise ValueError("ignored files may introduce unreviewed Android build inputs")
    paths = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "--cached"]
    ).decode("utf-8").rstrip("\0").split("\0")
    if len(paths) != len(set(paths)) or set(paths) != set(files) | {RECEIPT}:
        raise ValueError("tracked paths differ from the reviewed public manifest")
    if ".buttonpoint-public-source" not in files:
        raise ValueError("public source marker missing from the reviewed manifest")
    for path, entry in files.items():
        source = root / path
        if not source.is_file() or source.resolve() != source or sha256(source.read_bytes()) != entry["sha256"]:
            raise ValueError(f"public source hash differs from distribution evidence: {path}")
        asset = source.suffix.lower() in {".zip", ".clickpilotskin", ".jar", ".dll", ".exe", ".png", ".jpg", ".ico", ".svg"}
        expected = {"basis_recorded"} if asset else {"source_reviewed", "basis_recorded"}
        if entry.get("distribution") not in expected:
            raise ValueError(f"pending asset distribution review: {path}")
    return len(files)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        print(f"ButtonPoint public distribution evidence verified for {verify(ROOT)} files")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Public distribution evidence rejected: {error}\n")


if __name__ == "__main__":
    main()
