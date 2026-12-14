"""Contracts for the private upstream-shaped Qt split and no-updater UI."""
import pathlib
import subprocess
import sys
import unittest
from unittest import mock
try:
    from . import test_qt_settings_app as qt_tests
except ImportError:
    import test_qt_settings_app as qt_tests
qt = qt_tests.qt_settings_app
SOURCE_PACKAGE = pathlib.Path(__file__).resolve().parents[1] / "src" / "motedeck"


class QtSplitSourceTests(unittest.TestCase):
    def test_entry_does_not_import_qt_modules_at_module_scope(self):
        import ast
        tree = ast.parse((SOURCE_PACKAGE / 'qt_settings_app.py').read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                self.assertFalse((node.module or '').startswith('PySide6'))
                self.assertNotIn(node.module, {'qt_settings_controller', 'qt_settings_mapping_model', 'qt_settings_diagnostics_panel', 'qt_settings_qml_tokens'})

    def test_update_entrypoints_and_dependency_are_absent(self):
        for relative in ['qt_settings_app.py', 'qt_settings_controller.py', 'qml/main.qml', 'qml/SettingsPage.qml']:
            text = (SOURCE_PACKAGE / relative).read_text(encoding='utf-8')
            for removed in ['application_update', 'ApplicationUpdate', 'applicationUpdate', 'startupUpdateTimer', 'updateSection']:
                self.assertNotIn(removed, text, relative)
        self.assertIn('firstFocusItem: deviceUsageLink', (SOURCE_PACKAGE / 'qml/SettingsPage.qml').read_text(encoding="utf-8"))


@unittest.skipUnless(qt_tests._HAS_PYSIDE6, 'PySide6 unavailable')
class QtSplitRuntimeTests(unittest.TestCase):
    setUp = qt_tests.SettingsControllerTests.setUp
    tearDown = qt_tests.SettingsControllerTests.tearDown
    _make_controller = qt_tests.SettingsControllerTests._make_controller

    def test_classes_own_upstream_shaped_modules_and_cache_is_stable(self):
        classes = qt._load_qt_classes()
        for key, module in [('SettingsController','qt_settings_controller'), ('ButtonMappingModel','qt_settings_mapping_model'), ('DiagnosticsController','qt_settings_diagnostics_panel')]:
            self.assertTrue(classes[key].__module__.endswith('.'+module))
        self.assertIs(classes, qt._load_qt_classes())

    def test_legacy_boundary_patch_is_observed_after_class_creation(self):
        controller, _ = self._make_controller()
        from types import SimpleNamespace
        with mock.patch.object(qt, 'WEBSITE_URL', 'https://example.test/help'), mock.patch.object(qt.shell_targets, 'open_external_target', return_value=SimpleNamespace(outcome=qt.shell_targets.ExternalTargetOutcome.OPENED, target='https://example.test/help')) as opener:
            self.assertTrue(controller.openWebsite())
            opener.assert_called_once_with('https://example.test/help')

    def test_removed_update_methods_not_exposed_to_qml(self):
        controller, _ = self._make_controller()
        self.assertFalse(hasattr(controller, 'checkForApplicationUpdate'))
        self.assertFalse(hasattr(controller, 'downloadApplicationUpdate'))
        self.assertFalse(hasattr(controller, 'applicationUpdateChanged'))
        self.assertFalse(hasattr(controller, '_application_update_state'))

    def test_log_export_exit_gate_is_still_fail_closed(self):
        controller, _ = self._make_controller()
        controller._application_exit_intent.set()
        with mock.patch.object(qt.logging_setup, 'open_log_location') as opener:
            self.assertFalse(controller.openLogLocation())
            self.assertFalse(controller.exportLogs('file:///tmp/never-created.zip'))
            opener.assert_not_called()

    def test_missing_audio_library_is_not_a_qml_property_exception(self):
        controller, _ = self._make_controller()
        with mock.patch.object(qt.audio_output, 'enumerate_output_endpoints', side_effect=OSError('PortAudio unavailable')):
            self.assertFalse(controller._detect_vb_cable_installed())

    def test_shutdown_detaches_global_event_filter_before_module_teardown(self):
        controller, _ = self._make_controller()
        from motedeck import qt_settings_controller as implementation
        fake_application = mock.Mock()
        with mock.patch.object(implementation, 'QApplication') as application_type:
            application_type.instance.return_value = fake_application
            controller.shutdownBackgroundTasks()
        fake_application.removeEventFilter.assert_called_once_with(controller)
