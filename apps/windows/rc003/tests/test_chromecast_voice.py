"""谷歌遥控器 ATVV v1.0 CAPS 回包的能力判定。"""
import asyncio
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from motedeck import identity
from motedeck.chromecast_device_windows import SelectedDevice

from motedeck.chromecast_pipe_windows import PipeError
from motedeck.chromecast_voice import (
    EXTEND_SECONDS, FALLBACK_CAPABILITIES, GET_CAPABILITIES, Recording, supported_capabilities,
)
from motedeck.chromecast_voice_receiver import VoiceReceiver


class SupportedCapabilitiesTests(unittest.TestCase):
    def test_nine_byte_reply_is_supported(self):
        self.assertTrue(supported_capabilities(bytes.fromhex("0b0100020300a00100")))

    def test_rev_0110_reply_with_trailing_byte_is_supported(self):
        # 18D1:9450 REV 0110 实测回 10 字节：前 9 字节字段合规，末尾多一个字节。
        self.assertTrue(supported_capabilities(bytes.fromhex("0b0100020300f001001a")))

    def test_trailing_byte_does_not_hide_invalid_leading_fields(self):
        for payload in (
            bytes.fromhex("0b0100020000f001001a"),  # interaction 不是 3
            bytes.fromhex("0b0100010300f001001a"),  # 不支持 16 kHz ADPCM
            bytes.fromhex("0b0001020300f001001a"),  # 版本不是 v1.0
            bytes.fromhex("0b01000203020101001a"),  # 帧长超过 512
            bytes.fromhex("0b0100020300f001"),  # 不足 9 字节
        ):
            with self.subTest(payload=payload.hex()):
                self.assertFalse(supported_capabilities(payload))


class RemoteCompatibilityTests(unittest.TestCase):
    def test_known_advertising_aliases_only(self):
        self.assertTrue(identity.matches_chromecast_name("Chromecast Remote"))
        self.assertTrue(identity.matches_chromecast_name(" Google TV Remote "))
        self.assertFalse(identity.matches_chromecast_name("Google TV Remote Clone"))

    def test_physical_stream_byte_round_trips_through_extend_and_stop(self):
        for stream in (0, 1, 128, 129, 200, 255):
            with self.subTest(stream=stream):
                gate = Recording("hold", 120)
                gate.control(bytes((4, 3, 2, stream)), 1.0)
                self.assertEqual(gate.control_result, "accepted_start")
                gate.host_result(gate.attempt, True, 1.1)
                self.assertEqual(gate.state, "recording")
                next_extend = 1.0 + EXTEND_SECONDS
                gate.audio(b"\x00", next_extend - 0.5)
                extend, = gate.tick(next_extend)
                self.assertEqual((extend.kind, extend.value), ("device", bytes((0x0e, stream))))
                self.assertTrue(gate.command_valid(extend))
                close, = [effect for effect in gate.finish(next_extend + 0.1) if effect.kind == "device"]
                self.assertEqual(close.value, bytes((13, stream)))
                self.assertTrue(gate.command_valid(close))
                self.assertFalse(gate.command_valid(extend))

    def test_software_start_keeps_stream_zero_and_expected_codec(self):
        messages = [bytes((4, 0, 2, stream)) for stream in (1, 128, 129, 200, 255)]
        messages.extend((bytes((4, 0, 1, 0)), bytes((4, 3, 1, 255))))
        for message in messages:
            with self.subTest(message=message):
                gate = Recording("hold", 120)
                gate.control(message, 1.0)
                self.assertEqual(gate.control_result, "unsupported_voice_stream")
                self.assertIsNone(gate.stream)

    def test_software_start_requires_a_pending_open(self):
        software_start = b"\x04\x00\x02\x00"
        gate = Recording("toggle", 120)
        effects = gate.control(software_start, 1.0)
        self.assertEqual(gate.reason, "unsolicited_open")
        self.assertNotIn("host_start", [effect.kind for effect in effects])

        gate = Recording("toggle", 120)
        gate.control(b"\x04\x03\x02\xff", 1.0)
        gate.host_result(gate.attempt, True, 1.1)
        effects = gate.control(b"\x00\x02", 1.2)
        open_mic, = [effect for effect in effects if effect.kind == "device"]
        self.assertEqual(open_mic.value, b"\x0c\x00")
        self.assertTrue(gate.command_submitted(open_mic))
        gate.control(software_start, 1.3)
        self.assertEqual(gate.state, "recording")
        self.assertEqual(gate.stream, (0, 0))


