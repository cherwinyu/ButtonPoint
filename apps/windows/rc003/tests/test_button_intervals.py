from __future__ import annotations

import unittest

from motedeck import config, key_mapping
from motedeck.button_gesture import ButtonGestureDispatcher, ButtonTrigger
from motedeck.remote_pointer import RemotePointerController
from . import test_button_gesture as gesture_fixture


def _bindings(**primary_and_secondary):
    bindings = {
        "schema_version": config.SCHEMA_VERSION,
        "bindings": {},
        "secondary_bindings": {},
    }
    for button_id, spec in primary_and_secondary.items():
        primary = spec["primary"]
        bindings["bindings"][button_id] = primary.to_dict()
        secondary = {}
        if spec.get("double") is not None:
            secondary["double_click"] = spec["double"].to_dict()
        if spec.get("long") is not None:
            secondary["long_press"] = spec["long"].to_dict()
        if secondary:
            bindings["secondary_bindings"][button_id] = secondary
    return bindings


class InheritedIntervalDefaultsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = {
            "double_click_interval_ms": 250,
            "button_double_click_interval_ms": {},
        }
        click = key_mapping.ButtonAction(key_mapping.ActionKind.MOUSE_LEFT_CLICK)
        enter = key_mapping.ButtonAction(
            key_mapping.ActionKind.KEY_COMBO, keys=("ctrl", "enter")
        )
        shift_enter = key_mapping.ButtonAction(
            key_mapping.ActionKind.KEY_COMBO, keys=("shift", "enter")
        )
        self.bindings = _bindings(
            ok={
                "primary": click,
                "double": enter,
                "long": shift_enter,
            },
            up={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.ARROW_UP)},
            down={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.ARROW_DOWN)},
            left={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.ARROW_LEFT)},
            right={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.ARROW_RIGHT)},
            mic={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.VOICE_HOLD_2)},
            power={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.ESCAPE)},
            back={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.DELETE_BACKWARD)},
            home={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.SHOW_DESKTOP)},
            menu={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.CONTEXT_MENU)},
            volume_up={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.SYSTEM_VOLUME_UP)},
            volume_down={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.SYSTEM_VOLUME_DOWN)},
            tv={"primary": key_mapping.ButtonAction(key_mapping.ActionKind.APP_SWITCHER)},
        )

    def test_ok_and_dpad_default_to_global_250(self) -> None:
        for button_id in ("ok", "up", "down", "left", "right"):
            self.assertEqual(
                config.button_double_click_interval_ms(
                    self.cfg, button_id, self.bindings
                ),
                250,
                button_id,
            )

    def test_plain_keys_default_to_zero(self) -> None:
        for button_id in (
            "power",
            "back",
            "home",
            "menu",
            "volume_up",
            "volume_down",
            "tv",
        ):
            self.assertEqual(
                config.button_double_click_interval_ms(
                    self.cfg, button_id, self.bindings
                ),
                0,
                button_id,
            )

    def test_mic_defaults_to_zero_and_applies(self) -> None:
        self.assertTrue(config.button_click_wait_applies(self.bindings, "mic"))
        self.assertEqual(config.VOICE_TAP_INTERVAL_MS_DEFAULT, 0)
        self.assertEqual(
            config.button_double_click_interval_ms(
                self.cfg, "mic", self.bindings
            ),
            0,
        )
        self.cfg["button_double_click_interval_ms"] = {"mic": 0}
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "mic", self.bindings),
            0,
        )
        self.cfg["button_double_click_interval_ms"] = {"mic": 120}
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "mic", self.bindings),
            120,
        )


    def test_mic_cycle_tap_inherits_short_press_default_not_global(self) -> None:
        self.cfg["voice_cycle_short_press"] = True
        self.cfg["double_click_interval_ms"] = 250
        bindings = _bindings(
            mic={
                "primary": key_mapping.ButtonAction(
                    key_mapping.ActionKind.VOICE_MODE_CYCLE
                ),
                "long": key_mapping.ButtonAction(key_mapping.ActionKind.VOICE_HOLD_2),
            }
        )
        self.assertEqual(
            config.inherited_button_double_click_interval_ms(
                self.cfg, "mic", bindings
            ),
            180,
        )
        self.cfg["double_click_interval_ms"] = 400
        self.assertEqual(
            config.inherited_button_double_click_interval_ms(
                self.cfg, "mic", bindings
            ),
            180,
        )
        self.cfg["button_double_click_interval_ms"] = {"mic": 120}
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "mic", bindings),
            120,
        )
        self.assertEqual(
            config.voice_tap_policy(self.cfg, bindings).threshold_seconds,
            0.12,
        )

    def test_mic_long_press_only_voice_still_defaults_to_zero(self) -> None:
        bindings = _bindings(
            mic={
                "primary": key_mapping.ButtonAction(key_mapping.ActionKind.DISABLED),
                "long": key_mapping.ButtonAction(key_mapping.ActionKind.VOICE_HOLD_2),
            }
        )
        self.assertTrue(config._is_voice_primary(bindings, "mic"))
        self.assertEqual(
            config.inherited_button_double_click_interval_ms(
                self.cfg, "mic", bindings
            ),
            0,
        )
        # Must not fall through to the ordinary long-press 250ms default.
        self.assertNotEqual(
            config.inherited_button_double_click_interval_ms(
                self.cfg, "mic", bindings
            ),
            250,
        )

    def test_override_wins_and_zero_is_allowed(self) -> None:
        self.cfg["button_double_click_interval_ms"] = {"back": 180, "ok": 0}
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "back", self.bindings),
            180,
        )
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "ok", self.bindings),
            0,
        )
        self.assertTrue(
            config.has_button_double_click_interval_override(self.cfg, "ok")
        )

    def test_global_change_updates_inherited_250_keys_only(self) -> None:
        self.cfg["double_click_interval_ms"] = 200
        self.cfg["button_double_click_interval_ms"] = {"up": 120}
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "ok", self.bindings),
            200,
        )
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "up", self.bindings),
            120,
        )
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "back", self.bindings),
            0,
        )

    def test_remap_dpad_away_from_arrow_drops_default_to_zero(self) -> None:
        self.bindings["bindings"]["up"] = key_mapping.ButtonAction(
            key_mapping.ActionKind.RETURN
        ).to_dict()
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "up", self.bindings),
            0,
        )

    def test_clamp_and_unknown_button_dropped(self) -> None:
        self.assertEqual(config.clamp_button_double_click_interval_ms(-20), 0)
        self.assertEqual(config.clamp_button_double_click_interval_ms(900), 500)
        self.assertIsNone(config.clamp_button_double_click_interval_ms(True))
        cleaned = config.button_double_click_interval_overrides(
            {"button_double_click_interval_ms": {"nope": 200, "ok": 80}}
        )
        self.assertEqual(cleaned, {"ok": 80})

    def test_adding_double_click_raises_inherited_default(self) -> None:
        self.bindings["secondary_bindings"]["back"] = {
            "double_click": key_mapping.ButtonAction(
                key_mapping.ActionKind.ESCAPE
            ).to_dict()
        }
        self.assertEqual(
            config.button_double_click_interval_ms(self.cfg, "back", self.bindings),
            250,
        )


