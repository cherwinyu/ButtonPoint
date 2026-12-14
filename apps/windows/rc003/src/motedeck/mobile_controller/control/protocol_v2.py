"""Control-plane v2 frames. A v1 hello is rejected here and is not extended."""

from __future__ import annotations

import json
import re
import struct

SERVICE_UUID = "f3a1c0de-7b64-4e2a-9d10-6c8b5a4e2107"
V1_SERVICE_UUID = "34887e25-a743-4d02-84c3-19f19d8cca32"
VERSION = 2
LIMIT = 8192
HELLO_CAPABILITIES = {
    "multi_online": True,
    "control_handoff": True,
    "control_epoch": True,
}
INPUT_TYPES = frozenset({
    "action", "move", "scroll", "drag",
    "voice_start", "voice_data", "voice_end", "voice_cancel",
})
_ADDRESS = re.compile(r"[0-9A-F]{12}")
_SESSION = re.compile(r"[0-9a-f]{32}")
_REQUEST = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_RESUME = re.compile(r"[0-9a-f]{64}")
_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,64}")


class ProtocolError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def canonical_address(value: object) -> str:
    if not isinstance(value, str):
        raise ProtocolError("identity")
    text = value.upper().replace(":", "")
    if _ADDRESS.fullmatch(text) is None:
        raise ProtocolError("identity")
    return text


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ProtocolError("duplicate_key")
        obj[key] = value
    return obj


def _reject_constant(value):
    raise ProtocolError("non_json_constant")


def encode(message: dict) -> bytes:
    payload = json.dumps(
        message, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode()
    if not 2 <= len(payload) <= LIMIT:
        raise ProtocolError("length")
    return struct.pack("!I", len(payload)) + payload


def parse_payload(payload: bytes) -> dict:
    try:
        obj = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_constant=_reject_constant,
        )
    except ProtocolError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ProtocolError("json") from exc
    if type(obj) is not dict or type(obj.get("v")) is not int or obj["v"] != VERSION:
        raise ProtocolError("version")
    if type(obj.get("type")) is not str:
        raise ProtocolError("type")
    return obj


class Decoder:
    """One connection's bytes. A short read returns no frame and keeps the buffer."""

    def __init__(self) -> None:
        self._received = bytearray()

    def feed(self, chunk: bytes) -> list[dict]:
        if chunk:
            self._received.extend(chunk)
        frames = []
        while True:
            if len(self._received) < 4:
                return frames
            size = struct.unpack_from("!I", self._received)[0]
            if not 2 <= size <= LIMIT:
                raise ProtocolError("length")
            if len(self._received) < 4 + size:
                return frames
            payload = bytes(self._received[4:4 + size])
            del self._received[:4 + size]
            frames.append(parse_payload(payload))


def check_hello(message: dict) -> None:
    proto = message.get("proto")
    if message.get("type") != "hello" or message.get("role") != "phone" or type(proto) is not int or proto != 1:
        raise ProtocolError("hello")
    if "session" in message or "seq" in message or "deviceId" in message or "computerId" in message:
        raise ProtocolError("hello")
    capabilities = message.get("capabilities")
    if type(capabilities) is not dict:
        raise ProtocolError("capability_insufficient")
    for key, value in HELLO_CAPABILITIES.items():
        if capabilities.get(key) is not value:
            raise ProtocolError("capability_insufficient")
    resume = message.get("resume_token")
    if resume is not None and (type(resume) is not str or _RESUME.fullmatch(resume) is None):
        raise ProtocolError("hello")
    allowed = {"v", "type", "role", "proto", "capabilities", "resume_token"}
    if set(message) - allowed:
        raise ProtocolError("hello")


def check_session(message: dict, session: str, expected_seq: int) -> int:
    if message.get("session") != session or _SESSION.fullmatch(session) is None:
        raise ProtocolError("session_sequence")
    seq = message.get("seq")
    if type(seq) is not int or seq != expected_seq or seq > 2**53 - 1:
        raise ProtocolError("session_sequence")
    return seq


def request_id(message: dict) -> str:
    value = message.get("requestId")
    if type(value) is not str or _REQUEST.fullmatch(value) is None:
        raise ProtocolError("request")
    return value


def control_epoch(message: dict) -> int:
    value = message.get("controlEpoch")
    if type(value) is not int or value < 0:
        raise ProtocolError("control_epoch")
    return value


def check_input(message: dict) -> None:
    kind = message["type"]
    control_epoch(message)
    if kind == "action":
        if type(message.get("id")) is not str or not 1 <= len(message["id"]) <= 128:
            raise ProtocolError("unknown_action")
        if "expected" in message and (
            type(message["expected"]) is not str or not 1 <= len(message["expected"]) <= 128
        ):
            raise ProtocolError("unknown_action")
        return
    if kind in {"move", "scroll"}:
        bound = 128 if kind == "move" else 8
        x, y = message.get("dx"), message.get("dy")
        if type(x) is not int or type(y) is not int or max(abs(x), abs(y)) > bound:
            raise ProtocolError("motion_range")
        return
    if kind == "drag":
        if type(message.get("enabled")) is not bool:
            raise ProtocolError("drag_state")
        return
    if kind.startswith("voice_"):
        token = message.get("request")
        if type(token) is not str or _TOKEN.fullmatch(token) is None:
            raise ProtocolError("invalid_voice_request")
        return
    raise ProtocolError("unknown_type")
