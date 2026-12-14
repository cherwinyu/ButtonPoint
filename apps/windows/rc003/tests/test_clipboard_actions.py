"""Menu double-click copies and TV double-click pastes.

The physical button ids are the ones already enumerated for the RC003.
These tests inject a fake sender and never read the clipboard or deliver a
real chord.
"""

from __future__ import annotations

import json
import logging
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


_SOURCE_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "motedeck"


def _allow_app_import_without_qt() -> None:
    """Let this module import RC003App where PySide6 and Win32 ctypes are absent.

    The stub is installed only when the real modules cannot be imported. It
    is process-wide, so run this file in its own interpreter before any test
    that expects a missing Qt binding.
    """

    import ctypes

    if not hasattr(ctypes, "WINFUNCTYPE"):
        ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
    try:
        import PySide6.QtCore  # noqa: F401
    except Exception:
        qt_core = types.ModuleType("PySide6.QtCore")

        class _QObject:
            pass

        def _signal(*_args, **_kwargs):
            return lambda *_a, **_k: None

        def _slot(*_args, **_kwargs):
            def decorate(fn):
                return fn

            return decorate

        qt_core.QObject = _QObject
        qt_core.Signal = _signal
        qt_core.Slot = _slot
        package = types.ModuleType("PySide6")
        package.QtCore = qt_core
        sys.modules.setdefault("PySide6", package)
        sys.modules.setdefault("PySide6.QtCore", qt_core)


_allow_app_import_without_qt()

from motedeck import (
    app as app_module,
    config,
    device_profile,
    injection_backend,
    key_mapping,
    raw_input_windows,
    remote_layout,
    settings_ui,
    voice_key_physicalizer_windows,
    win32_input,
    win32_keys,
)
from motedeck.button_gesture import ButtonGestureDispatcher, ButtonTrigger


class _FakeTimer:
    def __init__(self, callback):
        self.callback = callback
        self.cancelled = False
        self.started = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.callback()


def _bare_app():
    app = app_module.RC003App.__new__(app_module.RC003App)
    app._button_key_release_pending = None
    app._button_mouse_release_pending = None
    app._button_hold_release_pending = False
    app._logger = logging.getLogger("clipboard-actions-test")
    app._diagnostic_trace = mock.Mock()
    app._diagnostic_trace.current_context.return_value = {}
    return app


class _RecordingSender:
    def __init__(self):
        self.calls = []

    def __call__(self, events):
        self.calls.append(list(events))
        return len(events)


class PhysicalKeyIdentityTests(unittest.TestCase):
    def test_menu_and_tv_use_the_existing_enumerations(self):
        self.assertEqual(device_profile.HID_USAGE_PAGE, 0x07)
        self.assertEqual(device_profile.BUTTON_USAGE_IDS[0x0065], "menu")
        self.assertEqual(device_profile.BUTTON_USAGE_IDS[0x0035], "tv")
        self.assertEqual(raw_input_windows.KEYBOARD_VK_TO_BUTTON[0x5D], "menu")
        self.assertEqual(raw_input_windows.KEYBOARD_VK_TO_BUTTON[0xC0], "tv")
        self.assertEqual(
            voice_key_physicalizer_windows._TRACE_VK_TO_BUTTON[0x5D], "menu"
        )
        self.assertEqual(
            voice_key_physicalizer_windows._TRACE_VK_TO_BUTTON[0xC0], "tv"
        )
        self.assertEqual(app_module._RAW_FALLBACK_KEY_TOKENS["menu"], "apps")
        self.assertEqual(app_module._RAW_FALLBACK_KEY_TOKENS["tv"], "backtick")
        self.assertEqual(remote_layout.BUTTON_DISPLAY_NAMES["menu"], "菜单键")
        self.assertEqual(remote_layout.BUTTON_DISPLAY_NAMES["tv"], "TV 键")
        qt_source = (_SOURCE_PACKAGE / "qt_settings_app.py").read_text(encoding="utf-8")
        self.assertIn('"menu": "菜单"', qt_source)
        self.assertIn('"tv": "TV"', qt_source)
        qml = (_SOURCE_PACKAGE / "qml" / "ButtonsPage.qml").read_text(encoding="utf-8")
        self.assertIn('"menu": qsTr("菜单")', qml)
        self.assertIn('"tv": "TV"', qml)


