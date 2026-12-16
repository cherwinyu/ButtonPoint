"""Legacy imports and launchers must not create a second application state."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

SRC = Path(__file__).resolve().parents[1] / 'src'

class PackageIdentityCompatibilityTests(unittest.TestCase):
    def run_python(self, *args, timeout=30):
        return subprocess.run(
            [sys.executable, *args],
            env=dict(os.environ, PYTHONPATH=str(SRC), QT_QPA_PLATFORM='offscreen',
                     PYTHONIOENCODING='utf-8'),
            capture_output=True, encoding='utf-8', timeout=timeout,
        )

    def run_code(self, code):
        result = self.run_python('-W', 'error::ResourceWarning', '-c', code)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('uncollectable', result.stderr)

    def test_python_output_protocol_includes_utf8_stdout_and_stderr(self):
        result = self.run_python('-X', 'utf8=0', '-c',
                                 r'print("\u8bed\u97f3"); raise SystemExit("\u9519\u8bef")')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '语音\n')
        self.assertEqual(result.stderr, '错误\n')

    def test_legacy_first_preserves_identity_metadata_and_patch(self):
        self.run_code('''import importlib
from unittest import mock
import ovb_rc003, motedeck
assert ovb_rc003 is motedeck
for name in ('config', 'private_profile', 'app_profiles', 'voice_host_diagnostics_windows'):
 a=importlib.import_module('ovb_rc003.'+name)
 b=importlib.import_module('motedeck.'+name)
 assert a is b
 assert a.__spec__.name == 'motedeck.'+name
with mock.patch('ovb_rc003.private_profile._active', True):
 assert motedeck.private_profile.is_active()
assert not motedeck.private_profile.is_active()
assert importlib.import_module('ovb_rc003.voice_host_diagnostics_windows')._WORKER_GATE is importlib.import_module('motedeck.voice_host_diagnostics_windows')._WORKER_GATE
''')

    def test_canonical_first_and_concurrent_imports_share_identity(self):
        self.run_code('''import importlib, concurrent.futures
from motedeck import config
with concurrent.futures.ThreadPoolExecutor(8) as pool:
 modules=list(pool.map(importlib.import_module, ['motedeck.config','ovb_rc003.config']*20))
assert all(module is config for module in modules)
''')

    def test_cold_concurrent_different_submodules_do_not_bypass_aliases(self):
        for _ in range(8):
            self.run_code("""import importlib, concurrent.futures
names=['private_profile','config','bridge_runtime_status','app_profiles','remote_pointer']
requested=[prefix+'.'+name for name in names for prefix in ['ovb_rc003','motedeck']]*8
with concurrent.futures.ThreadPoolExecutor(12) as pool:
 modules=list(pool.map(importlib.import_module,requested))
for requested_name,module in zip(requested,modules):
 assert module is importlib.import_module('motedeck.'+requested_name.split('.',1)[1])
""")

    def test_both_command_entrypoints_display_help_without_starting(self):
        for package in ('motedeck','ovb_rc003'):
            result = self.run_python('-m', package, '--help', timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('ButtonPoint',result.stdout)

    def test_qt_import_remains_lazy_under_both_names(self):
        self.run_code('''import ctypes,sys
# Linux lacks this ABI factory; only permit module declarations, not Win32 I/O.
if not hasattr(ctypes,'WINFUNCTYPE'): ctypes.WINFUNCTYPE=ctypes.CFUNCTYPE
import ovb_rc003.qt_settings_app as old
import motedeck.qt_settings_app as new
assert old is new
assert not any(name.startswith('PySide6') for name in sys.modules)
''')

    def test_qt_release_purges_legacy_aliases_and_allows_fresh_reload(self):
        self.run_code('''import ctypes,importlib,sys,gc
if not hasattr(ctypes,'WINFUNCTYPE'): ctypes.WINFUNCTYPE=ctypes.CFUNCTYPE
from PySide6.QtWidgets import QApplication
application=QApplication.instance() or QApplication([])
from motedeck import qt_settings_app as qt
for _ in range(2):
 qt._load_qt_classes()
 alias=importlib.import_module('ovb_rc003.qt_settings_controller')
 assert alias is importlib.import_module('motedeck.qt_settings_controller')
 del alias
 qt._release_qt_classes_cache()
 assert 'ovb_rc003.qt_settings_controller' not in sys.modules
 assert 'motedeck.qt_settings_controller' not in sys.modules
 gc.collect()
''')
