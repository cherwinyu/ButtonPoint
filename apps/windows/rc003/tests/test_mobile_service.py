import base64
import importlib.util
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from motedeck.mobile_controller.windows.arbiter import InputArbiter
from motedeck.mobile_controller.windows.backend import BackendError, WindowsBackend
from motedeck.mobile_controller.windows.devices import DeviceRegistry
from motedeck.mobile_controller.windows.protocol import Decoder, InvalidMessage, encode, load_actions
from motedeck.mobile_controller.windows.server import MobileServer
from motedeck.mobile_controller.windows.task_view import ControlUnavailable


class Output:
    def __init__(self):
        self.events = []

    def action(self, ident, *, source=None, check_session=None):
        self.events.append(ident)

    def move(self, x, y):
        self.events.append(("move", x, y))

    def scroll(self, x, y):
        self.events.append(("scroll", x, y))

    def button(self, b, down):
        self.events.append((b, down))


class Voice:
    def __init__(self):
        self.events = []

    def start(self, source, profile):
        self.events.append(("start", profile))

    def write(self, source, audio):
        self.events.append(("write", audio))

    def end(self, source, *, cancel):
        self.events.append(("end", cancel))


DEVICE = "0011AABB3478"


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.d = DeviceRegistry(Path(self.dir.name) / "devices.json")
        self.out, self.voice = Output(), Voice()
        self.s = MobileServer(None, self.out, self.d, self.voice)
        self.decode = Decoder()
        self.seq = 0

    def connect(self, approve=True, resume_token=None):
        if approve:
            self.d.observe(DEVICE)
            self.d.approve(DEVICE)
        h, self.p = socket.socketpair()
        for sock in (h, self.p):
            sock.settimeout(0.18)
        self.addCleanup(self.p.close)
        self.issues = []
        def run():
            with h:
                try:
                    self.s.handle(h, DEVICE)
                except (EOFError, InvalidMessage, OSError) as exc:
                    self.issues.append(exc)
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()
        hello = {"v": 1, "type": "hello"}
        if resume_token is not None:
            hello["resume_token"] = resume_token
        self.p.sendall(encode(hello))
        result = self.decode.receive(self.p)
        self.session = result.get("session")
        return result

    def send(self, typ, **payload):
        self.seq += 1
        self.p.sendall(encode(dict(v=1, type=typ, session=self.session, seq=self.seq, **payload)))

    def until_pong(self):
        self.send("ping")
        self.assertEqual(self.decode.receive(self.p)["type"], "pong")

    def end(self):
        self.p.close()
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())

    def test_negotiated_pointer_rejects_closed_gestures_and_preserves_barriers(self):
        events = self.out.events

        class Pointer:
            def begin(self):
                events.append("begin")

            def cancel(self):
                events.append("release")

            def move(self, dx, dy):
                events.append(("w2", dx, dy))
                return True

        class CandidateOutput(Output):
            def new_owned_pointer(self):
                return Pointer()

            def run_owned_pointer(self, operation):
                return operation()

        out = CandidateOutput()
        out.events = events
        self.s = MobileServer(None, out, self.d, self.voice)
        self.assertTrue(self.connect()["capabilities"]["pointer_gesture"])
        self.send("pointer_begin", gesture=1)
        self.send("move", gesture=1, dx=4, dy=0)
        self.send("pointer_end", gesture=1)
        self.send("move", gesture=1, dx=99, dy=0)
        self.send("pointer_begin", gesture=2)
        self.send("scroll", dx=0, dy=1)
        self.send("move", gesture=2, dx=99, dy=0)
        self.send("pointer_begin", gesture=3)
        self.send("pointer_cancel", gesture=3)
        self.send("move", gesture=3, dx=99, dy=0)
        self.until_pong()
        self.assertEqual(events, ["begin", ("w2", 4, 0), "release", "begin",
                                  "release", ("scroll", 0, 1), "begin", "release"])
        self.end()

    def test_unauthorized_is_observed_not_executed(self):
        self.assertEqual(self.connect(False)["type"], "denied")
        self.end()
        self.assertEqual(self.out.events, [])
        self.assertEqual(self.d.snapshot()[0]["state"], "pending")

    def test_resume_requires_current_credential_and_gets_fresh_session(self):
        current = "a" * 64
        self.s = MobileServer(None, self.out, self.d, self.voice, resume_token=lambda _address, _grant: current)
        original = self.connect()
        self.assertEqual(original["resume_token"], current)
        self.end()
        self.assertNotEqual(original["session"], self.connect(False, current)["session"])
        self.end()
        current = "b" * 64
        self.assertEqual(self.connect(False, original["resume_token"])["type"], "denied")
        self.end()
        self.assertEqual(self.out.events, [])

    def test_hello_waits_for_a_listener_that_has_not_finished_starting(self):
        with patch.object(self.d, "starting", create=True, side_effect=[True, True, False]) as starting:
            self.assertEqual(self.connect()["type"], "ready")
            self.assertEqual(starting.call_count, 3)
        self.end()

    def test_hello_wait_stops_without_admission_during_panic(self):
        def stopped():
            self.s._stop.set()
            return True

        with patch.object(self.d, "starting", create=True, side_effect=stopped):
            with self.assertRaises(EOFError):
                self.connect()
        self.end()
        self.assertEqual(self.out.events, [])

    def test_task_view_and_its_remap_preserve_the_session_even_if_unavailable(self):
        native = Mock()
        backend = WindowsBackend(native=native, eligible=lambda: True)
        self.s = MobileServer(None, backend, self.d, self.voice)
        self.assertEqual(self.connect()["type"], "ready")
        self.d.update_profile(DEVICE, 0, {"keyboard.copy": "window.switch_app"})
        with patch("motedeck.mobile_controller.windows.task_view.open_task_view") as open_view:
            for ident in ("window.switch_app", "keyboard.copy"):
                open_view.side_effect = None
                open_view.return_value = Mock()
                open_view.return_value.visible.return_value = False
                self.send("action", id=ident)
                self.until_pong()
                open_view.return_value = False
                self.send("action", id=ident)
                response = self.decode.receive(self.p)
                self.assertEqual((response["type"], response["code"]), ("error", "action_unavailable"))
                open_view.side_effect = ControlUnavailable()
                self.send("action", id=ident)
                response = self.decode.receive(self.p)
                self.assertEqual((response["type"], response["code"]), ("error", "task_view_open_failed"))
            self.assertEqual(open_view.call_count, 6)
        self.assertEqual(native.mock_calls, [])
        self.send("action", id="keyboard.enter")
        self.until_pong()
        native.send_key_combo_tap.assert_called_once_with(("enter",))
        self.end()

    def test_task_view_rechecks_the_original_session_after_control_lookup(self):
        for change in ("stop", "expire", "pause_and_resume"):
            with self.subTest(change=change):
                now = [100.0]
                self.seq = 0
                submitted = Mock()
                backend = WindowsBackend(native=Mock(), eligible=lambda: True)
                self.s = MobileServer(None, backend, self.d, clock=lambda: now[0])

                def delayed_lookup(before_toggle, owner):
                    if change == "stop":
                        self.s.close()
                    elif change == "expire":
                        now[0] += 2
                    else:
                        self.d.pause(DEVICE)
                        self.d.resume(DEVICE)
                    before_toggle()
                    submitted()
                    return True

                with patch("motedeck.mobile_controller.windows.task_view.open_task_view",
                           side_effect=delayed_lookup) as lookup:
                    self.assertEqual(self.connect()["type"], "ready")
                    self.send("action", id="window.switch_app")
                    self.worker.join(2)
                    self.assertFalse(self.worker.is_alive())
                    lookup.assert_called_once()
                submitted.assert_not_called()
                self.assertTrue(self.issues)
                self.p.close()

    def test_catalog_and_drag_release(self):
        self.assertEqual(self.connect()["type"], "ready")
        for ident in sorted(load_actions()):
            self.send("action", id=ident)
        self.send("drag", enabled=True)
        self.until_pong()
        self.end()
        self.assertEqual(self.out.events[:31], sorted(load_actions()))
        self.assertEqual(self.out.events[31:], [("left",True), ("left",False)])

    def test_ambiguous_native_tap_disables_mobile_listener(self):
        self.connect()
        def interrupted(_):
            raise BackendError("cleanup_unconfirmed")
        self.out.action = interrupted
        self.send("action", id="keyboard.ctrl_enter")
        self.assertEqual(self.decode.receive(self.p)["code"], "input_cleanup_unconfirmed")
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())
        self.assertTrue(self.s._stop.is_set())

    def test_replay_stops_and_does_not_repeat_click(self):
        self.connect()
        data = encode(dict(v=1, type="action", session=self.session, seq=1, id="keyboard.enter"))
        self.p.sendall(data + data)
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())
        self.assertEqual(self.out.events, ["keyboard.enter"])
        self.assertEqual(str(self.issues[-1]), "session_sequence")

    def test_late_voice_cannot_access_new_request(self):
        self.connect()
        self.send("voice_start", request="A")
        self.assertEqual(self.decode.receive(self.p)["type"], "voice_ready")
        self.send("voice_cancel", request="A")
        self.assertEqual(self.decode.receive(self.p)["type"], "voice_done")
        self.send("voice_start", request="B", profile="current")
        self.assertEqual(self.decode.receive(self.p)["type"], "voice_ready")
        b64 = base64.b64encode(b"\x00\x01").decode()
        self.send("voice_data", request="A", pcm=b64)
        self.assertEqual(self.decode.receive(self.p)["type"], "voice_error")
        self.send("voice_data", request="B", pcm=b64)
        self.until_pong()
        self.end()
        self.assertEqual(self.voice.events, [
            ("start","current"),("end",True),("start","current"),("write",b"\x00\x01"),("end",True)])

    def test_config_version_and_literal_direction(self):
        self.connect()
        self.send("config_update", revision=0, bindings={"keyboard.copy":"keyboard.paste"})
        self.assertEqual(self.decode.receive(self.p)["profile"]["revision"], 1)
        self.send("config_update", revision=0, bindings={})
        self.assertEqual(self.decode.receive(self.p)["code"], "profile_conflict")
        self.send("config_update", revision=1, bindings={"keyboard.arrow.up":"pointer.move.up"})
        self.assertEqual(self.decode.receive(self.p)["code"], "invalid_profile")
        self.send("action", id="keyboard.copy")
        self.until_pong()
        self.end()
        self.assertEqual(self.out.events, ["keyboard.paste"])

    def test_guarded_action_rechecks_current_mapping_and_legacy_library_still_remaps(self):
        self.connect()
        enter, paste = "keyboard.enter", "keyboard.paste"
        self.send("action", id=enter, expected=enter)
        self.until_pong()
        self.d.update_profile(DEVICE, 0, {enter: paste})
        self.send("action", id=enter, expected=enter)
        response = self.decode.receive(self.p)
        self.assertEqual((response["type"], response["code"]), ("error", "action_mapping_changed"))
        self.send("action", id=enter)
        self.until_pong()
        self.end()
        self.assertEqual(self.out.events, [enter, paste])

    def test_unknown_expected_action_rejected_without_input(self):
        self.connect()
        self.send("action", id="keyboard.enter", expected="unknown")
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())
        self.assertIsInstance(self.issues[0], InvalidMessage)
        self.assertEqual(self.out.events, [])
        self.end()

    def test_pause_expires_active_scope(self):
        self.connect()
        self.send("drag", enabled=True)
        self.until_pong()
        self.d.pause(DEVICE)
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())
        self.assertEqual(self.out.events, [("left",True),("left",False)])
        self.assertFalse(self.d.authorize(DEVICE))
        self.d.resume(DEVICE)
        self.d.revoke(DEVICE)
        self.assertFalse(DeviceRegistry(self.d._path).authorize(DEVICE))

    def test_pause_then_resume_cannot_reauthorize_old_generation(self):
        self.connect()
        self.send("drag", enabled=True)
        self.until_pong()
        # Hold the registry lock to remove the worker's chance of observing
        # the intermediate paused state. The epoch must still invalidate it.
        with self.d._lock:
            self.d.pause(DEVICE)
            self.d.resume(DEVICE)
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())
        self.assertEqual(self.out.events, [("left", True), ("left", False)])

    def test_dip_feed_cannot_extend_lease(self):
        clock = [0.0]
        self.s.clock = lambda: clock[0]
        self.connect()
        self.send("drag", enabled=True)
        self.until_pong()
        self.p.sendall(struct.pack("!I", 2048) + b"{")
        clock[0] = 2.0
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())
        self.assertEqual(self.out.events, [("left",True),("left",False)])

    def test_holds_only_release_owner(self):
        a = InputArbiter(self.out)
        a.drag("phone", True)
        a.drag("fixture-other", True)
        a.cleanup("phone")
        self.assertEqual(self.out.events, [("left",True)])
        a.cleanup("fixture-other")
        self.assertEqual(self.out.events, [("left",True),("left",False)])


if __name__ == "__main__":
    unittest.main()