class ClipboardChordTests(unittest.TestCase):
    def test_copy_and_paste_pair_press_and_release_without_live_input(self):
        self.assertEqual(win32_keys.VK_CODES["ctrl"], 0x11)
        self.assertEqual(win32_keys.VK_CODES["c"], 0x43)
        self.assertEqual(win32_keys.VK_CODES["v"], 0x56)
        ctrl = win32_keys.VK_CODES["ctrl"]
        letter_c = win32_keys.VK_CODES["c"]
        letter_v = win32_keys.VK_CODES["v"]
        copy_sender = _RecordingSender()
        paste_sender = _RecordingSender()
        with mock.patch.object(
            win32_input,
            "_real_send_input_batch",
            side_effect=AssertionError("live input"),
        ):
            win32_input.send_copy(_sender=copy_sender)
            win32_input.send_paste(_sender=paste_sender)
        self.assertEqual(
            copy_sender.calls,
            [[(ctrl, False), (letter_c, False), (letter_c, True), (ctrl, True)]],
        )
        self.assertEqual(
            paste_sender.calls,
            [[(ctrl, False), (letter_v, False), (letter_v, True), (ctrl, True)]],
        )
        self.assertEqual(
            injection_backend.key_tokens_for_action(
                key_mapping.ButtonAction(key_mapping.ActionKind.COPY)
            ),
            ("ctrl", "c"),
        )
        self.assertEqual(
            injection_backend.key_tokens_for_action(
                key_mapping.ButtonAction(key_mapping.ActionKind.PASTE)
            ),
            ("ctrl", "v"),
        )
        self.assertIsNone(key_mapping.semantic_action_for_keys(("ctrl", "c")))
        self.assertIsNone(key_mapping.semantic_action_for_keys(("ctrl", "v")))

    def test_user_trigger_sends_only_the_requested_chord(self):
        app = _bare_app()
        with mock.patch.object(win32_input, "send_copy") as send_copy, mock.patch.object(
            win32_input, "send_paste"
        ) as send_paste, mock.patch.object(
            win32_input, "send_context_menu"
        ) as send_menu, mock.patch.object(
            win32_input, "send_app_switcher"
        ) as send_switcher, mock.patch.object(
            win32_input, "_real_send_input_batch", side_effect=AssertionError("live")
        ):
            app._apply_button_action_locked(
                key_mapping.ButtonAction(key_mapping.ActionKind.COPY)
            )
            send_copy.assert_called_once_with()
            send_paste.assert_not_called()
            send_menu.assert_not_called()
            send_switcher.assert_not_called()
            app._apply_button_action_locked(
                key_mapping.ButtonAction(key_mapping.ActionKind.PASTE)
            )
            send_paste.assert_called_once_with()
            send_menu.assert_not_called()
            send_switcher.assert_not_called()


