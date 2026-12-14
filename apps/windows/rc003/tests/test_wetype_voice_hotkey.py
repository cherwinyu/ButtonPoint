# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""Per-machine WeType hold-to-talk detection does not hardcode Right Alt."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from motedeck import config
from motedeck import wetype_voice_hotkey_windows as wetype


class LabelCanonicalizationTests(unittest.TestCase):
    def test_right_ctrl_and_right_alt_map_to_explicit_tokens(self) -> None:
        self.assertEqual(wetype.canonicalize_wetype_hold_label("右Ctrl"), "rctrl")
        self.assertEqual(wetype.canonicalize_wetype_hold_label("Right Ctrl"), "rctrl")
        self.assertEqual(wetype.canonicalize_wetype_hold_label("右Alt"), "ralt")
        self.assertEqual(wetype.canonicalize_wetype_hold_label("左Ctrl"), "lctrl")

    def test_hands_free_combo_is_not_used_as_the_hold_key(self) -> None:
        self.assertEqual(
            wetype.canonicalize_wetype_hold_label("Ctrl + Win + Shift"), ""
        )
        self.assertEqual(wetype.canonicalize_wetype_hold_label("ralt+space"), "")

    def test_detection_is_not_hardcoded_to_ralt(self) -> None:
        source_path = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "wetype_voice_hotkey_windows.py"
        source = source_path.read_text(encoding="utf-8")
        self.assertNotIn("LEGACY_HOLD_VOICE_HOTKEY", source)
        self.assertNotRegex(
            source,
            r'canonicalize_wetype_hold_label\([^)]*\)\s*=\s*"ralt"',
        )


