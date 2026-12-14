from __future__ import annotations

import unittest

from motedeck import settings_ui


class DpadMappingDisplayTests(unittest.TestCase):
    def test_arrow_primary_shows_pointer_and_arrow_cells(self) -> None:
        view = settings_ui.dpad_mapping_view("up", "方向上", "", "", mouse_sim_active=True)
        self.assertTrue(view["mouseSim"])
        self.assertEqual(view["singleText"], "移动指针")
        self.assertEqual(view["doubleText"], "键盘 ↑")
        self.assertEqual(view["longText"], "连续移动")

    def test_stopped_engine_displays_saved_mapping_and_notes(self) -> None:
        view = settings_ui.dpad_mapping_view("up", "鼠标模拟方向", "", "", "我的按键")
        self.assertFalse(view["mouseSim"])
        self.assertEqual(view["singleText"], "方向上")
        self.assertEqual(view["singleNote"], "我的按键")
        self.assertEqual(view["doubleText"], "")

    def test_active_engine_displays_both_pointer_and_custom_secondary(self) -> None:
        view = settings_ui.dpad_mapping_view(
            "down", "方向下", "回车", "", mouse_sim_active=True
        )
        self.assertTrue(view["mouseSim"])
        self.assertEqual(view["doubleText"], "键盘 ↓ + 回车")
        self.assertEqual(view["longText"], "连续移动")

    def test_canonical_mouse_sim_label_stores_matching_arrow(self) -> None:
        self.assertEqual(
            settings_ui.canonical_mapping_text("left", "single_click", "鼠标模拟方向"),
            "方向左",
        )
        self.assertEqual(
            settings_ui.canonical_mapping_text("left", "double_click", "鼠标模拟方向"),
            "",
        )

    def test_unrelated_action_is_not_mouse_sim(self) -> None:
        self.assertFalse(settings_ui.is_dpad_mouse_sim_mapping("up", "回车", "", ""))
        view = settings_ui.dpad_mapping_view("up", "回车", "", "", mouse_sim_active=True)
        self.assertFalse(view["mouseSim"])
        self.assertEqual(view["singleText"], "回车")

    def test_mic_disabled_primary_reads_as_unbound(self) -> None:
        view = settings_ui.dpad_mapping_view("mic", "禁用", "未设置", "微信输入法语音")
        self.assertFalse(view["mouseSim"])
        self.assertEqual(view["singleText"], "未设置")
        self.assertEqual(view["doubleText"], "未设置")
        self.assertEqual(view["longText"], "微信输入法语音")

    def test_other_keys_keep_disabled_label(self) -> None:
        view = settings_ui.dpad_mapping_view("power", "禁用", "未设置", "未设置")
        self.assertEqual(view["singleText"], "禁用")
        self.assertEqual(view["doubleText"], "未设置")

    def test_disabled_secondaries_still_count_as_mouse_sim(self) -> None:
        self.assertTrue(
            settings_ui.is_dpad_mouse_sim_mapping("up", "方向上", "禁用", "禁用")
        )
        view = settings_ui.dpad_mapping_view(
            "up", "方向上", "禁用", "禁用", mouse_sim_active=True
        )
        self.assertTrue(view["mouseSim"])
        self.assertEqual(view["singleText"], "移动指针")
        self.assertEqual(view["doubleText"], "键盘 ↑")
        self.assertEqual(view["longText"], "连续移动")



if __name__ == "__main__":
    unittest.main()
