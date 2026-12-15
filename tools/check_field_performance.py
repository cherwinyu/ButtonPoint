"""Summarize field performance evidence without contacting the tested devices."""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path


FIELDS = (
    "candidate", "artifact", "case_id", "attempt_id", "direction", "clock_domain",
    "start_ns", "approval_wait_ns", "automatic_end_ns", "stop_ack_ns", "last_pcm_ns",
    "last_key_ns", "last_text_ns", "result", "error", "wrong_target", "measurement_error_ns",
)
TIME_FIELDS = (*FIELDS[6:13], "measurement_error_ns")
OUTCOMES = ("pass", "fail", "timeout", "cancelled")
HANDOFF_DIRECTIONS = {"phone_to_host", "host_to_phone"}
LIMIT_NS = {"PERF01": 100_000_000, "PERF02": 500_000_000, "PERF03": 500_000_000}
MIN_HANDOFF_SAMPLES = 100

HELP = """Use the exact acceptance CSV header below. Use one common monotonic
observation clock for all timestamps and attempts in each candidate/artifact/case
group. For synchronized clocks, use their common domain and give the error bound
of the resulting durations in ns. Mixed domains in one group are rejected.
Use a full commit SHA, an artifact identifier, and a unique attempt ID per
candidate/artifact/case. PERF02 directions are phone_to_host and host_to_phone.
Results are pass, fail, timeout or cancelled. wrong_target is 0 or 1.

PERF01 uses automatic_end_ns as visible feedback. PERF02 subtracts
approval_wait_ns from end minus start; record 0 for a known absence of human
waiting. PERF03 measures the latest of stop_ack_ns, last_pcm_ns and last_key_ns
relative to start. A missing marker makes the duration incomplete. last_text_ns
is a separate observation; a blank is unobserved. The CSV cannot establish the
origin or finality of an external IME event.

P50 and P95 use nearest ranks. The combined handoff summary uses both directions.
Overall numerical success also requires each direction to meet its own gate,
including 100 valid samples each.
Non-success attempts remain in every denominator. A cancelled attempt or
missing measurement makes the numerical verdict incomplete. A range that
crosses a threshold is uncertain. Output is JSON, with all timings in ns.
Exit 0 means the supplied groups met the numerical gates; 1 means an unmet gate;
2 means invalid input. Field acceptance requires evidence beyond this report.
"""


@dataclass(frozen=True)
class Attempt:
    candidate: str
    artifact: str
    case_id: str
    attempt_id: str
    direction: str
    clock: str
    result: str
    wrong_target: bool
    error_ns: int
    elapsed_ns: int | None
    approval_wait_ns: int | None
    text_after_ack_ns: int | None


def read_attempt(row):
    if None in row or any(value is None for value in row.values()):
        raise ValueError("wrong number of CSV fields")
    row = {key: value.strip() for key, value in row.items()}
    candidate = row["candidate"].lower()
    if not re.fullmatch(r"[0-9a-f]{40}", candidate):
        raise ValueError("candidate must be a full commit SHA")
    for name in ("artifact", "attempt_id", "direction", "clock_domain"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+-]*", row[name]):
            raise ValueError(f"{name} must be one nonempty identifier")
    case = row["case_id"]
    if case not in LIMIT_NS:
        raise ValueError("case_id must be PERF01, PERF02 or PERF03")
    if case == "PERF02" and row["direction"] not in HANDOFF_DIRECTIONS:
        raise ValueError("PERF02 direction must be phone_to_host or host_to_phone")
    result = row["result"].lower()
    if result not in OUTCOMES:
        raise ValueError("result must be pass, fail, timeout or cancelled")
    if row["wrong_target"] not in {"0", "1"}:
        raise ValueError("wrong_target must be 0 or 1")

    times = {}
    for field in TIME_FIELDS:
        value = row[field]
        if value and not re.fullmatch(r"[0-9]{1,19}", value):
            raise ValueError(f"{field} must be a nonnegative integer in ns")
        times[field] = int(value) if value else None
    start = times["start_ns"]
    error = times["measurement_error_ns"]
    if start is None or error is None:
        raise ValueError("start_ns and measurement_error_ns are required")

    end = times["automatic_end_ns"]
    approval = times["approval_wait_ns"]
    ack = times["stop_ack_ns"]
    last_pcm = times["last_pcm_ns"]
    last_key = times["last_key_ns"]
    last_text = times["last_text_ns"]
    if case == "PERF03":
        if end is not None or approval is not None:
            raise ValueError("PERF03 uses stop columns, with automatic_end_ns and approval_wait_ns blank")
        if ack is not None and ack < start:
            raise ValueError("stop_ack_ns is before start_ns")
        elapsed = max(ack, last_pcm, last_key) - start if None not in (ack, last_pcm, last_key) else None
        text_after_ack = last_text - ack if None not in (last_text, ack) else None
    else:
        if any(value is not None for value in (ack, last_pcm, last_key, last_text)):
            raise ValueError("stop columns are only valid for PERF03")
        if case == "PERF01" and approval is not None:
            raise ValueError("approval_wait_ns is only valid for PERF02")
        elapsed = end - start if end is not None else None
        if elapsed is not None and elapsed < (approval or 0):
            raise ValueError("automatic_end_ns precedes start or recorded approval wait")
        if case == "PERF02":
            elapsed = elapsed - approval if None not in (elapsed, approval) else None
        text_after_ack = None

    return Attempt(candidate, row["artifact"], case, row["attempt_id"], row["direction"],
                   row["clock_domain"], result, row["wrong_target"] == "1", error, elapsed, approval, text_after_ack)


