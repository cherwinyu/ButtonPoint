"""Hermetic gates for retiring official MoteDeck voice-slot tray badges.

These tests do not open a tray, toast, or any native UI on the interactive
desktop. They cover old-config migration, leftover PNG isolation, and
upgrade-exclusion source rules.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from motedeck import config, voice_tray_badge


def _write_settings(root: Path, payload: dict) -> Path:
    path = config.config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


class VoiceTrayBadgePolicyTests(unittest.TestCase):
    def test_activation_is_always_denied(self) -> None:
        self.assertFalse(voice_tray_badge.tray_badge_activation_allowed())
        self.assertFalse(
            voice_tray_badge.tray_badge_activation_allowed(
                {"voice_tray_badge_enabled": True, "voice_key_configs": [{"slot": 1}]}
            )
        )

    def test_select_tray_badge_png_ignores_leftovers_and_old_flag(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            leftover = root / "voice-tray-badge-3.png"
            leftover.write_bytes(b"not-used")
            self.assertIsNone(
                voice_tray_badge.select_tray_badge_png(
                    root,
                    config_data={"voice_tray_badge_enabled": True},
                    voice_active_slot=1,
                )
            )
            self.assertTrue(leftover.is_file())

    def test_clear_badge_pngs_deletes_leftovers_only(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            leftover = root / "voice-tray-badge-1.png"
            leftover.write_bytes(b"stale")
            keep = root / "settings.json"
            keep.write_text("{}", encoding="utf-8")
            self.assertEqual(voice_tray_badge.clear_badge_pngs(root), 1)
            self.assertFalse(leftover.exists())
            self.assertTrue(keep.is_file())
            self.assertEqual(voice_tray_badge.clear_badge_pngs(root), 0)


class VoiceTrayBadgeMigrationTests(unittest.TestCase):
    def test_old_enabled_config_is_retired_without_resetting_slots(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            stored = config.default_config()
            stored["voice_tray_badge_enabled"] = True
            stored["brand_icon_mode"] = 1
            stored = config.update_voice_key_config(stored, 1, name="工作", hotkey="ralt")
            settings_path = _write_settings(root, stored)

            loaded = config.load_config(settings_path)
            self.assertNotIn("voice_tray_badge_enabled", loaded)
            self.assertFalse(voice_tray_badge.tray_badge_activation_allowed(loaded))
            self.assertEqual(config.voice_key_name(loaded, 1), "工作")
            self.assertEqual(config.voice_key_configs(loaded)[0]["hotkey"], "ralt")
            self.assertEqual(loaded["brand_icon_mode"], 1)
            backup = root / voice_tray_badge.BACKUP_FILENAME
            self.assertTrue(backup.is_file())
            payload = json.loads(backup.read_text(encoding="utf-8"))
            self.assertEqual(payload["retired_key"], "voice_tray_badge_enabled")
            self.assertTrue(payload["value"])

            again = config.load_config(settings_path)
            self.assertEqual(
                json.loads(backup.read_text(encoding="utf-8")),
                payload,
            )
            self.assertNotIn("voice_tray_badge_enabled", again)

            config.save_config(settings_path, loaded)
            on_disk = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertNotIn("voice_tray_badge_enabled", on_disk)
            reloaded = config.load_config(settings_path)
            self.assertEqual(config.voice_key_name(reloaded, 1), "工作")
            self.assertEqual(config.voice_key_configs(reloaded)[0]["hotkey"], "ralt")
            self.assertEqual(reloaded["brand_icon_mode"], 1)

    def test_new_default_and_save_omit_deprecated_key(self) -> None:
        defaults = config.default_config()
        self.assertNotIn("voice_tray_badge_enabled", defaults)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            path = _write_settings(root, defaults)
            loaded = config.load_config(path)
            self.assertNotIn("voice_tray_badge_enabled", loaded)
            self.assertFalse((root / voice_tray_badge.BACKUP_FILENAME).exists())
            config.save_config(path, loaded)
            on_disk = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("voice_tray_badge_enabled", on_disk)

    def test_voice_key_badge_fields_remain_readable_for_toasts(self) -> None:
        data = config.default_config()
        data = config.set_voice_key_config_badge(
            data, 1, text="工", glyph="", color="#FF8800", bg=""
        )
        badge = config.voice_key_badge(data, 1)
        self.assertEqual(badge["color"], "#FF8800")
        self.assertEqual(badge["display"], "工")
        self.assertEqual(badge["text"], "工")


class VoiceTrayBadgeUpgradeExclusionTests(unittest.TestCase):
    _SRC = Path(__file__).resolve().parents[1] / "src" / "motedeck"
    _TESTS = Path(__file__).resolve().parent

    def test_exclusion_list_names_the_retired_surface(self) -> None:
        joined = " ".join(voice_tray_badge.EXCLUDED_UPSTREAM_FEATURES)
        self.assertIn("voice_tray_badge_enabled", joined)
        self.assertIn("voice-tray-badge", joined)
        self.assertIn("VoiceKeyBadgeDialog", joined)

    def test_decision_document_exists(self) -> None:
        path = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "decisions"
            / "no-upstream-voice-badges.md"
        )
        text = path.read_text(encoding="utf-8")
        self.assertIn("voice_tray_badge_enabled", text)
        self.assertIn("Upgrade exclusion", text)
        self.assertIn("Review checklist", text)
        self.assertIn("Voice-mode switch toasts", text)

    def test_source_no_longer_ships_badge_ui_or_default(self) -> None:
        voice_page = (self._SRC / "qml" / "VoicePage.qml").read_text(encoding="utf-8")
        for needle in (
            "VoiceKeyBadgeDialog",
            "voiceKeyBadgeDialog",
            "voiceKeyBadgeButton",
            "voiceTrayBadgeRow",
            "voiceTrayBadgeSwitch",
        ):
            self.assertNotIn(needle, voice_page)
        self.assertFalse((self._SRC / "qml" / "VoiceKeyBadgeDialog.qml").exists())

        defaults = config.default_config()
        self.assertNotIn("voice_tray_badge_enabled", defaults)
        config_src = (self._SRC / "config.py").read_text(encoding="utf-8")
        self.assertNotIn("voice_tray_badge_enabled", config_src)

        refresh = (self._SRC / "qt_settings_controller.py").read_text(encoding="utf-8")
        start = refresh.find("def _refresh_voice_tray_badge")
        end = refresh.find("\n    def ", start + 1)
        body = refresh[start:end]
        self.assertNotIn("_render_voice_badge_icon", body)
        self.assertIn("clear_badge_pngs", body)

        tray_src = (self._SRC / "bridge_tray_windows.py").read_text(encoding="utf-8")
        start = tray_src.find("def _voice_tray_badge_png")
        end = tray_src.find("\n    def ", start + 1)
        body = tray_src[start:end]
        self.assertIn("select_tray_badge_png", body)
        self.assertNotIn("VOICE_BADGE_PNG_GLOB", body)


class VoiceTrayBadgeRuntimeHookTests(unittest.TestCase):
    def test_slot_change_reconnect_and_startup_do_not_create_badges(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            leftover = root / "voice-tray-badge-startup.png"
            leftover.write_bytes(b"old")
            stored = config.default_config()
            stored["voice_tray_badge_enabled"] = True
            path = _write_settings(root, stored)
            loaded = config.load_config(path)
            self.assertNotIn("voice_tray_badge_enabled", loaded)
            self.assertIsNone(
                voice_tray_badge.select_tray_badge_png(
                    root, config_data=loaded, voice_active_slot=2
                )
            )
            # Reconnect / slot change hook equivalent: cleanup only.
            voice_tray_badge.clear_badge_pngs(root)
            self.assertFalse(leftover.exists())
            self.assertFalse(list(root.glob("voice-tray-badge-*.png")))
            config.save_config(path, loaded)
            # Saving after a slot-style refresh still must not write a PNG
            # or resurrect the deprecated key.
            self.assertFalse(list(root.glob("voice-tray-badge-*.png")))
            self.assertNotIn(
                "voice_tray_badge_enabled",
                json.loads(path.read_text(encoding="utf-8")),
            )


if __name__ == "__main__":
    unittest.main()
