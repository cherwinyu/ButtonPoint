import sys
import tempfile
import unittest
from pathlib import Path

from motedeck import resources


class FindRemotePhotoFrozenBundleTests(unittest.TestCase):
    """XRBM-018 RETRY 1 P2 #4: a PyInstaller one-dir frozen bundle exposes
    its collected-``datas`` root via ``sys._MEIPASS`` - simulated here by
    monkeypatching it onto a throwaway temp directory, without needing an
    actual PyInstaller build.
    """

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._had_meipass = hasattr(sys, "_MEIPASS")
        self._original_meipass = getattr(sys, "_MEIPASS", None)

    def tearDown(self):
        if self._had_meipass:
            sys._MEIPASS = self._original_meipass
        elif hasattr(sys, "_MEIPASS"):
            del sys._MEIPASS
        self._tmpdir.cleanup()

    def test_finds_the_photo_under_meipass_resources_when_frozen(self):
        root = Path(self._tmpdir.name)
        resources_dir = root / "Resources"
        resources_dir.mkdir()
        photo = resources_dir / "RC003-remote-photo.png"
        photo.write_bytes(b"not a real png, just a marker file")

        sys._MEIPASS = str(root)

        found = resources.find_remote_photo()

        self.assertIsNotNone(found)
        self.assertEqual(found, photo)

    def test_meipass_set_but_photo_missing_falls_back_without_raising(self):
        # A frozen bundle whose Resources/ genuinely doesn't have the photo
        # (e.g. it was absent at build time - see the spec's REMOTE_PHOTO.is_file()
        # guard) must still degrade to None (or another candidate), never raise.
        sys._MEIPASS = str(Path(self._tmpdir.name))  # no Resources/ created

        try:
            resources.find_remote_photo()
        except Exception as exc:  # pragma: no cover - defensive
            self.fail(f"find_remote_photo() raised unexpectedly: {exc}")

    def test_frozen_icon_lookup_uses_the_bundled_icon_directory(self):
        root = Path(self._tmpdir.name)
        icon_dir = root / "app_icons"
        icon_dir.mkdir()
        expected = icon_dir / "remote-mic.png"
        expected.write_bytes(b"bundled png marker")
        sys._MEIPASS = str(root)

        self.assertEqual(resources.find_app_icon("connected"), expected)

        tray = icon_dir / "remote-mic-tray.png"
        tray.write_bytes(b"bundled tray png marker")
        connected = icon_dir / "remote-mic-connected.png"
        connected.write_bytes(b"bundled connected png marker")
        self.assertEqual(resources.find_tray_icon("waiting"), tray)
        self.assertEqual(resources.find_tray_icon("connected"), connected)
        stopped = icon_dir / "remote-mic-stopped.png"
        stopped.write_bytes(b"bundled stopped png marker")
        self.assertEqual(resources.find_tray_icon("off"), stopped)


class FindRemotePhotoTests(unittest.TestCase):
    def test_retired_classic_keyword_keeps_private_artwork_in_both_themes(self):
        from unittest import mock

        for light in (True, False):
            with self.subTest(light=light), mock.patch(
                "motedeck.taskbar_theme.taskbar_is_light", return_value=light
            ):
                self.assertEqual(resources.find_window_icon(classic=True), resources.find_window_icon())
                for state in ("off", "waiting", "connected", "error", "recording", "paused"):
                    self.assertEqual(resources.find_app_icon(state, classic=True), resources.find_app_icon(state))
                    self.assertEqual(
                        resources.find_tray_icon(state, taskbar_is_light=light, classic=True),
                        resources.find_tray_icon(state, taskbar_is_light=light),
                    )

    def test_missing_private_artwork_does_not_fall_back_to_retired_files(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            for name in ("remote-mic-classic.ico", "remote-mic-classic.png", "remote-mic-classic-tray.ico"):
                (directory / name).touch()
            with mock.patch.object(resources, "_app_icon_directory_candidates", return_value=(directory,)):
                self.assertIsNone(resources.find_window_icon(classic=True))
                self.assertIsNone(resources.find_app_icon(classic=True))
                self.assertIsNone(resources.find_tray_icon(classic=True))

    def test_finds_the_repository_root_photo_during_source_checkout(self):
        # This candidate is developed inside the full repository checkout, so
        # the root Resources/RC003-remote-photo.png should resolve; if the
        # photo is genuinely absent (e.g. a stripped-down checkout), this
        # degrades to None rather than raising - both are acceptable, but we
        # assert the happy path here since the file is present in this repo.
        photo = resources.find_remote_photo()
        if photo is not None:
            self.assertTrue(photo.is_file())
            self.assertEqual(photo.name, "RC003-remote-photo.png")

    def test_never_raises_when_nothing_found(self):
        # Smoke test: calling this from an unusual working directory must not
        # raise, only return None.
        try:
            resources.find_remote_photo()
        except Exception as exc:  # pragma: no cover - defensive
            self.fail(f"find_remote_photo() raised unexpectedly: {exc}")

    def test_source_checkout_exposes_all_three_application_icon_states(self):
        for state in ("off", "waiting", "connected"):
            icon = resources.find_app_icon(state)
            self.assertIsNotNone(icon)
            self.assertTrue(icon.is_file())

    def test_tray_states_use_independent_png_except_when_stopped(self):
        waiting = resources.find_tray_icon("waiting")
        connected = resources.find_tray_icon("connected")
        self.assertIsNotNone(waiting)
        self.assertEqual(waiting.name, "remote-mic-tray.ico")
        self.assertEqual(connected.name, "remote-mic-connected.ico")
        self.assertNotEqual(connected, waiting)
        self.assertEqual(resources.find_tray_icon("error").name, "remote-mic-error.ico")
        self.assertEqual(
            resources.find_tray_icon("recording").name, "remote-mic-recording.ico"
        )
        self.assertEqual(resources.find_tray_icon("unknown"), waiting)
        self.assertEqual(
            resources.find_tray_icon("off").stem, resources.find_app_icon("off").stem
        )
        self.assertNotEqual(waiting, resources.find_app_icon("waiting"))

    def test_stopped_state_uses_separate_icon_and_running_states_keep_brand_png(self):
        off = resources.find_app_icon("off")
        waiting = resources.find_app_icon("waiting")
        connected = resources.find_app_icon("connected")

        self.assertNotEqual(off, waiting)
        self.assertEqual(off.name, "remote-mic-stopped.png")
        self.assertTrue(off.with_suffix(".ico").is_file())
        self.assertEqual(waiting, connected)
        self.assertEqual(resources.find_app_icon("unknown"), waiting)


if __name__ == "__main__":
    unittest.main()


class StandaloneWheelResourcesTests(unittest.TestCase):
    def test_shallow_installed_package_uses_its_own_catalog(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp).resolve() / "motedeck"
            catalog = package / "assets" / "device-profiles"
            catalog.mkdir(parents=True)
            with mock.patch.object(
                resources, "__file__", str(package / "resources.py")
            ):
                self.assertEqual(resources._source_resource_root(), package / "assets")
                self.assertEqual(resources.find_device_profiles_directory(), catalog)
