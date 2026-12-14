"""Private integration contracts for MoteDeck 0.2.8 backports."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from motedeck import config, app_profiles, private_profile, vokie_bridge


class StablePluginModeTests(unittest.TestCase):
    def test_mode_survives_rename_snapshot_and_reconnect_with_new_hotkey(self):
        modes = [{'id': 'vokie-quick-note', 'name': '闪记', 'hotkey': 'ctrl+f8'}]
        data = config.apply_plugin_voice_keys({}, 'vokie', modes)
        entry = next(x for x in config.voice_key_configs(data) if x['plugin'] == 'vokie')
        slot = entry['id']
        data = config.update_voice_key_config(data, slot, name='自定义闪记', enabled=False)
        snapshot = app_profiles.validate_voice_keys(config.voice_key_configs(data))
        self.assertEqual(next(x for x in snapshot if x['id'] == slot)['plugin_mode'], 'vokie-quick-note')
        modes[0]['hotkey'] = 'ctrl+f9'
        data = config.apply_plugin_voice_keys(data, 'vokie', modes)
        entry = next(x for x in config.voice_key_configs(data) if x['plugin'] == 'vokie')
        self.assertEqual(entry['id'], slot)
        self.assertEqual(entry['name'], '自定义闪记')
        self.assertFalse(entry['enabled'])
        self.assertEqual(entry['hotkey'], 'ctrl+f9')

    def test_new_listen_mode_never_steals_existing_physical_slots(self):
        old = [{'id': 'vokie-'+mode, 'name': mode, 'hotkey': 'ctrl+f'+str(i+1)}
               for i, mode in enumerate(['ptt', 'translation', 'command', 'quick-note'])]
        for legacy in (False, True):
            data = config.apply_plugin_voice_keys({}, 'vokie', old)
            original = {e['name']: e['id'] for e in config.voice_key_configs(data) if e['plugin'] == 'vokie'}
            if legacy:
                for row in data['voice_key_configs']:
                    row.pop('plugin_mode', None)
            new = old[:1] + [{'id': 'vokie-listen', 'name': 'listen', 'hotkey': 'ctrl+f8'}] + old[1:]
            result = config.apply_plugin_voice_keys(data, 'vokie', new)
            actual = {e['name']: e['id'] for e in config.voice_key_configs(result) if e['plugin'] == 'vokie'}
            for name, slot in original.items():
                self.assertEqual(actual[name], slot, (legacy, name))
            self.assertNotIn(actual['listen'], original.values())

    def test_new_mode_with_reused_hotkey_cannot_relabel_known_mode(self):
        data = config.apply_plugin_voice_keys({}, 'vokie', [{'id':'old-mode','name':'old','hotkey':'ctrl+f1'}])
        result = config.apply_plugin_voice_keys(data, 'vokie', [
            {'id':'new-mode','name':'new','hotkey':'ctrl+f1'},
            {'id':'old-mode','name':'old','hotkey':'ctrl+f2'}])
        rows = {e['plugin_mode']:e for e in config.voice_key_configs(result) if e['plugin']=='vokie'}
        original = next(e for e in config.voice_key_configs(data) if e['plugin']=='vokie')
        self.assertEqual(rows['old-mode']['id'], original['id'])
        self.assertNotEqual(rows['new-mode']['id'], original['id'])
        self.assertEqual(rows['new-mode']['name'], 'new')

    def test_legacy_snapshot_without_mode_still_reads(self):
        entry = config.voice_key_configs({})[0]
        entry.pop('plugin_mode')
        self.assertEqual(app_profiles.validate_voice_keys([entry])[0]['plugin_mode'], '')

    def test_invalid_mode_rejected_in_snapshot(self):
        entry = config.voice_key_configs({})[0]
        entry['plugin_mode'] = ['invalid']
        with self.assertRaises(ValueError):
            app_profiles.validate_voice_keys([entry])

    def test_protocol_keeps_legacy_mode_and_optional_stable_id(self):
        bridge = mock.Mock()
        bridge._send_line.return_value = True
        self.assertTrue(vokie_bridge.VokieBridge.send_audio_start(bridge, '自定义', 'vokie-quick-note'))
        payload = bridge._send_line.call_args.args[0]
        self.assertEqual(payload['modeId'], 'vokie-quick-note')
        self.assertEqual(payload['mode'], '自定义')
        vokie_bridge.VokieBridge.send_audio_start(bridge, '旧版')
        self.assertNotIn('modeId', bridge._send_line.call_args.args[0])

    def test_private_config_does_not_migrate_or_write_official_roots(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict('os.environ', {'LOCALAPPDATA': tmp}), mock.patch.object(private_profile, '_active', True):
            self.assertEqual(config.config_root(), Path(tmp)/'ClickPilot')
            self.assertFalse((Path(tmp)/'MoteDeck').exists())
            self.assertFalse((Path(tmp)/'RemoteMic').exists())


if __name__ == '__main__':
    unittest.main()
