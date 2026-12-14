"""Chromecast U05 report normalization, ownership, and late control regressions."""

import asyncio
from collections import deque
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

from motedeck import chromecast_hid_gatt_windows as gatt, chromecast_hid_worker as worker
from motedeck.chromecast_channel import Channel, SessionIdentity
from motedeck.chromecast_client import Client
from motedeck.chromecast_pipe_windows import PipeError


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
