import tempfile
import threading
import time
import unittest
import uuid
from types import SimpleNamespace

from motedeck.mobile_controller.control.handoff import HandoffBook
from motedeck.mobile_controller.control.protocol_v2 import Decoder, ProtocolError, encode
from motedeck.mobile_controller.windows.control_service import ControlService
from motedeck.mobile_controller.windows.host import PhoneHost
from motedeck.mobile_controller.windows.server_v2 import ServerV2, adapt_stream
from motedeck.mobile_controller.windows.voice import PhoneDictation


A = "001122334455"
B = "AABBCCDDEEFF"
C = "102030405060"
D = "112233445566"
HOST_EDITOR = "controlled-editor-A"


class Grants:
    def __init__(self):
        self._epochs = {}

    def approve(self, phone, epoch=1):
        self._epochs[phone] = epoch

    def revoke(self, phone):
        self._epochs.pop(phone, None)

    def lease(self, phone):
        return self._epochs.get(phone)

    def profile(self, phone):
        return {"revision": 0, "bindings": {}}


class Backend:
    drag_available = False

    def __init__(self):
        self.calls = []

    def action(self, ident, **_kwargs):
        self.calls.append(("action", ident))

    def move(self, dx, dy):
        self.calls.append(("move", dx, dy))

    def scroll(self, dx, dy):
        self.calls.append(("scroll", dx, dy))

    def button(self, key, down):
        self.calls.append(("button", key, down))


class VoiceJob:
    def __init__(self, voice, source, profile, streaming):
        self.voice = voice
        voice.events.append(("begin", source, profile, streaming))

    def write(self, pcm):
        self.voice.events.append(("write", pcm))

    def end(self, *, cancel):
        self.voice.events.append(("end", cancel))


class Voice:
    """Same begin/job shape as PhoneDictation. There is no start alias."""

    def __init__(self):
        self.events = []

    def begin(self, source, profile, admitted, *, streaming=False):
        if not callable(admitted):
            raise TypeError("admitted")
        return VoiceJob(self, source, profile, streaming)


class Pipe:
    def __init__(self):
        self.inbox = bytearray()
        self.closed = False
        self.lock = threading.Lock()
        self.block = None

    def sendall(self, data):
        with self.lock:
            if self.closed:
                raise OSError("closed")
            self.inbox.extend(data)

    def recv(self, size):
        if self.block is not None:
            self.block.wait(2)
        with self.lock:
            if self.inbox:
                out = bytes(self.inbox[:size])
                del self.inbox[:size]
                return out
            if self.closed:
                return b""
        raise BlockingIOError

    def close(self):
        with self.lock:
            self.closed = True


class Peer:
    def __init__(self, server, phone):
        self.phone = phone
        self.up = Pipe()
        self.down = Pipe()
        self.stream = _Stream(self.up, self.down)
        self.session = server.open(self.stream, phone)
        self.decoder = Decoder()
        self.seq = 0
        self.token = None

    def hello(self, **extra):
        body = {
            "v": 2, "type": "hello", "role": "phone", "proto": 1,
            "capabilities": {
                "multi_online": True, "control_handoff": True, "control_epoch": True,
            },
        }
        body.update(extra)
        self.up.sendall(encode(body))
        self.session.pump()
        frames = self.drain()
        ready = next(frame for frame in frames if frame["type"] == "ready")
        self.token = ready["session"]
        return frames

    def send(self, kind, **fields):
        self.seq += 1
        body = {"v": 2, "type": kind, "session": self.token, "seq": self.seq, **fields}
        self.up.sendall(encode(body))
        self.session.pump()
        return self.drain()

    def drain(self):
        with self.down.lock:
            data = bytes(self.down.inbox)
            self.down.inbox.clear()
        return self.decoder.feed(data)


class _Stream:
    def __init__(self, inbound, outbound):
        self._in = inbound
        self._out = outbound

    def recv(self, size):
        return self._in.recv(size)

    def sendall(self, data):
        self._out.sendall(data)

    def close(self):
        self._in.close()
        self._out.close()


def rid():
    return str(uuid.uuid4())


