"""Native filesystem + hermetic GATT/input/audio contracts. No real injection."""

import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from unittest.mock import AsyncMock, Mock, patch, ANY

try:
    import evdev  # noqa: F401
except ImportError:
    evdev = None

_EVDEV = unittest.skipUnless(evdev is not None, "evdev is not installed")


from motedeck import (
    app_settings_presets,
    atomic_files,
    ble_transport_bluez as ble,
    config,
    linux_audio,
    linux_input,
    linux_instance,
    linux_startup,
    private_profile,
    single_instance,
    taskbar_identity_windows,
    win32_input,
    win32_keys,
)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux contracts")
class FilesystemTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": str(self.root / "config"),
                "XDG_RUNTIME_DIR": str(self.root),
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def test_xdg_config(self):
        with (
            patch.dict(os.environ, {"LOCALAPPDATA": ""}),
            patch.object(private_profile, "is_active", return_value=False),
        ):
            self.assertTrue(config.config_root().is_relative_to(self.root / "config"))

    def test_private_xdg_contract(self):
        with (
            patch.dict(os.environ, {"LOCALAPPDATA": ""}),
            patch.object(private_profile, "is_active", return_value=True),
        ):
            self.assertEqual(
                config.config_root(),
                private_profile.config_root_for_base(str(self.root / "config")),
            )

    def test_atomic_equal_timestamp_seen(self):
        path = self.root / "config.json"
        path.write_text("aaaa")
        st = path.stat()
        old = app_settings_presets.SettingsPresetsMixin._settings_file_mtime_ns(path)
        atomic_files.write_text_atomic(
            path,
            "bbbb",
            prepare=lambda p: os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns)),
        )
        self.assertEqual(path.stat().st_mtime_ns, st.st_mtime_ns)
        self.assertNotEqual(
            app_settings_presets.SettingsPresetsMixin._settings_file_mtime_ns(path), old
        )

    def test_mutex_duplicate_release(self):
        with single_instance.ApplicationInstanceGuard():
            self.assertTrue(single_instance.application_instance_running())
            with self.assertRaises(single_instance.DuplicateInstanceError):
                with single_instance.ApplicationInstanceGuard():
                    pass
        self.assertFalse(single_instance.application_instance_running())

    def test_mutex_cross_process(self):
        with single_instance.ApplicationInstanceGuard():
            p = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from motedeck import single_instance as s; print(s.application_instance_running())",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.strip(), "True")

    def test_mutex_stale_file(self):
        first = linux_instance.create("test")
        linux_instance.close(first.handle)
        second = linux_instance.create("test")
        self.assertEqual(second.last_error, 0)
        linux_instance.close(second.handle)

    def test_public_runtime_denied(self):
        os.chmod(self.root, 0o755)
        with self.assertRaises(PermissionError):
            linux_instance.runtime_dir()

    def test_symlink_runtime_denied(self):
        (self.root / "clickpilot").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(PermissionError):
            linux_instance.runtime_dir()

    def test_autostart_roundtrip(self):
        self.assertFalse(linux_startup.read().enabled)
        self.assertTrue(linux_startup.set_enabled(True).enabled)
        self.assertFalse(linux_startup.set_enabled(False).enabled)
        self.assertFalse(linux_startup.path().exists())

    def test_unowned_autostart_not_modified(self):
        path = linux_startup.path()
        path.parent.mkdir(parents=True)
        path.write_text("[Desktop Entry]\nName=Other\n")
        for enabled in (True, False):
            self.assertTrue(linux_startup.set_enabled(enabled).error)
            self.assertIn("Name=Other", path.read_text())

    def test_autostart_exec_not_shell(self):
        with patch.object(sys, "executable", "/tmp/a b/$x;`%/python"):
            text = linux_startup.desktop_text()
        self.assertIn("%%", text)
        self.assertIn("\\$", text)
        self.assertNotIn("/bin/sh", text)

    def test_guid_abi(self):
        self.assertEqual(ctypes.sizeof(taskbar_identity_windows._GUID), 16)
        self.assertEqual(ctypes.sizeof(taskbar_identity_windows._PROPERTYKEY), 20)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux contracts")
