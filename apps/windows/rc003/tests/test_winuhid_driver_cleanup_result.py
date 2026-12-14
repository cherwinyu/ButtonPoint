"""Exercise the real slot body without constructing Qt/Windows UI."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from motedeck import winuhid_driver_install as driver
from motedeck import winuhid_host_windows as host


def slot_body():
    path = Path(__file__).resolve().parents[1] / "src" / "motedeck" / "qt_settings_controller.py"
    tree = ast.parse(path.read_text(encoding='utf-8'))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_launch_winuhid_installer')
    fn.decorator_list = []
    module = ast.Module(body=[fn], type_ignores=[])
    namespace = {'__package__': 'motedeck'}
    exec(compile(module, str(path), 'exec'), namespace)
    return namespace[fn.name]


class DriverCleanupResultTests(unittest.TestCase):
    def test_successful_driver_transaction_reports_pending_host_separately(self):
        fn = slot_body()
        for uninstall in (False, True):
            for error in (host.winuhid_windows.WinUHidUnavailableError('pending'), OSError('handle')):
                with self.subTest(uninstall=uninstall,error=error):
                    ui = SimpleNamespace(injectModesChanged=Mock())
                    with patch.object(driver, 'install_driver', return_value=0), patch.object(driver, 'uninstall_driver', return_value=0), patch.object(host, 'reset_host', side_effect=error):
                        result = fn(ui, uninstall)
                    self.assertTrue(result['ok']); self.assertTrue(result['driver_completed'])
                    self.assertTrue(result['cleanup_pending']); self.assertIn('退出尚未确认',result['message'])
                    ui.injectModesChanged.emit.assert_called_once()

    def test_reboot_required_is_preserved_with_pending_cleanup(self):
        with patch.object(driver,'install_driver',return_value=3010), patch.object(host,'reset_host',side_effect=OSError('pending')):
            result=slot_body()(SimpleNamespace(injectModesChanged=Mock()),False)
        self.assertIn('重启电脑',result['message'])

    def test_driver_cancel_does_not_attempt_cleanup(self):
        with patch.object(driver,'install_driver',side_effect=driver.DriverInstallCancelledError('cancel')), patch.object(host,'reset_host') as cleanup:
            result=slot_body()(SimpleNamespace(injectModesChanged=Mock()),False)
        self.assertFalse(result['ok']); self.assertTrue(result['cancelled']); cleanup.assert_not_called()

    def test_success_has_no_pending_cleanup(self):
        with patch.object(driver,'install_driver',return_value=0),patch.object(host,'reset_host'):
            result=slot_body()(SimpleNamespace(injectModesChanged=Mock()),False)
        self.assertTrue(result['ok']);self.assertFalse(result['cleanup_pending'])