class OneComputerTwoPhonesTests(unittest.TestCase):
    def setUp(self):
        self.now = [1_000.0]
        self.grants = Grants()
        self.grants.approve(A)
        self.grants.approve(B)
        self.backend = Backend()
        self.voice = Voice()
        self.service = ControlService(
            self.grants, self.backend, C, clock=lambda: self.now[0],
            drag_available=False, voice=self.voice, names={A: "甲", B: "乙"},
        )
        self.service.book.establish = self._establish_forbidden
        self.server = ServerV2(self.service, clock=lambda: self.now[0])
        self.phone_a = Peer(self.server, A)
        self.phone_b = Peer(self.server, B)

    def _establish_forbidden(self, *args, **kwargs):
        raise AssertionError("production path called establish")

    def test_invalidation_releases_only_revoked_connections_without_a_ping(self):
        from motedeck.mobile_controller.windows.server import MobileServer

        receiver = MobileServer(None, self.backend, self.grants)
        receiver._v2 = self.server
        self.addCleanup(self.server.close)
        self._ready(self.phone_a)
        self._ready(self.phone_b)
        epoch = self._commit(self.phone_a)["controlEpoch"]
        pending = Peer(self.server, A)
        self.grants.revoke(A)
        receiver.invalidate(A)
        self.assertTrue(self.phone_a.down.closed)
        self.assertTrue(pending.down.closed)
        self.assertEqual(self.server.sessions, {self.phone_b.session})
        self.assertIsNone(self.service.snapshot().active_phone)
        self.assertFalse(self.service.book.accepts_input(A, C, epoch))
        self._commit(self.phone_b)
        self.assertFalse(self.backend.calls)

    def test_delayed_invalidation_preserves_a_newly_approved_session(self):
        from motedeck.mobile_controller.windows.server import MobileServer

        receiver = MobileServer(None, self.backend, self.grants)
        receiver._v2 = self.server
        self.addCleanup(self.server.close)
        self._ready(self.phone_a)
        self.grants.approve(A, epoch=3)
        receiver.invalidate(A)
        self.assertTrue(self.phone_a.down.closed)
        fresh = Peer(self.server, A)
        self._ready(fresh)
        receiver.invalidate(A)
        self.assertEqual(fresh.send("ping")[-1]["type"], "pong")
        self.assertFalse(self.backend.calls)

    def test_a_late_hello_cannot_replace_an_existing_connection(self):
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES

        self.addCleanup(self.server.close)
        waiting = Peer(self.server, A)
        self.now[0] += 9
        current = Peer(self.server, A)
        self._ready(current)
        waiting.up.sendall(encode({
            "v": 2, "type": "hello", "role": "phone", "proto": 1,
            "capabilities": dict(HELLO_CAPABILITIES),
        }))
        waiting.session.pump()
        self.assertTrue(waiting.down.closed)
        self.assertFalse(waiting.drain())
        self.assertEqual(current.send("ping")[-1]["type"], "pong")

    def test_silent_or_partial_hello_releases_the_reader_and_transport(self):
        import socket

        self.addCleanup(self.server.close)
        for prefix in (b"", b"\x00\x00"):
            with self.subTest(prefix=prefix):
                client, inbound = socket.socketpair()
                with client, inbound:
                    client.settimeout(2)
                    stream = adapt_stream(inbound)
                    reading = threading.Event()
                    recv = stream.recv

                    def read(size):
                        if not prefix:
                            reading.set()
                        data = recv(size)
                        reading.set()
                        return data

                    stream.recv = read
                    session = self.server.open(stream, A)
                    if prefix:
                        client.sendall(prefix)
                    thread = threading.Thread(target=session.run, daemon=True)
                    thread.start()
                    try:
                        self.assertTrue(reading.wait(2))
                        self.now[0] += 9
                        thread.join(2)
                        self.assertFalse(thread.is_alive())
                        self.assertNotIn(session, self.server.sessions)
                        self.assertEqual(client.recv(1), b"")
                    finally:
                        session.close()
                        thread.join(2)

    def _ready(self, phone):
        frames = phone.hello()
        ready = next(frame for frame in frames if frame["type"] == "ready")
        self.assertFalse(ready["active"])
        self.assertEqual(ready["controlEpoch"], 0)
        self.assertEqual(ready["computerId"], C)
        self.assertFalse(ready["capabilities"]["drag"])
        return ready

    def _commit(self, phone, other=None):
        frames = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        self.assertFalse(self.service.book.accepts_input(phone.phone, C, commit["controlEpoch"]))
        self.assertFalse(self.service.snapshot().success)
        ready = phone.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        result = next(frame for frame in ready if frame["type"] == "control_result")
        self.assertEqual(result["result"], "committed")
        self.assertTrue(result["active"])
        self.assertTrue(self.service.book.accepts_input(phone.phone, C, commit["controlEpoch"]))
        surface = self.service.snapshot()
        self.assertTrue(surface.success)
        self.assertIn(self.service.names[phone.phone], surface.headline_zh)
        if other is not None:
            self.assertFalse(self.service.book.accepts_input(other.phone, C, commit["controlEpoch"]))
        return commit

    def test_idle_takeover_busy_outcomes_and_unique_input(self):
        self._ready(self.phone_a)
        self._ready(self.phone_b)
        self.assertIsNone(self.service.book.computers[C].active_peer)
        first = self._commit(self.phone_a, self.phone_b)
        self.phone_a.send("action", id="pointer.click.left", controlEpoch=first["controlEpoch"])
        self.assertEqual(self.backend.calls, [("action", "pointer.click.left")])
        denied = self.phone_b.send("move", dx=1, dy=0, controlEpoch=first["controlEpoch"])
        self.assertEqual(denied[-1]["code"], "stale_control")
        self.assertEqual(self.backend.calls, [("action", "pointer.click.left")])

        request = rid()
        pending = self.phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.assertEqual(next(frame["result"] for frame in pending if frame["type"] == "control_pending"), "awaiting_confirm")
        surface = self.service.snapshot()
        self.assertEqual(surface.phase, "awaiting_confirm")
        self.assertFalse(surface.success)
        self.assertIn("原控制", surface.headline_zh)
        self.phone_a.send("scroll", dx=0, dy=1, controlEpoch=first["controlEpoch"])
        self.assertIn(("scroll", 0, 1), self.backend.calls)

        self.service.local_decision(request, "reject")
        self.assertEqual(self.service.book.computers[C].active_peer, A)
        self.assertIn("已拒绝", self.service.snapshot().headline_zh)
        self.assertFalse(self.service.snapshot().success)

        again = rid()
        self.phone_b.send(
            "control_request", requestId=again, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.phone_b.send("control_decision", requestId=again, decision="cancel")
        self.assertEqual(self.service.book.computers[C].active_peer, A)
        self.assertIn("取消", self.service.snapshot().headline_zh)

        third = rid()
        self.phone_b.send(
            "control_request", requestId=third, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        for _ in range(20):
            self.now[0] += 1
            self.phone_a.send("ping")
            self.phone_b.send("ping")
        self.service.tick()
        self.assertEqual(self.service.book.requests[third].state.value, "expired")
        self.assertEqual(self.service.book.computers[C].active_peer, A)
        self.assertIn("超时", self.service.snapshot().headline_zh)

        fourth = rid()
        self.phone_b.send(
            "control_request", requestId=fourth, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.service.local_decision(fourth, "accept")
        self.assertIsNone(self.service.book.computers[C].active_peer)
        self.assertFalse(self.service.snapshot().success)
        self.phone_a.send("action", id="keyboard.enter", controlEpoch=first["controlEpoch"])
        self.assertNotIn(("action", "keyboard.enter"), self.backend.calls)
        for _ in range(3):
            self.now[0] += 1
            self.phone_a.send("ping")
            self.phone_b.send("ping")
        self.service.tick()
        self.assertEqual(self.service.book.requests[fourth].state.value, "failed")
        self.assertEqual(self.service.book.requests[fourth].code, "handoff_failed")
        self.assertIsNone(self.service.book.computers[C].active_peer)
        self.assertFalse(self.service.snapshot().success)
        self.assertIn("待机", self.service.snapshot().headline_zh)

        owned = self._commit(self.phone_b)
        self.phone_b.send("move", dx=2, dy=0, controlEpoch=owned["controlEpoch"])
        self.phone_a.send("move", dx=9, dy=0, controlEpoch=first["controlEpoch"])
        self.assertIn(("move", 2, 0), self.backend.calls)
        self.assertNotIn(("move", 9, 0), self.backend.calls)

    def test_revoke_ack_is_required_and_drag_stays_closed(self):
        self._ready(self.phone_a)
        self._ready(self.phone_b)
        first = self._commit(self.phone_a)
        request = rid()
        self.phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.service.local_decision(request, "accept")
        revoke = next(frame for frame in self.phone_a.drain() if frame["type"] == "control_revoke")
        self.assertNotEqual(self.service.book.requests[request].state.value, "committed")
        self.phone_a.send(
            "control_revoke_ack", requestId=request, controlEpoch=revoke["controlEpoch"],
            connectionId=revoke["connectionId"], invalidated=True,
        )
        commit = next(frame for frame in self.phone_b.drain() if frame["type"] == "control_commit")
        self.assertFalse(self.service.book.accepts_input(B, C, commit["controlEpoch"]))
        self.phone_b.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        self.assertTrue(self.service.book.accepts_input(B, C, commit["controlEpoch"]))
        self.assertFalse(self.service.book.accepts_input(A, C, first["controlEpoch"]))
        late = self.phone_a.send(
            "control_ready", requestId=request, controlEpoch=first["controlEpoch"],
        )
        self.assertEqual(late[-1]["code"], "state_changed")
        self.assertEqual(self.service.book.computers[C].active_peer, B)
        before = len(self.backend.calls)
        drag = self.phone_b.send("drag", enabled=True, controlEpoch=commit["controlEpoch"])
        self.assertEqual(drag[-1]["code"], "capability_insufficient")
        self.assertEqual(len(self.backend.calls), before)
        self.assertFalse(any(call[0] == "button" for call in self.backend.calls))

    def test_voice_stop_is_not_external_completion(self):
        self._ready(self.phone_a)
        self._ready(self.phone_b)
        first = self._commit(self.phone_a)
        self.phone_a.send("voice_start", request="rec-1", controlEpoch=first["controlEpoch"])
        self.assertEqual(self.voice.events[0][0], "begin")
        request = rid()
        self.phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.service.local_decision(request, "accept")
        self.assertEqual(self.service.book.requests[request].state.value, "awaiting_barrier")
        self.assertEqual(self.service.book.computers[C].active_peer, A)
        self.phone_a.send("voice_end", request="rec-1", controlEpoch=first["controlEpoch"])
        self.assertEqual(self.service.book.requests[request].state.value, "awaiting_barrier")
        self.assertTrue(self.service.book.accepts_input(A, C, first["controlEpoch"]))
        self.now[0] += 3
        self.service.tick()
        failed = self.service.book.requests[request]
        self.assertEqual(failed.state.value, "failed")
        self.assertEqual(failed.code, "voice_barrier_unconfirmed")
        self.assertEqual(self.service.book.computers[C].active_peer, A)

    def test_stale_epoch_between_queue_and_execute(self):
        self._ready(self.phone_a)
        commit = self._commit(self.phone_a)
        message = {"v": 2, "type": "action", "id": "keyboard.tab", "controlEpoch": commit["controlEpoch"]}
        self.assertIsNone(self.service.stage(self.phone_a.session.link, message))
        self.service.book.release_generation(
            A, C, commit["controlEpoch"], self.service.book.phones[A].connection_id,
        )
        self.assertEqual(self.service.perform(), "stale_control")
        self.assertFalse(any(call[0] == "action" and call[1] == "keyboard.tab" for call in self.backend.calls))

    def test_unknown_frame_does_not_drop_the_other_phone(self):
        self._ready(self.phone_a)
        self._ready(self.phone_b)
        unknown = self.phone_a.send("made_up")
        self.assertEqual(unknown[-1]["code"], "unknown_type")
        pong = self.phone_b.send("ping")
        self.assertEqual(pong[-1]["type"], "pong")

    def test_capacity_keeps_the_active_phone(self):
        self._ready(self.phone_a)
        owned = self._commit(self.phone_a)
        extras = []
        for index in range(7):
            phone = f"{index + 1:012X}"
            self.grants.approve(phone)
            peer = Peer(self.server, phone)
            self._ready(peer)
            extras.append(peer)
        ninth = "999999999999"
        self.grants.approve(ninth)
        peer = Peer(self.server, ninth)
        peer.up.sendall(encode({
            "v": 2, "type": "hello", "role": "phone", "proto": 1,
            "capabilities": {"multi_online": True, "control_handoff": True, "control_epoch": True},
        }))
        peer.session.pump()
        denied = peer.drain()
        self.assertEqual(denied[-1]["type"], "denied")
        self.assertEqual(denied[-1]["code"], "capacity_exceeded")
        self.assertTrue(self.service.book.accepts_input(A, C, owned["controlEpoch"]))

    def test_pause_timeout_and_physical_confirm_need_display_and_consumption(self):
        self._ready(self.phone_a)
        self._ready(self.phone_b)
        self._commit(self.phone_a)
        request = rid()
        self.phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.service.observe_physical(r"\\hid\\rc003", 4, True)
        self.service.offer_consumed_hid(
            device_id=r"\\hid\\rc003", generation=4, button="ok", pressed=True, consumed=True,
        )
        self.assertIsNone(self.service._confirm or None)
        self.assertEqual(self.service.book.requests[request].state.value, "awaiting_confirm")
        self.service.note_shown(True)
        self.service.offer_consumed_hid(
            device_id=r"\\hid\\other", generation=4, button="ok", pressed=False, consumed=True,
        )
        self.assertEqual(self.service.book.requests[request].state.value, "awaiting_confirm")
        for pressed in (True, False, True, False):
            self.service.offer_consumed_hid(
                device_id=r"\\hid\\rc003", generation=4, button="ok", pressed=pressed, consumed=True,
            )
        self.assertNotEqual(self.service.book.requests[request].state.value, "awaiting_confirm")
        self.service.set_admission("paused")
        self.assertEqual(self.service.book.computers[C].admission, "paused")


class TwoComputersRewrittenTests(unittest.TestCase):
    def setUp(self):
        self.now = [80.0]
        self.grants = Grants()
        self.grants.approve(A)
        self.grants.approve(B)
        self.left_backend = Backend()
        self.right_backend = Backend()
        self.left = ControlService(
            self.grants, self.left_backend, "010101010101", clock=lambda: self.now[0], drag_available=False,
        )
        self.right = ControlService(
            self.grants, self.right_backend, "020202020202", clock=lambda: self.now[0],
            book=self.left.book, drag_available=False,
        )
        self.left.book.establish = lambda *a, **k: (_ for _ in ()).throw(AssertionError("establish"))
        self.a_left = Peer(ServerV2(self.left), A)
        self.b_left = Peer(ServerV2(self.left), B)
        self.a_right = Peer(ServerV2(self.right), A)
        self.b_right = Peer(ServerV2(self.right), B)
        for peer in (self.a_left, self.b_left, self.a_right, self.b_right):
            peer.hello()

    def _own(self, phone):
        frames = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        return commit

    def test_busy_pairs_do_not_cross_commit(self):
        left = self._own(self.a_left)
        right = self._own(self.b_right)
        first = rid()
        second = rid()
        self.a_right.send(
            "control_request", requestId=first, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.b_left.send(
            "control_request", requestId=second, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.assertEqual(self.left.book.requests[first].state.value, "superseded")
        self.assertEqual(self.left.book.requests[second].state.value, "awaiting_confirm")
        self.assertEqual(self.left.book.computers["010101010101"].active_peer, A)
        self.assertEqual(self.left.book.computers["020202020202"].active_peer, B)
        self.assertTrue(self.left.book.accepts_input(A, "010101010101", left["controlEpoch"]))
        self.assertTrue(self.right.book.accepts_input(B, "020202020202", right["controlEpoch"]))
        self.left.local_decision(second, "reject")
        self.assertEqual(self.left.book.computers["010101010101"].active_peer, A)
        self.assertEqual(self.left.book.computers["020202020202"].active_peer, B)
        late = self.right.local_decision(first, "accept")
        self.assertFalse(late.success)
        self.assertEqual(self.left.book.computers["010101010101"].active_peer, A)
        self.assertEqual(self.left.book.computers["020202020202"].active_peer, B)


class SharedSlotTests(unittest.TestCase):
    def test_v1_claim_stops_when_a_v2_socket_is_open(self):
        grants = Grants()
        grants.approve(A)
        grants.approve(B)
        service = ControlService(grants, Backend(), C, drag_available=False)
        claimed = service.attach_v1(A)
        self.assertTrue(claimed["active"])
        self.assertEqual(service.allow_v1_execute(A, "action"), None)
        peer = Peer(ServerV2(service), B)
        peer.hello()
        self.assertIsNone(service.book.computers[C].active_peer)
        self.assertEqual(service.allow_v1_execute(A, "action"), "upgrade_required")
        self.assertEqual(service.allow_v1_execute(A, "drag"), "upgrade_required")

    def test_a_blocked_peer_does_not_stop_the_other(self):
        grants = Grants()
        grants.approve(A)
        grants.approve(B)
        service = ControlService(grants, Backend(), C, drag_available=False)
        server = ServerV2(service)
        slow = Peer(server, A)
        other = Peer(server, B)
        gate = threading.Event()
        slow.up.block = gate
        started = threading.Event()

        def blocked():
            started.set()
            slow.session.pump()

        thread = threading.Thread(target=blocked)
        thread.start()
        self.assertTrue(started.wait(1))
        other.hello()
        pong = other.send("ping")
        self.assertEqual(pong[-1]["type"], "pong")
        gate.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())


class ReviewBoundaryTests(unittest.TestCase):
    def _service(self):
        self.now = [2_000.0]
        grants = Grants()
        grants.approve(A)
        grants.approve(B)
        backend = Backend()
        voice = Voice()
        service = ControlService(
            grants, backend, C, clock=lambda: self.now[0], drag_available=False, voice=voice,
        )
        service.book.establish = lambda *a, **k: (_ for _ in ()).throw(AssertionError("establish"))
        return service, grants, backend, voice

    def test_v2_profile_edit_stays_on_the_authenticated_link_and_guarded_action(self):
        from pathlib import Path
        from motedeck.mobile_controller.windows.devices import DeviceRegistry

        with tempfile.TemporaryDirectory() as folder:
            devices = DeviceRegistry(Path(folder) / "devices.json")
            for address in (A, B):
                devices.observe(address)
                devices.approve(address)
            backend = Backend()
            service = ControlService(devices, backend, C, clock=lambda: 2000.0)
            server = ServerV2(service, clock=lambda: 2000.0)
            active = Peer(server, A)
            viewed = Peer(server, B)
            active.hello()
            ready = next(frame for frame in viewed.hello() if frame["type"] == "ready")
            self.assertIs(ready["capabilities"]["config_profile"], True)
            request = rid()
            opened = active.send("control_request", requestId=request, receiverState="idle", controlEpoch=0, admissionVersion=1)
            epoch = next(frame["controlEpoch"] for frame in opened if frame["type"] == "control_commit")
            active.send("control_ready", requestId=request, controlEpoch=epoch)
            mapping = {"keyboard.copy": "keyboard.paste"}
            result = viewed.send("config_update", revision=0, bindings=mapping)[-1]
            self.assertEqual(result["profile"], {"revision": 1, "bindings": mapping})
            self.assertTrue(result["updated"])
            self.assertEqual(service.snapshot().active_phone, A)
            conflict = viewed.send("config_update", revision=0, bindings={})[-1]
            self.assertEqual(conflict["code"], "profile_conflict")
            self.assertFalse(conflict["updated"])
            self.assertEqual(conflict["profile"], result["profile"])

            self.assertEqual(active.send("config_get")[-1]["profile"], {"revision": 0, "bindings": {}})
            active.send("action", id="keyboard.copy", expected="keyboard.copy", controlEpoch=epoch)
            self.assertEqual(backend.calls[-1], ("action", "keyboard.copy"))
            active.send("config_update", revision=0, bindings=mapping)
            blocked = active.send("action", id="keyboard.copy", expected="keyboard.copy", controlEpoch=epoch)
            self.assertEqual(blocked[-1]["code"], "action_mapping_changed")
            self.assertEqual(backend.calls[-1], ("action", "keyboard.copy"))
            active.send("action", id="keyboard.copy", controlEpoch=epoch)
            self.assertEqual(backend.calls[-1], ("action", "keyboard.paste"))

    def test_manual_stop_gates_input_until_exact_revoke_and_cleanup(self):
        service, _grants, backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        old = Peer(server, A)
        other = Peer(server, B)
        old.hello()
        other.hello()
        request = rid()
        opened = old.send("control_request", requestId=request, receiverState="idle", controlEpoch=0, admissionVersion=1)
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        epoch = commit["controlEpoch"]
        old.send("control_ready", requestId=request, controlEpoch=epoch)
        self.assertTrue(service.can_end_current_control())
        self.assertTrue(service.end_current_control())
        revoke = next(frame for frame in old.drain() if frame["type"] == "control_revoke")
        self.assertEqual(service.snapshot().phase, "stopping_control")
        rejected = old.send("action", id="keyboard.enter", controlEpoch=epoch)
        self.assertTrue(any(frame.get("code") == "stale_control" for frame in rejected))
        self.assertNotIn(("action", "keyboard.enter"), backend.calls)
        premature = other.send(
            "control_request", requestId=rid(), receiverState="busy", controlEpoch=0, admissionVersion=1,
        )
        self.assertTrue(any(frame.get("code") == "transaction_busy" for frame in premature))
        old.send(
            "control_revoke_ack", requestId=revoke["requestId"], controlEpoch=epoch,
            connectionId="wrong-generation", invalidated=True,
        )
        self.assertEqual(service.snapshot().phase, "stopping_control")
        old.send(
            "control_revoke_ack", requestId=revoke["requestId"], controlEpoch=epoch,
            connectionId=revoke["connectionId"], invalidated=True,
        )
        self.assertIsNone(service.snapshot().active_phone)
        self.assertEqual(service.snapshot().admission, "accepting")
        self.assertTrue(any(frame["type"] == "pong" for frame in old.send("ping")))
        self.assertTrue(any(frame["type"] == "pong" for frame in other.send("ping")))

    def test_computer_offer_waits_for_the_exact_phone_and_keeps_old_input(self):
        service, _grants, backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        old = Peer(server, A)
        target = Peer(server, B)
        old.hello()
        target.hello(capabilities={
            "multi_online": True, "control_handoff": True, "control_epoch": True,
            "computer_initiated_control": True,
        })
        opened = old.send("control_request", requestId=rid(), receiverState="idle", controlEpoch=0, admissionVersion=1)
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        epoch = commit["controlEpoch"]
        old.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)
        self.assertEqual(service.snapshot().active_phone, A)
        self.assertFalse(service.can_request_phone(A))
        self.assertTrue(service.can_request_phone(B))

        request = rid()
        self.assertEqual(service.request_phone(B, request).phase, "waiting_phone")
        offer = next(frame for frame in target.drain() if frame["type"] == "control_request")
        self.assertEqual((offer["requestId"], offer["receiverState"]), (request, "busy"))
        rejected = old.send("control_decision", requestId=request, decision="accept")
        self.assertTrue(any(frame.get("code") == "state_changed" for frame in rejected))
        old.send("action", id="keyboard.enter", controlEpoch=epoch)
        self.assertIn(("action", "keyboard.enter"), backend.calls)
        result = target.send("control_decision", requestId=request, decision="reject")
        self.assertTrue(any(frame.get("result") == "rejected" for frame in result))
        self.assertEqual(service.snapshot().active_phone, A)

        next_request = rid()
        service.request_phone(B, next_request)
        target.drain()
        target.send("control_decision", requestId=next_request, decision="accept")
        revoke = next(frame for frame in old.drain() if frame["type"] == "control_revoke")
        self.assertEqual(revoke["requestId"], next_request)
        self.assertIsNone(service.snapshot().active_phone)
        self.assertTrue(any(
            frame.get("code") == "stale_control"
            for frame in target.send("action", id="keyboard.escape", controlEpoch=epoch)
        ))
        old.send(
            "control_revoke_ack", requestId=next_request, controlEpoch=epoch,
            connectionId=revoke["connectionId"], invalidated=True,
        )
        new = next(frame for frame in target.drain() if frame["type"] == "control_commit")
        target.send("control_ready", requestId=next_request, controlEpoch=new["controlEpoch"])
        self.assertEqual(service.snapshot().active_phone, B)

    def test_repeated_computer_offer_projects_the_original_deadline_once(self):
        for offset in (-0.001, 0, 0.001):
            with self.subTest(offset=offset):
                service, _grants, backend, voice = self._service()
                server = ServerV2(service, clock=lambda: self.now[0])
                owner = Peer(server, A)
                target = Peer(server, B)
                owner.hello()
                target.hello(capabilities={
                    "multi_online": True, "control_handoff": True, "control_epoch": True,
                    "computer_initiated_control": True,
                })
                opened = owner.send(
                    "control_request", requestId=rid(), receiverState="idle",
                    controlEpoch=0, admissionVersion=1,
                )
                commit = next(frame for frame in opened if frame["type"] == "control_commit")
                epoch = commit["controlEpoch"]
                owner.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)
                owner.send("voice_start", request="current-recording", controlEpoch=epoch)
                connection_id = owner.session.link.control_connection_id
                job = owner.session.link.voice_job
                self.assertIsNotNone(job)

                original, repeated = rid(), rid()
                waiting = service.request_phone(B, original)
                offer = next(frame for frame in target.drain() if frame["type"] == "control_request")
                self.assertEqual(offer["requestId"], original)
                original_request = service.book.requests[original]
                deadline = original_request.deadline
                while self.now[0] < deadline - 1:
                    self.now[0] += 1
                    owner.send("ping")
                    target.send("ping")

                # No additional inbound frame or deadline pump may settle the request first.
                self.now[0] = deadline + offset
                result = service.request_phone(B, repeated)
                self.assertNotIn(repeated, service.book.requests)
                self.assertEqual(result.request_id, original)
                self.assertEqual(result.display_generation, waiting.display_generation)
                self.assertEqual((result.active_phone, result.active_epoch), (A, epoch))
                self.assertEqual(original_request.deadline, deadline)
                control_frames = [msg for msg in target.drain() if msg["type"].startswith("control_")]
                if offset < 0:
                    self.assertEqual(result.phase, "waiting_phone")
                    self.assertFalse(control_frames)
                else:
                    self.assertEqual(original_request.state.value, "expired")
                    self.assertEqual(result.phase, "expired")
                    self.assertTrue(result.kept_previous)
                    self.assertEqual(
                        [(msg["type"], msg["requestId"], msg["result"], msg["controlEpoch"],
                          msg["active"], msg["session"]) for msg in control_frames],
                        [("control_result", original, "expired", 0, False, target.token)],
                    )
                    service.tick()
                    self.assertEqual(service.request_phone(B, original), result)
                    late = target.send("control_decision", requestId=original, decision="accept")
                    self.assertTrue(any(msg.get("code") == "state_changed" for msg in late))
                    self.assertFalse(any(msg["type"].startswith("control_") for msg in late))

                self.assertIs(owner.session.link.voice_job, job)
                self.assertEqual(owner.session.link.control_connection_id, connection_id)
                owner.send("voice_data", request="current-recording", pcm="AQA=", controlEpoch=epoch)
                self.assertEqual([event[0] for event in voice.events], ["begin", "write"])
                owner.send("move", dx=2, dy=0, controlEpoch=epoch)
                self.assertEqual(backend.calls, [("move", 2, 0)])

    def test_retarget_cancel_and_retry_computer_offer_keep_request_identity(self):
        service, grants, _backend, _voice = self._service()
        grants.approve(D)
        server = ServerV2(service, clock=lambda: self.now[0])
        first, second = Peer(server, B), Peer(server, D)
        for peer in (first, second):
            peer.hello(capabilities={
                "multi_online": True, "control_handoff": True, "control_epoch": True,
                "computer_initiated_control": True,
            })
        old, replacement, retry = rid(), rid(), rid()
        service.request_phone(B, old)
        first.drain()
        self.assertEqual(service.request_phone(D, replacement).request_id, replacement)
        self.assertEqual(service.book.requests[old].state.value, "superseded")
        offer = next(msg for msg in second.drain() if msg["type"] == "control_request")
        self.assertEqual((offer["requestId"], offer["receiverState"]), (replacement, "idle"))
        for peer, request in ((first, old), (first, replacement)):
            late = peer.send("control_decision", requestId=request, decision="accept")
            self.assertTrue(any(msg.get("code") == "state_changed" for msg in late))
            self.assertEqual(service.snapshot().request_id, replacement)
        self.assertEqual(service.local_decision(replacement, "cancel").phase, "cancelled")
        self.assertTrue(any(msg.get("result") == "cancelled" for msg in second.drain()))

        self.assertEqual(service.request_phone(D, retry).request_id, retry)
        second.drain()
        late = second.send("control_decision", requestId=replacement, decision="accept")
        self.assertTrue(any(msg.get("code") == "state_changed" for msg in late))
        self.assertIsNone(service.snapshot().active_phone)
        accepted = second.send("control_decision", requestId=retry, decision="accept")
        commit = next(msg for msg in accepted if msg["type"] == "control_commit")
        self.assertEqual(commit["requestId"], retry)
        self.assertIsNone(service.snapshot().active_phone)
        second.send("control_ready", requestId=retry, controlEpoch=commit["controlEpoch"])
        self.assertEqual(service.snapshot().active_phone, D)

    def test_voice_request_limit_keeps_existing_control_and_deduplication(self):
        service, _grants, backend, _voice = self._service()
        phone = Peer(ServerV2(service, clock=lambda: self.now[0]), A)
        phone.hello()
        opened = phone.send("control_request", requestId=rid(), receiverState="idle", controlEpoch=0, admissionVersion=1)
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        epoch = commit["controlEpoch"]
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)
        link = phone.session.link
        link.used_voice_requests.update(f"used-{i}" for i in range(4095))
        reused = phone.send("voice_start", request="used-0", controlEpoch=epoch)
        self.assertEqual(reused[-1]["code"], "voice_request_reused")
        accepted = phone.send("voice_start", request="at-limit", controlEpoch=epoch)
        self.assertTrue(any(frame["type"] == "voice_ready" for frame in accepted))
        phone.send("voice_cancel", request="at-limit", controlEpoch=epoch)
        refused = phone.send("voice_start", request="over-limit", controlEpoch=epoch)
        self.assertEqual(refused[-1]["code"], "voice_request_limit")
        self.assertEqual(len(link.used_voice_requests), 4096)
        phone.send("move", dx=1, dy=0, controlEpoch=epoch)
        self.assertIn(("move", 1, 0), backend.calls)

    def test_stale_idle_request_gets_its_own_terminal_result(self):
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        first, second = Peer(server, A), Peer(server, B)
        first.hello()
        second.hello()
        request = rid()
        opened = first.send("control_request", requestId=request, receiverState="idle", controlEpoch=0, admissionVersion=1)
        epoch = next(frame["controlEpoch"] for frame in opened if frame["type"] == "control_commit")
        first.send("control_ready", requestId=request, controlEpoch=epoch)
        late = rid()
        reply = second.send("control_request", requestId=late, receiverState="idle", controlEpoch=0, admissionVersion=1)
        self.assertIn(
            (late, "failed", "state_changed"),
            [(msg.get("requestId"), msg.get("result"), msg.get("code")) for msg in reply
             if msg["type"] == "control_result"],
        )
        self.assertEqual(service.snapshot().active_phone, A)

    def test_grant_is_rechecked_at_the_actual_motion_submit(self):
        class AtomicGrants(Grants):
            revoke_before_submit = False

            def execute_input(self, phone_id, grant, operation):
                if self.revoke_before_submit:
                    self.revoke(phone_id)
                if self.lease(phone_id) != grant:
                    raise PermissionError("device_state")
                return operation()

        grants = AtomicGrants()
        grants.approve(A)
        backend = Backend()
        service = ControlService(grants, backend, C, clock=lambda: 2000.0)
        phone = Peer(ServerV2(service, clock=lambda: 2000.0), A)
        phone.hello()
        request = rid()
        opened = phone.send("control_request", requestId=request, receiverState="idle", controlEpoch=0, admissionVersion=1)
        epoch = next(frame["controlEpoch"] for frame in opened if frame["type"] == "control_commit")
        phone.send("control_ready", requestId=request, controlEpoch=epoch)
        phone.send("move", dx=2, dy=0, controlEpoch=epoch)
        self.assertEqual(backend.calls, [("move", 2, 0)])
        grants.revoke_before_submit = True
        refused = phone.send("move", dx=3, dy=0, controlEpoch=epoch)
        self.assertTrue(any(msg.get("code") == "unauthorized" for msg in refused))
        self.assertEqual(backend.calls, [("move", 2, 0)])

    def test_retired_links_and_terminal_request_history_stay_bounded(self):
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        old = Peer(server, A)
        old.hello()
        request = rid()
        opened = old.send("control_request", requestId=request, receiverState="idle", controlEpoch=0, admissionVersion=1)
        epoch = next(frame["controlEpoch"] for frame in opened if frame["type"] == "control_commit")
        old.send("control_ready", requestId=request, controlEpoch=epoch)

        for _ in range(100):
            retired = Peer(server, B)
            retired.hello()
            retired.session.close()
            service.pump_deadlines()
            self.assertEqual(list(service.links), [old.session.link.socket_id])
        phone = Peer(server, B)
        phone.hello()
        requests = [rid() for _ in range(70)]
        for request in requests:
            phone.send("control_request", requestId=request, receiverState="busy", controlEpoch=0, admissionVersion=1)
            service.local_decision(request, "reject")
        first = requests[0]
        self.assertNotIn(first, service.book.requests)
        self.assertNotIn(first, service._captured)
        self.assertNotIn(first, service._socket_for)
        self.assertIn(first, phone.session.link.used_control_requests)
        replay = phone.send("control_request", requestId=first, receiverState="busy", controlEpoch=0, admissionVersion=1)
        self.assertTrue(any(frame.get("code") == "request_expired" for frame in replay))
        self.assertNotIn(first, service.book.requests)
        self.assertEqual(service.snapshot().active_phone, A)

    def test_same_connection_advertises_capability_changes_without_reassignment(self):
        service, _grants, _backend, voice = self._service()
        voice.available = False
        phone = Peer(ServerV2(service, clock=lambda: self.now[0]), A)
        ready = next(frame for frame in phone.hello() if frame["type"] == "ready")
        self.assertFalse(ready["capabilities"]["voice"])
        for available in (True, False):
            voice.available = available
            frames = phone.send("ping")
            self.assertEqual([frame["type"] for frame in frames], ["pong", "snapshot"])
            self.assertEqual(frames[-1]["session"], ready["session"])
            self.assertIs(frames[-1]["capabilities"]["voice"], available)
            self.assertFalse(frames[-1]["active"])
            self.assertEqual([frame["type"] for frame in phone.send("ping")], ["pong"])
        snapshot = phone.send("control_sync")[-1]
        self.assertFalse(snapshot["capabilities"]["voice"])

    def test_pings_do_not_keep_a_confirm_alive_and_a_late_action_does_not_renew(self):
        service, _grants, backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        phone_a = Peer(server, A)
        phone_b = Peer(server, B)
        phone_a.hello()
        phone_b.hello()
        frames = phone_a.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        self.assertTrue(any(frame["type"] == "control_ready" for frame in frames))
        phone_a.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        request = rid()
        phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        for _ in range(20):
            self.now[0] += 1
            phone_a.send("ping")
            phone_b.send("ping")
        self.assertEqual(service.book.requests[request].state.value, "expired")
        self.assertFalse(phone_b.session._closed)
        self.now[0] += 2
        phone_b.send("action", id="keyboard.enter", controlEpoch=1)
        self.assertTrue(phone_b.session.link.closed)
        self.assertFalse(any(call[1] == "keyboard.enter" for call in backend.calls))

    def test_a_blocked_write_does_not_stop_b(self):
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        phone_a = Peer(server, A)
        phone_b = Peer(server, B)
        phone_a.hello()
        phone_b.hello()
        entered = threading.Event()
        release = threading.Event()

        def slow(data):
            entered.set()
            self.assertTrue(release.wait(2))

        phone_a.down.sendall = slow
        worker = threading.Thread(target=lambda: phone_a.send("ping"))
        worker.start()
        self.assertTrue(entered.wait(1))
        pong = phone_b.send("ping")
        self.assertEqual(pong[-1]["type"], "pong")
        release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())

    def test_old_ready_cannot_grant_the_replacement_socket(self):
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        first = Peer(server, A)
        first.hello()
        frames = first.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        replacement = Peer(server, A)
        replacement.hello()
        self.assertFalse(replacement.session.link.control_epoch)
        with self.assertRaises(OSError):
            first.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        self.assertFalse(service.book.accepts_input(A, C, commit["controlEpoch"]))
        self.assertEqual(replacement.session.link.control_epoch, 0)

    def test_stale_observation_is_rejected(self):
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        phone = Peer(server, A)
        phone.hello()
        denied = phone.send(
            "control_request", requestId=rid(), receiverState="busy",
            controlEpoch=4, admissionVersion=1,
        )
        self.assertEqual(denied[-1]["code"], "state_changed")
        self.assertIsNone(service.book.computers[C].active_peer)

    def test_two_books_exchange_ready_and_revoke_without_a_shared_book(self):
        now = [300.0]
        grants = Grants()
        grants.approve(A)
        left = ControlService(grants, Backend(), "010101010101", clock=lambda: now[0], drag_available=False, voice=Voice())
        right = ControlService(grants, Backend(), "020202020202", clock=lambda: now[0], drag_available=False, voice=Voice())
        self.assertIsNot(left.book, right.book)
        a_left = Peer(ServerV2(left), A)
        a_right = Peer(ServerV2(right), A)
        a_left.hello()
        a_right.hello()
        opened = a_left.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        self.assertTrue(any(frame["type"] == "control_ready" for frame in opened))
        a_left.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        self.assertEqual(left.book.computers["010101010101"].active_peer, A)
        move = a_right.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        new_commit = next(frame for frame in move if frame["type"] == "control_commit")
        a_right.send("control_ready", requestId=new_commit["requestId"], controlEpoch=new_commit["controlEpoch"])
        self.assertTrue(right.book.accepts_input(A, "020202020202", new_commit["controlEpoch"]))
        released = a_left.send(
            "control_revoke", requestId=rid(), controlEpoch=commit["controlEpoch"],
            connectionId=left.book.phones[A].connection_id, computerId="010101010101",
        )
        self.assertTrue(any(frame.get("invalidated") is True for frame in released if frame["type"] == "control_revoke_ack"))
        self.assertIsNone(left.book.computers["010101010101"].active_peer)
        self.assertFalse(left.book.accepts_input(A, "010101010101", commit["controlEpoch"]))

    def test_failed_voice_begin_does_not_leave_a_hold_and_start_is_not_enough(self):
        service, _grants, _backend, voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        phone = Peer(server, A)
        phone.hello()
        frames = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])

        class StartOnly:
            def start(self, *args, **kwargs):
                raise AssertionError("start alias")

        service.voice = StartOnly()
        denied = phone.send("voice_start", request="rec-1", controlEpoch=commit["controlEpoch"])
        self.assertEqual(denied[-1]["code"], "voice_unavailable")
        self.assertEqual(service.book.voice_holds, {})

        def fail_begin(*_args, **_kwargs):
            raise RuntimeError("no input")

        voice.begin = fail_begin
        service.voice = voice
        failed = phone.send("voice_start", request="rec-2", controlEpoch=commit["controlEpoch"])
        self.assertEqual(failed[-1]["code"], "voice_unavailable_or_busy")
        self.assertEqual(service.book.voice_holds, {})

    def test_unstarted_dictation_job_is_not_kept_as_a_barrier(self):
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        phone = Peer(server, A)
        phone.hello()
        frames = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])

        class Job:
            def __init__(self):
                self.closed = threading.Event()
                self.recording = False
                self.capture_started = False

            def end(self, *, cancel):
                return None

        class Dictation:
            def begin(self, source, profile, admitted, *, streaming=False):
                return Job()

        service.voice = Dictation()
        phone.send("voice_start", request="rec-3", controlEpoch=commit["controlEpoch"])
        service.pump_deadlines()
        self.assertTrue(service.book.voice_holds)
        service._voice_bindings[A].job.closed.set()
        service.pump_deadlines()
        self.assertEqual(service.book.voice_holds, {})

    def test_voice_start_uses_phone_dictation_begin(self):
        import tempfile
        from pathlib import Path
        from motedeck.mobile_controller.windows.voice import PhoneDictation

        seen = []

        class Factory:
            def __call__(self, root, profile, allowed):
                seen.append(profile)
                raise RuntimeError("stop-before-audio")

        service, _grants, _backend, _voice = self._service()
        service.voice = PhoneDictation(Path(tempfile.mkdtemp()), session_factory=Factory())
        server = ServerV2(service, clock=lambda: self.now[0])
        phone = Peer(server, A)
        phone.hello()
        frames = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        phone.send("voice_start", request="rec-live", controlEpoch=commit["controlEpoch"])
        job = service.voice._job
        self.assertIsNotNone(job)
        job.thread.join(1)
        self.assertIn("current", seen)

    def test_old_button_cannot_approve_the_next_request(self):
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        phone_a = Peer(server, A)
        phone_b = Peer(server, B)
        phone_a.hello()
        phone_b.hello()
        frames = phone_a.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        phone_a.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        first = rid()
        phone_b.send(
            "control_request", requestId=first, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        shown = service.snapshot()
        service.note_shown(True, first, shown.display_generation)
        second = rid()
        phone_b.send("control_decision", requestId=first, decision="cancel")
        phone_b.send(
            "control_request", requestId=second, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        service.local_decision(second, "accept", display_generation=shown.display_generation)
        self.assertEqual(service.book.requests[second].state.value, "awaiting_confirm")
        self.assertEqual(service.book.computers[C].active_peer, A)

    def test_rc003_adapter_keeps_the_last_ok_up_in_the_old_context(self):
        from motedeck.mobile_controller.control.rc003_adapter import Rc003ConfirmAdapter

        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        phone_a = Peer(server, A)
        phone_b = Peer(server, B)
        phone_a.hello()
        phone_b.hello()
        frames = phone_a.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        phone_a.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        request = rid()
        phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        values = {"ok": 0.25}
        adapter = Rc003ConfirmAdapter(service, lambda: values["ok"])
        shown = service.snapshot()
        service.observe_physical(r"\\hid\\rc003", 3, True)
        service.note_shown(True, request, shown.display_generation)
        for button, pressed in (("ok", True), ("ok", False), ("ok", True), ("back", True), ("back", False), ("ok", False)):
            self.assertTrue(adapter.edge(
                button, pressed, device_id=r"\\hid\\rc003", generation=3,
                consumed=True, interception_armed=True,
            ))
        self.assertEqual(service.book.requests[request].state.value, "rejected")
        self.assertEqual(service.book.computers[C].active_peer, A)
        values["ok"] = 0.0
        again = rid()
        phone_b.send(
            "control_request", requestId=again, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        service.interval_seconds = 0.0
        shown_again = service.snapshot()
        service.note_shown(True, again, shown_again.display_generation)
        self.assertEqual(service.snapshot().confirm_code, "double_window_zero")
        self.assertEqual(service.book.requests[again].state.value, "awaiting_confirm")

    def test_shared_flush_cannot_claim_a_terminal_hello(self):
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES

        service, _grants, _backend, _voice = self._service()
        hello = {"v": 2, "type": "hello", "role": "phone", "proto": 1,
                 "capabilities": dict(HELLO_CAPABILITIES)}
        accepted = service.accept_hello(A, hello)
        denied = service.accept_hello(D, hello)
        shared, terminal = [], []
        accepted.deliver = shared.append
        denied.deliver = terminal.append
        service.flush_all()
        self.assertEqual(Decoder().feed(shared[0])[0]["type"], "ready")
        self.assertEqual(terminal, [])
        self.assertNotIn(denied.socket_id, service.links)
        service.flush_link(denied)
        self.assertEqual(len(terminal), 1)
        self.assertEqual(Decoder().feed(terminal[0])[0]["code"], "unauthorized")

    def test_denied_hello_is_sent_once_before_close_even_when_writer_has_not_started(self):
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES

        for capabilities, reason in ((dict(HELLO_CAPABILITIES), "unauthorized"),
                                     ({}, "capability_insufficient")):
            with self.subTest(reason=reason):
                service, _grants, _backend, _voice = self._service()
                peer = Peer(ServerV2(service), D)
                peer.up.sendall(encode({"v": 2, "type": "hello", "role": "phone",
                                        "proto": 1, "capabilities": capabilities}))
                # Reproduce a reader that finishes before the writer gets scheduled.
                peer.session._write_queued = lambda: peer.session._local_stop.wait(2)
                peer.session.run()
                self.assertTrue(peer.down.closed)
                self.assertEqual(peer.drain(), [{"v": 2, "type": "denied", "code": reason}])
                self.assertIsNone(service.snapshot().active_phone)

    def test_finished_connections_leave_only_live_sessions_on_the_server(self):
        import gc
        import weakref
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES

        service, _, backend, _ = self._service()
        server = ServerV2(service)
        live = Peer(server, B)
        live.hello()
        retired = []
        for _ in range(3):
            denied = Peer(server, D)
            denied.up.sendall(encode({"v": 2, "type": "hello", "role": "phone",
                                      "proto": 1, "capabilities": dict(HELLO_CAPABILITIES)}))
            denied.session.run()
            self.assertEqual(denied.drain(), [{"v": 2, "type": "denied", "code": "unauthorized"}])
            eof = Peer(server, A)
            eof.up.close()
            eof.session.run()
            normal = Peer(server, A)
            normal.hello()
            normal.session.close()
            normal.session.close()
            retired.extend(weakref.ref(p.session) for p in (denied, eof, normal))
            del denied, eof, normal
        service.pump_deadlines()
        gc.collect()
        self.assertEqual(sum(ref() is not None for ref in retired), 0)
        self.assertEqual(list(server.sessions), [live.session])
        self.assertFalse(live.down.closed)
        self.assertEqual(backend.calls, [])
        server.close()
        self.assertTrue(live.down.closed)
        self.assertFalse(server.sessions)

    def test_listener_backs_off_on_transport_errors_but_not_normal_accept_timeouts(self):
        from unittest.mock import Mock, patch

        service, *_ = self._service()
        server = ServerV2(service)
        server._listener = Mock()
        server._listener.accept.side_effect = [TimeoutError(), OSError("radio unavailable")]
        with patch.object(server._stop, "wait") as wait:
            server._accept_one()
            wait.assert_not_called()
            server._accept_one()
            wait.assert_called_once_with(0.1)

    def test_idle_listener_releases_the_last_session_without_another_accept_or_sweep(self):
        import gc
        import queue
        import socket
        import weakref
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES

        class Listener:
            def __init__(self):
                self.pending = queue.Queue()
                self.accepts = 0

            def listen(self):
                pass

            def accept(self):
                self.accepts += 1
                pair = self.pending.get()
                if pair is None:
                    raise OSError("listener closed")
                return pair

            def close(self):
                self.pending.put(None)

        service, _, backend, _ = self._service()
        listener = Listener()
        server = ServerV2(service)
        original = server.open
        refs = []

        def track(stream, phone):
            session = original(stream, phone)
            refs.append((weakref.ref(session), weakref.ref(stream), weakref.ref(stream.conn)))
            return session

        server.open = track
        server.start(listener)
        try:
            for phone, expected in ((D, "denied"), (A, "ready")):
                with self.subTest(expected=expected):
                    client, remote = socket.socketpair()
                    listener.pending.put((remote, phone))
                    del remote
                    with client:
                        client.settimeout(3)
                        client.sendall(encode({"v": 2, "type": "hello", "role": "phone",
                                               "proto": 1, "capabilities": dict(HELLO_CAPABILITIES)}))
                        decoder = Decoder()
                        frames = []
                        while not frames:
                            data = client.recv(8192)
                            self.assertTrue(data)
                            frames = decoder.feed(data)
                        self.assertEqual(frames[0]["type"], expected)
                    self._wait_until(lambda: listener.accepts > len(refs) and not server.sessions and not any(
                        thread.name == f"buttonpoint-v2-{phone}" for thread in threading.enumerate()
                    ))
                    gc.collect()
                    self.assertTrue(server._thread.is_alive())
                    self.assertTrue(all(ref() is None for ref in refs[-1]))
                    self.assertFalse(service.links)
                    self.assertFalse(backend.calls)
        finally:
            server.close()
            server._thread.join(3)
        self.assertFalse(server._thread.is_alive())

    def test_full_outbound_queue_disconnects_the_owner_and_releases_its_slot(self):
        from motedeck.mobile_controller.windows.control_service import QUEUE_LIMIT

        service, _, backend, _ = self._service()
        server = ServerV2(service)
        peer = Peer(server, A)
        peer.hello()
        request = rid()
        frames = peer.send("control_request", requestId=request, receiverState="idle",
                           controlEpoch=0, admissionVersion=1)
        epoch = next(f["controlEpoch"] for f in frames if f["type"] == "control_commit")
        peer.send("control_ready", requestId=request, controlEpoch=epoch)
        self.assertEqual(service.snapshot().active_phone, A)
        standby = Peer(server, B)
        standby.hello()
        service.flush_all()
        peer.drain()
        # Simulate a writer that cannot drain while the reader still gets pings.
        peer.session.link.writer_active = True
        for _ in range(QUEUE_LIMIT):
            peer.send("ping")
        self.assertEqual(len(peer.session.link.outbound), QUEUE_LIMIT)
        self.assertEqual(service.snapshot().active_phone, A)
        peer.send("ping")
        self.assertTrue(peer.down.closed)
        self.assertNotIn(peer.session, server.sessions)
        self.assertNotIn(peer.session.link.socket_id, service.links)
        self.assertIsNone(service.snapshot().active_phone)
        self.assertFalse(service.book.accepts_input(A, C, epoch))
        self.assertEqual(standby.send("ping")[-1]["type"], "pong")
        self.assertFalse(backend.calls)
        server.close()

    def test_snapshot_overflow_does_not_fill_a_second_queue_with_duplicate_state(self):
        from motedeck.mobile_controller.windows.control_service import QUEUE_LIMIT

        service, _, backend, _ = self._service()
        server = ServerV2(service)
        stalled, other = Peer(server, A), Peer(server, B)
        stalled.hello()
        other.hello()
        service.flush_all()
        for peer, count in ((stalled, QUEUE_LIMIT), (other, QUEUE_LIMIT - 1)):
            peer.drain()
            peer.session.link.writer_active = True
            for _ in range(count):
                peer.send("ping")
        service.set_admission("paused")
        self.assertTrue(stalled.down.closed)
        self.assertFalse(other.down.closed)
        other.session.link.writer_active = False
        service.flush_all()
        updates = [frame for frame in other.drain() if frame["type"] == "snapshot"]
        self.assertEqual([frame["admission"] for frame in updates], ["paused"])
        self.assertFalse(backend.calls)
        server.close()

    def test_replaced_handshake_cannot_deliver_ready_to_the_retired_socket(self):
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES

        service, _, backend, _ = self._service()
        server = ServerV2(service)
        old = Peer(server, A)
        replacement = Peer(server, A)
        accept = service.accept_hello

        def replace_during_hello(*args):
            link = accept(*args)
            service.accept_hello = accept
            replacement.hello()
            return link

        service.accept_hello = replace_during_hello
        old.up.sendall(encode({"v": 2, "type": "hello", "role": "phone",
                               "proto": 1, "capabilities": dict(HELLO_CAPABILITIES)}))
        old.session.pump()
        self.assertTrue(old.down.closed)
        self.assertFalse(old.drain())
        self.assertEqual(replacement.send("ping")[-1]["type"], "pong")
        self.assertFalse(backend.calls)
        server.close()

    def test_service_close_retires_a_pumped_session_without_another_read(self):
        service, _, _, _ = self._service()
        server = ServerV2(service)
        peer = Peer(server, A)
        peer.hello()
        service.close_link(peer.session.link)
        self.assertTrue(peer.down.closed)
        self.assertFalse(server.sessions)

    def test_shutdown_releases_late_accept_and_inflight_handshake(self):
        service, _, _, _ = self._service()
        server = ServerV2(service)
        peer = Peer(server, A)
        accept = service.accept_hello

        def shutdown_during_hello(*args):
            link = accept(*args)
            server.close()
            return link

        service.accept_hello = shutdown_during_hello
        peer.up.sendall(encode({"v": 2, "type": "hello", "role": "phone", "proto": 1,
                                "capabilities": {"multi_online": True, "control_handoff": True,
                                                 "control_epoch": True}}))
        peer.session.pump()
        self.assertTrue(peer.down.closed)
        self.assertTrue(peer.session.link.closed)
        late = Peer(server, B)
        self.assertTrue(late.down.closed)
        self.assertFalse(server.sessions)

    def test_shutdown_during_denied_hello_does_not_write_to_the_closed_stream(self):
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES

        service, _, backend, _ = self._service()
        server = ServerV2(service)
        peer = Peer(server, D)
        accept = service.accept_hello

        def shutdown_during_denial(*args):
            link = accept(*args)
            self.assertTrue(link.closed)
            server.close()
            return link

        service.accept_hello = shutdown_during_denial
        peer.up.sendall(encode({"v": 2, "type": "hello", "role": "phone",
                                "proto": 1, "capabilities": dict(HELLO_CAPABILITIES)}))
        peer.session.pump()
        self.assertTrue(peer.down.closed)
        self.assertEqual(peer.drain(), [])
        self.assertFalse(server.sessions)
        self.assertFalse(service.links)
        self.assertEqual(backend.calls, [])

    def test_hello_returned_by_a_read_after_shutdown_cannot_replace_an_existing_link(self):
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES

        service, _, backend, _ = self._service()
        old = ServerV2(service)
        late = Peer(old, A)
        current = Peer(ServerV2(service), A)
        current.hello()

        def read_during_shutdown(size):
            old.close()
            return encode({"v": 2, "type": "hello", "role": "phone",
                           "proto": 1, "capabilities": dict(HELLO_CAPABILITIES)})

        late.stream.recv = read_during_shutdown
        late.session.pump()
        self.assertTrue(late.down.closed)
        self.assertFalse(current.down.closed)
        self.assertFalse(current.session.link.closed)
        self.assertEqual(backend.calls, [])
        current.session.close()

    def test_session_run_expires_a_silent_lease_and_keeps_write_order(self):
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        stream = _BlockingStream()
        session = server.open(stream, A)
        worker = threading.Thread(target=session.run, daemon=True)
        worker.start()
        stream.feed(encode({
            "v": 2, "type": "hello", "role": "phone", "proto": 1,
            "capabilities": {"multi_online": True, "control_handoff": True, "control_epoch": True},
        }))
        ready = self._wait_frames(stream, "ready")
        self.assertFalse(ready["active"])
        stream.feed(b"\x00\x00")
        self.now[0] += 2
        self._wait_until(lambda: session.link is not None and session.link.closed)
        self.assertTrue(session.link.closed)
        self.assertTrue(stream._closed)
        worker.join(2)
        self.assertFalse(worker.is_alive())

        service2, _g2, _b2, _v2 = self._service()
        server2 = ServerV2(service2, clock=lambda: self.now[0])
        ordered = _BlockingStream()
        seen = []
        started = threading.Event()
        release = threading.Event()

        def slow(data):
            payload = data[4:]
            if b'"seq":' in payload:
                seen.append(payload)
                if payload.count(b'"seq":') and not started.is_set():
                    started.set()
                    release.wait(2)

        ordered.sendall = slow
        session2 = server2.open(ordered, A)
        runner = threading.Thread(target=session2.run, daemon=True)
        runner.start()
        ordered.feed(encode({
            "v": 2, "type": "hello", "role": "phone", "proto": 1,
            "capabilities": {"multi_online": True, "control_handoff": True, "control_epoch": True},
        }))
        self.assertTrue(started.wait(1))
        link = session2.link
        service2._send(link, "ping")
        service2._send(link, "ping")
        release.set()
        self._wait_until(lambda: sum(item.count(b'"seq":') for item in seen) >= 3)
        seqs = []
        for item in seen:
            text = item.decode("ascii", "ignore")
            for token in text.split('"seq":')[1:]:
                digits = []
                for char in token:
                    if char.isdigit():
                        digits.append(char)
                    else:
                        break
                if digits:
                    seqs.append(int("".join(digits)))
        self.assertEqual(seqs, sorted(seqs))
        self.assertGreaterEqual(len(seqs), 2)
        session2.close()
        runner.join(1)

    def test_lease_expiry_closes_the_accepted_socket(self):
        import socket
        service, _grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        client = socket.socket()
        client.connect(listener.getsockname())
        accepted, _address = listener.accept()
        session = server.open(adapt_stream(accepted), A)
        self.assertIs(session.stream.conn, accepted)
        worker = threading.Thread(target=session.run, daemon=True)
        worker.start()
        client.sendall(encode({
            "v": 2, "type": "hello", "role": "phone", "proto": 1,
            "capabilities": {"multi_online": True, "control_handoff": True, "control_epoch": True},
        }))
        self._wait_until(lambda: session.link is not None and session.link.lease_deadline)
        client.sendall(b"\x00\x00")
        self.now[0] += 2
        self._wait_until(lambda: session.link.closed)
        client.settimeout(2)
        chunk = b"pending"
        while chunk:
            chunk = client.recv(4096)
        worker.join(2)
        self.assertFalse(worker.is_alive())
        client.close()
        listener.close()

    def test_hiding_without_a_confirm_does_not_close_a_newer_one(self):
        service, _grants, _backend, _voice = self._service()
        service.note_shown(False, "missing", 1)
        self.assertIsNone(service._confirm)
        server = ServerV2(service, clock=lambda: self.now[0])
        phone_a = Peer(server, A)
        phone_b = Peer(server, B)
        phone_a.hello()
        phone_b.hello()
        opened = phone_a.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        phone_a.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        request = rid()
        phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        shown = service.snapshot()
        self.assertEqual(shown.phase, "awaiting_confirm")
        self.assertEqual(shown.request_id, request)
        service.observe_physical(r"\\hid\\rc003", 3, True)
        service.note_shown(True, request, shown.display_generation)
        self.assertTrue(service._confirm.armed)
        service.note_shown(False, "older-request", shown.display_generation)
        self.assertFalse(service._confirm.closed)
        service.note_shown(False, request, shown.display_generation - 1)
        self.assertFalse(service._confirm.closed)
        self.assertTrue(service.offer_consumed_hid(
            device_id=r"\\hid\\rc003", generation=3, button="ok", pressed=True, consumed=True,
        ))
        service.note_shown(False, request, shown.display_generation)
        self.assertTrue(service._confirm.closed)
        self.assertFalse(service._confirm.armed)
        self.assertTrue(service.offer_consumed_hid(
            device_id=r"\\hid\\rc003", generation=3, button="ok", pressed=False, consumed=True,
        ))
        self.assertFalse(service.offer_consumed_hid(
            device_id=r"\\hid\\rc003", generation=3, button="back", pressed=True, consumed=True,
        ))

    def test_v1_job_is_cancelled_when_a_busy_switch_is_approved(self):
        service, _grants, _backend, _voice = self._service()
        service.book.establish = HandoffBook.establish.__get__(service.book, HandoffBook)
        service.attach_v1(A)

        class Job:
            def __init__(self):
                self.cancelled = False

            def allowed(self):
                return not self.cancelled

            def end(self, *, cancel):
                if cancel:
                    self.cancelled = True

        job = Job()
        self.assertIsNone(service.note_v1_capture(A, job))
        server = ServerV2(service, clock=lambda: self.now[0])
        phone_b = Peer(server, B)
        phone_b.hello()
        request = rid()
        phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        service.local_decision(request, "accept")
        self.assertTrue(job.cancelled)
        self.assertFalse(job.allowed())

    def test_an_admitted_v1_job_keeps_the_owner_when_cancel_does_not_land(self):
        service, _grants, _backend, _voice = self._service()
        service.book.establish = HandoffBook.establish.__get__(service.book, HandoffBook)
        service.attach_v1(A)

        class Stuck:
            def allowed(self):
                return True

            def end(self, *, cancel):
                return None

        self.assertIsNone(service.note_v1_capture(A, Stuck()))
        server = ServerV2(service, clock=lambda: self.now[0])
        phone_b = Peer(server, B)
        phone_b.hello()
        request = rid()
        phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        service.local_decision(request, "accept")
        self.assertEqual(service.book.computers[C].active_peer, A)
        self.assertEqual(service.snapshot().code, "handoff_failed")

    def test_deadline_and_late_accept_do_not_cancel_the_recording(self):
        service, _grants, backend, _voice = self._service()
        service.book.establish = HandoffBook.establish.__get__(service.book, HandoffBook)
        service.attach_v1(A)

        class Job:
            def __init__(self):
                self.cancelled = False

            def allowed(self):
                return not self.cancelled

            def end(self, *, cancel):
                if cancel:
                    self.cancelled = True

        job = Job()
        self.assertIsNone(service.note_v1_capture(A, job))
        server = ServerV2(service, clock=lambda: self.now[0])
        phone_b = Peer(server, B)
        phone_b.hello()
        request = rid()
        phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        self.now[0] = service.book.requests[request].deadline
        service.local_decision(request, "accept")
        self.assertFalse(job.cancelled)
        self.assertEqual(service.book.requests[request].state.value, "expired")
        service.local_decision(request, "accept")
        self.assertFalse(job.cancelled)
        service.book.requests[request].state = type(service.book.requests[request].state).REJECTED
        service.local_decision(request, "accept")
        self.assertFalse(job.cancelled)

    def test_v1_prepare_failure_allows_retry_but_started_capture_survives_cleanup_retry(self):
        from motedeck.mobile_controller.windows.voice import VoiceError

        class Session:
            def __init__(self, fail_prepare):
                self.fail_prepare = fail_prepare
                self.retried = False

            def prepare(self):
                if self.fail_prepare:
                    raise VoiceError("voice_route_unavailable")

            def check(self):
                pass

            def close(self):
                if not self.fail_prepare and not self.retried:
                    self.retried = True
                    raise OSError("retry cleanup")

        grants = Grants()
        grants.approve(A)
        routes = iter([Session(True), Session(False)])
        root = self.enterContext(tempfile.TemporaryDirectory())
        voice = PhoneDictation(root, session_factory=lambda *_: next(routes))
        service = ControlService(grants, Backend(), C, voice=voice)
        service.attach_v1(A)
        failed = voice.begin(f"{A}:control", "current", lambda: True)
        self.assertIsNone(service.note_v1_capture(A, failed))
        self.assertTrue(failed.closed.wait(2))
        self.assertEqual(failed.events.get(timeout=2), ("voice_error", "voice_route_unavailable"))
        self._wait_until(lambda: not service.book._open_holds(A))
        self.assertIsNone(service.allow_v1_execute(A, "voice_start"))

        job = voice.begin(f"{A}:control", "current", lambda: True)
        self.addCleanup(job.end, cancel=True)
        self.assertIsNone(service.note_v1_capture(A, job))
        self.assertEqual(job.events.get(timeout=2), ("voice_ready", None))
        self._arm_ime(service)
        binding = service._voice_bindings[A]
        hold = service.book.voice_holds[binding.recording_id]
        job.end(cancel=True)
        self.assertEqual(job.events.get(timeout=2), ("voice_error", "voice_cleanup_unconfirmed"))
        job.retry.set()
        self.assertTrue(job.closed.wait(2))
        self.assertFalse(job.cleanup_pending)
        self.assertTrue(job.events.empty())
        self._wait_until(lambda: hold.local_settled)
        self.assertFalse(hold.ime_settled)
        self.assertEqual(service.allow_v1_execute(A, "voice_start"), "voice_barrier_unconfirmed")
        self.assertTrue(service.confirm_external_ime(
            A, binding.recording_id, binding.epoch, binding.connection_id, observed_editor=HOST_EDITOR,
        ))
        self.assertIsNone(service.allow_v1_execute(A, "voice_start"))

    def test_v1_cleanup_lets_the_new_phone_commit(self):
        for started in (False, True):
            with self.subTest(started=started):
                self._check_v1_cleanup_handoff(started)

    def _check_v1_cleanup_handoff(self, started):
        now = [3_000.0]
        grants = Grants()
        grants.approve(A)
        grants.approve(B)
        backend = Backend()
        hold = threading.Event()
        preparing = threading.Event()
        self.addCleanup(hold.set)
        seen = []

        class SessionDouble:
            def prepare(self):
                seen.append("prepare")
                preparing.set()
                if not started:
                    hold.wait(2)

            def check(self):
                return None

            def deliver(self, data):
                seen.append("deliver")

            def close(self):
                seen.append("close")
                hold.wait(2)

        voice = PhoneDictation(tempfile.mkdtemp(), session_factory=lambda *_args: SessionDouble())
        service = ControlService(grants, backend, C, clock=lambda: now[0], drag_available=False, voice=voice)
        service.book.establish = HandoffBook.establish.__get__(service.book, HandoffBook)
        service.attach_v1(A)
        job = voice.begin(f"{A}:control", "general", lambda: True)
        self.assertIsNone(service.note_v1_capture(A, job))
        self.assertTrue(preparing.wait(2))
        if started:
            self._wait_until(lambda: job.capture_started)
            self._arm_ime(service)
        server = ServerV2(service, clock=lambda: now[0])
        phone_b = Peer(server, B)
        phone_b.hello()
        request = rid()
        phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        window = SimpleNamespace(_lock=threading.Lock(), _server=SimpleNamespace(control=service))
        shown = service.snapshot()
        PhoneHost.note_control_shown(window, True, request, shown.display_generation)
        self.assertTrue(PhoneHost.decide_control(window, "accept", request, shown.display_generation))
        self.assertNotEqual(service.book.requests[request].state.value, "committed")
        hold.set()
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(job.capture_started, started)
        if started:
            recording_id, item = next(iter(service.book.voice_holds.items()))
            self._wait_until(lambda: item.local_settled)
            self.assertEqual(service.book.requests[request].state.value, "awaiting_barrier")
            self.assertTrue(service.confirm_external_ime(
                A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
            ))
        else:
            self._wait_until(lambda: not service.book._open_holds(A))
        self._wait_until(lambda: service.book.requests[request].state.value in {"committing", "committed"})
        commit = phone_b.send("ping")
        ready = next(frame for frame in commit if frame["type"] == "control_commit")
        phone_b.send("control_ready", requestId=ready["requestId"], controlEpoch=ready["controlEpoch"])
        phone_b.send("action", id="keyboard.enter", controlEpoch=ready["controlEpoch"])
        self.assertIn(("action", "keyboard.enter"), [(call[0], call[1]) for call in backend.calls])
        self.assertEqual(service.allow_v1_execute(A, "action"), "upgrade_required")
        self.assertIn("prepare", seen)
        self.assertIn("close", seen)

    def test_streaming_v2_enters_the_realtime_core(self):
        seen = []

        class Factory:
            def __call__(self, _root, _profile, _allowed):
                seen.append("factory")

                class Session:
                    verified_phone_end_ns = 0

                    def prepare(self):
                        return None

                    def check(self):
                        return None

                    def start_stream(self):
                        seen.append("start_stream")

                    def write_frame(self, _pcm):
                        return None

                    def drain(self):
                        return None

                    def close(self):
                        seen.append("close")

                return Session()

        voice = PhoneDictation(tempfile.mkdtemp(), session_factory=Factory())
        job = voice.begin(f"{A}:control", "general", lambda: True, streaming=True)
        self.assertIsNotNone(voice._realtime)
        self.assertTrue(job._phone_v2)
        self.assertEqual(job.events.get(timeout=2), ("voice_ready", None))
        self.assertIn("start_stream", seen)
        self.assertIsNone(job.stream_error)
        job.end(cancel=True)
        self.assertTrue(job.closed.wait(2))
        self.assertIn("close", seen)

    def test_v2_revoke_waits_for_the_matching_ack_after_voice_cleanup(self):
        now = [4_000.0]
        grants = Grants()
        grants.approve(A)
        grants.approve(B)
        backend = Backend()
        hold = threading.Event()

        class SessionDouble:
            def prepare(self):
                return None

            def check(self):
                return None

            def deliver(self, _data):
                return None

            def close(self):
                hold.wait(2)

        voice = PhoneDictation(tempfile.mkdtemp(), session_factory=lambda *_args: SessionDouble())
        service = ControlService(grants, backend, C, clock=lambda: now[0], drag_available=False, voice=voice)
        server = ServerV2(service, clock=lambda: now[0])
        phone_a = Peer(server, A)
        phone_b = Peer(server, B)
        phone_a.hello()
        opened = phone_a.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        first = next(frame for frame in opened if frame["type"] == "control_commit")
        phone_a.send("control_ready", requestId=first["requestId"], controlEpoch=first["controlEpoch"])
        phone_a.send("voice_start", request="rec-v2", controlEpoch=first["controlEpoch"])
        job = voice._job
        self._wait_until(lambda: getattr(job, "capture_started", False))
        self._arm_ime(service)
        phone_b.hello()
        request = rid()
        phone_b.send(
            "control_request", requestId=request, receiverState="busy",
            controlEpoch=0, admissionVersion=1,
        )
        window = SimpleNamespace(_lock=threading.Lock(), _server=SimpleNamespace(control=service))
        shown = service.snapshot()
        PhoneHost.note_control_shown(window, True, request, shown.display_generation)
        self.assertTrue(PhoneHost.decide_control(window, "accept", request, shown.display_generation))
        self.assertNotEqual(service.book.requests[request].state.value, "committed")
        hold.set()
        self.assertTrue(job.closed.wait(2))
        self._wait_until(lambda: service.book.voice_holds and next(iter(service.book.voice_holds.values())).local_settled)
        recording_id, item = next(iter(service.book.voice_holds.items()))
        self.assertTrue(service.confirm_external_ime(
            A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
        ))
        service.book.phones[A].protocol = "v1"
        self.assertFalse(service.confirm_external_ime(
            A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
        ))
        self.assertEqual(service.book.requests[request].state.value, "revoking")
        service.flush_all()
        blocked = phone_b.send("action", id="keyboard.tab", controlEpoch=1)
        self.assertNotIn(("action", "keyboard.tab"), [(call[0], call[1]) for call in backend.calls])
        self.assertFalse(any(frame.get("type") == "control_commit" for frame in blocked))
        revoked = next(frame for frame in phone_a.drain() if frame.get("type") == "control_revoke")
        phone_a.send(
            "control_revoke_ack", requestId=request, controlEpoch=revoked["controlEpoch"],
            connectionId=revoked["connectionId"], invalidated=True,
        )
        commit = next(frame for frame in phone_b.drain() if frame["type"] == "control_commit")
        phone_b.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        phone_b.send("action", id="keyboard.tab", controlEpoch=commit["controlEpoch"])
        self.assertIn(("action", "keyboard.tab"), [(call[0], call[1]) for call in backend.calls])
        self.assertEqual(service.allow_v1_execute(A, "action"), "upgrade_required")
        self.assertFalse(service.confirm_external_ime(
            A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
        ))
        self.assertEqual(service.book.computers[C].active_peer, B)

    def test_streaming_prepare_failure_can_retry_but_an_attempted_start_needs_confirmation(self):
        import os
        from unittest.mock import patch
        from motedeck.mobile_controller.windows.voice import VoiceError

        self.enterContext(patch.dict(os.environ, CLICKPILOT_REALTIME_DICTATION_QA="1"))

        class ReadyVoice(PhoneDictation):
            @property
            def available(self):
                return True

        routes = []

        class Route:
            def prepare(self):
                if len(routes) == 1:
                    raise VoiceError("voice_route_unavailable")

            def start_stream(self):
                # The provider may have seen the key press before it failed.
                raise VoiceError("voice_route_unavailable")

            def close(self):
                pass

        def factory(*_args):
            routes.append(Route())
            return routes[-1]

        grants = Grants()
        grants.approve(A)
        voice = ReadyVoice(self.enterContext(tempfile.TemporaryDirectory()), session_factory=factory)
        service = ControlService(grants, Backend(), C, clock=lambda: 8400., voice=voice)
        phone = Peer(ServerV2(service, clock=lambda: 8400.), A)
        phone.hello()
        opened = phone.send("control_request", requestId=rid(), receiverState="idle",
                            controlEpoch=0, admissionVersion=1)
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        epoch = commit["controlEpoch"]
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)
        for request, attempted in (("rec-prepare", False), ("rec-start", True)):
            frames = phone.send("voice_start", request=request, mode="streaming_v2", controlEpoch=epoch)
            self.assertTrue(voice._job.closed.wait(2))
            service.pump_deadlines()
            frames += phone.drain()
            self.assertEqual([(f["type"], f.get("request"), f.get("code")) for f in frames
                              if f["type"].startswith("voice")],
                             [("voice_error", request, "voice_route_unavailable")])
            self.assertEqual(bool(service.book._open_holds(A)), attempted)
        self.assertEqual(len(routes), 2)

    def test_streaming_v2_ready_writes_one_frame_and_cancel_cleans_up(self):
        import base64
        import os
        previous = os.environ.get("CLICKPILOT_REALTIME_DICTATION_QA")
        os.environ["CLICKPILOT_REALTIME_DICTATION_QA"] = "1"
        now = [8_000.0]
        try:
            class Route:
                def __init__(self):
                    self.frames = []
                    self.closes = 0
                    self.drains = 0
                    self.played = threading.Event()

                def prepare(self):
                    return None

                def check(self):
                    return None

                def start_stream(self):
                    return None

                def write_frame(self, pcm):
                    self.frames.append(bytes(pcm))
                    self.played.set()

                def drain(self):
                    self.drains += 1

                def close(self):
                    self.closes += 1

            class ReadyVoice(PhoneDictation):
                @property
                def available(self):
                    return True

            routes = []

            def factory(*_args):
                route = Route()
                routes.append(route)
                return route

            grants = Grants()
            grants.approve(A)
            voice = ReadyVoice(tempfile.mkdtemp(), session_factory=factory)
            service = ControlService(grants, Backend(), C, clock=lambda: now[0], drag_available=False, voice=voice)
            phone = Peer(ServerV2(service, clock=lambda: now[0]), A)
            hello = phone.hello()
            ready = next(frame for frame in hello if frame["type"] == "ready")
            self.assertTrue(ready["capabilities"]["voice"])
            self.assertTrue(ready["capabilities"]["voice_streaming_v2"])
            opened = phone.send(
                "control_request", requestId=rid(), receiverState="idle",
                controlEpoch=0, admissionVersion=1,
            )
            commit = next(frame for frame in opened if frame["type"] == "control_commit")
            phone.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
            phone.send(
                "voice_start", request="rec-live", profile="general", mode="streaming_v2",
                controlEpoch=commit["controlEpoch"],
            )
            echoed = self._pump(service, phone, "voice_ready")
            self.assertEqual(echoed.get("mode"), "streaming_v2")
            self._arm_ime(service)
            self.assertIsNotNone(voice._realtime)
            pcm = b"\x01\x00"
            phone.send(
                "voice_data", request="rec-live", pcm=base64.b64encode(pcm).decode("ascii"),
                frame_seq=0, sample_offset=0, sample_count=1,
                controlEpoch=commit["controlEpoch"],
            )
            self.assertTrue(routes[0].played.wait(2))
            self.assertEqual(routes[0].frames, [pcm])
            binding = service._voice_bindings[A]
            recording_id = binding.recording_id
            item = service.book.voice_holds[recording_id]
            self.assertFalse(service.confirm_external_ime(
                A, recording_id, item.epoch, item.connection_id, observed_editor="other-editor",
            ))
            self.assertFalse(item.ime_settled)
            self.assertTrue(service.confirm_external_ime(
                A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
            ))
            self.assertFalse(item.local_settled)
            blocked = phone.send("voice_start", request="rec-too-early", controlEpoch=item.epoch)
            self.assertEqual(blocked[-1]["code"], "voice_barrier_unconfirmed")
            self._end_voice(phone, "rec-live", pcm, 1, commit["controlEpoch"])
            done = self._pump(service, phone, "voice_done")
            self.assertEqual(done.get("mode"), "streaming_v2")
            self.assertGreaterEqual(routes[0].drains, 1)
            self.assertGreaterEqual(routes[0].closes, 1)
            self._wait_until(lambda: any(hold.local_settled for hold in service.book.voice_holds.values()))
            self.assertTrue(item.ime_settled)
            phone.send(
                "voice_start", request="rec-cancel", profile="general", mode="streaming_v2",
                controlEpoch=commit["controlEpoch"],
            )
            self._pump(service, phone, "voice_ready")
            self._arm_ime(service)
            cancelled = service._voice_bindings[A]
            phone.send("voice_cancel", request="rec-cancel", controlEpoch=commit["controlEpoch"])
            self._pump(service, phone, "voice_done")
            self.assertTrue(voice._job.closed.wait(2))
            self.assertGreaterEqual(routes[1].closes, 1)
            self.assertTrue(voice._job.cancelled.is_set())
            cancelled_hold = service.book.voice_holds[cancelled.recording_id]
            self._wait_until(lambda: cancelled_hold.local_settled)
            self.assertFalse(service.confirm_external_ime(
                A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
            ))
            self.assertFalse(cancelled_hold.ime_settled)
            blocked = phone.send("voice_start", request="rec-after-cancel", controlEpoch=item.epoch)
            self.assertEqual(blocked[-1]["code"], "voice_barrier_unconfirmed")
            self.assertTrue(service.confirm_external_ime(
                A, cancelled.recording_id, cancelled.epoch, cancelled.connection_id, observed_editor=HOST_EDITOR,
            ))
        finally:
            if previous is None:
                os.environ.pop("CLICKPILOT_REALTIME_DICTATION_QA", None)
            else:
                os.environ["CLICKPILOT_REALTIME_DICTATION_QA"] = previous

    def test_switch_waits_for_the_old_revoke_ack_before_the_new_side_goes_live(self):
        now = [500.0]
        grants = Grants()
        grants.approve(A)
        left_backend, right_backend = Backend(), Backend()
        left = ControlService(grants, left_backend, "010101010101", clock=lambda: now[0], drag_available=False, voice=Voice())
        right = ControlService(grants, right_backend, "020202020202", clock=lambda: now[0], drag_available=False, voice=Voice())
        self.assertIsNot(left.book, right.book)
        left_peer = Peer(ServerV2(left), A)
        right_peer = Peer(ServerV2(right), A)
        left_peer.hello()
        right_hello = right_peer.hello()
        snapshot = next(frame for frame in right_hello if frame["type"] == "snapshot")
        opened = left_peer.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        left_commit = next(frame for frame in opened if frame["type"] == "control_commit")
        left_peer.send("control_ready", requestId=left_commit["requestId"], controlEpoch=left_commit["controlEpoch"])
        left_peer.send("action", id="keyboard.enter", controlEpoch=left_commit["controlEpoch"])
        self.assertIn(("action", "keyboard.enter"), left_backend.calls)
        requested = right_peer.send(
            "control_request", requestId=rid(), receiverState=snapshot["receiverState"],
            controlEpoch=snapshot["controlEpoch"], admissionVersion=snapshot["admissionVersion"],
        )
        right_commit = next(frame for frame in requested if frame["type"] == "control_commit")
        self.assertTrue(any(frame["type"] == "control_ready" for frame in requested))
        self.assertFalse(right.book.accepts_input(A, "020202020202", right_commit["controlEpoch"]))
        right_peer.send("action", id="keyboard.tab", controlEpoch=right_commit["controlEpoch"])
        self.assertNotIn(("action", "keyboard.tab"), right_backend.calls)
        self.assertTrue(left.book.accepts_input(A, "010101010101", left_commit["controlEpoch"]))
        revoked = left_peer.send(
            "control_revoke", requestId=rid(), controlEpoch=left_commit["controlEpoch"],
            connectionId=left.book.phones[A].connection_id, computerId="010101010101",
        )
        self.assertTrue(any(
            frame.get("type") == "control_revoke_ack" and frame.get("invalidated") is True
            for frame in revoked
        ))
        self.assertFalse(left.book.accepts_input(A, "010101010101", left_commit["controlEpoch"]))
        left_peer.send("action", id="keyboard.escape", controlEpoch=left_commit["controlEpoch"])
        self.assertNotIn(("action", "keyboard.escape"), left_backend.calls)
        right_peer.send("control_ready", requestId=right_commit["requestId"], controlEpoch=right_commit["controlEpoch"])
        self.assertTrue(right.book.accepts_input(A, "020202020202", right_commit["controlEpoch"]))
        self.assertFalse(left.book.accepts_input(A, "010101010101", left_commit["controlEpoch"]))
        right_peer.send("action", id="keyboard.tab", controlEpoch=right_commit["controlEpoch"])
        self.assertIn(("action", "keyboard.tab"), right_backend.calls)

    def test_started_capture_keeps_the_barrier_and_v1_release_reaches_the_job(self):
        service, grants, _backend, _voice = self._service()
        server = ServerV2(service, clock=lambda: self.now[0])
        phone = Peer(server, A)
        phone.hello()
        frames = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in frames if frame["type"] == "control_commit")
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])

        class Started:
            def __init__(self):
                self.closed = threading.Event()
                self.recording = False
                self.capture_started = True
                self.closed.set()

            def end(self, *, cancel):
                return None

            def begin(self, *args, **kwargs):
                return self

        started = Started()
        service.voice = started
        phone.send("voice_start", request="rec-started", controlEpoch=commit["controlEpoch"])
        service.pump_deadlines()
        self.assertTrue(service.book.voice_holds)

        class LiveJob:
            def __init__(self):
                self.source = f"{A}:v1"
                self.closed = threading.Event()
                self.ended = []

            def end(self, *, cancel):
                self.ended.append(cancel)

        class V1Voice:
            def __init__(self):
                self._job = LiveJob()

        service.voice = V1Voice()
        grants.approve(A)
        self.assertIsNone(service.allow_v1_execute(A, "voice_end"))
        self.assertEqual(service.allow_v1_execute(A, "action"), "upgrade_required")

    def test_prepare_failure_still_sends_one_terminal_before_the_barrier_is_dropped(self):
        from motedeck.mobile_controller.windows.voice import VoiceError

        grants = Grants()
        grants.approve(A)
        prepare_entered = threading.Event()
        release_prepare = threading.Event()
        self.addCleanup(release_prepare.set)
        routes = []

        class Route:
            def __init__(self, fail):
                self.fail = fail
                self.delivered = []

            def prepare(self):
                if not self.fail:
                    return None
                prepare_entered.set()
                release_prepare.wait()
                raise VoiceError("voice_route_unavailable")

            def check(self):
                return None

            def deliver(self, data):
                self.delivered.append(bytes(data))

            def close(self):
                return None

        def factory(*_args):
            route = Route(fail=not routes)
            routes.append(route)
            return route

        now = [12_000.0]
        voice = PhoneDictation(tempfile.mkdtemp(), session_factory=factory)
        service = ControlService(grants, Backend(), C, clock=lambda: now[0], drag_available=False, voice=voice)
        phone = Peer(ServerV2(service, clock=lambda: now[0]), A)
        phone.hello()
        opened = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        epoch = commit["controlEpoch"]
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)
        started = phone.send("voice_start", request="rec-prepare", controlEpoch=epoch)
        self.assertTrue(prepare_entered.wait(2))
        service.pump_deadlines()
        self.assertNotIn("voice_ready", [frame["type"] for frame in started + phone.drain()])
        release_prepare.set()
        job = voice._job
        self.assertTrue(job.closed.wait(2))
        self.assertFalse(job.capture_started)
        self.assertIs(service._link_for(A).voice_job, job)
        service.pump_deadlines()
        failed = [frame for frame in phone.drain() if frame.get("type") == "voice_error"]
        self.assertEqual([(frame["request"], frame["code"]) for frame in failed], [("rec-prepare", "voice_route_unavailable")])
        service.pump_deadlines()
        self.assertFalse(any(frame.get("type") in {"voice_error", "voice_done"} for frame in phone.drain()))
        self.assertIsNone(service._link_for(A).voice_request)
        self.assertIsNone(service._link_for(A).voice_job)
        self.assertEqual(service.book.voice_holds, {})
        phone.send("voice_start", request="rec-after", controlEpoch=epoch)
        self.assertEqual(self._pump(service, phone, "voice_ready")["request"], "rec-after")
        phone.send("voice_data", request="rec-after", pcm="AQA=", controlEpoch=epoch)
        phone.send("voice_end", request="rec-after", controlEpoch=epoch)
        self.assertEqual(self._collect_voice(service, phone), ["voice_done"])
        self.assertEqual(routes[-1].delivered, [b"\x01\x00"])

    def test_batch_terminal_receipt_keeps_the_ime_barrier_until_confirm(self):
        grants = Grants()
        grants.approve(A)
        sessions = []
        fail = {"on": False}

        class BatchSession:
            def __init__(self):
                self.pcm = []
                self.closes = 0

            def prepare(self):
                return None

            def check(self):
                return None

            def deliver(self, data):
                if fail["on"]:
                    from motedeck.mobile_controller.windows.voice import VoiceError
                    raise VoiceError("voice_route_unavailable")
                self.pcm.append(bytes(data))

            def close(self):
                self.closes += 1

        def factory(*_args):
            session = BatchSession()
            sessions.append(session)
            return session

        now = [9_000.0]
        voice = PhoneDictation(tempfile.mkdtemp(), session_factory=factory)
        service = ControlService(grants, Backend(), C, clock=lambda: now[0], drag_available=False, voice=voice)
        phone = Peer(ServerV2(service, clock=lambda: now[0]), A)
        phone.hello()
        opened = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        epoch = commit["controlEpoch"]
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)
        phone.send("voice_start", request="rec-batch", controlEpoch=epoch)
        self.assertEqual(self._pump(service, phone, "voice_ready")["request"], "rec-batch")
        self._arm_ime(service)
        phone.send("voice_data", request="rec-batch", pcm="AQA=", controlEpoch=epoch)
        phone.send("voice_end", request="rec-batch", controlEpoch=epoch)
        done = self._collect_voice(service, phone)
        self.assertEqual(done, ["voice_done"])
        self.assertEqual(sessions[0].pcm, [b"\x01\x00"])
        self.assertIsNone(service._link_for(A).voice_request)
        blocked = phone.send("voice_start", request="rec-next", controlEpoch=epoch)
        self.assertEqual(blocked[-1]["code"], "voice_barrier_unconfirmed")
        self._wait_until(lambda: any(hold.local_settled for hold in service.book.voice_holds.values()))
        recording_id, item = next(iter(service.book.voice_holds.items()))
        self.assertFalse(item.ime_settled)
        old_job = voice._job
        for phone_id, rec, generation, connection, editor in (
            (B, recording_id, item.epoch, item.connection_id, HOST_EDITOR),
            (A, "old-recording", item.epoch, item.connection_id, HOST_EDITOR),
            (A, recording_id, item.epoch + 1, item.connection_id, HOST_EDITOR),
            (A, recording_id, item.epoch, "old-connection", HOST_EDITOR),
            (A, recording_id, item.epoch, item.connection_id, "other-editor"),
        ):
            with self.subTest(phone=phone_id, recording=rec, epoch=generation, editor=editor):
                self.assertFalse(service.confirm_external_ime(
                    phone_id, rec, generation, connection, observed_editor=editor,
                ))
                self.assertFalse(item.ime_settled)
        self.assertTrue(service.confirm_external_ime(
            A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
        ))
        phone.send("voice_start", request="rec-next", controlEpoch=epoch)
        self.assertEqual(self._pump(service, phone, "voice_ready")["request"], "rec-next")
        self._arm_ime(service)
        next_job = voice._job
        next_recording = service._link_for(A).recording_id
        old_job.events.put(("voice_done", None))
        service.pump_deadlines()
        self.assertFalse(any(reply["type"] == "voice_done" for reply in phone.drain()))
        for kind, payload in (
            ("voice_data", {"pcm": "AgA="}),
            ("voice_end", {}),
            ("voice_cancel", {}),
        ):
            with self.subTest(kind=kind):
                replies = phone.send(kind, request="rec-batch", controlEpoch=epoch, **payload)
                self.assertIn(
                    ("voice_error", "rec-batch", "voice_not_current"),
                    [(reply["type"], reply.get("request"), reply.get("code")) for reply in replies],
                )
        self.assertFalse(service.confirm_external_ime(
            A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
        ))
        self.assertFalse(service.book.voice_holds[next_recording].ime_settled)
        self.assertFalse(next_job.release.is_set())
        self.assertFalse(next_job.cancelled.is_set())
        phone.send("voice_data", request="rec-next", pcm="AwA=", controlEpoch=epoch)
        phone.send("voice_end", request="rec-next", controlEpoch=epoch)
        self.assertEqual(self._collect_voice(service, phone), ["voice_done"])
        self.assertEqual(sessions[1].pcm, [b"\x03\x00"])
        self._release_voice(service)
        reused = phone.send("voice_start", request="rec-batch", controlEpoch=epoch)
        self.assertEqual(reused[-1]["code"], "voice_request_reused")
        fail["on"] = True
        phone.send("voice_start", request="rec-fail", controlEpoch=epoch)
        self.assertEqual(self._pump(service, phone, "voice_ready")["request"], "rec-fail")
        self._arm_ime(service)
        phone.send("voice_end", request="rec-fail", controlEpoch=epoch)
        self.assertEqual(self._collect_voice(service, phone), ["voice_error"])
        self._wait_until(lambda: any(not hold.ime_settled and hold.local_settled for hold in service.book.voice_holds.values()))
        for recording_id, item in list(service.book.voice_holds.items()):
            if not item.ime_settled:
                self.assertTrue(service.confirm_external_ime(
                    A, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
                ))
        phone.send("voice_start", request="rec-cancel", controlEpoch=epoch)
        self.assertEqual(self._pump(service, phone, "voice_ready")["request"], "rec-cancel")
        self._arm_ime(service)
        phone.send("voice_cancel", request="rec-cancel", controlEpoch=epoch)
        self.assertEqual(self._collect_voice(service, phone), ["voice_done"])
        self.assertGreaterEqual(sessions[-1].closes, 1)
        cancelled = service._voice_bindings[A]
        identity = (A, cancelled.recording_id, epoch, cancelled.connection_id)
        hold = service.book.voice_holds[cancelled.recording_id]
        self._wait_until(lambda: hold.local_settled)
        self.assertFalse(hold.ime_settled)
        blocked = phone.send("voice_start", request="rec-after-cancel", controlEpoch=epoch)
        self.assertEqual(blocked[-1]["code"], "voice_barrier_unconfirmed")
        self.assertFalse(service.confirm_external_ime(*identity, observed_editor="other-editor"))
        self.assertTrue(service.confirm_external_ime(*identity, observed_editor=HOST_EDITOR))
        self.assertFalse(service.confirm_external_ime(*identity, observed_editor=HOST_EDITOR))

    def test_connection_eof_before_capture_starts_releases_only_the_disconnected_grant(self):
        for retry_cleanup in (False, True):
            with self.subTest(retry_cleanup=retry_cleanup):
                self._check_eof_before_capture_starts(retry_cleanup)

    def _check_eof_before_capture_starts(self, retry_cleanup):
        prepare_entered = threading.Event()
        release_prepare = threading.Event()
        first_close_failed = threading.Event()
        self.addCleanup(release_prepare.set)

        class PendingSession:
            def prepare(self):
                prepare_entered.set()
                release_prepare.wait()

            def close(self):
                if retry_cleanup and not first_close_failed.is_set():
                    first_close_failed.set()
                    raise OSError("synthetic transient close failure")

        grants = Grants()
        grants.approve(A)
        root = self.enterContext(tempfile.TemporaryDirectory())
        voice = PhoneDictation(root, session_factory=lambda *_args: PendingSession())
        service = ControlService(grants, Backend(), C, clock=lambda: 9_100.0, voice=voice)
        server = ServerV2(service, clock=lambda: 9_100.0)
        phone = Peer(server, A)
        phone.hello()
        opened = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        epoch = commit["controlEpoch"]
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)
        phone.send("voice_start", request="rec-unstarted", controlEpoch=epoch)
        self.assertTrue(prepare_entered.wait(2))
        binding = service._voice_bindings[A]

        phone.up.close()
        phone.session.pump()
        self.assertTrue(binding.job.cancelled.is_set())
        self.assertTrue(service.book.accepts_input(A, C, epoch))
        replacement = Peer(server, A)
        replacement.hello()
        release_prepare.set()
        if retry_cleanup:
            self.assertTrue(first_close_failed.wait(2))
            binding.job.retry.set()
        self.assertTrue(binding.job.closed.wait(2))
        self.assertFalse(binding.job.capture_started)
        service.pump_deadlines()

        self.assertNotIn(binding.recording_id, service.book.voice_holds)
        self.assertNotIn(A, service._voice_bindings)
        self.assertFalse(service.book.accepts_input(A, C, epoch))
        self.assertIsNone(service.book.computers[C].active_peer)
        self.assertFalse(replacement.session.link.closed)
        self.assertIn(A, service.book.computers[C].online)
        opened = replacement.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        new_commit = next(frame for frame in opened if frame["type"] == "control_commit")
        new_epoch = new_commit["controlEpoch"]
        self.assertGreater(new_epoch, epoch)
        replacement.send("control_ready", requestId=new_commit["requestId"], controlEpoch=new_epoch)
        service.pump_deadlines()
        self.assertTrue(service.book.accepts_input(A, C, new_epoch))

    def test_connection_eof_cannot_confirm_the_editor_or_reuse_the_old_recording(self):
        grants = Grants()
        grants.approve(A)
        backend = Backend()

        class SessionDouble:
            def prepare(self):
                pass

            def check(self):
                pass

            def close(self):
                pass

        voice = PhoneDictation(tempfile.mkdtemp(), session_factory=lambda *_args: SessionDouble())
        service = ControlService(grants, backend, C, clock=lambda: 9_100.0, voice=voice)
        server = ServerV2(service, clock=lambda: 9_100.0)
        phone = Peer(server, A)
        phone.hello()
        opened = phone.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        commit = next(frame for frame in opened if frame["type"] == "control_commit")
        epoch = commit["controlEpoch"]
        phone.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)
        phone.send("voice_start", request="rec-old", controlEpoch=epoch)
        self._wait_until(lambda: voice._job.capture_started)
        binding = service._voice_bindings[A]
        original = (A, binding.recording_id, epoch, binding.connection_id)
        self.assertFalse(service.confirm_external_ime(*original, observed_editor=HOST_EDITOR))
        self._arm_ime(service)
        self.assertFalse(service.arm_external_ime(*original, original_editor="other-editor"))

        phone.up.close()
        phone.session.pump()
        self.assertTrue(phone.session.link.closed)
        self.assertTrue(binding.job.cancelled.is_set())
        hold = service.book.voice_holds[binding.recording_id]
        self._wait_until(lambda: hold.local_settled)
        self.assertFalse(hold.ime_settled)

        replacement = Peer(server, A)
        replacement.hello()
        self.assertFalse(service.confirm_external_ime(*original, observed_editor="other-editor"))
        self.assertTrue(service.confirm_external_ime(*original, observed_editor=HOST_EDITOR))
        self.assertEqual(replacement.session.link.control_epoch, 0)
        blocked = replacement.send("action", id="keyboard.enter", controlEpoch=epoch)
        self.assertEqual(blocked[-1]["code"], "stale_control")
        self.assertFalse(backend.calls)

        opened = replacement.send(
            "control_request", requestId=rid(), receiverState="idle",
            controlEpoch=0, admissionVersion=1,
        )
        new_commit = next(frame for frame in opened if frame["type"] == "control_commit")
        self.assertGreater(new_commit["controlEpoch"], epoch)
        replacement.send("control_ready", requestId=new_commit["requestId"], controlEpoch=new_commit["controlEpoch"])
        self.assertFalse(service.confirm_external_ime(*original, observed_editor=HOST_EDITOR))
        self.assertEqual(replacement.session.link.control_epoch, new_commit["controlEpoch"])
        replacement.send("action", id="keyboard.enter", controlEpoch=new_commit["controlEpoch"])
        self.assertEqual(backend.calls, [("action", "keyboard.enter")])

    def test_streaming_v2_confirms_a_partial_callback_tail_and_rejects_a_bad_end(self):
        import base64
        import hashlib
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        import numpy as np
        from motedeck.audio_pcm_output_buffer import PcmOutputBuffer

        previous = os.environ.get("CLICKPILOT_REALTIME_DICTATION_QA")
        os.environ["CLICKPILOT_REALTIME_DICTATION_QA"] = "1"
        now_ns = [1_000_000_000]
        try:
            class BufferSession:
                def __init__(self, _root, _profile, allowed):
                    self.allowed = allowed
                    self.verified_phone_end_ns = None
                    self.buffer = None
                    self.closes = 0

                def prepare(self):
                    return None

                def check(self):
                    if not self.allowed():
                        from motedeck.mobile_controller.windows.voice import VoiceError
                        raise VoiceError("voice_cancelled")
                    if self.buffer is not None:
                        self.buffer.check_continuity()

                def start_stream(self):
                    self.buffer = PcmOutputBuffer(
                        16000, 1, RuntimeError, RuntimeError,
                        verified_end_ns=self.verified_phone_end_ns,
                    )

                def write_frame(self, pcm):
                    self.buffer.put(np.frombuffer(pcm, dtype="<i2").reshape(-1, 1))

                def drain(self):
                    self.buffer.eof = True
                    self.buffer.check_continuity(final=True)
                    self.buffer.confirm_drained()

                def request_abort(self):
                    if self.buffer is not None:
                        self.buffer.cancelled = True

                def close(self):
                    self.closes += 1

            class ReadyVoice(PhoneDictation):
                @property
                def available(self):
                    return True

            routes = []

            def factory(*args):
                route = BufferSession(*args)
                routes.append(route)
                return route

            clock = patch("time.perf_counter_ns", lambda: now_ns[0])
            clock.start()
            self.addCleanup(clock.stop)
            now = [11_000.0]
            grants = Grants()
            grants.approve(A)
            voice = ReadyVoice(tempfile.mkdtemp(), session_factory=factory)
            service = ControlService(grants, Backend(), C, clock=lambda: now[0], drag_available=False, voice=voice)
            phone = Peer(ServerV2(service, clock=lambda: now[0]), A)
            hello = phone.hello()
            ready = next(frame for frame in hello if frame["type"] == "ready")
            self.assertTrue(ready["capabilities"]["voice_streaming_v2"])
            opened = phone.send(
                "control_request", requestId=rid(), receiverState="idle",
                controlEpoch=0, admissionVersion=1,
            )
            commit = next(frame for frame in opened if frame["type"] == "control_commit")
            epoch = commit["controlEpoch"]
            phone.send("control_ready", requestId=commit["requestId"], controlEpoch=epoch)

            def record(request, samples):
                phone.send(
                    "voice_start", request=request, profile="general", mode="streaming_v2",
                    controlEpoch=epoch,
                )
                echoed = self._pump(service, phone, "voice_ready")
                self.assertEqual(echoed.get("mode"), "streaming_v2")
                self._arm_ime(service)
                pcm = np.full(samples, 7, dtype="<i2").tobytes()
                phone.send(
                    "voice_data", request=request, pcm=base64.b64encode(pcm).decode("ascii"),
                    frame_seq=0, sample_offset=0, sample_count=samples, controlEpoch=epoch,
                )
                self._wait_until(lambda: routes[-1].buffer is not None and routes[-1].buffer.written == samples)
                return routes[-1], pcm

            full, full_pcm = record("rec-full", 960)
            status = SimpleNamespace(output_underflow=False)
            block = np.empty((960, 1), dtype=np.int16)
            full.buffer.render(block, 960, None, status)
            self.assertIsNone(full.buffer._pending_tail)
            self.assertEqual(full.buffer.played, 960)
            self._end_voice(phone, "rec-full", full_pcm, 1, epoch)
            self.assertEqual(self._pump(service, phone, "voice_done").get("mode"), "streaming_v2")
            self.assertIsNotNone(full.verified_phone_end_ns())
            self._release_voice(service)

            partial, partial_pcm = record("rec-tail", 960)
            block = np.empty((512, 1), dtype=np.int16)
            partial.buffer.render(block, 512, None, status)
            with self.assertRaises(RuntimeError):
                partial.buffer.render(block, 512, None, status)
            self.assertEqual(partial.buffer.tail_frames, 448)
            self.assertIsNone(partial.verified_phone_end_ns())
            now_ns[0] += 1_000_000
            self._end_voice(phone, "rec-tail", partial_pcm, 1, epoch)
            self.assertEqual(self._pump(service, phone, "voice_done")["type"], "voice_done")
            self.assertIsNotNone(partial.verified_phone_end_ns())
            self.assertIsNotNone(partial.buffer.confirmed_tail)
            self._release_voice(service)

            rejected, rejected_pcm = record("rec-bad", 960)
            self._end_voice(phone, "rec-bad", rejected_pcm, 1, epoch, pcm_sha256="0" * 64)
            failure = self._pump(service, phone, "voice_error")
            self.assertEqual(failure.get("code"), "voice_sample_mismatch")
            self.assertIsNone(rejected.verified_phone_end_ns())
            self._release_voice(service)

            phone.send(
                "voice_start", request="rec-stop", profile="general", mode="streaming_v2",
                controlEpoch=epoch,
            )
            self._pump(service, phone, "voice_ready")
            phone.send("voice_cancel", request="rec-stop", controlEpoch=epoch)
            self.assertEqual(self._pump(service, phone, "voice_done")["type"], "voice_done")
            self.assertGreaterEqual(routes[-1].closes, 1)
            self.assertTrue(voice._job.cancelled.is_set())
        finally:
            if previous is None:
                os.environ.pop("CLICKPILOT_REALTIME_DICTATION_QA", None)
            else:
                os.environ["CLICKPILOT_REALTIME_DICTATION_QA"] = previous

    def _end_voice(self, phone, request, pcm, frames, epoch, **overrides):
        import hashlib
        fields = dict(
            request=request, frame_count=frames, total_samples=len(pcm) // 2,
            source_cutoff_samples=len(pcm) // 2, pcm_sha256=hashlib.sha256(pcm).hexdigest(),
            controlEpoch=epoch,
        )
        fields.update(overrides)
        phone.send("voice_end", **fields)

    def _arm_ime(self, service):
        binding = service._voice_bindings[A]
        self.assertTrue(service.arm_external_ime(
            A, binding.recording_id, binding.epoch, binding.connection_id, original_editor=HOST_EDITOR,
        ))

    def _release_voice(self, service):
        self._wait_until(lambda: any(hold.local_settled for hold in service.book.voice_holds.values()))
        for recording_id, item in list(service.book.voice_holds.items()):
            if not item.ime_settled:
                self.assertTrue(service.confirm_external_ime(
                    item.phone_id, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
                ))

    def _collect_voice(self, service, peer):
        found = []
        for _ in range(100):
            service.pump_deadlines()
            for frame in peer.drain():
                if frame.get("type") in {"voice_ready", "voice_done", "voice_error"}:
                    found.append(frame["type"])
            if found and found[-1] in {"voice_done", "voice_error"}:
                return found
            time.sleep(0.02)
        self.fail(found)

    def _pump(self, service, peer, kind):
        for _ in range(150):
            service.pump_deadlines()
            for frame in peer.drain():
                if frame.get("type") in {kind, "voice_error"}:
                    self.assertEqual(frame.get("type"), kind, frame)
                    return frame
            time.sleep(0.02)
        self.fail(kind)

    def _wait_frames(self, stream, kind):
        found = {}

        def ready():
            frames = stream.take_frames()
            for frame in frames:
                if frame.get("type") == kind:
                    found["frame"] = frame
                    return True
            return False

        self._wait_until(ready)
        return found["frame"]

    def _wait_until(self, ready):
        for _ in range(50):
            if ready():
                return
            time.sleep(0.02)
        self.fail("timed out")


class _BlockingStream:
    def __init__(self):
        self._inbox = bytearray()
        self._outbox = bytearray()
        self._lock = threading.Lock()
        self._data = threading.Event()
        self._closed = False
        self._decoder = None

    def feed(self, data):
        with self._lock:
            self._inbox.extend(data)
        self._data.set()

    def recv(self, size):
        while True:
            with self._lock:
                if self._inbox:
                    out = bytes(self._inbox[:size])
                    del self._inbox[:size]
                    if not self._inbox:
                        self._data.clear()
                    return out
                if self._closed:
                    return b""
            self._data.wait()

    def sendall(self, data):
        with self._lock:
            if self._closed:
                raise OSError("closed")
            self._outbox.extend(data)

    def release_readers(self):
        with self._lock:
            self._closed = True
        self._data.set()

    def close(self):
        from motedeck.mobile_controller.windows.server_v2 import release_stream
        release_stream(self)

    def take_frames(self):
        from motedeck.mobile_controller.control.protocol_v2 import Decoder
        if self._decoder is None:
            self._decoder = Decoder()
        with self._lock:
            data = bytes(self._outbox)
            self._outbox.clear()
        return self._decoder.feed(data)


if __name__ == "__main__":
    unittest.main()