class InputTests(unittest.TestCase):
    def setUp(self):
        self.owner = object()
        win32_input.select_linux_backend(self.owner)
        self.addCleanup(lambda: win32_input.release_linux_backend(self.owner))
        self.device = Mock()
        self.get = patch.object(linux_input, "_get_device", return_value=self.device)
        self.get.start()
        self.addCleanup(self.get.stop)
        env = patch.dict(os.environ, {"RC003_DISABLE_LIVE_INPUT": "0"})
        env.start()
        self.addCleanup(env.stop)
        linux_input._owned.clear()
        self.addCleanup(linux_input._owned.clear)

    @_EVDEV
    def test_keyboard_translation_release(self):
        from evdev import ecodes as e

        self.assertEqual(linux_input.send_keys([(65, False), (65, True)]), 2)
        self.assertEqual(
            [c.args for c in self.device.write.call_args_list],
            [(e.EV_KEY, e.KEY_A, 1), (e.EV_KEY, e.KEY_A, 0)],
        )
        self.assertFalse(linux_input._owned)

    @_EVDEV
    def test_validate_batch_before_injection(self):
        with self.assertRaises(ValueError):
            linux_input.send_keys([(65, False), (0xFFFF, False)])
        self.device.write.assert_not_called()

    @_EVDEV
    def test_modifier_sides(self):
        from evdev import ecodes as e

        self.assertEqual(
            linux_input.key_code(win32_keys.VK_CODES["ralt"]), e.KEY_RIGHTALT
        )
        self.assertNotEqual(
            linux_input.key_code(win32_keys.VK_CODES["lalt"]), e.KEY_RIGHTALT
        )

    @_EVDEV
    def test_mouse_and_scroll(self):
        from evdev import ecodes as e

        self.assertEqual(
            linux_input.send_mouse([(2, 0), (4, 0), (2048, 120), (2048, -120)]), 4
        )
        self.assertIn(
            (e.EV_REL, e.REL_WHEEL, -1),
            [c.args for c in self.device.write.call_args_list],
        )

    @_EVDEV
    def test_relative_pointer(self):
        from evdev import ecodes as e

        linux_input.move(-7, 9)
        self.assertEqual(
            [c.args for c in self.device.write.call_args_list],
            [(e.EV_REL, e.REL_X, -7), (e.EV_REL, e.REL_Y, 9)],
        )

    @_EVDEV
    def test_failed_injection_not_success(self):
        self.device.write.side_effect = PermissionError("denied")
        with self.assertRaises(PermissionError):
            linux_input.send_keys([(65, False)])

    @_EVDEV
    def test_release_failure_retains_owner(self):
        with patch.object(linux_input, "_device", self.device):
            linux_input.send_keys([(65, False)])
            self.device.write.side_effect = OSError("offline")
            with self.assertRaises(OSError):
                linux_input.close()
            self.assertTrue(linux_input._owned)
            self.assertIs(linux_input._device, self.device)

    def test_common_keyboard_dispatch(self):
        with patch.object(linux_input, "send_keys", return_value=2) as sender:
            self.assertEqual(
                win32_input._real_send_input_batch([(65, False), (65, True)]), 2
            )
            sender.assert_called_once()

    @_EVDEV
    def test_common_pointer_dispatch(self):
        win32_input.send_mouse_move_pixels(4, 5)
        self.assertEqual(self.device.write.call_count, 2)

    def test_live_input_gate(self):
        self.get.stop()
        with patch.dict(os.environ, {"RC003_DISABLE_LIVE_INPUT": "1"}):
            with self.assertRaises(PermissionError):
                linux_input._get_device()


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux contracts")
class GattTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = Mock(is_connected=True)
        for name in ("connect", "start_notify", "write_gatt_char", "disconnect"):
            setattr(self.client, name, AsyncMock())
        self.session = ble.RC003BleSession(lambda samples: None)
        self.candidate = Mock(handle=Mock())
        factory = patch("bleak.BleakClient", return_value=self.client)
        factory.start()
        self.addCleanup(factory.stop)
        self.addAsyncCleanup(self.session.close)

    async def test_connect_shared_worker(self):
        from motedeck import atvv_protocol as p

        await self.session.connect(self.candidate)
        self.client.start_notify.assert_any_await(p.VOICE_CONTROL_UUID, ANY)
        self.client.start_notify.assert_any_await(p.VOICE_AUDIO_UUID, ANY)
        self.client.write_gatt_char.assert_awaited_once_with(
            p.VOICE_TX_UUID, p.GET_CAPABILITIES_V10, response=True
        )
        self.assertTrue(self.session._worker_thread.is_alive())

    async def test_stale_notification_ignored(self):
        await self.session.connect(self.candidate)
        callback = self.client.start_notify.call_args_list[0].args[1]
        await self.session.close()
        with patch.object(self.session, "_enqueue") as enqueue:
            callback(None, b"\0")
            enqueue.assert_not_called()

    async def test_close_disconnects_stops_worker(self):
        await self.session.connect(self.candidate)
        thread = self.session._worker_thread
        await self.session.close()
        self.assertFalse(thread.is_alive())
        self.client.disconnect.assert_awaited_once()

    async def test_disconnect_failure_retains_owner(self):
        await self.session.connect(self.candidate)
        self.client.disconnect.side_effect = OSError("busy")
        with self.assertRaises(RuntimeError):
            await self.session.close()
        self.assertIs(self.session._client, self.client)
        self.client.disconnect.side_effect = None
        await self.session.close()
        self.assertIsNone(self.session._client)

    async def test_partial_connect_cleaned(self):
        self.client.start_notify.side_effect = OSError("failed")
        with self.assertRaises(OSError):
            await self.session.connect(self.candidate)
        await self.session.close()
        self.client.disconnect.assert_awaited_once()

    async def test_missing_service_fail_closed(self):
        self.client.services.get_service.return_value = None
        with self.assertRaises(Exception):
            await self.session.connect(self.candidate)
        self.client.start_notify.assert_not_called()

    async def test_exact_selection(self):
        one = Mock(device_key="one")
        two = Mock(device_key="two")
        self.assertIs(
            await ble.select_connectable_candidate([one, two], selected_key="two"), two
        )
        for candidates, key in (
            ([one, two], ""),
            ([one, one], "one"),
            ([one], "absent"),
        ):
            with self.assertRaises(Exception):
                await ble.select_connectable_candidate(candidates, selected_key=key)

    async def test_digest_identity(self):
        key = ble.device_key("aa:bb:cc:dd:ee:ff")
        self.assertEqual(key, ble.device_key("AA:BB:CC:DD:EE:FF"))
        self.assertEqual(len(key), 64)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux contracts")
