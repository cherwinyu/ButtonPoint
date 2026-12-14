import os

from .test_app_wiring import _AppWiringTestCase

class SettingsAtomicRewriteTests(_AppWiringTestCase):
    def test_reloads_after_atomic_replace_with_unchanged_mtime(self):
        path = self.app._config_path
        before = path.stat()
        self._save_voice_settings(hotkey_text="ctrl+k")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns - 2_000_000_000))
        self.app._reload_settings_if_changed()
        self.assertEqual(self.app._voice_shortcut.hotkey.serialize(), "ctrl+k")
        old = path.stat()
        self._save_voice_settings(hotkey_text="ctrl+l")
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        new = path.stat()
        self.assertEqual(new.st_mtime_ns, old.st_mtime_ns)
        self.assertEqual(new.st_size, old.st_size)
        self.app._reload_settings_if_changed()
        self.assertEqual(self.app._voice_shortcut.hotkey.serialize(), "ctrl+l")
