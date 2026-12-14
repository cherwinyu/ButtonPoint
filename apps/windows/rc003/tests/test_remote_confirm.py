"""OK confirmation uses the live interval, and only a shown RC003 prompt can arm it."""

from __future__ import annotations

import unittest

from motedeck import config, key_mapping
from motedeck.mobile_controller.control.remote_confirm import (
    ConfirmEvent,
    RemoteConfirm,
    effective_ok_double_click_seconds,
)


def _bindings():
    click = key_mapping.ButtonAction(key_mapping.ActionKind.MOUSE_LEFT_CLICK)
    enter = key_mapping.ButtonAction(key_mapping.ActionKind.KEY_COMBO, keys=("ctrl", "enter"))
    bindings = {
        "schema_version": config.SCHEMA_VERSION,
        "bindings": {"ok": click.to_dict()},
        "secondary_bindings": {"ok": {"double_click": enter.to_dict()}},
    }
    return bindings


def press(confirm: RemoteConfirm, button: str, down: float, up: float, **overrides):
    base = dict(source="rc003_hid", device_id="rc003-a", generation=4, button=button)
    base.update(overrides)
    first = confirm.handle(ConfirmEvent(phase="down", at=down, **base))
    second = confirm.handle(ConfirmEvent(phase="up", at=up, **base))
    return first, second


class OkIntervalTests(unittest.TestCase):
    def test_new_install_override_custom_value_and_fallback(self) -> None:
        fresh = config.default_config()
        self.assertEqual(effective_ok_double_click_seconds(fresh), 0.2)
        fallback = {
            "double_click_interval_ms": 250,
            "button_double_click_interval_ms": {},
        }
        self.assertEqual(effective_ok_double_click_seconds(fallback, _bindings()), 0.25)
        custom = {
            "double_click_interval_ms": 250,
            "button_double_click_interval_ms": {"ok": 180},
        }
        self.assertEqual(effective_ok_double_click_seconds(custom, _bindings()), 0.18)


