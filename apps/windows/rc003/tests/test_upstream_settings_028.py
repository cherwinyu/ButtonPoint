"""ButtonPoint regressions for the selectively integrated MoteDeck 0.2.8 UI fixes."""
import unittest
from types import SimpleNamespace
from unittest import mock

try:
    from . import test_qt_settings_app as qt_tests
except ImportError:
    import test_qt_settings_app as qt_tests

qt = qt_tests.qt_settings_app


def setUpModule():
    qt_tests.setUpModule()


@unittest.skipUnless(qt_tests._HAS_PYSIDE6, "PySide6 unavailable")
class UpstreamSettings028Tests(unittest.TestCase):
    setUp = qt_tests.SettingsControllerTests.setUp
    tearDown = qt_tests.SettingsControllerTests.tearDown
    _make_controller = qt_tests.SettingsControllerTests._make_controller

    def test_warning_updates_and_clears_without_changing_voice_state(self):
        controller, _ = self._make_controller()
        emitted = []
        controller.voiceMicBlockedChanged.connect(lambda: emitted.append(True))
        status = SimpleNamespace(raw_input_state="unknown", hid_tap_state="unknown",
                                 voice_mic_blocked_reason="mic_bound_to_non_voice_action")
        controller._set_bridge_input_states(status)
        self.assertEqual(controller.voiceMicBlockedReason, "mic_bound_to_non_voice_action")
        controller._set_bridge_input_states(status)
        self.assertEqual(len(emitted), 1)
        controller._set_bridge_input_states(None)
        self.assertEqual(controller.voiceMicBlockedReason, "")
        self.assertEqual(len(emitted), 2)

    def test_dirty_application_mapping_failure_stops_settings_save(self):
        controller, _ = self._make_controller()
        controller._mapping_edit_target = "app-profile"
        controller._mapping_dirty = True
        completed = []
        with mock.patch.object(controller, "_save_mapping", return_value=False) as save_mapping, \
             mock.patch.object(qt.settings_ui, "build_save_model", return_value=({}, {})), \
             mock.patch.object(qt.config, "load_key_bindings") as load_global:
            self.assertFalse(controller._save(completion=completed.append))
        save_mapping.assert_called_once_with()
        load_global.assert_not_called()
        self.assertEqual(completed, [False])
        self.assertTrue(controller._mapping_dirty)

    def test_pending_application_mapping_saved_before_global_reload(self):
        controller, _ = self._make_controller()
        controller._mapping_edit_target = "app-profile"
        controller._mapping_dirty = True
        events = []
        def save_mapping():
            events.append("save-app")
            controller._mapping_dirty = False
            return True
        def load_global(*args):
            events.append("load-global")
            raise KeyboardInterrupt("stop test before unrelated endpoint saving")
        with mock.patch.object(controller, "_save_mapping", side_effect=save_mapping), \
             mock.patch.object(qt.settings_ui, "build_save_model", return_value=({}, {})), \
             mock.patch.object(qt.config, "load_key_bindings", side_effect=load_global):
            with self.assertRaises(KeyboardInterrupt):
                controller._save()
        self.assertEqual(events, ["save-app", "load-global"])

    def test_private_plugin_button_never_opens_official_download(self):
        controller, _ = self._make_controller()
        with mock.patch.object(qt.shell_targets, "open_external_target") as external, \
             mock.patch.object(controller, "_set_status_message") as status:
            self.assertFalse(controller.openVokiePluginDownload())
        external.assert_not_called()
        self.assertIn("私有插件", status.call_args.args[0])
