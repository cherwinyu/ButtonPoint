"""Connection facts must not turn a paired record into a live/other-host claim."""
import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from motedeck import bridge_runtime_status, identity
from motedeck.bluetooth_connection_diagnostics import BluetoothConnectionObservation as Observation, describe
from motedeck.ble_transport_winrt import RC003BleSession
from tests.fakes.fake_winrt import FakeWinRTEnvironment, FakeGattServicesResult, FakeGattCharacteristicsResult


class BluetoothConnectionDiagnosticTests(unittest.TestCase):
    def test_connected_and_paired_but_disconnected_are_distinct(self):
        connected = Observation(True, True, "success", "ready")
        disconnected = Observation(True, False, "unreachable", "voice_service")
        self.assertEqual(connected.state, "connected_to_this_computer")
        self.assertEqual(disconnected.state, "paired_not_connected")
        self.assertIn("蓝牙通信正常", describe(connected, service_connected=True))
        hint = describe(disconnected, service_connected=False)
        self.assertIn("当前未连接本机", hint)
        self.assertIn("若它正连接其他电脑", hint)
        self.assertEqual(disconnected.encode()["other_host_connection"], "unverified")

    def test_permission_and_gatt_errors_are_not_other_host_claims(self):
        for status in ("access_denied", "protocol_error", "error", "cancelled"):
            hint = describe(Observation(True, True, status, "characteristics"), service_connected=False)
            self.assertNotIn("其他电脑", hint)
            self.assertNotIn("蓝牙通信正常", hint)
        self.assertIn("未配对", describe(Observation(False, False), service_connected=False))
        self.assertIn("尚未确认", describe(Observation(), service_connected=False))

    def test_missing_or_malicious_payload_cannot_assert_another_host(self):
        self.assertIsNone(Observation.decode(None))
        for payload in ({"paired": "yes"}, {"gatt_status": [], "stage": "ready"}):
            self.assertIsNone(Observation.decode(payload))
        payload = Observation(True, False, "unreachable", "voice_service").encode()
        payload.update(other_host_connection="confirmed", state="connected_to_other_computer", path="private")
        restored = Observation.decode(payload)
        self.assertEqual(restored.state, "paired_not_connected")
        self.assertEqual(restored.encode()["other_host_connection"], "unverified")
        self.assertNotIn("private", json.dumps(restored.encode()))

    def test_status_round_trip_and_older_payload_compatibility(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            observation = Observation(True, False, "unreachable", "voice_service")
            bridge_runtime_status.publish_status(root, bridge_runtime_status.BridgeConnectionState.RETRY_WAIT,
                                                 bluetooth_connection=observation)
            self.assertEqual(bridge_runtime_status.read_status(root).bluetooth_connection, observation)
            path = bridge_runtime_status.status_path(root)
            payload = json.loads(path.read_text())
            payload.pop("bluetooth_connection")
            path.write_text(json.dumps(payload))
            self.assertIsNone(bridge_runtime_status.read_status(root).bluetooth_connection)
            payload["bluetooth_connection"] = {"paired": "invalid"}
            path.write_text(json.dumps(payload))
            self.assertIsNone(bridge_runtime_status.read_status(root).bluetooth_connection)

    def test_transport_captures_live_facts_and_preserves_original_failure(self):
        async def scenario(kind):
            env = FakeWinRTEnvironment()
            env.device.device_information = SimpleNamespace(pairing=SimpleNamespace(is_paired=True))
            if kind == "unreachable":
                env.device.connection_status = 0
                async def query(*_args):
                    return FakeGattServicesResult(1, [])
                env.device.get_gatt_services_for_uuid_with_cache_mode_async = query
            elif kind == "access_denied":
                async def query(*_args):
                    return FakeGattCharacteristicsResult(3, [])
                env.service.get_characteristics_with_cache_mode_async = query
            session = RC003BleSession(on_pcm_frame=lambda _: None, winrt=env.build_winrt_modules())
            candidate = identity.RC003Candidate(env.name, False, env.discovered_info)
            try:
                if kind == "success":
                    await session.connect(candidate)
                    self.assertEqual(session.connection_observation, Observation(True, True, "success", "ready"))
                    env.device.simulate_disconnect()
                    self.assertEqual(session.connection_observation, Observation(True, False, "not_checked", "disconnected"))
                else:
                    with self.assertRaises(ConnectionError):
                        await session.connect(candidate)
                    observation = session.connection_observation
                    self.assertEqual(observation.gatt_status, kind)
                    self.assertEqual(observation.paired, True)
                    self.assertEqual(observation.connected, kind == "access_denied")
            finally:
                await session.close()
        for kind in ("success", "unreachable", "access_denied"):
            with self.subTest(kind=kind):
                asyncio.run(scenario(kind))


if __name__ == "__main__":
    unittest.main()
