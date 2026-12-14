"""Bounded control messages shared with the Android RFCOMM client."""
import json
import struct
from pathlib import Path

VERSION = 1
LIMIT = 8192
PCM_LIMIT = 1920  # 60 ms mono signed 16-bit LE PCM at 16 kHz
ACTION_FILE = Path(__file__).resolve().parent.parent / "shared/action_catalog/actions.json"


class InvalidMessage(ValueError):
    pass


def _unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise InvalidMessage("duplicate_key")
        obj[k] = v
    return obj


def _reject_constant(value):
    raise InvalidMessage("non_json_constant")


def encode(message):
    payload = json.dumps(message, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()
    if not 2 <= len(payload) <= LIMIT:
        raise InvalidMessage("length")
    return struct.pack("!I", len(payload)) + payload


class Decoder:
    """Retain at most one bounded frame across partial reads and timeouts."""

    def __init__(self):
        self._received = bytearray()

    def receive(self, peer, *, check=lambda: None):
        while True:
            check()
            needed = 4
            if len(self._received) >= 4:
                size = struct.unpack_from("!I", self._received)[0]
                if not 2 <= size <= LIMIT:
                    raise InvalidMessage("length")
                needed += size
                if len(self._received) == needed:
                    payload = bytes(self._received[4:])
                    self._received.clear()
                    try:
                        obj = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique,
                                         parse_constant=_reject_constant)
                    except (ValueError, RecursionError) as exc:
                        raise InvalidMessage("json") from exc
                    if type(obj) is not dict or type(obj.get("v")) is not int or obj["v"] != VERSION:
                        raise InvalidMessage("version")
                    if type(obj.get("type")) is not str:
                        raise InvalidMessage("type")
                    return obj
            more = peer.recv(needed - len(self._received))
            if not more:
                raise EOFError
            self._received.extend(more)


def load_actions():
    data = json.loads(ACTION_FILE.read_text(encoding="utf-8"))
    ids = frozenset(a["id"] for a in data["actions"])
    if data["version"] != 1 or len(ids) != 31 or len(data["actions"]) != 31:
        raise RuntimeError("invalid_action_catalog")
    return ids