class AudioTests(unittest.TestCase):
    def test_no_default_speaker(self):
        for name, host in (("", ""), ("Default", "ALSA"), ("speaker", "PulseAudio")):
            with self.assertRaises(linux_audio.AudioOutputUnavailableError):
                linux_audio.VirtualMicSink(name, host)

    def test_failed_open_cleanup_retains_owner(self):
        sink = linux_audio.VirtualMicSink()
        with patch.object(
            linux_audio,
            "_pactl",
            side_effect=["", "123", OSError("load"), OSError("unload")],
        ):
            with self.assertRaises(linux_audio.AudioOutputUnavailableError):
                sink.open()
        self.assertTrue(sink.owns_stream)
        self.assertFalse(sink.ready)
        with patch.object(linux_audio, "_pactl", return_value="") as pactl:
            sink.close()
        pactl.assert_called_once_with("unload-module", "123")
        self.assertFalse(sink.owns_stream)

    def test_unopened_audio_refused(self):
        with self.assertRaises(linux_audio.AudioOutputUnavailableError):
            linux_audio.VirtualMicSink().write([1, 2])

    def test_no_default_audio_mutation(self):
        import inspect

        source = inspect.getsource(linux_audio)
        self.assertNotIn("set-default-", source)
        self.assertNotIn("set-sink-volume", source)

    def test_virtual_endpoint_descriptions_match_documented_names(self):
        import inspect

        source = inspect.getsource(linux_audio.VirtualMicSink.open)
        self.assertIn('device.description=\\"{PRIVATE_SINK_DESCRIPTION}\\"', source)
        self.assertIn('device.description=\\"{ENDPOINT_NAME}\\"', source)
        self.assertNotIn("ButtonPoint_Virtual_Microphone", source)
        self.assertNotIn("ButtonPoint_Private_Audio", source)
        self.assertEqual(linux_audio.ENDPOINT_NAME, "ButtonPoint Virtual Microphone")
        self.assertEqual(linux_audio.PRIVATE_SINK_DESCRIPTION, "ButtonPoint Private Audio")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux input backend")