class RemoteConfirmTests(unittest.TestCase):
    def confirm(self, interval: float, mode: str = "double", deadline: float = 20) -> RemoteConfirm:
        return RemoteConfirm(
            request_id="req",
            device_id="rc003-a",
            generation=4,
            deadline=deadline,
            mode=mode,
            interval_seconds=interval,
        )

    def test_double_uses_the_supplied_window_and_long_press_does_not_approve(self) -> None:
        armed = self.confirm(0.2)
        armed.arm(shown=True)
        self.assertIsNone(press(armed, "ok", 0.0, 0.05)[1].decision)
        outside = press(armed, "ok", 0.26, 0.30)
        self.assertIsNone(outside[1].decision)
        inside = self.confirm(0.2)
        inside.arm(shown=True)
        press(inside, "ok", 1.0, 1.04)
        accepted = press(inside, "ok", 1.24, 1.28)
        self.assertEqual(accepted[1].decision, "accept")
        self.assertTrue(accepted[0].consumed)
        leaked = press(inside, "ok", 1.40, 1.45)
        self.assertIsNone(leaked[1].decision)
        self.assertFalse(leaked[0].consumed)

        held = self.confirm(0.2)
        held.arm(shown=True)
        long_press = press(held, "ok", 2.0, 2.56)
        self.assertIsNone(long_press[1].decision)
        self.assertTrue(long_press[0].consumed)

    def test_unshown_prompt_foreign_sources_and_preheld_keys_cannot_approve(self) -> None:
        hidden = self.confirm(0.2)
        hidden.note_already_down("ok")
        before = press(hidden, "ok", 0.0, 0.04)
        self.assertFalse(before[0].consumed)
        self.assertIsNone(before[1].decision)
        hidden.arm(shown=True)
        release = hidden.handle(ConfirmEvent(
            source="rc003_hid", device_id="rc003-a", generation=4,
            button="ok", phase="up", at=0.1,
        ))
        self.assertTrue(release.consumed)
        self.assertIsNone(release.decision)
        press(hidden, "ok", 0.2, 0.24)
        self.assertEqual(press(hidden, "ok", 0.30, 0.34)[1].decision, "accept")

        for source in ("system_enter", "phone", "simulated"):
            other = self.confirm(0.2)
            other.arm(shown=True)
            result = press(other, "ok", 0, 0.02, source=source)[1]
            self.assertFalse(result.consumed)
            self.assertIsNone(result.decision)
        wrong_device = self.confirm(0.2)
        wrong_device.arm(shown=True)
        press(wrong_device, "ok", 0, 0.02)
        foreign = press(wrong_device, "ok", 0.05, 0.08, device_id="rc003-b")
        self.assertFalse(foreign[1].consumed)
        self.assertIsNone(foreign[1].decision)

    def test_expiry_between_down_and_up_consumes_without_approval(self) -> None:
        confirm = self.confirm(0.2, deadline=1.0)
        confirm.arm(shown=True)
        down = confirm.handle(ConfirmEvent(
            source="rc003_hid", device_id="rc003-a", generation=4,
            button="ok", phase="down", at=0.9,
        ))
        up = confirm.handle(ConfirmEvent(
            source="rc003_hid", device_id="rc003-a", generation=4,
            button="ok", phase="up", at=1.05,
        ))
        self.assertTrue(down.consumed)
        self.assertTrue(up.consumed)
        self.assertIsNone(up.decision)
        self.assertIsNone(confirm.decision)

    def test_single_mode_and_back(self) -> None:
        single = self.confirm(0.2, mode="single")
        single.arm(shown=True)
        self.assertEqual(press(single, "ok", 0, 0.04)[1].decision, "accept")
        reject = self.confirm(0.2)
        reject.arm(shown=True)
        self.assertEqual(press(reject, "back", 0, 0.04)[1].decision, "reject")
        self.assertFalse(press(reject, "ok", 0.1, 0.14)[0].consumed)
        self.assertIsNone(press(reject, "ok", 0.2, 0.24)[1].decision)

    def test_back_during_second_ok_hold_rejects_and_releases_the_tail(self) -> None:
        confirm = self.confirm(0.2)
        confirm.arm(shown=True)
        press(confirm, "ok", 0.0, 0.04)
        down = confirm.handle(ConfirmEvent(
            source="rc003_hid", device_id="rc003-a", generation=4,
            button="ok", phase="down", at=0.10,
        ))
        back = press(confirm, "back", 0.12, 0.16)
        tail = confirm.handle(ConfirmEvent(
            source="rc003_hid", device_id="rc003-a", generation=4,
            button="ok", phase="up", at=0.18,
        ))
        self.assertTrue(down.consumed)
        self.assertEqual(back[1].decision, "reject")
        self.assertTrue(tail.consumed)
        self.assertIsNone(tail.decision)
        self.assertFalse(press(confirm, "ok", 0.30, 0.34)[0].consumed)

    def test_preheld_back_or_ok_blocks_every_new_gesture_until_neutral(self) -> None:
        back_held = self.confirm(0.2)
        back_held.note_already_down("back")
        back_held.arm(shown=True)
        press(back_held, "ok", 0.0, 0.04)
        self.assertIsNone(press(back_held, "ok", 0.08, 0.12)[1].decision)
        back_held.handle(ConfirmEvent(
            source="rc003_hid", device_id="rc003-a", generation=4,
            button="back", phase="up", at=0.2,
        ))
        press(back_held, "ok", 0.3, 0.34)
        self.assertEqual(press(back_held, "ok", 0.40, 0.44)[1].decision, "accept")

        ok_held = self.confirm(0.2)
        ok_held.note_already_down("ok")
        ok_held.arm(shown=True)
        self.assertIsNone(press(ok_held, "back", 0.0, 0.04)[1].decision)
        ok_held.handle(ConfirmEvent(
            source="rc003_hid", device_id="rc003-a", generation=4,
            button="ok", phase="up", at=0.1,
        ))
        self.assertEqual(press(ok_held, "back", 0.2, 0.24)[1].decision, "reject")

    def test_zero_window_does_not_become_a_single_press(self) -> None:
        confirm = self.confirm(0.0)
        self.assertEqual(confirm.unavailable_reason, "double_window_zero")
        confirm.arm(shown=True)
        press(confirm, "ok", 0.0, 0.02)
        self.assertIsNone(press(confirm, "ok", 0.03, 0.05)[1].decision)
        self.assertIsNone(confirm.decision)


if __name__ == "__main__":
    unittest.main()
