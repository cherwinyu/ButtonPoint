"""Check the optional Windows branding assets and per-skin title lifecycle."""
import ctypes
from ctypes import wintypes
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from motedeck.skin.contract import SkinError
from motedeck.skin.store import ASUKA_ID, ASUKA_NAME, BUILTIN_SKINS, EVA08_ID, SkinStore


class AppAppearanceStoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = SkinStore(self.root / "skin")

    def package(self, name, title=None, *, badge_size=(64, 64), include_art=True, editorial=False):
        file = self.root / (name + ".clickpilotskin")
        manifest = {"format": "clickpilot-skin", "formatVersion": 1,
                    "assetContract": {"windows": 1, "android": 1}, "templateRevision": 1}
        if title is not None or editorial:
            manifest["appearance"] = {"windows": {"windowTitle": title or "", "editorial": editorial}}
        with ZipFile(file, "w", ZIP_DEFLATED) as archive:
            archive.writestr("skin.json", json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
            if include_art:
                for slot, size, alpha in (
                    ("icon", (128, 128), 255), ("title", (512, 128), 0),
                    ("taskbar", (128, 128), 255), ("badge", badge_size, 255),
                ):
                    with io.BytesIO() as output:
                        Image.new("RGBA", size, (120, 23, 12, alpha)).save(output, "PNG")
                        for theme in ("light", "dark"):
                            archive.writestr(f"windows/{theme}/app/{slot}.png", output.getvalue())
        return file

    def test_whole_package_updates_and_rolls_back_title_with_artwork(self):
        identity, _ = self.store.install(self.store.prepare(self.package("First", "EVA Control")))
        first, _ = self.store.apply(identity)
        self.assertEqual(first.window_title, "EVA Control")
        self.assertEqual(len(first.hashes), 8)
        self.assertEqual(set(first.invisible), {"light/app/title.png", "dark/app/title.png"})
        self.store.install(self.store.prepare(self.package("Second", "EVA Control", editorial=True)), identity)
        second, _ = self.store.apply(identity)
        self.assertNotEqual(first.revision, second.revision)
        self.assertEqual(second.window_title, first.window_title)
        self.assertTrue(second.editorial)
        old, _ = self.store.apply(identity, rollback=True)
        self.assertEqual(old.revision, first.revision)
        active, _, failure = SkinStore(self.store.root).start()
        self.assertIsNone(failure)
        self.assertEqual(active.window_title, first.window_title)
        self.assertFalse(active.editorial)
        self.assertEqual(active.hashes, first.hashes)
        restored, _ = self.store.apply("")
        self.assertFalse(restored.window_title)
        self.assertIsNone(restored.hashes)

    def test_invalid_manifest_or_image_does_not_change_active_revision(self):
        path = self.package("Good", "EVA Operations")
        identity, _ = self.store.install(self.store.prepare(path))
        installed, _ = self.store.apply(identity)
        cases = (
            (self.package("Bidi", "EVA\u202e"), "manifest"),
            (self.package("Numeric", 123), "manifest"),
            (self.package("Long", "字" * 81), "manifest"),
            (self.package("Non-boolean style", "EVA", editorial=1), "manifest"),
            (self.package("Wrong dimensions", "EVA", badge_size=(63, 64)), "dimensions"),
        )
        for bad, code in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(SkinError) as error:
                    self.store.prepare(bad)
                self.assertEqual(error.exception.code, code)
        active, _, error = self.store.start()
        self.assertIsNone(error)
        self.assertEqual(active.revision, installed.revision)

    def test_legacy_and_title_only_packages(self):
        legacy = self.store.prepare(self.package("Legacy"))
        self.addCleanup(legacy.close)
        self.assertEqual(legacy.result.window_title, "")
        self.assertEqual(legacy.result.fingerprint, self.store.contract.fingerprint(legacy.result.original_hashes))
        title_only = self.store.prepare(self.package("Title only", "EVA Operations", include_art=False))
        identity, _ = self.store.install(title_only)
        active, _ = self.store.apply(identity)
        self.assertEqual(active.window_title, "EVA Operations")
        self.assertEqual(active.hashes, {})

    @unittest.skipIf(
        (Path(__file__).resolve().parents[4] / ".buttonpoint-public-source").is_file(), "private sample artwork",
    )
    def test_eva08_example_imports_and_restores_program_style(self):
        root = Path(__file__).resolve().parents[4]
        example = root / "skin-spec/examples/ButtonPoint-Skin-EVA-08.clickpilotskin"
        identity, _ = self.store.install(self.store.prepare(example))
        active, _ = self.store.apply(identity)
        self.assertTrue(active.editorial)
        self.assertEqual(active.window_title, "ButtonPoint · EVA 08")
        self.assertEqual(len(active.hashes), 10)
        self.assertEqual(set(active.palettes), {"light", "dark"})
        self.assertEqual(active.hashes["light/app/icon.png"], active.hashes["dark/app/taskbar.png"])
        restored, _ = self.store.apply("")
        self.assertFalse(restored.editorial)


    @unittest.skipIf(
        (Path(__file__).resolve().parents[4] / ".buttonpoint-public-source").is_file(), "private sample artwork",
    )
    def test_builtin_is_protected_persistent_and_separate_from_import_capacity(self):
        example = Path(__file__).resolve().parents[4] / "skin-spec/examples/ButtonPoint-Skin-EVA-08.clickpilotskin"
        self.store.contract.budget["installedSkins"] = 1
        custom = self.package("EVA 08", "My custom skin")
        custom_id, _ = self.store.install(self.store.prepare(custom))
        self.store.apply(custom_id)

        self.store.install_eva08(example)
        active, state, failure = self.store.start()
        self.assertIsNone(failure)
        self.assertEqual(active.skin_id, custom_id)
        self.assertEqual(set(state["skins"]), {custom_id, EVA08_ID})
        self.assertIsNone(state["skins"][EVA08_ID]["previous"])

        with self.assertRaises(SkinError):
            self.store.install(self.store.prepare(custom), EVA08_ID)
        with self.assertRaises(SkinError):
            self.store.rename(EVA08_ID, "Replacement")
        with self.assertRaises(SkinError):
            self.store.delete(EVA08_ID)
        prepared = self.store.prepare(example)
        self.addCleanup(prepared.close)
        self.assertEqual(self.store.choices(prepared), (EVA08_ID, None))
        prepared_custom = self.store.prepare(custom)
        self.addCleanup(prepared_custom.close)
        self.assertEqual(self.store.choices(prepared_custom), (custom_id, custom_id))

        chosen, _ = self.store.apply(EVA08_ID)
        self.assertTrue(chosen.editorial)
        reopened = SkinStore(self.store.root)
        active, _, error = reopened.start()
        self.assertIsNone(error)
        self.assertEqual((active.skin_id, active.window_title), (EVA08_ID, "ButtonPoint · EVA 08"))
        restored, state = reopened.apply("")
        self.assertFalse(restored.skin_id)
        self.assertIn(EVA08_ID, state["skins"])

    @unittest.skipIf(
        (Path(__file__).resolve().parents[4] / ".buttonpoint-public-source").is_file(), "private sample artwork",
    )
    def test_asuka_builtin_installs_applies_and_is_protected(self):
        example = Path(__file__).resolve().parents[4] / "skin-spec/examples/ButtonPoint-Skin-Asuka-EVA02.clickpilotskin"
        self.assertEqual(set(BUILTIN_SKINS), {EVA08_ID, ASUKA_ID})
        self.store.install_builtin(ASUKA_ID, example)
        state = self.store._read_state()
        self.assertEqual(state["skins"][ASUKA_ID]["name"], ASUKA_NAME)
        active, _ = self.store.apply(ASUKA_ID)
        self.assertEqual(active.window_title, "ButtonPoint · EVA-02 · 明日香")
        self.assertEqual(set(active.palettes), {"light", "dark"})
        # both themes carry a window background; the device photo keeps the stock geometry
        for theme in ("light", "dark"):
            self.assertIn(f"{theme}/surfaces/window-bg.png", active.hashes)
            self.assertIn(f"{theme}/device/rc003.png", active.hashes)
        with self.assertRaises(SkinError):
            self.store.rename(ASUKA_ID, "Replacement")
        with self.assertRaises(SkinError):
            self.store.delete(ASUKA_ID)
        with self.assertRaises(SkinError):
            self.store.install_builtin("0" * 32, example)
        prepared = self.store.prepare(example)
        self.addCleanup(prepared.close)
        self.assertEqual(self.store.choices(prepared), (ASUKA_ID, None))
        restored, state = self.store.apply("")
        self.assertFalse(restored.skin_id)
        self.assertIn(ASUKA_ID, state["skins"])


class AppAppearanceBadgeTests(unittest.TestCase):
    def test_badge_recovers_on_own_shell_message_and_clears_on_hide(self):
        from motedeck.skin.taskbar_art import TaskbarSkinBadge

        app = Mock()
        window = Mock()
        window.winId.return_value = 42
        window.isVisible.return_value = True
        user32 = Mock()
        user32.RegisterWindowMessageW.return_value = 0xD135
        with tempfile.TemporaryDirectory() as temporary:
            art = Path(temporary) / "badge.png"
            Image.new("RGBA", (64, 64), (220, 50, 50, 255)).save(art)
            with (
                patch("motedeck.skin.taskbar_art.ctypes.WinDLL", return_value=user32, create=True),
                patch("motedeck.skin.taskbar_art.set_skin_taskbar_badge", return_value=True) as write,
                patch("motedeck.skin.taskbar_art.QTimer.singleShot", side_effect=lambda _, callback: callback()),
            ):
                hidden = Mock(return_value=False)
                badge = TaskbarSkinBadge(app, window, hidden)
                self.addCleanup(badge.close)
                badge.set_artwork(art)
                active_icon = write.call_args.args[1]
                self.assertTrue(active_icon.is_file())
                badge.set_artwork(art)
                self.assertEqual(write.call_count, 1)
                message = wintypes.MSG()
                message.hWnd = 41
                message.message = 0xD135
                badge.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(message))
                self.assertEqual(write.call_count, 1)
                message.hWnd = 42
                badge.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(message))
                write.assert_called_with(42, active_icon)
                hidden.return_value = True
                badge.refresh()
                write.assert_called_with(42, None)
                badge.close()
                self.assertFalse(active_icon.exists())
