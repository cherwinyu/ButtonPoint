"""Chromecast U05 report normalization, ownership, and late control regressions."""

import asyncio
from collections import deque
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

from motedeck import chromecast_device_windows as device_identity
from motedeck import chromecast_diagnostics_windows as diagnostics
from motedeck import chromecast_hid_gatt_windows as gatt, chromecast_hid_worker as worker
from motedeck import chromecast_hid_tap_windows as tap_driver, remote_selection
from motedeck.chromecast_buttons import ButtonReceiver
from motedeck.chromecast_channel import Channel, ChannelError, SessionIdentity
from motedeck.chromecast_client import Client
from motedeck.chromecast_pipe_windows import PipeError


class PnpCompatibilityTests(unittest.TestCase):
    _hid = "{00001812-0000-1000-8000-00805f9b34fb}_"
    _old = r"\\?\HID#VID_18D1&PID_9450&REV_0110#device"
    _new = r"\\?\BTHLEDEVICE#DEV_VID&0218D1_PID&9451_REV&011B#device"
    _samples = (
        (_old, True), (_new, True), (_new.lower(), True),
        (_hid.upper() + "DEV_VID&0118D1_PID&9451_REV&abcd_001122334455", True),
        ("vid_18d1&pid_9451&rev_1234&col01", True),
        ("vid_18d2&pid_9451&rev_011b", False),
        ("vid_18d1&pid_9452&rev_011b", False),
        ("vid_18d1&pid_9451", False),
        ("vid_18d1_pid&9451_rev&011b", False),
        ("dev_vid&0218d1&pid_9451&rev_011b", False),
        ("dev_vid&0218d1_pid&9451&rev_011b", False),
        ("xvid_18d1&pid_9451&rev_011b", False),
        ("vid_18d1&pid_9451&rev_011b0", False),
        ("vid_18d1&pid_9451&rev_011b:x", False),
        # The diagnostic only asks if the path contains a known family string.
        (_new + "_vid_1234&pid_abcd&rev_1122", True),
    )

    def test_python_diagnostic_lexical_samples(self):
        for sample, matches in self._samples:
            with self.subTest(sample=sample):
                self.assertEqual(bool(re.search(device_identity.GOOGLE_PNP_PATTERN, sample, re.I)), matches)

    if sys.platform == "win32":
        def test_windows_powershell_diagnostic_lexical_samples(self):
            assignment = next(line for line in diagnostics._QUERY.splitlines() if line.startswith("$googlePnp = "))
            paths = tuple(sample for sample, _ in self._samples)
            script = f"{assignment}\n$paths = ConvertFrom-Json '{json.dumps(paths)}'\n"
            script += "@($paths | ForEach-Object { $_ -match $googlePnp }) | ConvertTo-Json -Compress\n"
            powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                                    capture_output=True, text=True, encoding="utf-8", check=True, timeout=15)
            self.assertEqual(json.loads(result.stdout), [matches for _, matches in self._samples])

    def test_complete_identity_requires_exactly_one_tuple(self):
        self.assertEqual(device_identity.google_pnp_identity(self._old), (0x18D1, 0x9450, 0x0110))
        self.assertEqual(device_identity.google_pnp_identity(self._new), (0x18D1, 0x9451, 0x011B))
        for path in (self._new + "#" + self._new, self._new + "_vid_1234&pid_abcd&rev_1122"):
            with self.subTest(path=path):
                self.assertFalse(device_identity.supported_path(path))

        new_service = self._hid + "DEV_VID&0218D1_PID&9451_REV&011B_001122334455"
        self.assertTrue(device_identity.supported_hid_service(new_service))
        self.assertFalse(device_identity.supported_hid_service(new_service + "_vid_1234&pid_abcd&rev_1122"))
        self.assertFalse(device_identity.supported_hid_service(
            self._hid + "dev_vid&xyz_" + new_service[len(self._hid):]))

    def test_gatt_report_handle_is_specific_to_selected_container_and_verified_revision(self):
        selected = remote_selection.container_key("00000000-0000-4000-8000-000000000002")
        other = remote_selection.container_key("00000000-0000-4000-8000-000000000003")

        def lookup(containers):
            return device_identity.input_handle(
                selected, enumerate_paths=lambda *, matches: [path for path in containers if matches(path)],
                resolve=containers.__getitem__)

        self.assertEqual(lookup({self._old: selected, self._new: other}), 0x29)
        with self.assertRaisesRegex(PipeError, "^input_identity_unconfirmed$"):
            lookup({self._old: other})
        for paths in ({self._new: selected}, {self._new: selected, self._old: selected},
                      {self._old.replace("0110", "0111"): selected}):
            with self.subTest(paths=paths), self.assertRaisesRegex(PipeError, "^unsupported_layout$"):
                lookup(paths)

    def test_hid_source_requires_one_host_address_in_selected_container(self):
        selected_id = "00000000-0000-4000-8000-000000000002"
        selected = remote_selection.container_key(selected_id)
        other_id = "00000000-0000-4000-8000-000000000003"
        service = self._hid + "DEV_VID&0218D1_PID&9451_REV&011B_"
        first, second = service + "001122334455", service + "001122334466"
        broken = service + "not_an_address"
        hidden = service + "011b_vid_1234&pid_abcd&rev_1122_001122334477"
        containers = {first: selected_id, second: other_id, broken: selected_id, hidden: selected_id}
        info = r"Device Parameters\WUDFDiagnosticInfo"
        nodes = {(): tuple(containers)}
        for name in containers:
            nodes[(name,)] = ("instance",)

        def read_value(key, name):
            if name == "ContainerID" and key[1:] == ("instance",):
                return containers[key[0]], 1
            self.assertEqual(key[1:], ("instance", info))
            self.assertEqual(name, "HostPid")
            return 420, 4

        registry = SimpleNamespace(
            HKEY_LOCAL_MACHINE=None,
            OpenKey=lambda root, name: nullcontext((*root, name) if root is not None else ()),
            QueryInfoKey=lambda key: (len(nodes[key]),),
            EnumKey=lambda key, index: nodes[key][index],
            QueryValueEx=read_value,
        )
        with mock.patch.dict(sys.modules, {"winreg": registry}):
            self.assertEqual(tap_driver.selected_host_and_address(selected), (420, "001122334455"))
            self.assertEqual(tap_driver.selected_host_and_address(remote_selection.container_key(other_id)),
                             (420, "001122334466"))
            containers[second] = selected_id
            with self.assertRaisesRegex(tap_driver.TapError, "^hid_source_unconfirmed$"):
                tap_driver.selected_host_and_address(selected)

    def test_verified_layout_still_requires_live_selected_nonce_and_reply(self):
        selected, generation, radio = ("a" * 64, "b" * 64, "c" * 64)
        receiver = ButtonReceiver(selected, generation, radio, 1.0)
        receiver.api_result(selected, generation, success=True, services=0, input_attribute=0x29, now=1.1)

        def feed(direction, handle, att, now, *, run=generation):
            l2cap = struct.pack("<HH", len(att), 4) + att
            return receiver.feed(radio, run, direction, struct.pack("<HH", handle | 0x2000, len(l2cap)) + l2cap, now)

        prefix = b"\x06\x01\x00\xff\xff\x00\x28"
        nonce = receiver.marker.bytes[::-1]
        reply = b"\x01\x06\x01\x00\x0a"
        feed(4, 7, prefix + bytes([nonce[0] ^ 1]) + nonce[1:], 1.2)
        feed(3, 7, reply, 1.3)
        feed(4, 7, prefix + nonce, 1.4, run="d" * 64)
        self.assertFalse(receiver.ready)
        feed(4, 7, prefix + nonce, 1.5)
        feed(3, 8, reply, 1.6)
        self.assertFalse(receiver.ready)
        feed(3, 7, reply, 1.7)
        self.assertTrue(receiver.ready)
        self.assertEqual(receiver.attribute, 0x29)


class GattReportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        props = SimpleNamespace(NOTIFY=1, INDICATE=2)
        modules = mock.patch.dict(sys.modules, {
            "winrt.windows.devices.bluetooth": SimpleNamespace(
                BluetoothCacheMode=SimpleNamespace(UNCACHED=1), BluetoothConnectionStatus=SimpleNamespace(CONNECTED=1)),
            "winrt.windows.devices.bluetooth.genericattributeprofile": SimpleNamespace(
                GattCharacteristicProperties=props,
                GattClientCharacteristicConfigurationDescriptorValue=SimpleNamespace(NOTIFY=1, INDICATE=2)),
        })
        modules.start()
        self.addCleanup(modules.stop)
        self.report = mock.Mock(uuid=uuid.UUID("00002a4d-0000-1000-8000-00805f9b34fb"),
                                attribute_handle=0x29, characteristic_properties=1)
        self.report.write_client_characteristic_configuration_descriptor_async = mock.AsyncMock(return_value=0)
        self.service = mock.Mock()
        self.service.get_characteristics_with_cache_mode_async = mock.AsyncMock(
            return_value=SimpleNamespace(status=0, characteristics=[self.report]))
        self.device = mock.Mock(entity="selected", changed=threading.Event())
        self.device.device.connection_status = 1
        self.device.device.get_gatt_services_for_uuid_with_cache_mode_async = mock.AsyncMock(
            return_value=SimpleNamespace(status=0, services=[self.service]))
        checked_handle = mock.patch.object(gatt, "input_handle", return_value=0x29)
        self.checked_handle = checked_handle.start()
        self.addCleanup(checked_handle.stop)
        self.tap = gatt.GattHidTap(self.device)
        self.addCleanup(self.tap.close)

    async def test_exact_report_handle_normalizes_and_detaches_only_its_callback(self):
        await self.tap.start()
        receiver = self.report.add_value_changed.call_args.args[0]
        for report in (b"\x07\x00", b"\x02\xe9\x00", b"\x00\x00"):
            receiver(None, SimpleNamespace(characteristic_value=report))
        frames = self.tap.poll()
        self.assertEqual([kind for kind, _, _ in frames], ["hook_ready", "report", "report", "report"])
        self.assertEqual([bytes.fromhex(value)[0] for _, value, _ in frames[1:]], [7, 12, 0])
        self.tap.close()
        self.report.write_client_characteristic_configuration_descriptor_async.assert_awaited_once_with(1)
        self.report.remove_value_changed.assert_called_once_with(self.report.add_value_changed.return_value)
        receiver(None, SimpleNamespace(characteristic_value=b"\x07\x00"))
        self.assertEqual(self.tap.poll(), [])

    async def test_ambiguous_or_unverified_handles_never_subscribe(self):
        for selected in (0x28, 0x29):
            with self.subTest(selected=selected):
                self.checked_handle.return_value = selected
                second = mock.Mock(uuid=self.report.uuid, attribute_handle=0x29, characteristic_properties=1)
                self.service.get_characteristics_with_cache_mode_async.return_value = SimpleNamespace(
                    status=0, characteristics=[self.report, second])
                with self.assertRaises(PipeError):
                    await self.tap.start()
                self.report.add_value_changed.assert_not_called()
                second.add_value_changed.assert_not_called()
                self.tap.close()

    async def test_detected_9451_never_queries_for_assumed_gatt_report_handle(self):
        path = PnpCompatibilityTests._new
        self.assertTrue(device_identity.supported_path(path))
        with (
            mock.patch.object(gatt, "input_handle", device_identity.input_handle),
            mock.patch.object(device_identity.raw_input_windows, "enumerate_matching_device_paths",
                              side_effect=lambda *, matches: [path] if matches(path) else []),
            mock.patch.object(device_identity.remote_selection, "raw_path_key", return_value=self.device.entity),
        ):
            with self.assertRaisesRegex(PipeError, "^unsupported_layout$"):
                await self.tap.start()
        self.device.device.get_gatt_services_for_uuid_with_cache_mode_async.assert_not_awaited()
        self.report.add_value_changed.assert_not_called()


class ReceiverFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, primary_failure, fallback_failure=None, *, cleanup_failure=None):
        identity = SessionIdentity.create("a" * 64)
        commands = Channel(identity, commands=True)
        events = Channel(identity, commands=False)
        incoming = deque([commands.encode("start", mode="run", voice=False)])
        frames = []
        device = SimpleNamespace(open=mock.AsyncMock(), changed=threading.Event(),
                                 close_voice=mock.AsyncMock(), close=mock.Mock())
        tap = mock.Mock()
        tap.start.side_effect = primary_failure
        tap.close.side_effect = cleanup_failure

        def write(raw):
            frame = events.decode(raw)
            frames.append(frame)
            if frame["type"] == "ready":
                incoming.append(commands.encode("stop"))

        pipe = SimpleNamespace(read=lambda: incoming.popleft() if incoming else None, write=write)
        backup = mock.Mock()
        backup.start = mock.AsyncMock(side_effect=fallback_failure)
        backup.poll.return_value = [("hook_ready", "", time.monotonic())]
        backup.source_alive.return_value = True

        def create_backup(selected_device):
            self.assertIs(selected_device, device)
            tap.close.assert_called_once_with()
            return backup

        with (mock.patch.object(worker, "_selected", return_value=True),
              mock.patch.object(worker, "inspect_peer"), mock.patch.object(worker, "verify_peer"),
              mock.patch.object(worker, "SelectedDevice", return_value=device),
              mock.patch.object(worker, "HidTap", return_value=tap),
              mock.patch.object(worker, "GattHidTap", side_effect=create_backup) as constructor):
            result = await asyncio.wait_for(worker.receive(identity, SimpleNamespace(pid=1), pipe), 2)
        self.assertEqual(result, 0 if cleanup_failure is None else 2)
        self.assertEqual(tap.close.call_count, 1 if cleanup_failure is None else 2)
        device.close_voice.assert_awaited_once_with()
        device.close.assert_called_once_with()
        return frames, constructor.call_count

    async def test_symbol_failure_can_fall_back_without_reusing_primary(self):
        frames, created = await self.exercise(PipeError("hid_symbol_unavailable"))
        self.assertEqual(created, 1)
        self.assertTrue(any(item["type"] == "ready" for item in frames))
        self.assertEqual(frames[-1]["reason"], "stopped")
        diagnostic = next(item for item in frames if item.get("reason") == "hid_symbol_unavailable")
        self.assertEqual(diagnostic["stage"], "capture_primary")

    async def test_identity_failure_cannot_subscribe_gatt(self):
        frames, created = await self.exercise(PipeError("hid_source_unconfirmed"))
        self.assertEqual(created, 0)
        self.assertFalse(any(item["type"] == "ready" for item in frames))
        self.assertEqual(frames[-1]["reason"], "hid_source_unconfirmed")

    async def test_backup_failure_retains_actionable_primary_failure(self):
        permission_error = type("PermissionDeniedError", (Exception,), {})("untrusted detail")
        frames, created = await self.exercise(permission_error, PipeError("hid_capture_failed"))
        self.assertEqual(created, 1)
        self.assertFalse(any(item["type"] == "ready" for item in frames))
        self.assertEqual(frames[-1]["reason"], "hid_tap_access_denied")

    async def test_timeout_types_fall_back_after_primary_cleanup(self):
        for timeout_class in (TimedOutError, TimeoutError):
            with self.subTest(timeout_class=timeout_class.__name__):
                frames, created = await self.exercise(timeout_class("expired"))
                self.assertEqual(created, 1)
                self.assertEqual(sum(item["type"] == "ready" for item in frames), 1)
                self.assertEqual(frames[-1]["type"], "stopped")
                self.assertTrue(any(item.get("reason") == "hid_tap_timeout" for item in frames))

    async def test_timeout_survives_gatt_start_failure(self):
        frames, created = await self.exercise(TimedOutError("expired"), PipeError("hid_capture_failed"))
        self.assertEqual(created, 1)
        self.assertFalse(any(item["type"] == "ready" for item in frames))
        self.assertEqual((frames[-1]["type"], frames[-1]["reason"]), ("error", "hid_tap_timeout"))

    async def test_timeout_with_cleanup_failure_never_creates_gatt(self):
        frames, created = await self.exercise(TimedOutError("expired"), cleanup_failure=PipeError("cleanup_failed"))
        self.assertEqual(created, 0)
        self.assertFalse(any(item["type"] in {"ready", "stopped", "error"} for item in frames))
        self.assertEqual([item["reason"] for item in frames if item["type"] == "diagnostic"],
                         ["hid_tap_timeout", "cleanup_failed"])