class GestureExclusionTests(unittest.TestCase):
    def _drive(self, bindings):
        triggers = []
        timers = []
        app = _bare_app()

        def timer_factory(_delay, callback):
            timer = _FakeTimer(callback)
            timers.append(timer)
            return timer

        def on_trigger(button, trigger):
            action = key_mapping.button_action_for(
                bindings, button, key_mapping.ButtonTrigger(trigger.value)
            )
            triggers.append((button, trigger.value, action.kind))
            app._apply_button_action_locked(action)

        dispatcher = ButtonGestureDispatcher(
            is_action_configured=lambda button, trigger: (
                key_mapping.button_action_for(
                    bindings, button, key_mapping.ButtonTrigger(trigger.value)
                ).kind
                != key_mapping.ActionKind.DISABLED
            ),
            on_trigger=on_trigger,
            timer_factory=timer_factory,
        )
        return dispatcher, triggers, timers

    def test_menu_double_click_copies_without_the_single_click_menu(self):
        bindings = config.default_key_bindings()
        dispatcher, triggers, timers = self._drive(bindings)
        with mock.patch.object(win32_input, "send_copy") as send_copy, mock.patch.object(
            win32_input, "send_context_menu"
        ) as send_menu, mock.patch.object(
            win32_input, "send_paste"
        ) as send_paste:
            dispatcher.press("menu")
            dispatcher.release("menu")
            self.assertEqual(triggers, [])
            send_copy.assert_not_called()
            send_menu.assert_not_called()
            dispatcher.press("menu")
            dispatcher.release("menu")
            self.assertEqual(
                triggers,
                [("menu", ButtonTrigger.DOUBLE_CLICK.value, key_mapping.ActionKind.COPY)],
            )
            send_copy.assert_called_once_with()
            send_menu.assert_not_called()
            send_paste.assert_not_called()
            timers[0].fire()
            send_menu.assert_not_called()
            self.assertEqual(len(triggers), 1)

    def test_menu_single_click_still_opens_the_context_menu(self):
        bindings = config.default_key_bindings()
        dispatcher, triggers, timers = self._drive(bindings)
        with mock.patch.object(win32_input, "send_copy") as send_copy, mock.patch.object(
            win32_input, "send_context_menu"
        ) as send_menu:
            dispatcher.press("menu")
            dispatcher.release("menu")
            self.assertEqual(triggers, [])
            timers[0].fire()
        self.assertEqual(
            triggers,
            [
                (
                    "menu",
                    ButtonTrigger.SINGLE_CLICK.value,
                    key_mapping.ActionKind.CONTEXT_MENU,
                )
            ],
        )
        send_menu.assert_called_once_with()
        send_copy.assert_not_called()

    def test_tv_double_click_pastes_without_the_app_switcher(self):
        bindings = config.default_key_bindings()
        dispatcher, triggers, timers = self._drive(bindings)
        with mock.patch.object(win32_input, "send_paste") as send_paste, mock.patch.object(
            win32_input, "send_app_switcher"
        ) as send_switcher, mock.patch.object(
            win32_input, "send_copy"
        ) as send_copy:
            dispatcher.press("tv")
            dispatcher.release("tv")
            dispatcher.press("tv")
            dispatcher.release("tv")
            timers[0].fire()
        self.assertEqual(
            triggers,
            [("tv", ButtonTrigger.DOUBLE_CLICK.value, key_mapping.ActionKind.PASTE)],
        )
        send_paste.assert_called_once_with()
        send_switcher.assert_not_called()
        send_copy.assert_not_called()

    def test_configured_long_press_still_suppresses_click_actions(self):
        bindings = config.default_key_bindings()
        bindings["secondary_bindings"]["menu"]["long_press"] = {
            "kind": "escape",
            "keys": [],
        }
        dispatcher, triggers, timers = self._drive(bindings)
        with mock.patch.object(win32_input, "send_escape") as send_escape, mock.patch.object(
            win32_input, "send_copy"
        ) as send_copy, mock.patch.object(
            win32_input, "send_context_menu"
        ) as send_menu:
            dispatcher.press("menu")
            long_timer = next(timer for timer in timers if not timer.cancelled)
            long_timer.fire()
            dispatcher.release("menu")
        self.assertEqual(
            triggers,
            [("menu", ButtonTrigger.LONG_PRESS.value, key_mapping.ActionKind.ESCAPE)],
        )
        send_escape.assert_called_once_with()
        send_copy.assert_not_called()
        send_menu.assert_not_called()


