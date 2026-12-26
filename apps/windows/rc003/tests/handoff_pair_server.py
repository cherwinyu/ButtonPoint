"""Two independent Windows control services on localhost TCP.

The phone is the Kotlin V2Phone loop. This process only runs the Windows side.
"""

from __future__ import annotations

import socket
import sys
import tempfile
import threading
import time

from pathlib import Path
from types import SimpleNamespace

from motedeck.mobile_controller.windows.control_service import ControlService
from motedeck.mobile_controller.windows.devices import DeviceRegistry
from motedeck.mobile_controller.windows.host import PhoneHost
from motedeck.mobile_controller.windows.server import MobileServer
from motedeck.mobile_controller.windows.server_v2 import ServerV2, Session, SocketStream
from motedeck.mobile_controller.windows.voice import PhoneDictation

PHONE = "001122334455"
OTHER = "AABBCCDDEEFF"
LEFT = "010101010101"
RIGHT = "020202020202"
HOST_EDITOR = "pair-test-editor"


class Clock:
    def __init__(self) -> None:
        self.now = time.monotonic()
        self._lock = threading.Lock()

    def __call__(self) -> float:
        with self._lock:
            return self.now

    def step(self, seconds: float) -> None:
        with self._lock:
            self.now += seconds


class Grants:
    def __init__(self):
        self._epochs = {PHONE: 1, OTHER: 1}

    def lease(self, phone):
        return self._epochs.get(phone)

    def profile(self, phone):
        return {"revision": 0, "bindings": {}}


class Backend:
    drag_available = False

    def __init__(self, name):
        self.name = name

    def action(self, ident, **_kwargs):
        print(f"INPUT {self.name} {ident}", flush=True)

    def move(self, dx, dy):
        print(f"INPUT {self.name} move", flush=True)

    def scroll(self, dx, dy):
        print(f"INPUT {self.name} scroll", flush=True)

    def button(self, name, pressed):
        return None


class Hold:
    def __init__(self):
        self.release = threading.Event()

    def prepare(self):
        print("SESSION prepare", flush=True)

    def check(self):
        return None

    def deliver(self, data):
        print(f"SESSION deliver {len(data)}", flush=True)

    def close(self):
        print("SESSION close", flush=True)
        self.release.wait(30)


def serve(name, computer, clock, voice=None, devices=None):
    service = ControlService(
        devices or Grants(), Backend(name), computer, clock=clock, voice=voice,
        names={PHONE: "phone", OTHER: "other"},
    )
    service.book.establish = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("establish"))
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    listener.settimeout(0.5)
    server = ServerV2(service, clock=clock)
    return listener, service, server


def accept_loop(listener, server, phone, stop):
    while not stop.is_set():
        try:
            conn, _addr = listener.accept()
        except socket.timeout:
            continue
        except OSError:
            return
        conn.settimeout(None)
        session = Session(server, SocketStream(conn), phone)
        threading.Thread(target=session.run, name=f"pair-{phone}", daemon=True).start()


def announce_requests(service):
    original = service.receive

    def receive(link, message):
        previous_voice = service._voice_bindings.get(link.phone_id)
        original(link, message)
        if message.get("type") == "control_request":
            ident = message.get("requestId")
            request = service.book.requests.get(ident)
            print(f"REQUEST {ident} {request.state.value if request is not None else 'missing'}", flush=True)
        elif message.get("type") == "control_decision":
            print(f"PHONE_DECISION {service.computer_id} {message['requestId']} {message['decision']}", flush=True)
        elif message.get("type") == "voice_start":
            binding = service._voice_bindings.get(link.phone_id)
            if binding is not None and binding is not previous_voice:
                assert service.arm_external_ime(
                    binding.phone_id, binding.recording_id, binding.epoch, binding.connection_id,
                    original_editor=HOST_EDITOR,
                )

    service.receive = receive


def awaiting(service):
    for request in service.book.requests.values():
        if request.state.value == "awaiting_confirm":
            return request.request_id
    return None


def approved_devices(root, side):
    devices = DeviceRegistry(Path(root) / f"test-devices-{side}.json")
    for peer, name in ((PHONE, "phone"), (OTHER, "other")):
        devices.observe(peer)
        devices.approve(peer, name)
    return devices


def admission_pair():
    """Exercise fresh grants and one Android client without device or input access."""
    class Listener:
        def listen(self):
            listener.listen()

        def accept(self):
            stream, _ = listener.accept()
            stream.settimeout(None)
            return stream, PHONE

        def close(self):
            listener.close()

    class Receiver(MobileServer):
        running = False

        def start(self):
            self._v2.start(Listener())
            self.running = True

        def close(self):
            self.running = False
            self._v2.close()
            return True

    def create(*, devices):
        backend = Backend("LEFT")
        receiver = Receiver(None, backend, devices)
        receiver.control = ControlService(devices, backend, LEFT)
        receiver._v2 = ServerV2(receiver.control)
        return receiver, None

    with tempfile.TemporaryDirectory() as folder, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(0.2)
        host = PhoneHost(
            Path(folder), server_factory=create, owner_factory=lambda: SimpleNamespace(close=lambda: None),
        )
        try:
            if not host.set_enabled(True):
                raise RuntimeError("test receiver could not start")
            host._worker.join(5)
            assert host.status().phase == "listening"
            print(f"READY {listener.getsockname()[1]}", flush=True)
            invitation = None
            for line in sys.stdin:
                command = line.strip()
                if command == "STOP":
                    break
                if command == "EMPTY":
                    assert not host.devices()
                elif command == "INVITE":
                    invitation = host.invite()
                elif command == "APPROVE":
                    assert [(row["device_id"], row["invite"]) for row in host.devices()] == [(PHONE, invitation)]
                    host.approve(PHONE, invitation, name="Test phone")
                elif command in {"PAUSE", "RESUME", "REVOKE"}:
                    if not host.permission(PHONE, command.lower()):
                        raise RuntimeError("test grant change failed")
                else:
                    raise ValueError("unknown command")
                assert host.control_surface().active_phone is None
                print(f"DONE {command}", flush=True)
        finally:
            if not host.shutdown(timeout=5):
                raise RuntimeError("test receiver could not stop")