class TimedOutError(Exception):
    """Test stand-in for the exact exception exported by Frida 17.15.3."""


class DelayedVoiceTests(unittest.TestCase):
    def test_delayed_stop_and_lifecycle_survive_while_audio_and_probe_drop(self):
        client = Client("a" * 64, mode="run", on_edge=mock.Mock(), on_voice=mock.Mock())
        sender, receiver = (Channel(client.identity, commands=False) for _ in range(2))
        receiver.decode(sender.encode("ready"))
        for kind, data, attempt in (
            ("host_start", "", 3), ("audio", "1234", 3),
            ("probe", "layout/003c/003f", 0), ("host_stop", "", 3),
            ("lifecycle", "stopping/hold/120/3000/released", 3), ("state", "stopping", 3),
        ):
            event = receiver.decode(sender.encode("voice", event=kind, data=data, attempt=attempt, time=1))
            client._receive_voice(event, 3)
        self.assertEqual([call.args[0]["event"] for call in client.on_voice.call_args_list],
                         ["host_start", "host_stop", "state"])
        future = receiver.decode(sender.encode("voice", event="host_stop", data="", attempt=3, time=8))
        with self.assertRaisesRegex(PipeError, "^capture_lost$"):
            client._receive_voice(future, 3)

    def test_previous_worker_voice_events_are_rejected_after_restart(self):
        entity = "a" * 64
        for kind, data in (("audio", "1234"), ("host_stop", ""), ("state", "stopping")):
            with self.subTest(kind=kind):
                previous = Client(entity, mode="run", on_edge=mock.Mock(), on_voice=mock.Mock())
                replacement = Client(entity, mode="run", on_edge=mock.Mock(), on_voice=mock.Mock())
                self.assertNotEqual(previous.identity.generation, replacement.identity.generation)
                old_sender = Channel(previous.identity, commands=False)
                new_sender = Channel(replacement.identity, commands=False)
                new_receiver = Channel(replacement.identity, commands=False)

                old_sender.encode("ready")
                old_sender.encode("voice", event="host_start", data="", attempt=1, time=1)
                old_frame = old_sender.encode("voice", event=kind, data=data, attempt=1, time=2)
                previous.stop()
                new_receiver.decode(new_sender.encode("ready"))
                start = new_receiver.decode(new_sender.encode("voice", event="host_start", data="", attempt=1, time=2))
                replacement._receive_voice(start, 2)

                # The old frame matches the expected sequence and attempt, and
                # its timestamp would pass the voice event's age check.
                with self.assertRaises(ChannelError) as rejected:
                    new_receiver.decode(old_frame)
                self.assertEqual(str(rejected.exception.__cause__), "session_mismatch")
                self.assertTrue(new_receiver.closed)
                replacement.on_voice.assert_called_once_with(start)
