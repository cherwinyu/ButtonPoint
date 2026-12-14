import ctypes
import queue
import unittest
from unittest.mock import Mock, patch

from motedeck.wetype_continuation import cycle_windows as bridge


class GuardTests(unittest.TestCase):
    @unittest.skipUnless(bridge.os.name == "nt", "Windows probe transport")
    def test_probe_timing_separates_lock_setup_and_reply_including_timeout(self):
        for error, expected in ((None, "idle"), (queue.Empty, "unknown")):
            with self.subTest(error=error):
                child = Mock()
                child.poll.return_value = None
                lines = Mock()
                lines.get.return_value = "idle"
                lines.get.side_effect = error
                timings = {}
                with patch.object(bridge, "_process", child), patch.object(bridge, "_lines", lines), \
                        patch.object(bridge, "_quarantined", False), \
                        patch.object(bridge.time, "monotonic", side_effect=(1, 1.25, 1.375, 4.375)):
                    self.assertEqual(bridge.read_mic(timings=timings), expected)
                self.assertEqual(timings, {
                    "probe_lock_ms": 250.0, "probe_setup_ms": 125.0, "probe_reply_ms": 3000.0,
                })
                lines.get.assert_called_once_with(timeout=3.0)
                if error:
                    child.stdin.close.assert_called_once()
                else:
                    child.stdin.close.assert_not_called()

    @unittest.skipUnless(bridge.os.name == "nt", "Win32 GUI thread flags")
    def test_target_allows_both_caret_phases_only_with_keyboard_focus(self):
        user = Mock()
        user.GetForegroundWindow.return_value = 10
        user.GetWindowThreadProcessId.return_value = 42

        def fill_thread_info(thread, address):
            self.assertEqual(thread, 42)
            info = ctypes.cast(address, ctypes.POINTER(bridge._Gui)).contents
            self.assertEqual(info.size, ctypes.sizeof(bridge._Gui))
            info.flags = flags
            info.focus = focus
            return True

        user.GetGUIThreadInfo.side_effect = fill_thread_info
        with patch.object(bridge.ctypes, "WinDLL", return_value=user):
            for flags, focus, allowed in (
                (0, 11, True), (1, 11, True), (1, 0, False), (2, 11, False),
                (4, 11, False), (5, 11, False), (8, 11, False), (16, 11, False),
                (0x80000000, 11, False),
            ):
                with self.subTest(flags=flags, focus=focus):
                    self.assertEqual(bridge._target(), (10, 11) if allowed else None)

    def test_timed_out_child_keeps_ownership_until_exit(self):
        child = Mock()
        child.poll.return_value = None
        with patch.object(bridge, "_process", child), patch.object(bridge, "_lines", object()), \
                patch.object(bridge, "_quarantined", True), patch.object(bridge.subprocess, "Popen") as spawn:
            bridge.close_probe()
            self.assertIs(bridge._process, child)
            self.assertEqual(bridge._request("mic"), "unknown")
            spawn.assert_not_called()
            child.poll.return_value = 0
            bridge.close_probe()
            self.assertIsNone(bridge._process)

    def test_does_not_switch_after_focus_changed(self):
        with patch.object(bridge, "_target", side_effect=[(10, 11), (10, 12)]), \
                patch.object(bridge, "_request") as request:
            self.assertFalse(bridge.cycle_if_safe(lambda: True))
            request.assert_not_called()

    def test_requires_native_and_editor_readbacks(self):
        for reply, valid_after, expected in (
            ("ready", True, True), ("ready_conversion_changed", True, True),
            ("ready_english_reopened", True, True), ("ready_english_reopened", False, False),
            ("english_reopen_unconfirmed", True, False),
            ("ready", False, False), ("language_unconfirmed", True, False),
            ("target_changed", True, False), ("pinyin_unavailable", True, False)
        ):
            with self.subTest(reply=reply, valid_after=valid_after), \
                    patch.object(bridge, "_target", return_value=(10, 11)), \
                    patch.object(bridge, "_request", return_value=reply) as request:
                permission = iter((True, valid_after))
                self.assertEqual(bridge.cycle_if_safe(lambda: next(permission)), expected)
                request.assert_called_once_with("cycle 10 11")

    def test_only_known_capture_states_pass(self):
        for reply in ("idle", "cable", "other", "eof", "ready", "unknown"):
            with self.subTest(reply=reply), patch.object(bridge, "_request", return_value=reply):
                self.assertEqual(bridge.read_mic(), reply if reply in ("idle", "cable", "other") else "unknown")

    def test_diagnostic_preserves_native_result_and_post_restore_target_loss(self):
        for native in ("per_app", "english_mode_preserved", "restore_unconfirmed", "pinyin_unavailable",
                       "ready", "ready_conversion_changed"):
            with self.subTest(native=native), patch.object(bridge, "_target", return_value=(10, 11)), \
                    patch.object(bridge, "_request", return_value=native):
                self.assertEqual(bridge.cycle_status_if_safe(lambda: True), native)
        with patch.object(bridge, "_target", side_effect=[(10, 11), (10, 11), (20, 21)]), \
                patch.object(bridge, "_request", return_value="ready"):
            self.assertEqual(bridge.cycle_status_if_safe(lambda: True), "target_or_permission_changed_after_restore")

    def test_native_cycle_records_modes_without_changing_the_scheduler_result(self):
        with patch.object(bridge, "_target", return_value=(10, 11)), \
                patch.object(bridge, "_request", return_value=(
                    "ready_english_reopened before_open=0 before_conversion=0 after_open=1 after_conversion=1"
                )), self.assertLogs(bridge._log, level="INFO") as logs:
            self.assertEqual(bridge.cycle_status_if_safe(lambda: True), "ready_english_reopened")
        self.assertIn("before_open=0 before_conversion=0 after_open=1 after_conversion=1", logs.output[0])


