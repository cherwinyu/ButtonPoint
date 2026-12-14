
from __future__ import annotations

import unittest

from motedeck.remote_pointer import RemotePointerController


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeTimers:
    def __init__(self) -> None:
        self.items: list[tuple[float, object, object]] = []

    def schedule(self, delay: float, callback):
        handle = object()
        due = delay
        self.items.append((due, callback, handle))
        return handle

    def cancel(self, handle) -> None:
        self.items = [item for item in self.items if item[2] is not handle]

    def fire_due(self, elapsed: float) -> None:
        due = []
        pending = []
        for delay, callback, handle in self.items:
            remain = delay - elapsed
            if remain <= 1e-9:
                due.append(callback)
            else:
                pending.append((remain, callback, handle))
        self.items = pending
        for callback in due:
            callback()


class RemotePointerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.timers = FakeTimers()
        self.moves: list[tuple[int, int]] = []
        self.arrows: list[str] = []
        self.active = True
        self.controller = RemotePointerController(
            move=self.moves.append if False else (lambda dx, dy: self.moves.append((dx, dy))),
            arrow=self.arrows.append,
            speeds=lambda: (250, 650, 600),
            enabled=lambda: self.active,
            clock=self.clock,
            timer_factory=self.timers.schedule,
        )

    def test_double_tap_sends_arrow_and_does_not_move(self) -> None:
        self.controller.press("up")
        self.clock.now = 0.05
        self.controller.release("up")
        self.clock.now = 0.15
        self.controller.press("up")
        self.controller.release("up")
        self.assertEqual(self.arrows, ["up"])
        self.assertEqual(self.moves, [])

    def test_hold_moves_without_arrow(self) -> None:
        self.controller.press("right")
        self.clock.now = 0.250
        self.timers.fire_due(0.250)
        # 8ms tick at 250 px/s = 2.0 px
        self.clock.now = 0.308
        self.timers.fire_due(0.008)
        self.assertTrue(self.moves)
        self.assertEqual(self.arrows, [])
        self.assertTrue(all(dx > 0 and dy == 0 for dx, dy in self.moves))

    def test_single_nudge_after_timeout(self) -> None:
        self.controller.press("down")
        self.clock.now = 0.05
        self.controller.release("down")
        self.clock.now = 0.350
        self.timers.fire_due(0.250)
        # nudge runs ~80ms of ticks
        self.clock.now = 0.358
        self.timers.fire_due(0.008)
        self.assertTrue(self.moves)
        self.assertEqual(self.arrows, [])
        self.assertTrue(all(dx == 0 and dy > 0 for dx, dy in self.moves))

    def test_tick_stops_when_engine_inactive(self) -> None:
        self.controller.press("left")
        self.clock.now = 0.250
        self.timers.fire_due(0.250)
        self.active = False
        self.clock.now = 0.308
        self.timers.fire_due(0.008)
        self.assertEqual(self.moves, [])


    def test_custom_interval_window(self) -> None:
        self.controller.set_double_click_seconds(0.400)
        self.controller.press("up")
        self.clock.now = 0.250
        self.controller.release("up")
        self.clock.now = 0.350
        self.controller.press("up")
        self.controller.release("up")
        self.assertEqual(self.arrows, ["up"])
        self.assertEqual(self.moves, [])

    def test_stale_hold_callback_does_not_start_new_press_motion(self) -> None:
        self.controller.press("up")
        first_gen = self.controller._hold_generations["up"]
        self.clock.now = 0.05
        self.controller.release("up")
        # Let the first single-click window and its nudge finish. A press
        # inside this window would intentionally be a double tap, not a hold.
        self.clock.now = 0.30
        self.timers.fire_due(0.250)
        self.clock.now = 0.40
        self.timers.fire_due(0.100)
        self.controller.press("up")
        # Queued callback from the first press must be rejected.
        self.controller._on_hold_ready("up", first_gen)
        self.assertNotIn("up", self.controller._moving)
        self.clock.now = 0.650
        self.timers.fire_due(0.250)
        self.assertIn("up", self.controller._moving)
        self.assertEqual(self.arrows, [])

    def test_shutdown_cancels_motion_and_queued_callbacks(self) -> None:
        self.controller.press("right")
        self.clock.now = 0.250
        self.timers.fire_due(0.250)
        self.controller.shutdown()
        self.assertFalse(self.controller.is_busy())
        self.assertEqual(self.controller._moving, set())
        self.controller._on_hold_ready("right", self.controller._hold_generations.get("right"))
        self.assertEqual(self.controller._moving, set())

    def test_release_from_other_owner_is_ignored(self) -> None:
        self.controller.press("left", owner="hid")
        self.controller.release("left", owner="raw")
        self.assertIn("left", self.controller._down)
        self.controller.release("left", owner="hid")
        self.assertNotIn("left", self.controller._down)

    def test_expired_up_nudge_does_not_keep_diagonal_when_right_is_held(self) -> None:
        self.controller.press("up")
        self.clock.now = 0.05
        self.controller.release("up")
        self.clock.now = 0.30
        self.timers.fire_due(0.250)
        self.assertIn("up", self.controller._nudge_until)
        # The existing nudge remains active while a zero-window right hold
        # starts immediately; its expiration must remove only the up vector.
        self.controller.set_double_click_seconds(0.0)
        self.controller.press("right")
        self.assertIn("right", self.controller._moving)
        self.clock.now = self.controller._nudge_until["up"] + 0.001
        self.controller._on_tick(self.controller._tick_token)
        self.assertNotIn("up", self.controller._moving)
        self.assertIn("right", self.controller._moving)


if __name__ == "__main__":
    unittest.main()
