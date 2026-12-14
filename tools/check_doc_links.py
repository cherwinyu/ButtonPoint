"""Check relative inline and reference-style Markdown links in tracked files."""

import posixpath
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
FENCES = re.compile(r"(?sm)^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[^\n]*$")
LINK = re.compile(r"!?\[[^\]\n]+\]\(\s*(?:<([^>\n]+)>|([^\s)]+))[^)\n]*\)")
REFERENCE = re.compile(r"(?m)^ {0,3}\[[^\]\n]+\]:\s*(?:<([^>\n]+)>|([^\s]+))")
HTML = re.compile(r"""(?:href|src)=(?:"([^"\n]+)"|'([^'\n]+)')""", re.I)


def targets(body: str):
    body = FENCES.sub("", body)
    for pattern in (LINK, REFERENCE, HTML):
        for link in pattern.finditer(body):
            yield next(group for group in link.groups() if group is not None)


def relative_target(document: str, raw: str) -> str | None:
    if raw.startswith(("#", "/")) or re.match(r"^[a-z][a-z0-9+.-]*:", raw, re.I):
        return None
    path = unquote(urlsplit(raw).path)
    if not path:
        return None
    return posixpath.normpath(posixpath.join(posixpath.dirname(document), path))


def check(paths: set[str], root: Path):
    directories = {parent.as_posix() for name in paths for parent in Path(name).parents}
    markdown = sorted(name for name in paths if name.lower().endswith(".md"))
    missing = []
    for document in markdown:
        for raw in targets((root / document).read_text(encoding="utf-8-sig")):
            target = relative_target(document, raw)
            if target is not None and target not in paths and target not in directories:
                missing.append((document, raw))
    return len(markdown), missing


def main() -> int:
    raw = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"])
    count, missing = check(set(filter(None, raw.decode("utf-8").split("\0"))), ROOT)
    for document, raw in missing:
        print(f"{document}: {raw}")
    print(f"{count} Markdown documents, {len(missing)} missing relative targets")
    return int(bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
