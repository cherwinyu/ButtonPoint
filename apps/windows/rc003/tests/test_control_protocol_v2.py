import unittest

from motedeck.mobile_controller.control.protocol_v2 import (
    SERVICE_UUID,
    V1_SERVICE_UUID,
    Decoder,
    ProtocolError,
    check_hello,
    encode,
)


HELLO = {
    "v": 2,
    "type": "hello",
    "role": "phone",
    "proto": 1,
    "capabilities": {
        "multi_online": True,
        "control_handoff": True,
        "control_epoch": True,
    },
}


class ProtocolV2Tests(unittest.TestCase):
    def test_v2_uuid_is_separate_and_frames_round_trip(self):
        self.assertEqual(SERVICE_UUID, "f3a1c0de-7b64-4e2a-9d10-6c8b5a4e2107")
        self.assertEqual(V1_SERVICE_UUID, "34887e25-a743-4d02-84c3-19f19d8cca32")
        frame = encode(HELLO)
        self.assertEqual(Decoder().feed(frame), [HELLO])
        self.assertEqual(Decoder().feed(frame[:3]), [])
        with self.assertRaises(ProtocolError) as raised:
            Decoder().feed(encode({"v": 1, "type": "hello"}))
        self.assertEqual(raised.exception.code, "version")

    def test_v1_hello_and_self_reported_address_are_rejected(self):
        with self.assertRaises(ProtocolError) as raised:
            Decoder().feed(encode({"v": 1, "type": "hello"}))
        self.assertEqual(raised.exception.code, "version")
        bad = dict(HELLO, deviceId="FFFFFFFFFFFF")
        with self.assertRaises(ProtocolError):
            check_hello(bad)
        check_hello(HELLO)

    def test_duplicate_key_and_oversize_length_fail(self):
        payload = b'{"v":2,"v":2}'
        frame = len(payload).to_bytes(4, "big") + payload
        with self.assertRaises(ProtocolError) as raised:
            Decoder().feed(frame)
        self.assertEqual(raised.exception.code, "duplicate_key")
        with self.assertRaises(ProtocolError):
            Decoder().feed((9000).to_bytes(4, "big") + b"{}")


if __name__ == "__main__":
    unittest.main()