class ProbeAutoBuildTests(unittest.TestCase):
    def test_frozen_uses_bundled_probe_and_never_compiles(self):
        import sys
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            bundled = Path(tmp) / "WeTypeMicProbe.exe"
            bundled.write_bytes(b"stub")
            with patch.object(sys, "frozen", True, create=True), \
                    patch.object(bridge, "PROBE_EXECUTABLE", bundled), \
                    patch.object(bridge, "_DEFAULT_PROBE_EXECUTABLE", bundled), \
                    patch.object(bridge, "_compile_probe") as compile_probe:
                self.assertEqual(bridge.ensure_probe_executable(), bundled)
                compile_probe.assert_not_called()

    def test_source_checkout_builds_on_missing_reuses_fresh_and_rebuilds_on_source_change(self):
        import tempfile
        from pathlib import Path

        if bridge.os.name != "nt":
            self.skipTest("Windows source auto-build")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "build" / "wetype_probe"
            src_dir.mkdir(parents=True)
            for name in bridge._PROBE_SOURCE_NAMES:
                (src_dir / name).write_text(f"// {name} v1\n", encoding="utf-8")

            compile_calls = []

            def fake_compile(sources, target, digest):
                compile_calls.append(digest)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"MZ-stub")
                target.with_name(bridge._PROBE_STAMP_NAME).write_text(digest + "\n", encoding="ascii")
                return target

            with patch.object(bridge, "_compile_probe", side_effect=fake_compile):
                first = bridge.ensure_probe_executable(rc003_root=root)
                self.assertEqual(first, root / ".build" / "wetype_probe" / "WeTypeMicProbe.exe")
                self.assertEqual(len(compile_calls), 1)

                # Unchanged sources reuse the cached executable without recompiling.
                second = bridge.ensure_probe_executable(rc003_root=root)
                self.assertEqual(second, first)
                self.assertEqual(len(compile_calls), 1)

                # Updating a C# source file (as after git pull) triggers an automatic rebuild.
                (src_dir / "Profiles.cs").write_text("// Profiles.cs v2\n", encoding="utf-8")
                third = bridge.ensure_probe_executable(rc003_root=root)
                self.assertEqual(third, first)
                self.assertEqual(len(compile_calls), 2)
                self.assertNotEqual(compile_calls[0], compile_calls[1])