class SharedDataParseTests(unittest.TestCase):
    def test_hold_field_is_used_not_hands_free(self) -> None:
        payload = wetype.build_shared_data_bytes(hold_label="右Ctrl")
        result = wetype.parse_hold_shortcut(payload, source_path="fixture")
        self.assertTrue(result.found)
        self.assertEqual(result.hotkey, "rctrl")
        self.assertEqual(result.label, "右Ctrl")

    def test_right_alt_machine_is_detected_as_ralt(self) -> None:
        payload = wetype.build_shared_data_bytes(hold_label="右Alt")
        result = wetype.parse_hold_shortcut(payload)
        self.assertEqual(result.hotkey, "ralt")

    def test_missing_file_is_not_a_guess(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "WeTypeSharedData.pb"
            result = wetype.detect_wetype_hold_shortcut(missing)
        self.assertFalse(result.found)
        self.assertEqual(result.error, "missing-shared-data")
        self.assertEqual(result.hotkey, "")


class SourceAndApplyTests(unittest.TestCase):
    def test_factory_rctrl_and_auto_source_are_distinct_settings(self) -> None:
        data = config.default_config()
        self.assertEqual(data["voice_hotkey"], config.DEFAULT_VOICE_HOTKEY)
        self.assertEqual(data["voice_hotkey_source"], config.VOICE_HOTKEY_SOURCE_AUTO)
        self.assertEqual(
            wetype.resolve_voice_hotkey_source(data),
            config.VOICE_HOTKEY_SOURCE_AUTO,
        )

    def test_empty_config_resolves_to_auto_not_ralt(self) -> None:
        # Exercise an explicitly empty legacy configuration rather than the
        # current new-install defaults, which deliberately record right Ctrl.
        data = {"voice_hotkey": "", "voice_hotkeys": {"hold": ""}}
        self.assertEqual(data.get("voice_hotkey"), "")
        self.assertEqual(
            wetype.resolve_voice_hotkey_source(data),
            config.VOICE_HOTKEY_SOURCE_AUTO,
        )

    def test_existing_recorded_key_without_source_stays_manual(self) -> None:
        data = {"voice_hotkey": "ralt", "voice_hotkeys": {"hold": "ralt"}}
        self.assertEqual(
            wetype.resolve_voice_hotkey_source(data),
            config.VOICE_HOTKEY_SOURCE_MANUAL,
        )
        detected = wetype.WeTypeHoldShortcut(hotkey="rctrl", label="右Ctrl")
        updated, result, changed = wetype.maybe_apply_detected_hotkey(
            data, detected
        )
        self.assertFalse(changed)
        self.assertEqual(updated["voice_hotkey"], "ralt")
        self.assertEqual(result.hotkey, "rctrl")

    def test_auto_source_applies_detected_rctrl(self) -> None:
        data = {
            "voice_hotkey": "",
            "voice_hotkeys": {"hold": ""},
            "voice_hotkey_source": "auto",
            "voice_slot_hotkeys": {"1": "", "2": ""},
            "voice_key_configs": [{"id": 1, "hotkey": "", "plugin": ""}],
        }
        detected = wetype.WeTypeHoldShortcut(hotkey="rctrl", label="右Ctrl")
        updated, result, changed = wetype.maybe_apply_detected_hotkey(
            data, detected
        )
        self.assertTrue(changed)
        self.assertEqual(result.hotkey, "rctrl")
        self.assertEqual(updated["voice_hotkey"], "rctrl")
        self.assertEqual(updated["voice_hotkeys"]["hold"], "rctrl")
        self.assertEqual(updated["voice_slot_hotkeys"]["1"], "rctrl")
        self.assertEqual(updated["voice_key_configs"][0]["hotkey"], "rctrl")
        self.assertEqual(updated["voice_hotkey_source"], "auto")
        self.assertNotEqual(updated["voice_hotkey"], "ralt")

    def test_force_detect_overrides_manual(self) -> None:
        data = {
            "voice_hotkey": "lalt",
            "voice_hotkeys": {"hold": "lalt"},
            "voice_hotkey_source": "manual",
        }
        detected = wetype.WeTypeHoldShortcut(hotkey="rctrl", label="右Ctrl")
        updated, _result, changed = wetype.maybe_apply_detected_hotkey(
            data, detected, force=True
        )
        self.assertTrue(changed)
        self.assertEqual(updated["voice_hotkey"], "rctrl")
        self.assertEqual(updated["voice_hotkey_source"], "auto")


class StatusAndWiringTests(unittest.TestCase):
    def test_status_text_describes_sync_without_naming_a_specific_shortcut(self) -> None:
        auto = {
            "voice_hotkey": "rctrl",
            "voice_hotkey_source": "auto",
        }
        ctrl = wetype.WeTypeHoldShortcut(hotkey="rctrl", label="右Ctrl")
        alt = wetype.WeTypeHoldShortcut(hotkey="ralt", label="右Alt")
        synced = wetype.hold_hotkey_status_text(auto, ctrl)
        self.assertIn("已同步", synced)
        self.assertIn("手动录入", synced)
        self.assertNotIn("Ctrl", synced)
        self.assertEqual(
            synced,
            wetype.hold_hotkey_status_text({**auto, "voice_hotkey": "ralt"}, alt),
        )
        self.assertIn("尚未同步", wetype.hold_hotkey_status_text(auto, alt))
        manual = {**auto, "voice_hotkey_source": "manual"}
        self.assertIn("手动录入", wetype.hold_hotkey_status_text(manual, ctrl))
        self.assertNotIn("rctrl", wetype.hold_hotkey_status_text(manual, ctrl))

    def test_voice_page_and_settings_controller_expose_detection_controls(self) -> None:
        qml = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "motedeck"
            / "qml"
            / "VoicePage.qml"
        ).read_text(encoding="utf-8")
        self.assertIn('objectName: "weTypeVoiceHotkeyRow"', qml)
        self.assertIn('objectName: "weTypeVoiceHotkeyAutoSwitch"', qml)
        self.assertIn('objectName: "detectWeTypeVoiceHotkeyButton"', qml)
        self.assertIn("SettingsController.detectWeTypeVoiceHotkey()", qml)
        self.assertIn("SettingsController.setVoiceHotkeyAutoDetect", qml)
        self.assertIn("SettingsController.weTypeHoldHotkeyStatusText", qml)
        controller = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "motedeck"
            / "qt_settings_controller.py"
        ).read_text(encoding="utf-8")
        self.assertIn("def applyWeTypeVoiceHotkeyIfAuto(", controller)
        self.assertIn("def detectWeTypeVoiceHotkey(", controller)
        self.assertIn("def setVoiceHotkeyAutoDetect(", controller)
        self.assertIn("VOICE_HOTKEY_SOURCE_MANUAL", controller)
        # Production applies detection after construction, not in __init__.
        init_index = controller.index("class SettingsController")
        apply_index = controller.index("def applyWeTypeVoiceHotkeyIfAuto(")
        controller = (Path(__file__).resolve().parents[1] / "src" / "motedeck" / "qt_settings_app.py").read_text(encoding="utf-8")
        construct = controller.index("controller = SettingsController(")
        call = controller.index("controller.applyWeTypeVoiceHotkeyIfAuto()")
        self.assertGreater(apply_index, init_index)
        self.assertGreater(call, construct)
        # Do not hardcode this machine's key in the UI or controller.
        self.assertNotIn("LEGACY_HOLD_VOICE_HOTKEY", qml)
        self.assertNotIn('hotkey="rctrl"', qml)


if __name__ == "__main__":
    unittest.main()
