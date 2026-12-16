#!/usr/bin/env python3
"""Per-module isolated unittest runner for ButtonPoint on Linux."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TESTS = ROOT / "tests"
PY = Path(sys.executable)
OUT = Path(os.environ.get("CLICKPILOT_QA_OUTPUT", str(ROOT / ".build/linux-qa")))
RUN_DIR = OUT / "unittest-runs-final"
RUN_DIR.mkdir(parents=True, exist_ok=True)

# Longer timeouts for the huge Qt suites
DEFAULT_TIMEOUT = 180
LONG_TIMEOUTS = {
    "test_qt_settings_app": 900,
    "test_settings_configuration_flow": 300,
    "test_build_artifacts": 300,
    "test_package_identity_compat": 240,
    "test_windows_diagnostics": 300,
}

modules = sorted(
    p.stem
    for p in TESTS.glob("test_*.py")
)
# also tests/windows if present
for p in TESTS.rglob("test_*.py"):
    rel = p.relative_to(TESTS)
    if rel.parent == Path("."):
        continue
    name = ".".join(rel.with_suffix("").parts)
    modules.append(name)
# unique preserve order
seen = set()
ordered = []
for m in modules:
    if m not in seen:
        seen.add(m)
        ordered.append(m)
modules = ordered

# Prefer running heavier Qt modules later so we get core results first
def sort_key(name: str):
    heavy = name.endswith("test_qt_settings_app") or "test_qt_settings_app" in name
    return (1 if heavy else 0, name)

modules = sorted(modules, key=sort_key)

summary_rows = []
started = time.time()
index_path = OUT / "unittest-progress-final.json"

for i, name in enumerate(modules, 1):
    timeout = LONG_TIMEOUTS.get(name.split(".")[-1], DEFAULT_TIMEOUT)
    log_path = RUN_DIR / f"{name.replace('.', '_')}.log"
    env = os.environ.copy()
    isol = OUT / "qa-home" / name.replace(".", "_")
    isol.mkdir(parents=True, exist_ok=True)
    env.update({
        "PYTHONPATH": str(SRC),
        "QT_QPA_PLATFORM": "offscreen",
        "QT_QUICK_BACKEND": "software",
        "QT_LOGGING_RULES": "*.debug=false",
        "RC003_DISABLE_LIVE_INPUT": "1",
        "HOME": str(isol),
        "XDG_CONFIG_HOME": str(isol / "xdg-config"),
        "XDG_DATA_HOME": str(isol / "xdg-data"),
        "XDG_CACHE_HOME": str(isol / "xdg-cache"),
        "XDG_RUNTIME_DIR": str(isol / "xdg-runtime"),
        "PYTHONUNBUFFERED": "1",
    })
    # Do not set REMOTE_MIC_ISOLATED_TEST or LOCALAPPDATA: product tests
    # already isolate themselves, and that gate redirects config_root to a
    # shared .build/isolated-runtime and changes launch/elevation behavior.
    env.pop("REMOTE_MIC_ISOLATED_TEST", None)
    env.pop("LOCALAPPDATA", None)
    env.pop("APPDATA", None)
    for d in ("xdg-config", "xdg-data", "xdg-cache", "xdg-runtime"):
        (isol / d).mkdir(mode=0o700, exist_ok=True)
    (isol / "xdg-runtime").chmod(0o700)

    target = f"tests.{name}" if not name.startswith("windows") else f"tests.{name}"
    cmd = [str(PY), "-m", "unittest", target, "-v"]
    t0 = time.time()
    status = "ok"
    parsed = {"ran": 0, "ok": 0, "failed": 0, "errors": 0, "skipped": 0}
    failures = []
    errors = []
    skips = []
    with open(log_path, "w", encoding="utf-8") as log:
        popen_kwargs = dict(
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        if sys.platform != "win32":
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)
        try:
            proc.communicate(timeout=timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = -9
            status = "timeout"
            if sys.platform != "win32":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    if status == "timeout":
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"\n\n[RUNNER] TIMEOUT after {timeout}s\n")
    elapsed = round(time.time() - t0, 3)
    text = log_path.read_text(encoding="utf-8", errors="replace")
    # Parse unittest output
    m = re.search(r"^Ran (\d+) tests? in ", text, re.M)
    if m:
        parsed["ran"] = int(m.group(1))
    skip_count = len(re.findall(r" \.\.\. skipped", text))
    # also skipped (reason)
    skip_re = re.findall(r"^(?:\S.*) \.\.\. skipped(?: '([^']*)')?", text, re.M)
    # Better: lines ending with skipped
    for line in text.splitlines():
        if " ... skipped" in line:
            skips.append(line.strip())
        elif " ... FAIL" in line or line.startswith("FAIL:"):
            if " ... FAIL" in line:
                failures.append(line.strip())
        elif " ... ERROR" in line or line.startswith("ERROR:"):
            if " ... ERROR" in line or line.startswith("ERROR:"):
                errors.append(line.strip())
    # OK / FAILED footer
    if status != "timeout":
        if re.search(r"^OK\b", text, re.M) and rc == 0:
            status = "ok"
        elif "FAILED" in text or rc != 0:
            status = "failed"
        elif parsed["ran"] == 0 and rc != 0:
            status = "error"
        elif rc != 0:
            status = "failed"
    parsed["skipped"] = len(skips)
    # Unique FAIL:/ERROR: headers
    fail_headers = re.findall(r"^FAIL: (\S+)", text, re.M)
    error_headers = re.findall(r"^ERROR: (\S+)", text, re.M)
    parsed["failed"] = len(fail_headers)
    parsed["errors"] = len(error_headers)
    parsed["ok"] = max(parsed["ran"] - parsed["failed"] - parsed["errors"] - parsed["skipped"], 0)

    row = {
        "module": name,
        "status": status,
        "rc": rc,
        "seconds": elapsed,
        "timeout_limit": timeout,
        "log": str(log_path),
        **parsed,
        "fail_names": fail_headers,
        "error_names": error_headers,
        "skip_lines": skips,
    }
    summary_rows.append(row)
    index_path.write_text(json.dumps({
        "completed": i,
        "total": len(modules),
        "elapsed_sec": round(time.time() - started, 1),
        "rows": summary_rows,
    }, ensure_ascii=False, indent=2))
    print(
        f"[{i}/{len(modules)}] {name} {status} ran={parsed['ran']} "
        f"fail={parsed['failed']} err={parsed['errors']} skip={parsed['skipped']} "
        f"{elapsed}s",
        flush=True,
    )
    if status != "ok":
        print(f"--- {name} unittest output ---", flush=True)
        print(text, end="" if text.endswith("\n") else "\n", flush=True)

totals = {
    "modules": len(modules),
    "module_ok": sum(1 for r in summary_rows if r["status"] == "ok"),
    "module_failed": sum(1 for r in summary_rows if r["status"] == "failed"),
    "module_timeout": sum(1 for r in summary_rows if r["status"] == "timeout"),
    "module_error": sum(1 for r in summary_rows if r["status"] == "error"),
    "tests_ran": sum(r["ran"] for r in summary_rows),
    "tests_ok": sum(r["ok"] for r in summary_rows),
    "tests_failed": sum(r["failed"] for r in summary_rows),
    "tests_errors": sum(r["errors"] for r in summary_rows),
    "tests_skipped": sum(r["skipped"] for r in summary_rows),
    "elapsed_sec": round(time.time() - started, 1),
}
final = {"totals": totals, "rows": summary_rows}
(OUT / "unittest-summary-final.json").write_text(json.dumps(final, ensure_ascii=False, indent=2))
print("TOTALS", json.dumps(totals, indent=2))

raise SystemExit(0 if all(row["status"] == "ok" for row in summary_rows) else 1)
