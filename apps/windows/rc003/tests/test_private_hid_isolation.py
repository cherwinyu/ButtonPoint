# Copyright (C) 2026 MoteDeck contributors
# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""Private HID install names stay off the official RemoteMic task and directories."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from motedeck import frida_hid_tap_runtime, hid_elevation_windows, private_profile


SID = "S-1-5-21-111-222-333-1001"
OFFICIAL_TASK_PREFIX = r"\RemoteMicRC003-HidTap-"
OFFICIAL_MUTEX = r"Global\RemoteMicRC003_HidHelperOperation"


class PrivateHidIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        private_profile.activate()

    def tearDown(self) -> None:
        private_profile.deactivate()

    def test_missing_gadget_fails_before_any_official_task_api(self) -> None:
        register = mock.Mock()
        delete = mock.Mock()
        read = mock.Mock()
        launch = mock.Mock()
        inspect = mock.Mock()
        with tempfile.TemporaryDirectory() as missing_dir, mock.patch.object(
            frida_hid_tap_runtime, "gadget_archive_path",
            return_value=Path(missing_dir) / "missing-gadget.xz",
        ), mock.patch.object(hid_elevation_windows, "_register_task", register), mock.patch.object(
            hid_elevation_windows, "_delete_task", delete
        ), mock.patch.object(
            hid_elevation_windows, "_read_registered_task", read
        ), mock.patch.object(
            hid_elevation_windows, "_restore_registered_task", mock.Mock()
        ):
            with self.assertRaises(hid_elevation_windows.HidElevationError) as caught:
                hid_elevation_windows.install_task(request_sid=SID)
            state = hid_elevation_windows.request_install_elevation(
                _launch=launch,
                _inspect=inspect,
            )
        self.assertEqual(str(caught.exception), "frida_gadget_archive_missing")
        self.assertEqual(state.available, False)
        self.assertEqual(state.detail, "frida_gadget_archive_missing")
        register.assert_not_called()
        delete.assert_not_called()
        read.assert_not_called()
        launch.assert_not_called()
        inspect.assert_not_called()

    def test_unverified_gadget_hash_also_refuses_before_tasks(self) -> None:
        register = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "frida-gadget-17.15.3-windows-x86_64.dll.xz"
            archive.write_bytes(b"not-the-pinned-gadget")
            with mock.patch.object(
                frida_hid_tap_runtime, "gadget_archive_path", return_value=archive
            ), mock.patch.object(hid_elevation_windows, "_register_task", register):
                with self.assertRaises(hid_elevation_windows.HidElevationError) as caught:
                    hid_elevation_windows.install_task(request_sid=SID)
                state = hid_elevation_windows.request_install_elevation(
                    _launch=mock.Mock(),
                    _inspect=mock.Mock(),
                )
        self.assertEqual(str(caught.exception), "frida_gadget_archive_hash_mismatch")
        self.assertEqual(state.detail, "frida_gadget_archive_hash_mismatch")
        register.assert_not_called()

    def test_verified_gadget_plan_uses_only_private_names(self) -> None:
        payload = b"private-gadget-fixture"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "frida-gadget-17.15.3-windows-x86_64.dll.xz"
            archive.write_bytes(payload)
            with mock.patch.object(
                frida_hid_tap_runtime, "gadget_archive_path", return_value=archive
            ), mock.patch.object(
                frida_hid_tap_runtime, "GADGET_ARCHIVE_SHA256", digest
            ):
                self.assertEqual(hid_elevation_windows.gadget_verification_detail(), "")
                plan = hid_elevation_windows.private_hid_install_plan(
                    SID,
                    program_files_root=Path(r"C:\Program Files"),
                )
        self.assertEqual(
            plan["task_prefix"], hid_elevation_windows.PRIVATE_TASK_NAME_PREFIX
        )
        self.assertTrue(plan["task_name"].startswith(plan["task_prefix"]))
        self.assertNotIn(OFFICIAL_TASK_PREFIX, plan["task_name"])
        self.assertEqual(
            plan["mutex"], hid_elevation_windows.PRIVATE_HELPER_OPERATION_MUTEX_NAME
        )
        self.assertNotEqual(plan["mutex"], OFFICIAL_MUTEX)
        for key in ("owner_root", "runtime_root", "helper_path"):
            folded = plan[key].casefold().replace("/", "\\")
            self.assertNotIn("remotemic", folded)
            self.assertNotIn("\\motedeck\\", folded)
            self.assertIn("motedeckmousecontrolprivate", folded)
        self.assertIn(
            hid_elevation_windows.PRIVATE_HELPER_EXE_NAME.casefold(),
            plan["helper_path"].casefold(),
        )

    def test_private_mode_rejects_official_task_names_without_calling_scheduler(self) -> None:
        root = mock.Mock()
        with self.assertRaises(hid_elevation_windows.HidElevationError) as caught:
            hid_elevation_windows._register_task(
                OFFICIAL_TASK_PREFIX + "abc",
                "<Task/>",
                "D:",
                _root=root,
            )
        self.assertEqual(str(caught.exception), "official_hid_task_forbidden")
        root.RegisterTask.assert_not_called()
        with self.assertRaises(hid_elevation_windows.HidElevationError) as deleted:
            hid_elevation_windows._delete_task(
                r"\RemoteMic\RC003\HidTapInjector",
                missing_ok=True,
                _root=root,
            )
        self.assertEqual(str(deleted.exception), "official_hid_task_forbidden")
        root.GetFolder.assert_not_called()

    def test_private_cleanup_does_not_read_the_official_legacy_task(self) -> None:
        read = mock.Mock()
        with mock.patch.object(hid_elevation_windows, "_read_registered_task", read):
            removed = hid_elevation_windows._cleanup_legacy_contract_for_user(
                SID,
                trusted_root=Path(r"C:\Program Files"),
            )
        self.assertFalse(removed)
        read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
