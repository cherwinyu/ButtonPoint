"""Static factory-default contract: stdlib AST only; never import the app/device code."""
import ast
from pathlib import Path
import unittest

SRC = Path(__file__).resolve().parents[1] / 'src' / 'motedeck'
SPEEDS = {'initial_velocity': ('DEFAULT_INITIAL_VELOCITY', 400),
          'max_velocity': ('DEFAULT_MAX_VELOCITY', 3000),
          'acceleration': ('DEFAULT_ACCELERATION', 1300)}

class FactoryDefaultsStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (SRC / 'mouse_control.py').read_text(encoding='utf-8')
        cls.tree = ast.parse(cls.text)
        cls.supervisor = next(n for n in cls.tree.body if isinstance(n, ast.ClassDef) and n.name == 'Supervisor')

    def method(self, name):
        return next(n for n in self.supervisor.body if isinstance(n, ast.FunctionDef) and n.name == name)

    def test_named_constants(self):
        constants = {n.targets[0].id: ast.literal_eval(n.value)
                     for n in self.tree.body if isinstance(n, ast.Assign)
                     and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Constant)}
        for constant, value in SPEEDS.values():
            self.assertEqual(constants[constant], value)
        self.assertIs(constants['DEFAULT_AUTO_START_WITH_APP'], True)

    def test_settings_and_snapshot_use_named_defaults(self):
        for name in ('MouseSettings', 'StatusSnapshot'):
            cls = next(n for n in self.tree.body if isinstance(n, ast.ClassDef) and n.name == name)
            fields = {n.target.id: ast.unparse(n.value) for n in cls.body if isinstance(n, ast.AnnAssign)}
            for field, (constant, _) in SPEEDS.items():
                self.assertEqual(fields[field], constant)

    def test_missing_file_uses_factory_settings(self):
        branch = next(n for n in self.method('load').body if isinstance(n, ast.If))
        self.assertEqual(ast.unparse(branch.test), 'not path.is_file()')
        self.assertIn('self._settings = MouseSettings()', ast.unparse(branch))
        self.assertNotIn('_commit_settings', ast.unparse(self.method('load')))
        self.assertNotIn('write_text', ast.unparse(self.method('load')))

    def test_saved_values_win_and_missing_fields_fall_back(self):
        calls = [n for n in ast.walk(self.method('load')) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name) and n.func.id == 'MouseSettings']
        call = next(n for n in calls if any(k.arg == 'max_velocity' and isinstance(k.value, ast.Call) for k in n.keywords))
        args = {k.arg: ast.unparse(k.value) for k in call.keywords}
        for field, (constant, _) in SPEEDS.items():
            self.assertEqual(args[field], f"payload.get('{field}', {constant})")
        self.assertEqual(args['auto_start_with_app'], "payload.get('auto_start_with_app', DEFAULT_AUTO_START_WITH_APP)")

    def test_restore_omits_speeds_and_preserves_other_settings(self):
        method = self.method('restore_speed_defaults')
        call = next(n for n in ast.walk(method) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'MouseSettings')
        self.assertEqual({k.arg: ast.unparse(k.value) for k in call.keywords}, {
            'executable_path': 'current.executable_path',
            'auto_start_with_app': 'current.auto_start_with_app',
            'hide_console': 'current.hide_console'})
        self.assertIn('self._commit_settings(replacement, render_properties(replacement))', ast.unparse(method))

    def test_properties_keep_field_names(self):
        for field in SPEEDS:
            prop = field.replace('_', '-')
            self.assertIn(f'"idle-mode.mouse.{prop}": str(settings.{field})', self.text)

    def test_ui_does_not_swap_speed_fields(self):
        text = (SRC / 'mouse_control_qt.py').read_text(encoding='utf-8')
        tree = ast.parse(text)
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'applySpeeds')
        kwargs = {k.arg: ast.unparse(k.value) for n in ast.walk(method) if isinstance(n, ast.Call) for k in n.keywords}
        self.assertEqual({k: kwargs[k] for k in SPEEDS}, {'initial_velocity': 'initial', 'max_velocity': 'maximum', 'acceleration': 'acceleration'})
        qml = (SRC / 'qml' / 'MouseControlPage.qml').read_text(encoding='utf-8')
        self.assertIn('initialField.text, maxField.text, accelerationField.text', qml)
        self.assertIn('\u50cf\u7d20/\u79d2\uff0c\u9ed8\u8ba4 3000\uff0c\u4e0d\u80fd\u4f4e\u4e8e\u521d\u901f\u5ea6', qml)
        self.assertIn('\u50cf\u7d20/\u79d2\u00b2\uff0c\u9ed8\u8ba4 1300', qml)
        for target, prop in [('initialField', 'initialVelocity'), ('maxField', 'maxVelocity'), ('accelerationField', 'acceleration')]:
            self.assertIn(f'target: {target}', qml)
            self.assertIn(f'value: MouseControlController.{prop}', qml)

if __name__ == '__main__':
    unittest.main()