def load_attempts(path):
    attempts = []
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if sorted(reader.fieldnames or []) != sorted(FIELDS):
            raise ValueError("CSV header must contain the acceptance fields exactly once")
        for row in reader:
            try:
                attempt = read_attempt(row)
                key = (attempt.candidate, attempt.artifact, attempt.case_id, attempt.attempt_id)
                if key in seen:
                    raise ValueError("duplicate attempt_id within candidate/artifact/case")
                seen.add(key)
            except ValueError as error:
                raise ValueError(f"line {reader.line_num}: {error}") from error
            attempts.append(attempt)
    if not attempts:
        raise ValueError("CSV contains no attempts")
    return attempts


def statistics(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "p50_ns": ordered[(len(ordered) * 50 + 99) // 100 - 1],
        "p95_ns": ordered[(len(ordered) * 95 + 99) // 100 - 1],
        "max_ns": ordered[-1],
    }


def effect_on_threshold(lower, upper, limit):
    if lower > limit:
        return "over_limit"
    if upper > limit:
        return "uncertain"
    return "within_limit"


def summarize(attempts, direction):
    case = attempts[0].case_id
    limit = LIMIT_NS[case]
    outcomes = Counter(item.result for item in attempts)
    valid = [item for item in attempts if item.result == "pass" and item.elapsed_ns is not None
             and not item.wrong_target]
    wrong_target = sum(item.wrong_target for item in attempts)
    incomplete = sum(item.result == "pass" and item.elapsed_ns is None for item in attempts)
    lower = [max(0, item.elapsed_ns - item.error_ns) for item in valid]
    upper = [item.elapsed_ns + item.error_ns for item in valid]
    raw_stats = statistics([item.elapsed_ns for item in valid])
    low_stats, high_stats = statistics(lower), statistics(upper)
    gate_stat = "p95_ns" if case == "PERF02" else "max_ns"
    threshold_counts = Counter(effect_on_threshold(lo, hi, limit) for lo, hi in zip(lower, upper))
    comparison = effect_on_threshold(low_stats[gate_stat], high_stats[gate_stat], limit) if valid else "unobserved"

    group_incomplete = case == "PERF02" and (
        len(valid) < MIN_HANDOFF_SAMPLES or (direction is None and {i.direction for i in valid} != HANDOFF_DIRECTIONS)
    )
    if wrong_target or outcomes["fail"] or outcomes["timeout"]:
        status = "fail"
    elif not valid or incomplete or outcomes["cancelled"] or group_incomplete:
        status = "incomplete"
    elif comparison == "over_limit":
        status = "fail"
    elif comparison == "uncertain":
        status = "uncertain"
    else:
        status = "pass"

    report = {
        "candidate": attempts[0].candidate,
        "artifact": attempts[0].artifact,
        "case_id": case,
        "direction": direction,
        "status": status,
        "attempts": len(attempts),
        "outcomes": {name: outcomes[name] for name in OUTCOMES},
        "wrong_target": wrong_target,
        "valid_timings": len(valid),
        "incomplete_timings": incomplete,
        "clock_domains": sorted({item.clock for item in attempts}),
        "max_measurement_error_ns": max(item.error_ns for item in attempts),
        "observed": raw_stats,
        "lower_bound": low_stats,
        "upper_bound": high_stats,
        "limit_ns": limit,
        "gate_statistic": gate_stat,
        "observed_comparison": comparison,
        "threshold_counts": {name: threshold_counts[name] for name in ("over_limit", "uncertain", "within_limit")},
    }
    if case == "PERF02":
        approval = [item.approval_wait_ns for item in attempts if item.approval_wait_ns is not None]
        report["approval_wait"] = {"observed": len(approval), "timing": statistics(approval)}
    if case == "PERF03":
        observed = [item for item in attempts if item.text_after_ack_ns is not None]
        report["external_last_text"] = {
            "observed": len(observed),
            "unobserved": len(attempts) - len(observed),
            "definitely_after_ack": sum(item.text_after_ack_ns > item.error_ns for item in observed),
            "ambiguous_against_ack": sum(
                item.text_after_ack_ns - item.error_ns <= 0 < item.text_after_ack_ns + item.error_ns
                for item in observed
            ),
            "latest_offset_from_ack_ns": max((item.text_after_ack_ns for item in observed), default=None),
        }
    return report


def analyze(attempts):
    groups = defaultdict(list)
    for item in attempts:
        groups[item.candidate, item.artifact, item.case_id].append(item)
    report, gates = [], []
    for (_, _, case), group in sorted(groups.items()):
        if len({item.clock for item in group}) != 1:
            raise ValueError(f"{case}: mixed clock_domain values within candidate/artifact/case")
        by_direction = defaultdict(list)
        for item in group:
            by_direction[item.direction].append(item)
        directions = [summarize(rows, direction) for direction, rows in sorted(by_direction.items())]
        if case == "PERF02":
            combined = summarize(group, None)
            report.append(combined)
            gates.append(combined)
        gates.extend(directions)
        report.extend(directions)
    return report, all(item["status"] == "pass" for item in gates)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, epilog=HELP + "\nCSV header:\n" + ",".join(FIELDS),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("csv", type=Path, help="UTF-8 field samples to analyze")
    args = parser.parse_args(argv)
    try:
        report, passed = analyze(load_attempts(args.csv))
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(2, f"Invalid field evidence: {error}\n")
    print(json.dumps({"numerical_gates_met": passed, "groups": report}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