class CapabilitiesNegotiationTests(unittest.IsolatedAsyncioTestCase):
    def make_receiver(self, **kwargs):
        load = mock.patch("motedeck.chromecast_voice_receiver.config.load_config", return_value={})
        self.addCleanup(load.stop)
        load.start()
        device = mock.Mock(voice_attributes={1: "control", 2: "audio"})
        device.open_voice = mock.AsyncMock()
        device.reset_voice = mock.AsyncMock()
        return VoiceReceiver(device, mock.Mock(), **kwargs)

    async def test_silent_caps_defaults_require_current_verified_source(self):
        for direct, verified, expected in ((True, True, True), (True, False, False), (False, True, False)):
            with self.subTest(direct=direct, verified=verified):
                receiver = self.make_receiver(direct_notifications=direct,
                                              verify_caps_fallback=lambda: verified)
                receiver.device.write_voice = mock.AsyncMock()
                with (
                    mock.patch("motedeck.chromecast_voice_receiver.CAPABILITIES_TIMEOUT", .001),
                    mock.patch("motedeck.chromecast_voice_receiver.RETRY_DELAYS", ()),
                ):
                    await receiver.open()
                self.assertEqual(receiver.available, expected)
                self.assertEqual(receiver.capabilities, FALLBACK_CAPABILITIES if expected else None)
                receiver.device.write_voice.assert_awaited_once_with(GET_CAPABILITIES)

    async def test_explicitly_unsupported_caps_still_fail_closed(self):
        verify = mock.Mock(return_value=True)
        receiver = self.make_receiver(direct_notifications=True, verify_caps_fallback=verify)

        async def reply(_command):
            receiver.notification(1, b"\x0b\x00", time.monotonic())

        receiver.device.write_voice = mock.AsyncMock(side_effect=reply)
        await receiver.open()
        self.assertFalse(receiver.available)
        verify.assert_not_called()

    async def test_first_timeout_then_ready(self):
        receiver = self.make_receiver(detect_only=True, direct_notifications=True)
        device = receiver.device
        device.open_voice.side_effect = [TimeoutError(), None]
        with mock.patch("motedeck.chromecast_voice_receiver.asyncio.sleep", new_callable=mock.AsyncMock) as delay:
            await receiver.open()
        self.assertTrue(receiver.available)
        self.assertEqual(device.open_voice.await_args_list, [
            mock.call(direct=True, discovery_timeout=5), mock.call(direct=True, discovery_timeout=15)])
        device.reset_voice.assert_awaited_once_with()
        delay.assert_awaited_once_with(2)

    async def test_discovery_timeout_exhaustion_is_bounded(self):
        receiver = self.make_receiver()
        receiver.device.open_voice.side_effect = TimeoutError()
        with mock.patch("motedeck.chromecast_voice_receiver.asyncio.sleep", new_callable=mock.AsyncMock) as delay:
            await receiver.open()
        self.assertFalse(receiver.available)
        self.assertEqual(delay.await_args_list, [mock.call(n) for n in (2, 10, 30, 120, 300)])
        self.assertEqual(receiver.device.open_voice.await_count, 6)
        self.assertEqual(receiver.device.reset_voice.await_count, 6)

    async def test_cleanup_failure_or_unsupported_layout_ends_probe(self):
        for failure, cleanup in ((PipeError("unsupported_layout"), None),
                                 (TimeoutError(), PipeError("cleanup_failed"))):
            with self.subTest(failure=failure, cleanup=cleanup):
                receiver = self.make_receiver(observation=mock.Mock())
                receiver.device.open_voice.side_effect = failure
                receiver.device.reset_voice.side_effect = cleanup
                await receiver.open()
                self.assertFalse(receiver.available)
                receiver.device.open_voice.assert_awaited_once()
                receiver.device.reset_voice.assert_awaited_once()
                if cleanup:
                    receiver.observation.stage.assert_any_call("voice_cleanup_failed")

    async def test_late_caps_and_queued_start_from_failed_attempt_are_discarded(self):
        receiver = self.make_receiver()
        caps = bytes.fromhex("0b0100020300f001001a")
        start = bytes.fromhex("04030201")
        clock = mock.Mock(monotonic=mock.Mock(return_value=10.0))
        old_stamp = 0

        async def negotiate(_command):
            nonlocal old_stamp
            if not old_stamp:
                old_stamp = clock.monotonic()
                receiver.notification(1, caps, old_stamp)
                receiver.notification(1, start, old_stamp)
                clock.monotonic.return_value = 20.0
                raise TimeoutError()
            receiver.notification(1, b"\x0b", old_stamp)
            self.assertFalse(receiver._caps_event.is_set())
            self.assertFalse(receiver._startup)
            receiver.notification(1, caps, clock.monotonic())
            receiver.notification(1, start, old_stamp)
            receiver.notification(1, start, clock.monotonic())

        receiver.device.write_voice = mock.AsyncMock(side_effect=negotiate)
        with mock.patch("motedeck.chromecast_voice_receiver.time", clock), mock.patch(
                "motedeck.chromecast_voice_receiver.asyncio.sleep", new_callable=mock.AsyncMock):
            await receiver.open()
        self.assertTrue(receiver.available)
        starts = [c for c in receiver.send.call_args_list if c.args[0] == "host_start"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(receiver.gate.control_result, "accepted_start")

    async def test_disconnected_unsubscribe_must_finish_before_reopen(self):
        receiver = self.make_receiver(detect_only=True)
        events = []

        async def discover(**_kwargs):
            events.append("open")
            if len(events) == 1:
                raise ConnectionError()

        async def reset():
            events.append("reset")
            if events.count("reset") < 3:
                raise ConnectionError()

        receiver.device.open_voice.side_effect = discover
        receiver.device.reset_voice.side_effect = reset
        with mock.patch("motedeck.chromecast_voice_receiver.asyncio.sleep", new_callable=mock.AsyncMock) as delay:
            await receiver.open()
        self.assertTrue(receiver.available)
        self.assertEqual(events, ["open", "reset", "reset", "reset", "open"])
        self.assertEqual(delay.await_args_list, [mock.call(2), mock.call(10)])

    async def test_stop_cancels_longest_retry_wait(self):
        receiver = self.make_receiver()
        receiver.device.open_voice.side_effect = TimeoutError()
        waiting = asyncio.Event()

        async def delay(seconds):
            if seconds == 300:
                waiting.set()
                await asyncio.Event().wait()

        with mock.patch("motedeck.chromecast_voice_receiver.asyncio.sleep", side_effect=delay):
            opening = asyncio.create_task(receiver.open())
            try:
                await asyncio.wait_for(waiting.wait(), 1)
            finally:
                opening.cancel()
                await asyncio.gather(opening, return_exceptions=True)
        self.assertTrue(opening.cancelled())
        self.assertEqual(receiver.device.open_voice.await_count, 5)
        receiver.send.assert_not_called()

    async def test_a_start_arriving_with_extended_caps_is_replayed(self):
        for caps, expected in (
            ("0b0100020300f001001a", True),
            ("0b0100010300f001001a", False),
        ):
            with self.subTest(caps=caps), mock.patch(
                "motedeck.chromecast_voice_receiver.config.load_config", return_value={}
            ):
                device = mock.Mock(voice_attributes={1: "control", 2: "audio"})
                device.open_voice = mock.AsyncMock()
                device.reset_voice = mock.AsyncMock()
                observation = mock.Mock()
                receiver = VoiceReceiver(device, mock.Mock(), observation=observation)

                async def reply(_command):
                    receiver.notification(1, bytes.fromhex(caps), time.monotonic())
                    receiver.notification(1, bytes.fromhex("04030201"), time.monotonic())
                    receiver.notification(2, bytes.fromhex("0102"), time.monotonic())

                device.write_voice = mock.AsyncMock(side_effect=reply)
                await receiver.open()
                self.assertEqual(receiver.available, expected)
                stages = [call.args[0] for call in observation.stage.call_args_list]
                self.assertIn("voice_caps_ready" if expected else "voice_caps_unsupported", stages)
                if expected:
                    calls = [call.args[0] for call in observation.control.call_args_list]
                    self.assertEqual(calls, [bytes.fromhex(caps), bytes.fromhex("04030201")])
                    self.assertIn(mock.call("accepted_audio"), observation.count.call_args_list)
                self.assertFalse(receiver._startup)


class VoiceResourceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # The actual adapter runs against deterministic WinRT results on any platform.
        properties = SimpleNamespace(WRITE=1, WRITE_WITHOUT_RESPONSE=2, NOTIFY=4, INDICATE=8)
        profile = SimpleNamespace(
            GattCharacteristicProperties=properties, GattWriteOption=SimpleNamespace(WRITE_WITH_RESPONSE=1),
            GattClientCharacteristicConfigurationDescriptorValue=SimpleNamespace(NONE=0, NOTIFY=1, INDICATE=2))
        modules = mock.patch.dict(sys.modules, {
            "winrt.windows.devices.bluetooth": SimpleNamespace(
                BluetoothCacheMode=SimpleNamespace(UNCACHED=1), BluetoothConnectionStatus=SimpleNamespace(CONNECTED=1, DISCONNECTED=0)),
            "winrt.windows.storage.streams": SimpleNamespace(DataWriter=mock.Mock()),
            "winrt.windows.devices.bluetooth.genericattributeprofile": profile})
        modules.start()
        self.addCleanup(modules.stop)
        self.selected = SelectedDevice("selected")
        self.selected.device = mock.Mock()
        self.selected.watcher = mock.Mock()
        self.service = mock.Mock(attribute_handle=0x38)
        self.chars = []
        for part, handle, props in ((2, 0x39, 1), (3, 0x3b, 4), (4, 0x3e, 4)):
            char = mock.Mock(uuid=f"ab5e000{part}-5a21-4f05-bc7d-af01f617b664",
                             attribute_handle=handle, characteristic_properties=props)
            char.write_client_characteristic_configuration_descriptor_async = mock.AsyncMock(return_value=0)
            self.chars.append(char)
        self.service.get_characteristics_with_cache_mode_async = mock.AsyncMock(
            return_value=SimpleNamespace(status=0, characteristics=self.chars))
        self.discover = mock.AsyncMock(return_value=SimpleNamespace(status=0, services=[self.service]))
        self.selected.device.get_gatt_services_for_uuid_with_cache_mode_async = self.discover

    async def test_disconnected_caps_write_is_transient_only_for_valid_source_and_command(self):
        self.selected.voice_tx = self.chars[0]
        self.selected.device.connection_status = 0
        with self.assertRaises(ConnectionError):
            await self.selected.write_voice(GET_CAPABILITIES)
        with self.assertRaises(PipeError):
            await self.selected.write_voice(b"invalid")
        self.selected.changed.set()
        with self.assertRaises(PipeError):
            await self.selected.write_voice(GET_CAPABILITIES)

    async def test_extended_stream_write_keeps_clip_and_open_guard(self):
        tx = self.selected.voice_tx = self.chars[0]
        self.selected.voice_write_option = 1
        self.selected.device.connection_status = 1
        tx.write_value_with_result_and_option_async = mock.AsyncMock(return_value=SimpleNamespace(status=0))
        for command in (b"\x0d\xff", b"\x0e\x81"):
            await self.selected.write_voice(command)
        self.assertEqual(tx.write_value_with_result_and_option_async.await_count, 2)
        with self.assertRaises(PipeError):
            await self.selected.write_voice(b"\x0c\xff")

    async def test_only_unreachable_discovery_retries(self):
        for status, error in ((0, PipeError), (1, ConnectionError), (3, PipeError)):
            with self.subTest(status=status):
                self.discover.return_value = SimpleNamespace(status=status, services=[])
                with self.assertRaises(error):
                    await self.selected.open_voice()

    async def test_timed_out_cccd_and_late_native_callbacks_are_isolated(self):
        _, audio, control = self.chars
        control.write_client_characteristic_configuration_descriptor_async.side_effect = [TimeoutError(), 0, 0]
        with self.assertRaises(TimeoutError):
            await self.selected.open_voice(direct=True)
        old_callback = audio.add_value_changed.call_args.args[0]
        old_callback(None, SimpleNamespace(characteristic_value=b"a"))
        await self.selected.reset_voice()
        self.assertFalse(self.selected.voice_attributes)
        self.assertIsNone(self.selected.voice_tx)
        self.service.close.assert_called_once()
        for char in (audio, control):
            self.assertEqual(char.write_client_characteristic_configuration_descriptor_async.await_args_list,
                             [mock.call(1), mock.call(0)])
            char.remove_value_changed.assert_called_once()
        self.selected.watcher.stop.assert_not_called()
        self.selected.device.close.assert_not_called()
        await self.selected.open_voice(direct=True)
        old_callback(None, SimpleNamespace(characteristic_value=b"b"))
        old_callback(None, SimpleNamespace(characteristic_value=bytes(513)))
        new_callback = audio.add_value_changed.call_args.args[0]
        new_callback(None, SimpleNamespace(characteristic_value=b"c"))
        self.assertEqual([event[:2] for event in self.selected.poll_voice()], [(0x3b, b"c")])

    async def test_unconfirmed_unsubscribe_only_retries_on_disconnect(self):
        await self.selected.open_voice(direct=True)
        audio = self.chars[1]
        write = audio.write_client_characteristic_configuration_descriptor_async
        write.side_effect = [1, 1, 0]
        for status, error in ((0, ConnectionError), (1, PipeError)):
            self.selected.device.connection_status = status
            with self.assertRaises(error):
                await self.selected.reset_voice()
            self.service.close.assert_not_called()
        await self.selected.reset_voice()
        self.service.close.assert_called_once()

    async def test_cancelled_reset_preserves_outstanding_cccd_for_worker_shutdown(self):
        _, audio, control = self.chars
        await self.selected.open_voice(direct=True)
        started = asyncio.Event()

        async def wait_for_write(_mode):
            started.set()
            await asyncio.Event().wait()

        write = audio.write_client_characteristic_configuration_descriptor_async
        write.side_effect = wait_for_write
        resetting = asyncio.create_task(self.selected.reset_voice())
        await asyncio.wait_for(started.wait(), 1)
        resetting.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await resetting
        write.side_effect = None
        await self.selected.close_voice()
        self.assertEqual(write.await_args_list, [mock.call(1), mock.call(0), mock.call(0)])
        self.assertEqual(control.write_client_characteristic_configuration_descriptor_async.await_args_list,
                         [mock.call(1), mock.call(0)])


if __name__ == "__main__":
    unittest.main()