class NativeHoldSafetyTests(unittest.TestCase):
    def setUp(self):
        from motedeck import win32_input

        self.owner = object()
        win32_input.select_linux_backend(self.owner)
        self.addCleanup(win32_input.release_linux_backend, self.owner)

    @_EVDEV
    def test_entire_existing_shortcut_vocabulary_has_native_mapping(self):
        from motedeck import linux_input, win32_keys

        self.assertEqual(set(win32_keys.VK_CODES.values()), set(linux_input._codes()))

    def test_hold_readiness_requires_real_access_not_just_backend_selection(self):
        from motedeck import linux_input, win32_input

        with mock.patch.object(
            linux_input, "physical_key_is_down", side_effect=PermissionError
        ):
            self.assertFalse(win32_input.can_begin_tracked_hold(("ralt",)))
            with self.assertRaises(win32_input.Win32InputUnavailableError):
                win32_input._ensure_tracked_hold_available([0xA5])

    def test_voice_ralt_query_does_not_fall_back_to_windows_hook(self):
        from motedeck import linux_input, win32_input

        with (
            mock.patch.object(linux_input, "physical_key_is_down", return_value=True),
            mock.patch.object(
                win32_input.voice_key_physicalizer_windows,
                "physical_key_is_down",
                side_effect=AssertionError,
            ),
        ):
            query = win32_input._voice_physical_query_for_sender(False, None)
            self.assertTrue(query(0xA5))

    def test_mouse_query_uses_native_physical_state(self):
        from motedeck import linux_input, win32_input

        with mock.patch.object(
            linux_input, "physical_button_is_down", return_value=True
        ) as read:
            self.assertTrue(win32_input._real_mouse_button_is_down("left"))
        read.assert_called_once_with("left")

    def test_voice_down_is_rejected_when_physical_key_is_held(self):
        from motedeck import linux_input, win32_input

        with (
            mock.patch.object(linux_input, "physical_key_is_down", return_value=True),
            mock.patch.object(linux_input, "send_keys") as send,
        ):
            with self.assertRaises(win32_input.PhysicalKeyInUseError):
                win32_input.send_voice_key_combo_down(("ralt",))
        send.assert_not_called()


class NativeOutputEnumerationTests(unittest.TestCase):
    def test_linux_only_lists_private_virtual_endpoint(self):
        from motedeck import audio_output, linux_audio

        with (
            mock.patch("sys.platform", "linux"),
            mock.patch.object(linux_audio, "available", return_value=True),
        ):
            result = audio_output.enumerate_output_endpoints()
        self.assertEqual([e.name for e in result], [linux_audio.ENDPOINT_NAME])

    def test_missing_audio_server_is_not_a_speaker_fallback(self):
        from motedeck import audio_output, linux_audio

        with (
            mock.patch("sys.platform", "linux"),
            mock.patch.object(linux_audio, "available", return_value=False),
        ):
            self.assertEqual(audio_output.enumerate_output_endpoints(), [])


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux input backend")
class NativeAppAdapterTests(unittest.TestCase):
    def test_input_capture_feeds_common_engine_and_records_native_readiness(self):
        from motedeck import linux_app, linux_input, win32_input

        app = linux_app.LinuxRC003App.__new__(linux_app.LinuxRC003App)
        app._selected_remote_key = "selected-digest"
        app._on_button_event = mock.Mock()
        app._set_runtime_input_state = mock.Mock()
        with (
            mock.patch.object(linux_input, "_get_device"),
            mock.patch.object(linux_input, "tracking_available", return_value=True),
            mock.patch.object(linux_app, "RemoteInput") as remote,
        ):
            try:
                app._start_input_channels()
                remote.return_value.start.assert_called_once()
                remote.call_args.args[1]("mic", True)
                app._on_button_event.assert_called_once_with(
                    "mic", True, event_source="hid"
                )
                self.assertIs(win32_input._linux_native_owner, app)
                self.assertEqual(
                    app._set_runtime_input_state.call_args.kwargs[
                        "voice_key_physicalizer_state"
                    ],
                    "native_ready",
                )
            finally:
                win32_input.release_linux_backend(app)

    def test_capture_does_not_start_when_physical_ownership_is_unknown(self):
        from motedeck import linux_app, linux_input, win32_input

        app = linux_app.LinuxRC003App.__new__(linux_app.LinuxRC003App)
        with (
            mock.patch.object(linux_input, "_get_device"),
            mock.patch.object(linux_input, "tracking_available", return_value=False),
            mock.patch.object(linux_app, "RemoteInput") as remote,
        ):
            try:
                with self.assertRaises(PermissionError):
                    app._start_input_channels()
                remote.assert_not_called()
            finally:
                win32_input.release_linux_backend(app)


