import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from motedeck import cursor_ledger, win32_input


class FakeApi:
    """Cursor on a 100x100 desktop; SetCursorPos clamps to it like Windows."""

    def __init__(self, pos=(10, 10), fail=False):
        self.pos = pos
        self.fail = fail
        self.calls = []

    def get_cursor_pos(self):
        return self.pos

    def set_cursor_pos(self, x, y):
        self.calls.append((x, y))
        if self.fail:
            return False, 5
        self.pos = (min(max(x, 0), 99), min(max(y, 0), 99))
        return True, 0

    def environment(self, pos):
        return {"virtual": [0, 0, 100, 100], "monitor": [0, 0, 100, 100], "clip": None, "dpi": "per_monitor"}


def clock():
    clock.now += 1000
    return clock.now


clock.now = 0


class CursorLedgerTests(unittest.TestCase):
    def test_records_requested_and_applied_for_each_frame(self):
        api = FakeApi()
        ledger = cursor_ledger.CursorLedger(None, api, clock)
        cursor_ledger.set_tag(7)
        ledger.move(5, -3)
        row = ledger.rows[0]
        self.assertEqual((row["tag"], row["pre"], row["target"], row["post"]), (7, [10, 10], [15, 7], [15, 7]))
        self.assertEqual((row["applied"], row["residual"], row["ext"]), ([5, -3], [0, 0], None))
        self.assertEqual(api.calls, [(15, 7)])

    def test_screen_clipping_is_visible_without_compensation(self):
        api = FakeApi(pos=(95, 50))
        ledger = cursor_ledger.CursorLedger(None, api, clock)
        ledger.move(10, 0)
        ledger.move(10, 0)
        first, second = ledger.rows
        self.assertEqual((first["post"], first["residual"]), ([99, 50], [6, 0]))
        self.assertEqual(second["target"], [109, 50])
        self.assertEqual(ledger.cum_req, [20, 0])
        self.assertEqual(ledger.cum_applied, [4, 0])

    def test_other_input_between_frames_is_reported_as_external(self):
        api = FakeApi()
        ledger = cursor_ledger.CursorLedger(None, api, clock)
        ledger.move(1, 1)
        api.pos = (api.pos[0] + 12, api.pos[1])
        ledger.move(1, 1)
        self.assertEqual(ledger.rows[1]["ext"], [12, 0])

    def test_mark_resets_external_baseline_and_records_boundary(self):
        api = FakeApi()
        ledger = cursor_ledger.CursorLedger(None, api, clock)
        ledger.move(1, 0)
        api.pos = (50, 50)
        ledger.mark("start")
        ledger.move(1, 0)
        self.assertEqual(ledger.rows[1]["kind"], "mark")
        self.assertEqual(ledger.rows[2]["ext"], [0, 0])

    def test_failed_set_is_recorded_and_still_raises(self):
        ledger = cursor_ledger.CursorLedger(None, FakeApi(fail=True), clock)
        with self.assertRaises(OSError):
            ledger.move(1, 0)
        self.assertEqual((ledger.rows[0]["ok"], ledger.rows[0]["err"]), (False, 5))

    def test_flush_writes_rows_and_summary_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.jsonl"
            ledger = cursor_ledger.CursorLedger(path, FakeApi(), clock)
            ledger.move(3, 0)
            ledger.flush()
            lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([line["kind"] for line in lines], ["move", "summary"])
            self.assertEqual(lines[1]["cum_applied"], [3, 0])
            with self.assertLogs(cursor_ledger._LOG, "ERROR"):
                ledger.flush()  # exclusive create: an existing export is never overwritten

    def test_production_move_uses_ledger_only_when_enabled(self):
        ledger = mock.Mock()
        with mock.patch.object(win32_input, "_require_live_input_allowed"), \
                mock.patch.object(win32_input, "_linux_native_owner", None), \
                mock.patch.object(cursor_ledger, "current_cursor_ledger", return_value=ledger):
            win32_input.send_mouse_move_pixels(4, -2)
        ledger.move.assert_called_once_with(4, -2)


if __name__ == "__main__":
    unittest.main()
