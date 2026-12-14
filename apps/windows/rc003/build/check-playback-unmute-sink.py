"""Compile and run the portable callback self-test.

A successful ELF or host compile does not certify the Win64 COM calling
convention or a real WASAPI session. Those remain a manual Windows probe.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "playback_unmute_sink.c"
HARNESS = Path(__file__).resolve().parent / "playback_unmute_sink_refcount_harness.c"


def main() -> int:
    compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if compiler is None:
        print("SKIPPED: no C compiler for the portable callback self-test")
        return 2
    with tempfile.TemporaryDirectory() as temporary:
        binary = Path(temporary) / "playback-unmute-sink-selftest"
        compiled = subprocess.run(
            [
                compiler,
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-DPLAYBACK_UNMUTE_SINK_SELFTEST",
                "-o",
                str(binary),
                str(SOURCE),
            ],
            check=False,
            text=True,
        )
        if compiled.returncode != 0:
            print("FAIL: portable callback self-test did not compile")
            return compiled.returncode
        ran = subprocess.run([str(binary)], check=False, text=True)
        if ran.returncode != 0:
            print("FAIL: portable callback self-test failed")
            return ran.returncode
        refcount = Path(temporary) / "playback-unmute-sink-refcount"
        compiled = subprocess.run(
            [
                compiler,
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(SOURCE.parent),
                "-o",
                str(refcount),
                str(HARNESS),
            ],
            check=False,
            text=True,
        )
        if compiled.returncode != 0:
            print("FAIL: refcount harness did not compile")
            return compiled.returncode
        ran = subprocess.run([str(refcount)], check=False, text=True)
        if ran.returncode != 0:
            print("FAIL: refcount harness failed")
            return ran.returncode
    print(
        "SKIPPED: Win64 vtable ABI and real WASAPI were not executed. "
        f"host={sys.platform}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