class ClipboardConfigTests(unittest.TestCase):
    def test_fresh_defaults_keep_single_click_and_add_double_click(self):
        bindings = config.default_key_bindings()
        self.assertEqual(bindings["bindings"]["menu"]["kind"], "context_menu")
        self.assertEqual(bindings["bindings"]["tv"]["kind"], "app_switcher")
        self.assertEqual(
            bindings["secondary_bindings"]["menu"]["double_click"]["kind"], "copy"
        )
        self.assertEqual(
            bindings["secondary_bindings"]["tv"]["double_click"]["kind"], "paste"
        )
        self.assertNotIn("long_press", bindings["secondary_bindings"]["menu"])
        self.assertNotIn("long_press", bindings["secondary_bindings"]["tv"])
        state = settings_ui.default_display_state()
        self.assertEqual(state.button_display_map["menu"], "右键菜单")
        self.assertEqual(state.button_display_map["tv"], "应用切换")
        self.assertEqual(state.secondary_display_map["menu"]["double_click"], "复制")
        self.assertEqual(state.secondary_display_map["tv"]["double_click"], "粘贴")
        self.assertEqual(state.secondary_display_map["menu"]["long_press"], "")
        self.assertEqual(state.secondary_display_map["tv"]["long_press"], "")

    def test_actions_are_selectable_and_round_trip(self):
        group = dict(settings_ui.ACTION_OPTION_GROUPS)["按键操作"]
        self.assertIn("复制", group)
        self.assertIn("粘贴", group)
        self.assertIn("复制", settings_ui._PRESET_KEY_COMBOS)
        self.assertIn("粘贴", settings_ui._PRESET_KEY_COMBOS)
        qt_source = (_SOURCE_PACKAGE / "qt_settings_app.py").read_text(encoding="utf-8")
        self.assertIn(
            "settings_ui._PRESET_KEY_COMBOS",
            qt_source,
        )
        primary = list(dict.fromkeys(settings_ui._PRESET_KEY_COMBOS))
        secondary = list(
            dict.fromkeys(
                (settings_ui.SECONDARY_UNCONFIGURED_DISPLAY,)
                + tuple(
                    option
                    for option in settings_ui._PRESET_KEY_COMBOS
                    if option != "禁用"
                )
            )
        )
        self.assertIn("复制", primary)
        self.assertIn("粘贴", primary)
        self.assertIn("复制", secondary)
        self.assertIn("粘贴", secondary)
        for label, kind in (
            ("复制", key_mapping.ActionKind.COPY),
            ("粘贴", key_mapping.ActionKind.PASTE),
        ):
            action = settings_ui._display_to_action(label)
            self.assertEqual(action.kind, kind)
            self.assertEqual(action.keys, ())
            self.assertEqual(settings_ui._action_to_display(action), label)
            self.assertEqual(
                key_mapping.ButtonAction.from_dict(action.to_dict()), action
            )

    def _load(self, document):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "key_bindings.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return config.load_key_bindings(path), path

    def test_old_config_gains_only_the_absent_double_clicks(self):
        loaded, path = self._load(
            {
                "schema_version": 18,
                "bindings": {
                    "menu": {"kind": "escape", "keys": []},
                    "tv": {"kind": "return", "keys": []},
                    "ok": {"kind": "mouse_left_click", "keys": []},
                    "home": {"kind": "show_desktop", "keys": []},
                    "power": {"kind": "key_combo", "keys": ["ctrl", "c"]},
                },
                "secondary_bindings": {
                    "ok": {"double_click": {"kind": "return", "keys": []}},
                    "home": {"double_click": {"kind": "escape", "keys": []}},
                    "menu": {"long_press": {"kind": "arrow_up", "keys": []}},
                },
            }
        )
        self.assertEqual(loaded["bindings"]["menu"]["kind"], "escape")
        self.assertEqual(loaded["bindings"]["tv"]["kind"], "return")
        self.assertEqual(loaded["bindings"]["power"]["kind"], "key_combo")
        self.assertEqual(loaded["bindings"]["power"]["keys"], ["ctrl", "c"])
        self.assertEqual(
            loaded["secondary_bindings"]["menu"]["double_click"]["kind"], "copy"
        )
        self.assertEqual(
            loaded["secondary_bindings"]["menu"]["long_press"]["kind"], "arrow_up"
        )
        self.assertEqual(
            loaded["secondary_bindings"]["tv"]["double_click"]["kind"], "paste"
        )
        self.assertNotIn("long_press", loaded["secondary_bindings"]["tv"])
        self.assertEqual(
            loaded["secondary_bindings"]["ok"]["double_click"]["kind"], "return"
        )
        self.assertEqual(
            loaded["secondary_bindings"]["home"]["double_click"]["kind"], "escape"
        )
        self.assertNotIn("mic", loaded["secondary_bindings"])
        config.save_key_bindings(path, loaded)
        reloaded = config.load_key_bindings(path)
        self.assertEqual(
            reloaded["secondary_bindings"]["menu"]["double_click"]["kind"], "copy"
        )
        self.assertEqual(
            reloaded["secondary_bindings"]["tv"]["double_click"]["kind"], "paste"
        )
        self.assertEqual(
            reloaded["secondary_bindings"]["ok"]["double_click"]["kind"], "return"
        )
        self.assertEqual(reloaded["bindings"]["power"]["keys"], ["ctrl", "c"])

    def test_custom_and_disabled_double_clicks_are_not_replaced(self):
        loaded, _path = self._load(
            {
                "secondary_bindings": {
                    "menu": {"double_click": {"kind": "disabled", "keys": []}},
                    "tv": {"double_click": {"kind": "escape", "keys": []}},
                }
            }
        )
        self.assertEqual(
            loaded["secondary_bindings"]["menu"]["double_click"]["kind"], "disabled"
        )
        self.assertEqual(
            loaded["secondary_bindings"]["tv"]["double_click"]["kind"], "escape"
        )
        self.assertEqual(loaded["bindings"]["menu"]["kind"], "context_menu")
        self.assertEqual(loaded["bindings"]["tv"]["kind"], "app_switcher")

    def test_active_combo_modifier_does_not_receive_the_new_double_click(self):
        loaded, _path = self._load(
            {
                "combo_bindings": {
                    "modifier": "tv",
                    "bindings": {"up": {"kind": "return", "keys": []}},
                    "display_notes": {"up": "确认"},
                }
            }
        )
        self.assertNotIn("tv", loaded["secondary_bindings"])
        self.assertEqual(
            loaded["secondary_bindings"]["menu"]["double_click"]["kind"], "copy"
        )
        self.assertEqual(
            loaded["combo_bindings"]["bindings"]["up"]["kind"], "return"
        )
        self.assertEqual(loaded["combo_bindings"]["modifier"], "tv")

        menu_modifier, _path = self._load(
            {
                "combo_bindings": {
                    "modifier": "menu",
                    "bindings": {"ok": {"kind": "escape", "keys": []}},
                    "display_notes": {},
                }
            }
        )
        self.assertNotIn("menu", menu_modifier["secondary_bindings"])
        self.assertEqual(
            menu_modifier["secondary_bindings"]["tv"]["double_click"]["kind"],
            "paste",
        )
        self.assertEqual(
            menu_modifier["combo_bindings"]["bindings"]["ok"]["kind"], "escape"
        )

    def test_saved_default_paste_yields_to_an_existing_tv_combo(self):
        original = config.default_key_bindings()
        original["combo_bindings"] = {
            "modifier": "tv",
            "bindings": {
                "up": {
                    "kind": "quicker_uri",
                    "keys": [],
                    "uri": "quicker:runaction:test-action",
                }
            },
            "display_notes": {"up": "置顶窗口"},
        }
        loaded, _path = self._load(original)
        self.assertEqual(loaded["combo_bindings"], original["combo_bindings"])
        self.assertNotIn("tv", loaded["secondary_bindings"])
        self.assertEqual(
            loaded["secondary_bindings"]["menu"]["double_click"]["kind"], "copy"
        )
        self.assertEqual(
            loaded["secondary_bindings"]["ok"]["double_click"]["kind"],
            "grok_enter_or_ctrl_enter",
        )

    def test_ui_unset_stays_off_after_save_and_reload(self):
        loaded, path = self._load(
            {
                "bindings": {
                    "menu": {"kind": "context_menu", "keys": []},
                    "tv": {"kind": "app_switcher", "keys": []},
                    "ok": {"kind": "mouse_left_click", "keys": []},
                },
                "secondary_bindings": {
                    "ok": {"double_click": {"kind": "return", "keys": []}},
                    "menu": {"long_press": {"kind": "escape", "keys": []}},
                },
                "combo_bindings": {
                    "modifier": "home",
                    "bindings": {"up": {"kind": "arrow_up", "keys": []}},
                    "display_notes": {},
                },
            }
        )
        self.assertEqual(
            loaded["secondary_bindings"]["menu"]["double_click"]["kind"], "copy"
        )
        self.assertEqual(
            loaded["secondary_bindings"]["tv"]["double_click"]["kind"], "paste"
        )
        marker = key_mapping.CLIPBOARD_DOUBLE_CLICK_DEFAULTS_KEY
        self.assertIs(loaded["secondary_bindings"][marker]["applied"], True)

        secondary_display = {}
        for button_id, triggers in loaded["secondary_bindings"].items():
            if button_id == marker or not isinstance(triggers, dict):
                continue
            secondary_display[button_id] = {}
            for trigger, raw in triggers.items():
                shown = settings_ui.secondary_gesture_display(
                    key_mapping.ButtonAction.from_dict(raw)
                )
                if button_id in {"menu", "tv"} and trigger == "double_click":
                    shown = settings_ui.SECONDARY_UNCONFIGURED_DISPLAY
                secondary_display[button_id][trigger] = (
                    settings_ui.secondary_save_text(shown)
                )
        self.assertEqual(secondary_display["menu"]["double_click"], "")
        self.assertEqual(secondary_display["tv"]["double_click"], "")
        button_display = {
            button_id: settings_ui._action_to_display(
                key_mapping.ButtonAction.from_dict(raw)
            )
            for button_id, raw in loaded["bindings"].items()
            if isinstance(raw, dict)
        }
        _, saved = settings_ui.build_save_model(
            button_display_map=button_display,
            secondary_display_map=secondary_display,
            hotkey_text="ralt",
            endpoint_display_text="",
            base_config={"voice_hotkey": "ralt"},
            base_bindings=loaded,
        )
        config.save_key_bindings(path, saved)
        reloaded = config.load_key_bindings(path)
        for button_id in ("menu", "tv"):
            action = key_mapping.button_action_for(
                reloaded, button_id, key_mapping.ButtonTrigger.DOUBLE_CLICK
            )
            self.assertEqual(action.kind, key_mapping.ActionKind.DISABLED)
            self.assertEqual(settings_ui.secondary_gesture_display(action), "未设置")
        self.assertEqual(reloaded["bindings"]["menu"]["kind"], "context_menu")
        self.assertEqual(reloaded["bindings"]["tv"]["kind"], "app_switcher")
        self.assertEqual(
            reloaded["secondary_bindings"]["menu"]["long_press"]["kind"], "escape"
        )
        self.assertEqual(
            reloaded["secondary_bindings"]["ok"]["double_click"]["kind"], "return"
        )
        self.assertEqual(
            reloaded["combo_bindings"]["bindings"]["up"]["kind"], "arrow_up"
        )
        self.assertEqual(
            config.load_key_bindings(path)["secondary_bindings"]["menu"][
                "double_click"
            ]["kind"],
            "disabled",
        )

        stored = json.loads(path.read_text(encoding="utf-8"))
        stored["secondary_bindings"]["menu"].pop("double_click")
        stored["secondary_bindings"]["tv"].pop("double_click")
        path.write_text(json.dumps(stored), encoding="utf-8")
        kept = config.load_key_bindings(path)
        self.assertNotEqual(
            kept["secondary_bindings"].get("menu", {}).get("double_click", {}).get(
                "kind"
            ),
            "copy",
        )
        self.assertNotEqual(
            kept["secondary_bindings"].get("tv", {}).get("double_click", {}).get(
                "kind"
            ),
            "paste",
        )
        self.assertEqual(
            key_mapping.button_action_for(
                kept, "menu", key_mapping.ButtonTrigger.DOUBLE_CLICK
            ).kind,
            key_mapping.ActionKind.DISABLED,
        )
        self.assertEqual(
            key_mapping.button_action_for(
                kept, "tv", key_mapping.ButtonTrigger.DOUBLE_CLICK
            ).kind,
            key_mapping.ActionKind.DISABLED,
        )

    def test_invalid_modifier_is_not_given_a_double_click_that_drops_combos(self):
        loaded, _path = self._load(
            {
                "combo_bindings": {
                    "modifier": "mic",
                    "bindings": {"up": {"kind": "return", "keys": []}},
                    "display_notes": {},
                }
            }
        )
        self.assertEqual(loaded["combo_bindings"]["modifier"], "tv")
        self.assertEqual(
            loaded["combo_bindings"]["bindings"]["up"]["kind"], "return"
        )
        self.assertNotIn("tv", loaded["secondary_bindings"])
        self.assertEqual(
            loaded["secondary_bindings"]["menu"]["double_click"]["kind"], "copy"
        )