class _FakeTimer:
    def __init__(self, delay, callback):
        self.delay = delay
        self.callback = callback
        self.cancelled = False

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.callback()


class PerButtonGestureWindowTests(gesture_fixture._OwnedDispatcherTestCase):
    def test_zero_interval_fires_single_immediately(self) -> None:
        timers = []
        triggers = []

        def factory(delay, callback):
            timer = _FakeTimer(delay, callback)
            timers.append(timer)
            return timer

        dispatcher = self._new_dispatcher(
            is_action_configured=lambda button, trigger: trigger
            in {ButtonTrigger.SINGLE_CLICK, ButtonTrigger.DOUBLE_CLICK},
            on_trigger=lambda button, trigger: triggers.append((button, trigger)),
            timer_factory=factory,
        )
        dispatcher.set_double_click_seconds_for(lambda button: 0.0)
        dispatcher.press("ok")
        dispatcher.release("ok")
        self.assertEqual(triggers, [("ok", ButtonTrigger.SINGLE_CLICK)])
        self.assertEqual(timers, [])

    def test_two_buttons_can_use_different_windows(self) -> None:
        delays = {}

        def factory(delay, callback):
            timer = _FakeTimer(delay, callback)
            delays[timer] = delay
            return timer

        dispatcher = self._new_dispatcher(
            is_action_configured=lambda button, trigger: trigger
            in {ButtonTrigger.SINGLE_CLICK, ButtonTrigger.DOUBLE_CLICK},
            on_trigger=lambda button, trigger: None,
            timer_factory=factory,
        )
        dispatcher.set_double_click_seconds_for(
            lambda button: 0.4 if button == "ok" else 0.1
        )
        dispatcher.press("ok")
        dispatcher.release("ok")
        dispatcher.press("back")
        dispatcher.release("back")
        self.assertEqual(sorted(delays.values()), [0.1, 0.4])


class PerButtonPointerWindowTests(unittest.TestCase):
    def test_zero_window_starts_move_without_waiting(self) -> None:
        moves = []
        arrows = []
        clock = [0.0]
        timers = []

        def factory(delay, callback):
            timer = _FakeTimer(delay, callback)
            timers.append(timer)
            return timer

        controller = RemotePointerController(
            move=lambda dx, dy: moves.append((dx, dy)),
            arrow=lambda button: arrows.append(button),
            speeds=lambda: (250, 650, 600),
            double_click_seconds_for=lambda button: 0.0,
            clock=lambda: clock[0],
            timer_factory=factory,
        )
        controller.press("up")
        self.assertEqual(arrows, [])
        # Hold/double timers are not scheduled when the window is 0.
        hold_or_double = [t for t in timers if t.delay != 0.008]
        self.assertEqual(hold_or_double, [])
        controller.release("up")
        self.assertEqual(arrows, [])


if __name__ == "__main__":
    unittest.main()
