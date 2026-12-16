import ctypes
import subprocess
import unittest
import uuid
from pathlib import Path
from unittest import mock
from motedeck import taskbar_identity_windows as m

class TaskbarIdentityTests(unittest.TestCase):
    def test_property_store_guid_has_exact_windows_layout(self):
        value=m._GUID.from_string(m._IID_IPROPERTYSTORE)
        self.assertEqual(ctypes.sizeof(value),16)
        self.assertEqual(bytes(value),uuid.UUID(m._IID_IPROPERTYSTORE).bytes_le)
    def test_source_relaunch_targets_this_checkout_not_desktop_old_copy(self):
        with mock.patch.object(m.sys,'frozen',False,create=True):
            command=m._relaunch_command()
        launcher=Path(m.__file__).resolve().parents[1]/'launcher.py'
        self.assertIn(str(launcher),command)
        self.assertIn('--settings',command)
        self.assertNotIn('Desktop',command)
    def test_frozen_relaunch_targets_own_executable(self):
        with mock.patch.object(m.sys,'frozen',True,create=True),mock.patch.object(m.sys,'executable',r'C:\Apps\ButtonPoint.exe'):
            self.assertEqual(m._relaunch_command(),subprocess.list2cmdline([r'C:\Apps\ButtonPoint.exe','--settings']))

    def test_settings_initialization_actually_applies_identity(self):
        # Exercise the real guarded initialization block: exceptions there
        # used to hide an undefined window_icon before the native call.
        import ast
        from types import SimpleNamespace
        source_path = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "qt_settings_app.py"
        source = source_path.read_text(encoding="utf-8")
        tree=ast.parse(source)
        handler = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == 'update_native_window_icon'
        )
        namespace = {
            '__package__': 'motedeck',
            'root_window': object(),
            'resources': SimpleNamespace(find_window_icon=lambda **kw: Path('brand.ico')),
            'controller': SimpleNamespace(taskbarIconHidden=False),
            'window_chrome_windows': SimpleNamespace(apply_native_window_icon=mock.Mock()),
        }
        with mock.patch.object(m,'apply_taskbar_app_identity') as apply:
            exec(compile(ast.Module(body=[handler], type_ignores=[]), '<taskbar-init>', 'exec'), namespace)
            namespace['update_native_window_icon']()
        apply.assert_called_once_with(namespace['root_window'],icon_path='brand.ico',show_in_taskbar=True)