def main():
    if sys.argv[1:] == ["--admission"]:
        admission_pair()
        return
    clock = Clock()
    hold = Hold()
    root = tempfile.mkdtemp(prefix="buttonpoint-pair-")
    voice = PhoneDictation(root, session_factory=lambda _root, _profile, _allowed: hold)
    left_devices = approved_devices(root, "left")
    right_devices = approved_devices(root, "right")
    listener_left, left, server_left = serve("LEFT", LEFT, clock, voice, left_devices)
    listener_right, right, server_right = serve("RIGHT", RIGHT, clock, devices=right_devices)
    announce_requests(left)
    announce_requests(right)
    listener_other, _other_service, server_other = serve("LEFT", LEFT, clock)
    # The second phone shares the left computer's book and service.
    server_other.service = left
    stop = threading.Event()
    threading.Thread(target=accept_loop, args=(listener_left, server_left, PHONE, stop), daemon=True).start()
    threading.Thread(target=accept_loop, args=(listener_right, server_right, PHONE, stop), daemon=True).start()
    threading.Thread(target=accept_loop, args=(listener_other, server_other, OTHER, stop), daemon=True).start()
    announced = False

    def watch():
        nonlocal announced
        while not stop.is_set():
            job = getattr(voice, "_job", None)
            if job is not None and getattr(job, "capture_started", False) and not announced:
                announced = True
                print("VOICE", flush=True)
            time.sleep(0.05)

    threading.Thread(target=watch, daemon=True).start()
    print(
        "READY "
        f"{listener_left.getsockname()[1]} {listener_right.getsockname()[1]} {listener_other.getsockname()[1]}",
        flush=True,
    )
    for line in sys.stdin:
        command = line.strip()
        if command == "RELEASE":
            hold.release.set()
            job = getattr(voice, "_job", None)
            if job is not None:
                job.closed.wait(2)
            deadline = time.time() + 2
            while time.time() < deadline:
                holds = list(left.book.voice_holds.values())
                if holds and all(item.local_settled for item in holds):
                    break
                time.sleep(0.02)
            for recording_id, item in list(left.book.voice_holds.items()):
                if item.local_settled and not item.ime_settled:
                    left.confirm_external_ime(
                        PHONE, recording_id, item.epoch, item.connection_id, observed_editor=HOST_EDITOR,
                    )
            print(f"RELEASED open={len(left.book._open_holds(PHONE))}", flush=True)
        elif command.startswith("STEP "):
            clock.step(float(command.split()[1]))
            left.pump_deadlines()
            right.pump_deadlines()
            states = ",".join(item.state.value for item in left.book.requests.values())
            print(f"STEPPED {states}", flush=True)
        elif command.startswith("PROFILE "):
            _, side, revision, mapped = command.split()
            service = {"LEFT": left, "RIGHT": right}[side]
            profile = service.devices.update_profile(PHONE, int(revision), {"keyboard.enter": mapped})
            print(f"PROFILE {side} {profile['revision']}", flush=True)
        elif command.startswith("END_CONTROL "):
            _, side = command.split()
            service = {"LEFT": left, "RIGHT": right}[side]
            print(f"END_CONTROL {side} {service.end_current_control()}", flush=True)
        elif command.startswith("OFFER "):
            _, side, request_id = command.split()
            service = {"LEFT": left, "RIGHT": right}[side]
            surface = service.request_phone(PHONE, request_id)
            print(f"OFFER {side} {request_id} {surface.phase}", flush=True)
        elif command.startswith("WINDOW "):
            _, decision, request_id = command.split()
            window = SimpleNamespace(_lock=threading.Lock(), _server=SimpleNamespace(control=left))
            shown = left.snapshot()
            PhoneHost.note_control_shown(window, True, request_id, shown.display_generation)
            PhoneHost.decide_control(window, decision, request_id, shown.display_generation)
            request = left.book.requests.get(request_id)
            print(f"WINDOW {decision} {request.state.value if request is not None else 'missing'}", flush=True)
        elif command.startswith("ACCEPT "):
            left.local_decision(command.split()[1], "accept")
            print("DECIDED accept", flush=True)
        elif command.startswith("REJECT "):
            request_id = command.split()[1]
            request = left.book.requests.get(request_id)
            if request is None:
                print("DECIDED reject missing", flush=True)
                continue
            left.local_decision(request_id, "reject")
            print(f"DECIDED reject {left.book.requests[request_id].state.value}", flush=True)
        elif command == "STOP":
            break
    stop.set()
    listener_left.close()
    listener_right.close()
    listener_other.close()


if __name__ == "__main__":
    main()
