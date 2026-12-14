"""Windows config-reader sharing races; no native input or audio access."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from motedeck import atomic_files


def windows_error(code):
    error = PermissionError("fake Windows sharing/access failure")
    error.winerror = code
    return error


class WindowsReplaceRetryTests(unittest.TestCase):
    def test_transient_sharing_errors_retry_rename_without_inplace_fallback(self):
        for code in (5, 32, 33):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp) / "config.json"
                source = Path(tmp) / ".pending.tmp"
                target.write_bytes(b"old"); source.write_bytes(b"new")
                original = atomic_files.os.replace
                attempts = []
                def replace(src, dst):
                    attempts.append((src, dst))
                    if len(attempts) == 1: raise windows_error(code)
                    return original(src, dst)
                with mock.patch.object(atomic_files.os, "replace", side_effect=replace), \
                     mock.patch.object(atomic_files.time, "sleep") as sleep, \
                     mock.patch.object(atomic_files, "_overwrite_in_place") as fallback:
                    atomic_files.replace_existing(source, target)
                self.assertEqual(target.read_bytes(), b"new")
                self.assertFalse(source.exists())
                self.assertEqual(len(attempts), 2)
                sleep.assert_called_once_with(atomic_files._WINDOWS_REPLACE_RETRY_DELAYS[0])
                fallback.assert_not_called()

    def test_persistent_busy_failure_is_bounded_and_keeps_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"; target.write_bytes(b"old")
            with mock.patch.object(atomic_files.os, "replace", side_effect=windows_error(5)) as replace, \
                 mock.patch.object(atomic_files.time, "sleep") as sleep, \
                 mock.patch.object(atomic_files, "_overwrite_in_place") as fallback:
                with self.assertRaises(PermissionError):
                    atomic_files.write_bytes_atomic(target, b"new")
            self.assertEqual(replace.call_count, len(atomic_files._WINDOWS_REPLACE_RETRY_DELAYS) + 1)
            self.assertEqual(sleep.call_count, len(atomic_files._WINDOWS_REPLACE_RETRY_DELAYS))
            self.assertLessEqual(sum(atomic_files._WINDOWS_REPLACE_RETRY_DELAYS), 0.2)
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual(list(Path(tmp).iterdir()), [target])
            fallback.assert_not_called()

    def test_unrelated_permissions_do_not_retry(self):
        with mock.patch.object(atomic_files.os, "replace", side_effect=PermissionError("denied")) as replace, \
             mock.patch.object(atomic_files.time, "sleep") as sleep:
            with self.assertRaises(PermissionError):
                atomic_files.replace_existing(Path("missing-source"), Path("target"))
        self.assertEqual(replace.call_count, 1)
        sleep.assert_not_called()

    def test_prepare_runs_once_even_when_replacement_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"; target.write_bytes(b"old")
            original = atomic_files.os.replace; calls = []
            def replace(src, dst):
                calls.append(1)
                if len(calls) == 1: raise windows_error(32)
                return original(src, dst)
            with mock.patch.object(atomic_files.os, "replace", side_effect=replace), \
                 mock.patch.object(atomic_files.time, "sleep"):
                prepare = mock.Mock()
                atomic_files.write_bytes_atomic(target, b"new", prepare=prepare)
            prepare.assert_called_once()
            self.assertEqual(target.read_bytes(), b"new")


class WindowsReadRetryTests(unittest.TestCase):
    def test_transient_open_sharing_error_is_retried_without_defaulting(self):
        for code in (5, 32, 33):
            with self.subTest(code=code), \
                 mock.patch.object(Path, "read_text", side_effect=[windows_error(code), '{"enabled":false}']) as read, \
                 mock.patch.object(atomic_files.time, "sleep") as sleep:
                self.assertEqual(atomic_files.read_text_with_retry("config.json"), '{"enabled":false}')
                self.assertEqual(read.call_count, 2)
                sleep.assert_called_once()

    def test_persistent_open_failure_is_bounded_and_propagated(self):
        with mock.patch.object(Path, "read_text", side_effect=windows_error(32)) as read, \
             mock.patch.object(atomic_files.time, "sleep") as sleep:
            with self.assertRaises(PermissionError):
                atomic_files.read_text_with_retry("config.json")
        self.assertEqual(read.call_count, len(atomic_files._WINDOWS_REPLACE_RETRY_DELAYS) + 1)
        self.assertEqual(sleep.call_count, len(atomic_files._WINDOWS_REPLACE_RETRY_DELAYS))

    def test_invalid_json_is_not_masked_as_an_empty_config(self):
        import json
        from motedeck import config
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"; path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError): config.load_config(path)

    def test_crt_access_denied_is_retried_on_windows(self):
        import errno, os
        if os.name != "nt": self.skipTest("Windows CRT EACCES translation")
        with mock.patch.object(Path, "read_text", side_effect=[PermissionError(errno.EACCES,"busy"),"ok"]), \
             mock.patch.object(atomic_files.time,"sleep") as sleep:
            self.assertEqual(atomic_files.read_text_with_retry("config.json"), "ok")
        sleep.assert_called_once()
