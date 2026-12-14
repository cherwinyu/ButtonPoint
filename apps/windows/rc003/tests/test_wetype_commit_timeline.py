"""Exercise the timeline against rotated application and trace records."""
from datetime import datetime
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "wetype_commit_timeline.py"
spec = importlib.util.spec_from_file_location("wetype_commit_timeline", SCRIPT)
timeline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(timeline)


class TimelineTests(unittest.TestCase):
    def test_joins_rotations_and_uses_observation_times_without_leaking_content(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            start = datetime(2026, 11, 26, 16, 53)
            end = start.replace(second=20)
            (root / "app.log.1").write_text(
                "2026-11-26 16:52:50,000 INFO motedeck: wetype_continuation enabled host=0.8.4 pid=42\n"
                "2026-11-26 16:53:01,000 INFO motedeck: wetype_segment segment=7 t=6.000 stage=cycle_begin_1\n",
                encoding="utf-8")
            (root / "app.log").write_text(
                "2026-11-26 16:53:02,000 INFO motedeck: wetype_segment segment=7 t=7.000 stage=result "
                "outcome=delivered text=private_dictation\n", encoding="utf-8")
            stamp = start.replace(second=3).timestamp()
            edge = dict(event="voice_editor_text_changed", event_id="edge1", session_id="s1", pid=42,
                        attempt_id="a1", wall_time=stamp, monotonic_ms=8000,
                        notification_monotonic_ms=7800, target_ref="edit")
            sample = dict(edge, event="voice_host_observation", event_id="sample1",
                          wetype_visible_windows=[], target_input=dict(
                              character_count=48, composition_state="inactive", status="captured",
                              target_ref="edit", query_finished_monotonic_ms=7900,
                              text="private_dictation", title="private_title"))
            other_attempt = dict(edge, event_id="edge2", attempt_id="b1")
            (root / "diagnostic-trace.jsonl.1").write_text(json.dumps(edge) + "\n", encoding="utf-8")
            (root / "diagnostic-trace.jsonl").write_text(
                "truncated record\n" + "\n".join(map(json.dumps, [edge, sample, other_attempt])) + "\n",
                encoding="utf-8")
            app = list(timeline.app_events(root, start, end, 42))
            self.assertEqual(len(app), 2)
            self.assertIn("cycle_begin_1", app[0][1])
            self.assertIn("outcome=delivered", app[1][1])
            trace = list(timeline.trace_events(root, start, end, 42, "a"))
            self.assertEqual(sum("UIA_TextChanged" in row for _, row in trace), 1)
            self.assertEqual(trace[0][0], start.replace(second=2, microsecond=800000))
            editor = next((at, row) for at, row in trace if "chars=48" in row)
            self.assertEqual(editor[0], start.replace(second=2, microsecond=900000))
            self.assertNotIn("private", repr(app + trace))
            self.assertNotIn("attempt=b1", repr(trace))


if __name__ == "__main__":
    unittest.main()