class NativeExitReceiptTests(unittest.TestCase):
    def test_socket_acceptance_does_not_count_as_completed_exit(self):
        from motedeck import linux_desktop, single_instance

        with (
            mock.patch.object(
                single_instance, "application_instance_running", return_value=True
            ),
            mock.patch.object(linux_desktop, "request", return_value=True),
        ):
            self.assertEqual(linux_desktop.request_exit(timeout=0), 1)

    def test_no_gui_but_live_bridge_is_not_a_successful_exit(self):
        from motedeck import linux_desktop, single_instance

        with (
            mock.patch.object(
                single_instance, "application_instance_running", return_value=False
            ),
            mock.patch.object(
                single_instance, "bridge_instance_running", return_value=True
            ),
        ):
            self.assertEqual(linux_desktop.request_exit(), 1)


class NativeStatusTests(unittest.TestCase):
    def test_native_receipt_requires_all_three_real_input_stages(self):
        from motedeck import bridge_runtime_status as status

        self.assertTrue(
            status.button_receiver_usable(
                "xiaomi-rc003",
                raw_input_state="native_ready",
                hid_tap_state="native_grabbed",
                voice_key_physicalizer_state="native_ready",
            )
        )
        self.assertFalse(
            status.button_receiver_usable(
                "xiaomi-rc003",
                raw_input_state="native_ready",
                hid_tap_state="failed",
                voice_key_physicalizer_state="native_ready",
            )
        )

    def test_native_process_does_not_invent_mousemaster_ownership(self):
        from motedeck import component_health as health

        report = health.evaluate(
            health.RuntimeHealthSnapshot(
                mouse_backend="uinput",
                mousemaster_expected=True,
                connection_state="connected",
                mouse_ticket_active=False,
            ),
            now=10.0,
        )
        findings = [item for item in report.findings if item.component == "mousemaster"]
        self.assertTrue(any(item.result == health.RESULT_FAILED for item in findings))
        self.assertFalse(
            any(item.reason == "mousemaster_job_owned" for item in findings)
        )


class NativeRemoteCaptureTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux evdev required")
    @_EVDEV
    def test_duplicate_interfaces_cannot_release_another_live_owner(self):
        from types import SimpleNamespace
        from evdev import ecodes as e
        from motedeck.linux_remote_input import RemoteInput

        edge = mock.Mock()
        failure = mock.Mock()
        listener = RemoteInput("digest", edge, failure)
        a = mock.Mock(fd=3)
        b = mock.Mock(fd=4)
        listener.devices = [a, b]
        listener._wake = (5, 6)
        down = SimpleNamespace(type=e.EV_KEY, code=e.KEY_F5, value=1)
        up = SimpleNamespace(type=e.EV_KEY, code=e.KEY_F5, value=0)
        a.read.side_effect = [[down], [up]]
        b.read.side_effect = [[down], [up]]
        with mock.patch(
            "motedeck.linux_remote_input.select.select",
            side_effect=[
                ([a], [], []),
                ([b], [], []),
                ([a], [], []),
                ([b], [], []),
                ([5], [], []),
            ],
        ):
            listener._run()
        failure.assert_not_called()
        self.assertEqual(
            edge.call_args_list, [mock.call("mic", True), mock.call("mic", False)]
        )
