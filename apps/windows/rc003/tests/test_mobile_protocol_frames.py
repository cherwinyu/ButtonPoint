"""Use fixed bytes and partial reads to verify the protocol framing contract."""
import io
import struct
import unittest

from motedeck.mobile_controller.windows.protocol import Decoder, InvalidMessage, encode


class Fragmented:
    def __init__(self, data, limit=1):
        self.raw = io.BytesIO(data)
        self.limit = limit
        self.calls = 0

    def recv(self, size):
        self.calls += 1
        return self.raw.read(min(size, self.limit))


def frame(payload):
    return struct.pack("!I", len(payload)) + payload


class FramingTests(unittest.TestCase):
    def test_fragmented_and_coalesced(self):
        hello = {"v": 1, "type": "hello"}
        ping = {"v": 1, "type": "ping", "session": "42", "seq": 1}
        stream = Fragmented(encode(hello) + encode(ping))
        d = Decoder()
        self.assertEqual(hello, d.receive(stream))
        self.assertEqual(ping, d.receive(stream))
        with self.assertRaises(EOFError):
            d.receive(stream)

    def test_undersize_payload_length_is_rejected(self):
        stream = Fragmented(struct.pack("!I", 1) + b"{", limit=5)
        with self.assertRaisesRegex(InvalidMessage, "length"):
            Decoder().receive(stream)

    def test_server_uuid_is_the_rfcomm_service_uuid(self):
        from motedeck.mobile_controller.windows import rfcomm, server
        self.assertEqual(server.UUID, rfcomm.SERVICE_UUID)

    def test_oversize_requires_no_body_read(self):
        stream = Fragmented(struct.pack("!I", 8193), limit=4)
        with self.assertRaisesRegex(InvalidMessage, "length"):
            Decoder().receive(stream)
        self.assertEqual(stream.calls, 1)

    def test_non_json_duplicate_and_exact_wire_version(self):
        for payload in (
            b'{"v":1,"type":"hello","type":"action"}',
            b'{"v":1,"type":"hello","dx":NaN}',
            b'{"v":true,"type":"hello"}',
            b'{"v":1.0,"type":"hello"}',
            b'{"v":2,"type":"hello"}',
            b'{"v":1,"type":2}',
            b'{"v":1,"type":"\xff"}',
        ):
            with self.subTest(payload=payload), self.assertRaises(InvalidMessage):
                Decoder().receive(Fragmented(frame(payload)))

    def test_lease_checked_before_each_partial_read(self):
        stream = Fragmented(encode({"v": 1, "type": "hello"}))
        def check():
            if stream.calls == 5:
                raise InvalidMessage("expired")
        with self.assertRaisesRegex(InvalidMessage, "expired"):
            Decoder().receive(stream, check=check)
        self.assertEqual(5, stream.calls)
