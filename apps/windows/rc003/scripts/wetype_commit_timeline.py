"""Read ButtonPoint's local WeType logs and print a text-free incident timeline."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re


SEGMENT = re.compile(r"wetype_segment segment=(\d+) t=([\d.]+) stage=([\w]+)(?: (.*))?")
START = re.compile(r"wetype_continuation enabled\b.*\bpid=(\d+)\b")
SEGMENT_FIELDS = re.compile(r"\b(attempt|outcome|elapsed_ms|cached_samples|source_samples)=([a-z0-9_.]+)\b")
SAFE_TOKEN = re.compile(r"[a-zA-Z0-9_.-]{1,80}\Z")


def token(value, fallback="-"):
    return value if isinstance(value, str) and SAFE_TOKEN.fullmatch(value) else fallback


def log_lines(root, name):
    paths = [p for p in root.glob(name + ".*") if p.suffix[1:].isdecimal()]
    paths.sort(key=lambda p: int(p.suffix[1:]), reverse=True)
    for path in [*paths, root / name]:
        try:
            with path.open(encoding="utf-8", errors="replace") as stream:
                yield from stream
        except FileNotFoundError:  # A file can rotate while the app is running.
            continue


def app_events(root, since, until, expected_pid):
    pid = None
    for line in log_lines(root, "app.log"):
        if match := START.search(line):
            pid = int(match[1])
        if expected_pid is not None and pid != expected_pid:
            continue
        match = SEGMENT.search(line)
        if not match:
            continue
        try:
            at = datetime.fromisoformat(line[:23].replace(",", "."))
        except ValueError:
            continue
        if since <= at <= until:
            details = " ".join(f"{k}={v}" for k, v in SEGMENT_FIELDS.findall(match[4] or ""))
            yield at, f"pid={pid or '?'} segment={match[1]} {match[3]} mono={match[2]}s {details}".rstrip()


def trace_events(root, since, until, expected_pid, attempt_prefix):
    last = {}
    seen = set()
    for line in log_lines(root, "diagnostic-trace.jsonl"):
        try:
            row = json.loads(line)
            wall = row["wall_time"]
            timestamp = datetime.fromtimestamp(wall)
            event = row["event"]
        except (KeyError, TypeError, ValueError, OSError, OverflowError):
            continue
        if not since - timedelta(seconds=2) <= timestamp <= until + timedelta(seconds=2):
            continue
        pid = row.get("pid")
        if type(pid) is not int or (expected_pid is not None and pid != expected_pid):
            continue
        attempt = token(row.get("attempt_id") or row.get("source_attempt_id"))
        if attempt_prefix and not attempt.startswith(attempt_prefix):
            continue
        session = token(row.get("session_id"))
        event_id = token(row.get("event_id"))
        if event_id != "-":
            if (session, event_id) in seen:
                continue
            seen.add((session, event_id))
        prefix = f"pid={pid} attempt={attempt[:12]}"
        mono = row.get("monotonic_ms")

        def at_monotonic(sample_ms):
            if type(mono) is int and type(sample_ms) is int:
                return timestamp + timedelta(milliseconds=sample_ms - mono)
            return timestamp

        key = (session, pid, attempt)
        entries = []
        if event == "voice_host_observation":
            editor = row.get("target_input", {})
            windows = row.get("wetype_visible_windows")
            window_refs = None if windows is None else tuple(
                f"{token(w.get('class_name'))}/{token(w.get('window_ref'))}" for w in windows)
            window_state = (window_refs, token(row.get("window_status")))
            window_at = at_monotonic(row.get("sample_finished_monotonic_ms"))
            if since <= window_at <= until and last.get((key, "windows")) != window_state:
                last[key, "windows"] = window_state
                window_list = "unavailable" if windows is None else ",".join(window_refs) or "none"
                entries.append((window_at, f"windows={window_list} window_sample={window_state[1]}"))
            count = editor.get("character_count")
            count = str(count) if type(count) is int else "-"
            state = (token(editor.get("target_ref")), token(editor.get("status")), count,
                     token(editor.get("composition_state")), token(editor.get("text_event_status")))
            editor_at = at_monotonic(editor.get("query_finished_monotonic_ms"))
            if since <= editor_at <= until and last.get((key, "editor")) != state:
                last[key, "editor"] = state
                entries.append((editor_at, f"editor={state[0]} sample={state[1]} chars={state[2]} "
                                           f"composition={state[3]} events={state[4]}"))
        elif event == "voice_editor_text_changed":
            entries.append((at_monotonic(row.get("notification_monotonic_ms")),
                            f"editor={token(row.get('target_ref'))} UIA_TextChanged"))
        elif event == "voice_editor_event_status":
            entries.append((timestamp, f"editor={token(row.get('target_ref'))} events={token(row.get('status'))}"))
        elif event == "voice_attempt_context":
            entries.append((timestamp, "attempt started"))
        elif event == "voice_gesture_diag" and row.get("phase") in ("after_native_down", "after_native_up"):
            entries.append((timestamp, f"{row['phase']} returned={row.get('native_call_returned') is True}"))
        elif event == "voice_host_summary":
            entries.append((timestamp, f"observation ended reason={token(row.get('reason'))}"))
        elif event == "voice_host_diagnostic_gap":
            entries.append((timestamp, f"diagnostic gap={token(row.get('reason') or row.get('failure_key'))}"))
        elif event == "submission_key_observation":
            entries.append((timestamp, f"{token(row.get('scope'))} {token(row.get('edge'))} "
                                       f"injected={row.get('injected') is True}"))
        elif event == "input_context_observation":
            clipboard = row.get("clipboard", {})
            if clipboard.get("changed_since_previous_sample") is True and type(clipboard.get("sequence")) is int:
                entries.append((timestamp, f"clipboard sequence={clipboard['sequence']} changed"))

        for at, detail in entries:
            if since <= at <= until:
                yield at, f"{prefix} {detail}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-dir", type=Path,
                        default=Path(os.environ["LOCALAPPDATA"]) / "ButtonPoint" / "logs"
                        if "LOCALAPPDATA" in os.environ else None)
    parser.add_argument("--since", type=datetime.fromisoformat, help="Local ISO timestamp")
    parser.add_argument("--until", type=datetime.fromisoformat, help="Local ISO timestamp (default: now)")
    parser.add_argument("--minutes", type=int, default=10, help="Lookback when --since is omitted")
    parser.add_argument("--pid", type=int, help="Filter to a ButtonPoint process")
    parser.add_argument("--attempt", help="Filter trace entries by attempt ID prefix")
    args = parser.parse_args()
    if args.log_dir is None or not args.log_dir.is_dir():
        parser.error("provide an existing --log-dir")
    until = args.until or datetime.now()
    since = args.since or until - timedelta(minutes=args.minutes)
    if since.tzinfo is not None or until.tzinfo is not None or since > until:
        parser.error("use ordered local timestamps without an offset")
    rows = [*app_events(args.log_dir, since, until, args.pid),
            *trace_events(args.log_dir, since, until, args.pid, args.attempt)]
    if not rows:
        print("No matching events in the retained logs.")
    for timestamp, message in sorted(rows, key=lambda item: item[0]):
        print(f"{timestamp.isoformat(timespec='milliseconds')} {message}")
    print("UIA notifications describe editor changes. The provider can coalesce or omit events; they do not establish a commit count.")


if __name__ == "__main__":
    main()
