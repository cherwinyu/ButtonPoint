
"""Fresh-config / restore-defaults for OK and the default mic voice card."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from motedeck import app as app_module
from motedeck import config
from motedeck import key_mapping
from motedeck import settings_ui
from motedeck import win32_input


class ForegroundGrokBotTests(unittest.TestCase):
    def test_title_and_process_names_are_recognized(self):
        self.assertTrue(
            key_mapping.foreground_looks_like_grok_bot(title="Grok Bot")
        )
        self.assertTrue(
            key_mapping.foreground_looks_like_grok_bot(
                executable=r"C:\\Program Files\\Grok\\Grok.exe",
                title="",
            )
        )
        self.assertFalse(
            key_mapping.foreground_looks_like_grok_bot(
                executable="chrome.exe",
                title="Grok conversation - Google Chrome",
            )
        )
        self.assertFalse(
            key_mapping.foreground_looks_like_grok_bot(
                executable="notepad.exe", title="Untitled"
            )
        )


class OkAndMicDefaultTests(unittest.TestCase):
    def test_fresh_defaults_use_ok_and_mic_product_mappings(self):
        bindings = config.default_key_bindings()
        self.assertEqual(bindings["bindings"]["ok"]["kind"], "mouse_left_click")
        ok_secondary = bindings["secondary_bindings"]["ok"]
        self.assertEqual(
            ok_secondary["double_click"]["kind"], "grok_enter_or_ctrl_enter"
        )
        self.assertEqual(ok_secondary["long_press"]["kind"], "shift_enter")
        self.assertEqual(bindings["bindings"]["mic"]["kind"], "voice_mode_cycle")
        self.assertEqual(
            bindings["secondary_bindings"]["mic"]["long_press"]["kind"],
            "voice_hold",
        )

    def test_restore_defaults_display_matches_runtime_card(self):
        state = settings_ui.default_display_state()
        self.assertEqual(state.button_display_map["ok"], "鼠标左键单击")
        self.assertEqual(
            state.secondary_display_map["ok"]["double_click"],
            "Grok 回车，否则 Ctrl+Enter",
        )
        self.assertEqual(
            state.secondary_display_map["ok"]["long_press"],
            "Shift+Enter",
        )
        self.assertEqual(state.button_display_map["mic"], "语音模式切换")
        self.assertEqual(
            state.secondary_display_map["mic"]["long_press"],
            settings_ui.voice_slot_display(1),
        )

    def test_existing_custom_ok_mapping_is_not_overwritten_on_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "key_bindings.json"
            stored = {
                "schema_version": config.SCHEMA_VERSION,
                "bindings": {"ok": {"kind": "return", "keys": []}},
                "secondary_bindings": {},
            }
            path.write_text(json.dumps(stored), encoding="utf-8")
            loaded = config.load_key_bindings(path)
        self.assertEqual(loaded["bindings"]["ok"]["kind"], "return")
        self.assertNotIn("ok", loaded.get("secondary_bindings") or {})

    def test_legacy_mic_ptt_moves_to_hold_with_disabled_tap(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "key_bindings.json"
            stored = {
                "schema_version": config.SCHEMA_VERSION,
                "bindings": {"mic": {"kind": "voice_hold", "keys": []}},
                "secondary_bindings": {},
            }
            path.write_text(json.dumps(stored), encoding="utf-8")
            loaded = config.load_key_bindings(path)
        self.assertEqual(loaded["bindings"]["mic"]["kind"], "disabled")
        self.assertEqual(
            loaded["secondary_bindings"]["mic"]["long_press"]["kind"],
            "voice_hold",
        )

    def test_legacy_custom_mic_ptt_payload_moves_without_losing_double_click(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "key_bindings.json"
            stored = {
                "schema_version": config.SCHEMA_VERSION,
                "bindings": {"mic": {"kind": "voice_hold_2", "keys": []}},
                "secondary_bindings": {
                    "mic": {"double_click": {"kind": "escape", "keys": []}}
                },
            }
            path.write_text(json.dumps(stored), encoding="utf-8")
            loaded = config.load_key_bindings(path)
        self.assertEqual(loaded["bindings"]["mic"]["kind"], "disabled")
        self.assertEqual(
            loaded["secondary_bindings"]["mic"]["double_click"]["kind"],
            "escape",
        )
        self.assertEqual(
            loaded["secondary_bindings"]["mic"]["long_press"],
            stored["bindings"]["mic"],
        )


class OkDoubleClickForegroundTests(unittest.TestCase):
    def test_grok_and_other_apps_both_get_ctrl_enter(self):
        host = mock.Mock()
        host._foreground_is_grok_bot = lambda: True
        self.assertEqual(
            app_module.RC003App._grok_or_ctrl_enter_tokens(host),
            ("ctrl", "enter"),
        )
        host._foreground_is_grok_bot = lambda: False
        self.assertEqual(
            app_module.RC003App._grok_or_ctrl_enter_tokens(host),
            ("ctrl", "enter"),
        )


if __name__ == "__main__":
    unittest.main()
