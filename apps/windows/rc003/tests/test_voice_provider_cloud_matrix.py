"""Mocked OS services; real settings controller and configuration persistence."""
import copy
import unittest
from unittest import mock
from tests import test_qt_settings_app as qt_fixture
from motedeck import config, quick_setup_windows as setup, qt_settings_app

@unittest.skipUnless(qt_fixture._HAS_PYSIDE6, "Qt is unavailable")
class VoiceProviderMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_fixture.setUpModule()

    def setUp(self):
        self.fixture = qt_fixture.SettingsControllerTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.controller, self.model = self.fixture._make_controller(selected_remote=True)

    def test_install_discovery_separates_vendor_profiles(self):
        cases = (
            ("WeType", setup.wetype_installed, True),
            ("微信输入法", setup.wetype_installed, True),
            ("豆包输入法", setup.doubao_installed, True),
            ("Chatterfly", setup.chatterfly_installed, True),
            ("搜狗输入法", setup.wetype_installed, False),
            ("豆包", setup.doubao_installed, False),
        )
        with mock.patch.object(setup, "winreg", object()):
            for name, detect, expected in cases:
                with self.subTest(name=name), mock.patch.object(
                    setup.tsf_input_windows, "list_input_methods", return_value=[{"name": name}]
                ), mock.patch.object(setup, "_uninstall_display_names", return_value=iter(())):
                    self.assertEqual(detect(), expected)
            with mock.patch.object(setup.tsf_input_windows, "list_input_methods", return_value=[]):
                for name, detect in (("微信输入法", setup.wetype_installed),
                                     ("豆包输入法", setup.doubao_installed),
                                     ("Chatterfly", setup.chatterfly_installed),
                                     ("Vokie", setup.vokie_installed)):
                    with self.subTest(registry=name), mock.patch.object(
                        setup, "_uninstall_display_names", return_value=iter([name])
                    ):
                        self.assertTrue(detect())

    def test_wetype_binds_sendinput_and_edits_same_slot(self):
        c = self.controller
        self.assertTrue(c.createWetypeVoiceKey("rctrl"))
        self.assertTrue(c.createWetypeVoiceKey("alt+f8"))
        self.assertFalse(c.createWetypeVoiceKey("invalid hotkey"))
        slots = [x for x in config.voice_key_configs(c._config) if x["name"] == config.WETYPE_VOICE_KEY_NAME]
        self.assertEqual([(x["hotkey"], x["provider"]) for x in slots], [("alt+f8", config.VOICE_PROVIDER_WETYPE)])
        self.assertEqual(self.model.inject_mode_for("mic"), "sendinput")

    def test_doubao_and_chatterfly_bind_available_native_driver(self):
        c = self.controller
        with mock.patch.object(setup, "installed_driver_inject_mode", return_value="winuhid"):
            self.assertTrue(c.createDoubaoVoiceKey("alt+f9"))
            self.assertEqual(self.model.inject_mode_for("mic"), "winuhid")
        with mock.patch.object(setup, "installed_driver_inject_mode", return_value="interception"):
            for index, key in enumerate(("alt+f6", "alt+f7", "alt+f8")):
                self.assertTrue(c.createChatterflyVoiceKey(index, key))
                self.assertEqual(self.model.inject_mode_for("mic"), "interception")
            self.assertFalse(c.createChatterflyVoiceKey(-1, "f5"))
            self.assertFalse(c.createChatterflyVoiceKey(3, "f5"))
        slots = {x["name"]: x for x in config.voice_key_configs(c._config)}
        for name in qt_settings_app.CHATTERFLY_VOICE_KEY_NAMES:
            self.assertTrue(slots[name]["short_press_resend"])

    def test_no_driver_does_not_claim_or_persist_doubao_chatterfly_setup(self):
        c = self.controller
        before = copy.deepcopy(c._config)
        mic_before = self.model.inject_mode_for("mic")
        config_file = config.config_path(c._config_root)
        disk_before = config_file.read_bytes() if config_file.exists() else None
        with mock.patch.object(setup, "installed_driver_inject_mode", return_value=""):
            for setup_call in (lambda: c.createDoubaoVoiceKey("alt+f9"),
                               lambda: c.createChatterflyVoiceKey(0, "alt+f8")):
                with self.subTest(setup_call=setup_call):
                    self.assertFalse(setup_call())
                    self.assertEqual(c._config, before)
                    self.assertIn("没有可用的驱动级按键注入", c.errorMessage)
                    self.assertEqual(config_file.read_bytes() if config_file.exists() else None, disk_before)
                    self.assertEqual(self.model.inject_mode_for("mic"), mic_before)

if __name__ == "__main__":
    unittest.main(verbosity=2)
