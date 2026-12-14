"""Compatibility of settings written before the current input design."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from motedeck import app_profiles, config, key_mapping


class MicOnlyCycleTests(unittest.TestCase):
    def test_old_key_bindings_disable_only_the_retired_gesture(self):
        switch = {"kind": "voice_mode_cycle", "keys": []}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config.config_path(root).write_text(
                json.dumps({"voice_other_key_switch": True}), encoding="utf-8"
            )
            path = config.key_bindings_path(root)
            path.write_text(json.dumps({
                "bindings": {"mic": switch, "ok": switch},
                "secondary_bindings": {"ok": {
                    "double_click": {"kind": "key_combo", "keys": ["ctrl", "enter"]},
                    "long_press": switch,
                }},
            }), encoding="utf-8")
            loaded = config.load_key_bindings(path)
            self.assertNotIn("voice_other_key_switch", config.load_config(config.config_path(root)))

        self.assertEqual(key_mapping.voice_tap_action_for(loaded).kind,
                         key_mapping.ActionKind.VOICE_MODE_CYCLE)
        for trigger in (key_mapping.ButtonTrigger.SINGLE_CLICK, key_mapping.ButtonTrigger.LONG_PRESS):
            self.assertEqual(key_mapping.button_action_for(loaded, "ok", trigger).kind,
                             key_mapping.ActionKind.DISABLED)
        self.assertEqual(key_mapping.button_action_for(
            loaded, "ok", key_mapping.ButtonTrigger.DOUBLE_CLICK).keys, ("ctrl", "enter"))

    def test_retired_sparse_override_does_not_inherit_global_action(self):
        mapping = {field: {} for field in app_profiles.MAPPING_FIELDS}
        mapping["bindings"]["ok"] = {"kind": "voice_mode_cycle", "keys": []}
        merged = app_profiles.resolve_mapping(config.default_key_bindings(), mapping)
        self.assertEqual(key_mapping.button_action_for(
            merged, "ok", key_mapping.ButtonTrigger.SINGLE_CLICK).kind,
            key_mapping.ActionKind.DISABLED)


class RetiredOpenMexiaTests(unittest.TestCase):
    def test_legacy_slot_is_inactive_and_remains_reserved(self):
        slots = [
            {"id": 1, "name": "WeType", "hotkey": "rctrl"},
            {"id": 2, "name": "Legacy", "enabled": True, "plugin": "openmexia",
             "hotkey": "lalt"},
            {"id": 3, "name": "Spare", "hotkey": "f9"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = config.config_path(Path(directory))
            path.write_text(json.dumps({
                "openmexia_auto_connect": True, "voice_key_configs": slots,
            }), encoding="utf-8")
            loaded = config.load_config(path)
            self.assertNotIn("openmexia_auto_connect", loaded)
            self.assertEqual(config.voice_cycle_slot_ids(loaded), [1, 3])
            self.assertFalse(config.voice_key_config(loaded, 2)["enabled"])
            self.assertEqual(config.voice_key_config(loaded, 2)["hotkey"], "")
            expanded = config.add_voice_key_config(loaded)
            self.assertEqual([key["id"] for key in config.voice_key_configs(expanded)],
                             [1, 2, 3, 4])
            config.save_config(path, loaded)
            self.assertEqual(config.load_config(path), loaded)

    def test_retired_slot_never_opens_a_vokie_session(self):
        from motedeck.app_chromecast_voice import ChromecastVoiceMixin
        from motedeck.app_voice_capture import VoiceCaptureMixin, vokie_bridge

        class VoiceHost(ChromecastVoiceMixin, VoiceCaptureMixin):
            def _active_voice_slot(self):
                return 2

        app = VoiceHost()
        app._config = {"voice_key_configs": [{"id": 2, "plugin": "openmexia"}]}
        with mock.patch.object(vokie_bridge, "active_bridge") as bridge:
            self.assertFalse(app._chromecast_plugin_voice_ready())
            self.assertFalse(app._begin_plugin_voice_audio_locked(2))
        bridge.assert_not_called()
