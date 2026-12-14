"""Compatibility contracts for the upstream-aligned application module split."""
import ast
import importlib
from pathlib import Path
import unittest
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1] / 'src' / 'motedeck'
MODULES = ('runtime_status', 'chromecast_voice', 'input_channels',
           'voice_config', 'voice_capture', 'button_routing', 'settings_presets')


class ApplicationSplitSourceTests(unittest.TestCase):
    def test_methods_have_one_implementation_owner(self):
        owners = {}
        for module in ('app', *('app_'+part for part in MODULES)):
            tree = ast.parse((PACKAGE / (module+'.py')).read_text(encoding="utf-8"))
            for cls in tree.body:
                if not isinstance(cls, ast.ClassDef):
                    continue
                # Only classes composed into RC003App share method ownership.
                # Helper exceptions have their own independent constructors.
                if cls.name != "RC003App" and not cls.name.endswith("Mixin"):
                    continue
                for method in cls.body:
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        self.assertNotIn(method.name, owners, method.name)
                        owners[method.name] = module
        self.assertEqual(owners['__init__'], 'app')
        self.assertEqual(owners['_ime_voice_release_tail_elapsed'], 'app_voice_capture')
        self.assertEqual(owners['_voice_current_tap_policy'], 'app_voice_config')
        self.assertEqual(owners['_route_remote_pointer'], 'app_button_routing')
        self.assertEqual(owners['_on_control_event'], 'app_input_channels')

    def test_mixin_imports_do_not_import_the_entrypoint(self):
        for part in MODULES:
            tree = ast.parse((PACKAGE / ('app_'+part+'.py')).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.ImportFrom):
                    self.assertNotEqual(node.module, 'app')
                    self.assertFalse(node.level and any(a.name == 'app' for a in node.names))

    def test_constants_and_private_timing_values_are_reexported(self):
        # This check stays pure: no native Win32/Qt dependency is imported.
        tree = ast.parse((PACKAGE / 'app.py').read_text(encoding="utf-8"))
        imported = {alias.name for node in tree.body
                    if isinstance(node, ast.ImportFrom) and node.module == 'app_constants'
                    for alias in node.names}
        self.assertTrue({'CleanupIncompleteError', '_IME_VOICE_RELEASE_TAIL_SECONDS',
                         '_IME_VOICE_ARM_SETTLE_SECONDS', '_VOICE_TAP_MAX_SECONDS',
                         '_runtime_voice_hotkey_text'}.issubset(imported))

    def test_application_action_seam_still_resolves_at_call_time(self):
        # Compile only the forwarding seam to avoid loading native dependencies.
        tree = ast.parse((PACKAGE / 'app_button_routing.py').read_text(encoding="utf-8"))
        seam = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == 'open_configured_application')
        ns = {'__package__': 'fake_split_package'}
        facade = mock.Mock()
        package = mock.Mock(app=facade)
        with mock.patch.dict('sys.modules', {'fake_split_package': package}):
            exec(compile(ast.Module(body=[seam], type_ignores=[]), '<seam>', 'exec'), ns)
            action = object()
            facade.open_configured_application.return_value = False
            self.assertFalse(ns['open_configured_application'](action))
            facade.open_configured_application.return_value = True
            self.assertTrue(ns['open_configured_application'](action))
            self.assertEqual(facade.open_configured_application.call_args.args, (action,))


if __name__ == '__main__':
    unittest.main()
