import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[4] / "tools" / "check_field_performance.py"
FIELDNAMES = (
    "candidate", "artifact", "case_id", "attempt_id", "direction", "clock_domain",
    "start_ns", "approval_wait_ns", "automatic_end_ns", "stop_ack_ns", "last_pcm_ns",
    "last_key_ns", "last_text_ns", "result", "error", "wrong_target", "measurement_error_ns",
)
MS = 1_000_000
START = 2_000 * MS


def sample(**overrides):
    return {
        "candidate": "1" * 40, "artifact": "fixture-apk", "case_id": "PERF01", "attempt_id": "1",
        "direction": "phone_to_host", "clock_domain": "observer", "start_ns": START,
        "automatic_end_ns": START + 100 * MS, "result": "pass", "wrong_target": 0, "measurement_error_ns": 0,
        **overrides,
    }


class FieldPerformanceTests(unittest.TestCase):
    def run_samples(self, rows):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "samples.csv"
            with path.open("w", encoding="utf-8", newline="") as output:
                writer = csv.DictWriter(output, fieldnames=FIELDNAMES)
                writer.writeheader()
                writer.writerows(rows)
            return subprocess.run(
                [sys.executable, "-B", str(SCRIPT), str(path)],
                check=False, capture_output=True, text=True, encoding="utf-8",
            )

    def test_feedback_maximum_counts_uncertainty_at_the_limit(self):
        passed = self.run_samples([sample()])
        self.assertEqual(passed.returncode, 0, passed.stderr)
        uncertain = self.run_samples([sample(measurement_error_ns=MS)])
        self.assertEqual(uncertain.returncode, 1, uncertain.stderr)
        group = json.loads(uncertain.stdout)["groups"][0]
        self.assertEqual(group["status"], "uncertain")
        self.assertEqual(group["observed"]["max_ns"], 100 * MS)
        self.assertEqual(group["threshold_counts"]["uncertain"], 1)
        self.assertEqual(group["upper_bound"]["max_ns"], 101 * MS)

    def test_handoff_nearest_rank_and_directional_sample_requirements(self):
        # The slowest five attempts still count, even though the 95th rank passes.
        rows = [
            sample(case_id="PERF02", attempt_id=str(index), approval_wait_ns=1_000 * MS,
                   direction="phone_to_host" if index < 50 else "host_to_phone",
                   automatic_end_ns=START + (1500 if index < 95 else 1750) * MS)
            for index in range(100)
        ]
        run = self.run_samples(rows)
        self.assertEqual(run.returncode, 1, run.stderr)
        report = json.loads(run.stdout)
        self.assertFalse(report["numerical_gates_met"])
        combined, *directions = report["groups"]
        self.assertEqual(combined["status"], "pass")
        self.assertEqual(combined["valid_timings"], 100)
        self.assertEqual(combined["observed"], {"p50_ns": 500 * MS, "p95_ns": 500 * MS, "max_ns": 750 * MS})
        self.assertEqual(combined["threshold_counts"]["over_limit"], 5)
        self.assertEqual(combined["approval_wait"]["timing"]["max_ns"], 1_000 * MS)
        self.assertEqual({item["valid_timings"] for item in directions}, {50})
        self.assertNotIn("pass", {item["status"] for item in directions})

    def test_handoff_with_two_sufficient_directions_meets_the_numerical_gate(self):
        rows = [sample(case_id="PERF02", attempt_id=str(index), approval_wait_ns=0,
                       direction="phone_to_host" if index < 100 else "host_to_phone")
                for index in range(200)]
        result = self.run_samples(rows)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["numerical_gates_met"])

    def test_dominant_direction_does_not_hide_undersampled_slow_direction(self):
        rows = [sample(case_id="PERF02", attempt_id=str(index), approval_wait_ns=0,
                       direction="phone_to_host" if index < 2_000 else "host_to_phone",
                       automatic_end_ns=START + (200 if index < 2_000 else 600) * MS)
                for index in range(2_099)]
        result = self.run_samples(rows)
        self.assertEqual(result.returncode, 1, result.stderr)
        combined, *directions = json.loads(result.stdout)["groups"]
        self.assertEqual(combined["status"], "pass")
        slow = next(item for item in directions if item["direction"] == "host_to_phone")
        self.assertEqual(slow["status"], "incomplete")
        self.assertEqual(slow["valid_timings"], 99)
        self.assertEqual(slow["observed"]["p95_ns"], 600 * MS)

    def test_incomplete_attempts_failures_and_wrong_targets_remain_in_denominator(self):
        result = self.run_samples([
            sample(), sample(attempt_id="2", result="fail"), sample(attempt_id="3", result="timeout"),
            sample(attempt_id="4", result="cancelled"), sample(attempt_id="5", wrong_target=1),
            sample(attempt_id="6", automatic_end_ns=""),
        ])
        self.assertEqual(result.returncode, 1, result.stderr)
        group = json.loads(result.stdout)["groups"][0]
        self.assertEqual(group["attempts"], 6)
        self.assertEqual(group["outcomes"], {"pass": 3, "fail": 1, "timeout": 1, "cancelled": 1})
        self.assertEqual(group["wrong_target"], 1)
        self.assertEqual(group["valid_timings"], 1)
        self.assertEqual(group["incomplete_timings"], 1)

    def test_sufficient_direction_does_not_hide_its_bad_p95_in_combined_statistics(self):
        rows = [
            sample(case_id="PERF02", attempt_id=str(index), approval_wait_ns=0,
                   direction="phone_to_host" if index < 100 else "host_to_phone",
                   automatic_end_ns=START + (600 if index < 10 else 200) * MS)
            for index in range(200)
        ]
        result = self.run_samples(rows)
        self.assertEqual(result.returncode, 1, result.stderr)
        combined, *directions = json.loads(result.stdout)["groups"]
        self.assertEqual(combined["status"], "pass")
        slow = next(item for item in directions if item["direction"] == "phone_to_host")
        self.assertEqual(slow["status"], "fail")
        self.assertEqual(slow["observed"]["p95_ns"], 600 * MS)

    def test_stop_uses_the_latest_pcm_or_key_and_reports_external_text_separately(self):
        stop = {
            "case_id": "PERF03", "automatic_end_ns": "", "stop_ack_ns": START + 100 * MS,
            "last_pcm_ns": START + 300 * MS, "last_key_ns": START + 450 * MS,
        }
        result = self.run_samples([
            sample(**stop, last_text_ns=START + 900 * MS),
            sample(**stop, attempt_id="2"),
        ])
        self.assertEqual(result.returncode, 0, result.stderr)
        group = json.loads(result.stdout)["groups"][0]
        self.assertEqual(group["observed"]["max_ns"], 450 * MS)
        self.assertEqual(group["external_last_text"]["definitely_after_ack"], 1)
        self.assertEqual(group["external_last_text"]["unobserved"], 1)
        self.assertEqual(group["external_last_text"]["latest_offset_from_ack_ns"], 800 * MS)
        stop["last_key_ns"] = ""
        incomplete = self.run_samples([sample(**stop)])
        self.assertEqual(incomplete.returncode, 1, incomplete.stderr)
        group = json.loads(incomplete.stdout)["groups"][0]
        self.assertEqual(group["status"], "incomplete")
        self.assertEqual(group["valid_timings"], 0)

    def test_artifact_and_candidate_groups_cannot_share_the_sample_minimum(self):
        rows = [
            sample(case_id="PERF02", attempt_id=str(index), approval_wait_ns=0,
                   artifact="first" if index < 50 else "second",
                   direction="host_to_phone" if index % 2 else "phone_to_host")
            for index in range(100)
        ]
        result = self.run_samples(rows)
        self.assertEqual(result.returncode, 1, result.stderr)
        combined = [item for item in json.loads(result.stdout)["groups"] if item["direction"] is None]
        self.assertEqual(len(combined), 2)
        self.assertTrue(all(item["valid_timings"] == 50 and item["status"] == "incomplete" for item in combined))

    def test_invalid_provenance_duplicate_attempts_or_timing_fail_closed(self):
        for rows, message in (
            ([sample(candidate="short")], "full commit SHA"),
            ([sample(artifact="")], "artifact must be one nonempty identifier"),
            ([sample(clock_domain="windows|android")], "clock_domain must be one nonempty identifier"),
            ([sample(), sample(attempt_id="2", clock_domain="observer-b")], "mixed clock_domain"),
            ([sample(measurement_error_ns="")], "measurement_error_ns are required"),
            ([sample(start_ns=START + 1_000 * MS)], "automatic_end_ns precedes"),
            ([sample(), sample(direction="host_to_phone")], "duplicate attempt_id"),
            ([], "contains no attempts"),
        ):
            with self.subTest(message=message):
                rejected = self.run_samples(rows)
                self.assertEqual(rejected.returncode, 2, rejected.stdout or rejected.stderr)
                self.assertEqual(rejected.stdout, "")
                self.assertIn(message, rejected.stderr)


if __name__ == "__main__":
    unittest.main()
