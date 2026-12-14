"""Test-only callback declarations must not impersonate native Windows APIs."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class TestPackageBootstrapTests(unittest.TestCase):
    def _probe(self, source):
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ)
        env['PYTHONPATH'] = os.pathsep.join((str(root), str(root / 'src')))
        result = subprocess.run([sys.executable, '-c', source], env=env,
                                capture_output=True, text=True, timeout=30, cwd=root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_each_previous_collection_failure_imports_first(self):
        for name in ('test_app_wiring', 'test_application_icon',
                     'test_bridge_control_windows', 'test_bridge_tray'):
            with self.subTest(module=name):
                self._probe(f'import tests.{name}')

    def test_no_native_api_is_added_or_replaced(self):
        self._probe('''
import ctypes, sys
names = ("windll", "WinDLL", "OleDLL", "oledll")
before = {n: getattr(ctypes, n, None) for n in names}
import tests
assert before == {n: getattr(ctypes, n, None) for n in names}
if sys.platform != "win32":
    assert ctypes.WINFUNCTYPE is ctypes.CFUNCTYPE
''')

    def test_existing_callback_factory_is_preserved(self):
        self._probe('''
import ctypes
sentinel = object()
ctypes.WINFUNCTYPE = sentinel
import tests
assert ctypes.WINFUNCTYPE is sentinel
''')

    def test_windows_branch_does_not_supply_callback_factory(self):
        # Execute only the fixture on the simulated branch: no native imports.
        self._probe('''
import ctypes, pathlib, sys
source = pathlib.Path("tests/__init__.py").read_text()
original = sys.platform
had = hasattr(ctypes, "WINFUNCTYPE")
value = getattr(ctypes, "WINFUNCTYPE", None)
try:
    if had: del ctypes.WINFUNCTYPE
    sys.platform = "win32"
    exec(compile(source, "tests/__init__.py", "exec"), {})
    assert not hasattr(ctypes, "WINFUNCTYPE")
finally:
    sys.platform = original
    if had: ctypes.WINFUNCTYPE = value
''')
