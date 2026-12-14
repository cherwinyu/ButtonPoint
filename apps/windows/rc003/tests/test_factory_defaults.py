# -*- coding: utf-8 -*-
"""New-install factory defaults, upgrade preservation, and speed restore.

These tests are pure configuration and fully mocked lifecycle only.
They must not start Mousemaster, send HID/input, or touch the live AppData tree.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from motedeck import config, key_mapping, mouse_control, settings_ui
from motedeck.mouse_control import MouseSettings, Supervisor


class _NoEnginePort:
    """Reject any attempt to start or signal a real mouse engine."""

    def snapshot(self):
        return []

    def spawn(self, *args, **kwargs):
        raise AssertionError('factory-default tests must not spawn Mousemaster')

    def poll(self, pid):
        return 1

    def terminate(self, pid):
        raise AssertionError('factory-default tests must not terminate processes')

    def query_mutex(self, name):
        return False


def _button_interval_defaults():
    return {
        'up': 200,
        'down': 200,
        'left': 200,
        'right': 200,
        'ok': 200,
    }


class FreshInstallDefaultTests(unittest.TestCase):
    def test_mouse_settings_dataclass_uses_user_corrected_speeds_and_autostart(self):
        settings = MouseSettings().validated()
        self.assertEqual(settings.initial_velocity, 400)
        self.assertEqual(settings.max_velocity, 3000)
        self.assertEqual(settings.acceleration, 1300)
        self.assertTrue(settings.auto_start_with_app)
        self.assertEqual(mouse_control.DEFAULT_INITIAL_VELOCITY, 400)
        self.assertEqual(mouse_control.DEFAULT_MAX_VELOCITY, 3000)
        self.assertEqual(mouse_control.DEFAULT_ACCELERATION, 1300)
        self.assertTrue(mouse_control.DEFAULT_AUTO_START_WITH_APP)

    def test_missing_mouse_file_uses_new_defaults_without_starting_engine(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            supervisor = Supervisor(root, _NoEnginePort(), handoff_polls=0, stop_polls=2)
            snap = supervisor.snapshot()
            self.assertEqual(snap.initial_velocity, 400)
            self.assertEqual(snap.max_velocity, 3000)
            self.assertEqual(snap.acceleration, 1300)
            self.assertTrue(snap.auto_start_with_app)
            self.assertTrue(mouse_control.mouse_auto_start_with_app_enabled(root))
            self.assertFalse((root / mouse_control.SETTINGS_FILENAME).exists())

    def test_generated_properties_use_new_speed_defaults(self):
        text = mouse_control.render_properties(MouseSettings().validated())
        self.assertIn('idle-mode.mouse.initial-velocity=400', text)
        self.assertIn('idle-mode.mouse.max-velocity=3000', text)
        self.assertIn('idle-mode.mouse.acceleration=1300', text)

    def test_default_config_uses_rctrl_and_arrow_ok_double_click_overrides(self):
        defaults = config.default_config()
        self.assertEqual(defaults['voice_hotkey'], 'rctrl')
        self.assertEqual(defaults['voice_hotkeys'], {'hold': 'rctrl'})
        self.assertEqual(defaults['voice_slot_hotkeys']['1'], 'rctrl')
        self.assertEqual(defaults['voice_slot_hotkeys']['2'], '')
        self.assertEqual(defaults['voice_key_configs'][0]['hotkey'], 'rctrl')
        self.assertEqual(defaults['voice_hotkey_source'], config.VOICE_HOTKEY_SOURCE_AUTO)
        self.assertEqual(
            defaults['button_double_click_interval_ms'],
            _button_interval_defaults(),
        )
        self.assertEqual(defaults['double_click_interval_ms'], 250)

    def test_missing_config_file_loads_new_defaults(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            loaded = config.load_config(root / 'config.json')
            self.assertEqual(loaded['voice_hotkey'], 'rctrl')
            self.assertEqual(loaded['voice_hotkeys']['hold'], 'rctrl')
            self.assertEqual(
                loaded['button_double_click_interval_ms'],
                _button_interval_defaults(),
            )

    def test_default_display_state_shows_rctrl_and_keeps_builtin_actions(self):
        state = settings_ui.default_display_state()
        self.assertEqual(state.voice_hotkeys, {'hold': 'rctrl'})
        self.assertEqual(state.hotkey_text, 'rctrl')
        actions = key_mapping.default_button_actions()
        self.assertEqual(actions['ok'].kind, key_mapping.ActionKind.MOUSE_LEFT_CLICK)
        self.assertEqual(actions['home'].kind, key_mapping.ActionKind.SHOW_DESKTOP)
        self.assertEqual(actions['mic'].kind, key_mapping.ActionKind.VOICE_MODE_CYCLE)
        self.assertEqual(actions['tv'].kind, key_mapping.ActionKind.APP_SWITCHER)
        secondaries = key_mapping.default_secondary_actions()
        self.assertEqual(
            secondaries['ok'][key_mapping.ButtonTrigger.DOUBLE_CLICK.value].kind,
            key_mapping.ActionKind.GROK_ENTER_OR_CTRL_ENTER,
        )
        power_double = secondaries['power'][key_mapping.ButtonTrigger.DOUBLE_CLICK.value]
        self.assertEqual(power_double.kind, key_mapping.ActionKind.KEY_COMBO)
        self.assertEqual(power_double.keys, ("tab",))


class UpgradePreservesExplicitValuesTests(unittest.TestCase):
    def test_edit_then_clear_slot_one_does_not_resurrect_legacy_hotkey(self):
        original = config.default_config()
        changed = config.update_voice_key_config(original, 1, hotkey='ctrl+l')
        self.assertEqual(config.voice_slot_hotkey(changed, 1), 'ctrl+l')
        self.assertEqual(changed['voice_hotkey'], 'ctrl+l')
        cleared = config.update_voice_key_config(changed, 1, hotkey='')
        self.assertEqual(original['voice_hotkey'], 'rctrl')
        self.assertEqual(cleared['voice_hotkeys'], {'hold': ''})
        self.assertEqual(config.voice_slot_hotkey(cleared, 1), '')
        with tempfile.TemporaryDirectory() as raw:
            loaded = config.save_config_and_load(Path(raw) / 'config.json', cleared)
            self.assertEqual(config.voice_slot_hotkey(loaded, 1), '')
            self.assertEqual(loaded['voice_hotkey'], '')

    def test_locked_plugin_slot_one_keeps_its_hotkey_and_legacy_mirrors(self):
        original = config.default_config()
        original['voice_key_configs'][0]['plugin'] = config.VOICE_KEY_PLUGIN_VOKIE
        changed = config.update_voice_key_config(original, 1, hotkey='')
        self.assertEqual(config.voice_slot_hotkey(changed, 1), 'rctrl')
        self.assertEqual(changed['voice_hotkey'], 'rctrl')
        self.assertEqual(changed['voice_hotkeys'], {'hold': 'rctrl'})

    def test_edit_slot_two_does_not_change_slot_one_legacy_hotkey(self):
        original = config.add_voice_key_config(config.default_config())
        changed = config.update_voice_key_config(original, 2, hotkey='ctrl+l')
        self.assertEqual(config.voice_slot_hotkey(changed, 2), 'ctrl+l')
        self.assertEqual(changed['voice_hotkey'], 'rctrl')
        self.assertEqual(changed['voice_hotkeys'], {'hold': 'rctrl'})

    def test_existing_mouse_speeds_and_autostart_false_are_kept(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            payload = {
                'schema': 1,
                'executable_path': '',
                'auto_start_with_app': False,
                'hide_console': True,
                'initial_velocity': 250,
                'max_velocity': 650,
                'acceleration': 600,
            }
            (root / mouse_control.SETTINGS_FILENAME).write_text(
                json.dumps(payload), encoding='utf-8'
            )
            supervisor = Supervisor(root, _NoEnginePort(), handoff_polls=0, stop_polls=2)
            snap = supervisor.snapshot()
            self.assertEqual(snap.initial_velocity, 250)
            self.assertEqual(snap.max_velocity, 650)
            self.assertEqual(snap.acceleration, 600)
            self.assertFalse(snap.auto_start_with_app)
            self.assertFalse(mouse_control.mouse_auto_start_with_app_enabled(root))

    def test_missing_mouse_fields_in_existing_file_take_new_defaults(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / mouse_control.SETTINGS_FILENAME).write_text(
                json.dumps({'schema': 1, 'hide_console': True}),
                encoding='utf-8',
            )
            supervisor = Supervisor(root, _NoEnginePort(), handoff_polls=0, stop_polls=2)
            snap = supervisor.snapshot()
            self.assertEqual(snap.initial_velocity, 400)
            self.assertEqual(snap.max_velocity, 3000)
            self.assertEqual(snap.acceleration, 1300)
            self.assertTrue(snap.auto_start_with_app)

    def test_corrupt_mouse_file_does_not_enable_autostart(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / mouse_control.SETTINGS_FILENAME).write_text('{', encoding='utf-8')
            self.assertFalse(mouse_control.mouse_auto_start_with_app_enabled(root))

    def test_explicit_empty_hotkey_and_empty_interval_map_are_kept(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / 'config.json'
            path.write_text(
                json.dumps({
                    'schema_version': 18,
                    'voice_hotkey': '',
                    'voice_hotkeys': {'hold': ''},
                    'voice_slot_hotkeys': {'1': '', '2': ''},
                    'voice_key_configs': [{
                        'id': 1,
                        'name': '',
                        'hotkey': '',
                        'source': 'remote',
                        'device': '',
                        'enabled': True,
                    }],
                    'button_double_click_interval_ms': {},
                }),
                encoding='utf-8',
            )
            loaded = config.load_config(path)
            self.assertEqual(loaded['voice_hotkey'], '')
            self.assertEqual(loaded['voice_hotkeys']['hold'], '')
            self.assertEqual(loaded['voice_slot_hotkeys']['1'], '')
            self.assertEqual(loaded['button_double_click_interval_ms'], {})

    def test_explicit_custom_hotkey_and_intervals_are_kept(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / 'config.json'
            path.write_text(
                json.dumps({
                    'schema_version': 18,
                    'voice_hotkey': 'ralt',
                    'voice_hotkeys': {'hold': 'ralt'},
                    'button_double_click_interval_ms': {'up': 120, 'ok': 0},
                }),
                encoding='utf-8',
            )
            loaded = config.load_config(path)
            self.assertEqual(loaded['voice_hotkey'], 'ralt')
            self.assertEqual(loaded['voice_hotkeys']['hold'], 'ralt')
            self.assertEqual(loaded['button_double_click_interval_ms']['up'], 120)
            self.assertEqual(loaded['button_double_click_interval_ms']['ok'], 0)
            self.assertNotIn('left', loaded['button_double_click_interval_ms'])


class RestoreSpeedDefaultsTests(unittest.TestCase):
    def test_restore_speed_defaults_writes_new_speeds_and_keeps_autostart(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            supervisor = Supervisor(root, _NoEnginePort(), handoff_polls=0, stop_polls=2)
            supervisor.save_settings(
                MouseSettings(
                    executable_path='',
                    auto_start_with_app=False,
                    hide_console=True,
                    initial_velocity=250,
                    max_velocity=650,
                    acceleration=600,
                )
            )
            supervisor.restore_speed_defaults()
            snap = supervisor.snapshot()
            self.assertEqual(snap.initial_velocity, 400)
            self.assertEqual(snap.max_velocity, 3000)
            self.assertEqual(snap.acceleration, 1300)
            self.assertFalse(snap.auto_start_with_app)
            text = (root / mouse_control.PROPERTIES_FILENAME).read_text(encoding='utf-8')
            self.assertIn('idle-mode.mouse.initial-velocity=400', text)
            self.assertIn('idle-mode.mouse.max-velocity=3000', text)
            self.assertIn('idle-mode.mouse.acceleration=1300', text)
            data = json.loads((root / mouse_control.SETTINGS_FILENAME).read_text(encoding='utf-8'))
            self.assertEqual(data['initial_velocity'], 400)
            self.assertEqual(data['max_velocity'], 3000)
            self.assertEqual(data['acceleration'], 1300)
            self.assertFalse(data['auto_start_with_app'])


if __name__ == '__main__':
    unittest.main()
