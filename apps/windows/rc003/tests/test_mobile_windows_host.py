"""Host tests use no Bluetooth, desktop injection, IME or external process."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from motedeck.mobile_controller.windows.host import PhoneHost, ReceiverBusy, ReceiverOwner

PC1, PC2 = "AABBCDD00110", "AABBCDD00111"


class Server:
    def __init__(self, devices):
        self.devices, self.running = devices, False
        self.start_count = self.close_count = 0
        self.invalidations = []
        self.start_error = False
        self.start_gate = None
        self.starting = threading.Event()
        self.clean = True
        self.invalidate_clean = None

    def start(self):
        self.start_count += 1
        self.starting.set()
        if self.start_gate:
            self.start_gate.wait(2)
        if self.start_error:
            raise RuntimeError("fixture start failed")
        self.running = True

    def close(self):
        self.close_count += 1
        if self.clean:
            self.running = False
        return self.clean

    def invalidate(self, device_id):
        self.invalidations.append(device_id)
        return self.invalidate_clean


class Voice:
    available = False


class TestOwner:
    def __init__(self):
        self.closed = False
        self.close_error = False

    def close(self):
        if self.close_error:
            raise OSError("fixture owner close failed")
        self.closed = True


class PhoneHostTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "private"
        self.clock = 100.
        self.servers = []
        self.owners = []

        def create(*, devices):
            server = Server(devices)
            self.servers.append(server)
            return server, Voice()

        def acquire():
            if self.owners and not self.owners[-1].closed:
                raise ReceiverBusy()
            owner = TestOwner()
            self.owners.append(owner)
            return owner

        self.host = PhoneHost(self.path, server_factory=create,
                              owner_factory=acquire, clock=lambda: self.clock)
        self.create = create
        self.acquire = acquire
        self.addCleanup(self.host.shutdown)

    def wait(self, phase):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            worker = self.host._worker
            if worker:
                worker.join(.02)
            if self.host.status().phase == phase:
                return
        self.fail(f"expected {phase}; got {self.host.status()}")

    def enable(self):
        self.assertTrue(self.host.set_enabled(True))
        self.wait("listening")
        return self.servers[-1]

    def enroll(self, server, device):
        invite = self.host.invite()
        server.devices.observe(device)
        return self.host.approve(device, invite, name="Test Phone")

    def test_control_admission_is_restored_without_replaying_active_control(self):
        from motedeck.mobile_controller.windows.control_service import ControlService

        server = self.enable()
        gate = server.devices

        def create_control(devices):
            return ControlService(
                devices, None, PC1, initial_admission=devices.control_admission(),
                save_admission=devices.save_control_admission,
            )

        server.control = create_control(gate)
        self.assertEqual(self.host.control_surface().admission, "accepting")
        self.assertTrue(self.host.set_control_admission("paused"))
        self.assertEqual(self.host.control_surface().admission, "paused")
        self.assertTrue(self.host.shutdown())
        reopened = PhoneHost(self.path, server_factory=self.create, owner_factory=self.acquire)
        self.addCleanup(reopened.shutdown)
        self.assertTrue(reopened.start_configured())
        reopened._worker.join(2)
        recreated = self.servers[-1]
        recreated.control = create_control(recreated.devices)
        self.assertEqual(reopened.control_surface().admission, "paused")
        self.assertIsNone(reopened.control_surface().active_phone)
        self.assertTrue(reopened.set_control_admission("accepting"))
        self.assertEqual(recreated.devices.control_admission(), "accepting")

    def test_no_transport_before_explicit_enable_and_restart_without_rc003(self):
        self.assertFalse(self.host.start_configured())
        self.assertEqual(self.servers, [])
        self.assertFalse(self.path.exists())
        server = self.enable()
        self.assertEqual(server.start_count, 1)
        self.assertFalse(self.host.status().voice_available)
        self.assertTrue(self.host.shutdown())
        self.assertEqual(server.close_count, 1)
        other = PhoneHost(self.path, server_factory=self.create, owner_factory=self.acquire)
        self.addCleanup(other.shutdown)
        self.assertEqual(len(self.servers), 1)
        self.assertTrue(other.start_configured())
        other._worker.join(2)
        self.assertEqual(other.status().phase, "listening")
        self.assertEqual(len(self.servers), 2)

    def test_v2_first_contact_requires_an_open_invite_and_explicit_approval(self):
        from motedeck.mobile_controller.control.protocol_v2 import HELLO_CAPABILITIES, ProtocolError
        from motedeck.mobile_controller.windows.control_service import ControlService

        server = self.enable()
        service = ControlService(server.devices, None, PC2)
        hello = {"v": 2, "type": "hello", "role": "phone", "proto": 1,
                 "capabilities": dict(HELLO_CAPABILITIES)}
        self.assertTrue(service.accept_hello(PC1, hello).closed)
        self.assertEqual(self.host.devices(), [])
        ticket = self.host.invite()
        with self.assertRaises(ProtocolError):
            service.accept_hello(PC1, {**hello, "deviceId": PC2})
        self.assertTrue(service.accept_hello(PC1, {**hello, "capabilities": {}}).closed)
        self.assertEqual(self.host.devices(), [])

        denied = service.accept_hello(PC1, hello)
        self.assertTrue(denied.closed)
        self.assertIsNone(denied.session)
        self.assertFalse(server.devices.authorize(PC1))
        self.assertEqual([(d["device_id"], d["state"], d["invite"]) for d in self.host.devices()],
                         [(PC1, "pending", ticket)])
        self.clock += 61
        with self.assertRaises(PermissionError):
            self.host.approve(PC1, ticket)
        fresh = self.host.invite()
        with self.assertRaises(PermissionError):
            self.host.approve(PC1, fresh)
        self.assertTrue(service.accept_hello(PC1, hello).closed)
        self.host.approve(PC1, fresh, name="Test phone")
        self.assertTrue(denied.closed)
        link = service.accept_hello(PC1, hello)
        self.assertFalse(link.closed)
        self.assertIsNotNone(link.session)
        self.assertIsNone(service.snapshot().active_phone)
        self.assertTrue(self.host.permission(PC1, "revoke"))
        self.assertTrue(service.accept_hello(PC1, hello).closed)
        self.assertIsNone(self.host.devices()[0]["invite"])
        self.assertFalse(server.devices.authorize(PC1))

    def test_finished_invites_free_pending_capacity_without_losing_approved_devices(self):
        server = self.enable()
        self.enroll(server, PC2)
        for round_no, finish in enumerate(("cancel", "expire", "replace")):
            with self.subTest(finish=finish):
                stale = self.host.invite()
                for i in range(32):
                    server.devices.observe(f"{0x1000 + 32 * round_no + i:012X}")
                self.assertEqual(sum(d["state"] == "pending" for d in self.host.devices()), 32)
                if finish == "cancel":
                    self.host.cancel_invite()
                elif finish == "expire":
                    self.clock += 61
                    self.assertIsNone(self.host.status().invite)
                ticket = self.host.invite()
                with self.assertRaises(PermissionError):
                    self.host.approve(PC1, stale)
                server.devices.observe(PC1)
                self.assertTrue(server.devices.authorize(PC2))
                self.assertEqual([d["device_id"] for d in self.host.devices()
                                  if d["invite"] == ticket], [PC1])
        self.host.approve(PC1, ticket)
        self.assertTrue(server.devices.authorize(PC1))

    def test_invite_needs_fresh_observation_exact_generation_and_is_single_use(self):
        server = self.enable()
        server.devices.observe(PC1)
        self.assertEqual(self.host.devices(), [])
        first = self.host.invite()
        with self.assertRaises(PermissionError):
            self.host.approve(PC1, first)
        server.devices.observe(PC1)
        server.devices.observe(PC2)
        second = self.host.invite()
        with self.assertRaises(PermissionError):
            self.host.approve(PC1, first)
        server.devices.observe(PC1)
        self.assertEqual(self.host.devices()[0]["invite"], second)
        with self.assertRaises(PermissionError):
            self.host.approve(PC2, second)
        self.host.approve(PC1, second, name="Test Phone")
        self.assertTrue(server.devices.authorize(PC1))
        self.assertFalse(server.devices.authorize(PC2))
        with self.assertRaises(PermissionError):
            self.host.approve(PC1, second)

    def test_invite_expiry_pause_resume_revoke_and_profile_scope(self):
        server = self.enable()
        ticket = self.host.invite()
        server.devices.observe(PC1)
        self.clock += 61
        self.assertIsNone(self.host.status().invite)
        with self.assertRaises(PermissionError):
            self.host.approve(PC1, ticket)
        self.enroll(server, PC1)
        self.assertEqual(server.devices.profile(PC1)["revision"], 0)
        server.devices.update_profile(PC1, 0, {"keyboard.enter": "keyboard.enter"})
        self.assertEqual(self.host.devices()[0]["revision"], 1)
        self.assertTrue(self.host.permission(PC1, "pause"))
        self.assertFalse(server.devices.authorize(PC1))
        self.assertEqual(server.invalidations, [PC1])
        with self.assertRaises(PermissionError):
            server.devices.profile(PC1)
        self.assertTrue(self.host.permission(PC1, "resume"))
        self.assertTrue(server.devices.authorize(PC1))
        server.invalidate_clean = False
        self.assertFalse(self.host.permission(PC1, "revoke"))
        self.assertEqual(self.host.status().problem, "session_invalidation")
        self.assertFalse(server.devices.authorize(PC1))
        self.assertEqual(self.host.devices()[0]["state"], "revoked")
        self.assertEqual(server.invalidations, [PC1, PC1])

    def test_failed_close_keeps_owner_and_no_auto_reenable(self):
        server = self.enable()
        self.enroll(server, PC1)
        server.clean = False
        self.assertTrue(self.host.set_enabled(False))
        self.wait("blocked")
        self.assertFalse(server.devices.authorize(PC1))
        self.assertFalse(self.host.status().configured)
        self.assertFalse(self.host.set_enabled(True))
        self.assertEqual(self.servers, [server])
        self.assertFalse(self.owners[0].closed)
        server.clean = True
        self.assertTrue(self.host.shutdown())
        self.assertEqual(server.close_count, 2)
        self.assertTrue(self.owners[0].closed)

    def test_second_receiver_waits_for_native_cleanup_and_can_retry(self):
        server = self.enable()
        second = PhoneHost(self.path.parent / "second", server_factory=self.create,
                           owner_factory=self.acquire)
        self.addCleanup(second.shutdown)
        server.clean = False
        self.assertTrue(self.host.set_enabled(False))
        self.wait("blocked")
        self.assertTrue(second.set_enabled(True))
        second._worker.join(2)
        self.assertEqual(second.status().problem, "receiver_busy")
        self.assertEqual(self.servers, [server])
        server.clean = True
        self.assertTrue(self.host.set_enabled(False))
        self.wait("off")
        self.assertTrue(second.set_enabled(True))
        second._worker.join(2)
        self.assertEqual(second.status().phase, "listening")

    def test_owner_close_failure_is_retried_without_reclosing_listener(self):
        server = self.enable()
        self.owners[0].close_error = True
        self.assertTrue(self.host.set_enabled(False))
        self.wait("blocked")
        self.assertFalse(self.host.set_enabled(True))
        self.owners[0].close_error = False
        self.assertTrue(self.host.shutdown())
        self.assertTrue(self.owners[0].closed)
        self.assertEqual(server.close_count, 1)

    @unittest.skipUnless(sys.platform == "win32", "Windows service ownership")
    def test_win32_owner_prevents_second_process_then_allows_restart(self):
        command = [sys.executable, "-c", (
            "from motedeck.mobile_controller.windows.host import ReceiverBusy, ReceiverOwner\n"
            "try:\n"
            "    claim = ReceiverOwner()\n"
            "except ReceiverBusy:\n"
            "    raise SystemExit(42)\n"
            "claim.close()\n"
        )]
        claim = ReceiverOwner()
        try:
            self.assertEqual(subprocess.run(command, timeout=5).returncode, 42)
        finally:
            claim.close()
        self.assertEqual(subprocess.run(command, timeout=5).returncode, 0)

    def test_failed_listener_health_is_not_hidden(self):
        server = self.enable()
        self.enroll(server, PC1)
        server.running = False
        self.assertEqual(self.host.status().phase, "blocked")
        self.assertEqual(self.host.status().problem, "listen_lost")
        self.assertFalse(server.devices.authorize(PC1))
        self.assertFalse(self.host.set_enabled(True))

    def test_resume_credentials_follow_bond_and_persisted_authorization(self):
        server = self.enable()
        self.enroll(server, PC1)
        self.enroll(server, PC2)
        token = lambda s, key: s.devices.resume_token(key, s.devices.lease(key))
        first = token(server, PC1)
        self.assertNotEqual(first, token(server, PC2))
        self.assertTrue(self.host.set_enabled(False))
        self.wait("off")
        server = self.enable()
        self.assertEqual(first, token(server, PC1))
        self.assertTrue(self.host.permission(PC1, "pause"))
        self.assertTrue(self.host.permission(PC1, "resume"))
        second = token(server, PC1)
        self.assertNotEqual(first, second)
        self.assertTrue(self.host.permission(PC1, "revoke"))
        self.enroll(server, PC1)
        third = token(server, PC1)
        self.assertNotIn(third, (first, second))
        self.assertTrue(self.host.shutdown())
        reopened = PhoneHost(
            self.path, server_factory=self.create, owner_factory=self.acquire, clock=lambda: self.clock,
        )
        self.addCleanup(reopened.shutdown)
        self.assertTrue(reopened.start_configured())
        reopened._worker.join(2)
        self.assertEqual(reopened.status().phase, "listening")
        self.assertIsNot(server, self.servers[-1])
        self.assertEqual(third, token(self.servers[-1], PC1))

    def test_starting_panic_never_admits_and_remains_off_after_restart(self):
        unblock = threading.Event()
        def started(*, devices):
            server, voice = self.create(devices=devices)
            server.start_gate = unblock
            return server, voice
        self.host._factory = started
        self.assertTrue(self.host.set_enabled(True))
        self.addCleanup(unblock.set)
        while not self.servers:
            time.sleep(.002)
        self.assertTrue(self.servers[0].starting.wait(1))
        self.assertTrue(self.host.emergency_stop())
        self.assertFalse(self.servers[0].devices.authorize(PC1))
        unblock.set()
        self.wait("off")
        self.assertFalse(PhoneHost(self.path, server_factory=self.create).start_configured())

    def test_failed_panic_persistence_leaves_dirty_marker_and_denies_restart(self):
        server = self.enable()
        self.enroll(server, PC1)
        with patch("motedeck.mobile_controller.windows.host._save_preference", side_effect=PermissionError()):
            self.assertTrue(self.host.emergency_stop())
            self.wait("error")
        self.assertFalse(server.devices.authorize(PC1))
        self.assertFalse(PhoneHost(self.path, server_factory=self.create).start_configured())

    def test_shutdown_racing_start_closes_same_server_without_admission(self):
        blocker = threading.Event()

        def blocked_start(*, devices):
            server, voice = self.create(devices=devices)
            server.start_gate = blocker
            return server, voice

        self.host._factory = blocked_start
        self.assertTrue(self.host.set_enabled(True))
        while not self.servers:
            time.sleep(.001)
        server = self.servers[0]
        self.assertTrue(server.starting.wait(1))
        self.assertFalse(self.host.shutdown(timeout=.01))
        self.assertFalse(server.devices.authorize(PC1))
        blocker.set()
        self.assertTrue(self.host.shutdown(timeout=1))
        self.assertEqual(server.close_count, 1)
        self.assertEqual(self.servers, [server])

    def test_malformed_config_preserved_and_enable_refused(self):
        self.path.mkdir()
        prefs = self.path / "phone-controller-settings.json"
        prefs.write_text('{"schema":1,"enabled":"yes"}')
        host = PhoneHost(self.path, server_factory=self.create, owner_factory=self.acquire)
        self.assertEqual(host.status().phase, "unavailable")
        self.assertFalse(host.set_enabled(True))
        self.assertFalse(host.start_configured())
        self.assertEqual(prefs.read_text(), '{"schema":1,"enabled":"yes"}')
        self.assertEqual(self.servers, [])

    def test_preference_failure_rolls_back_start(self):
        with patch("motedeck.mobile_controller.windows.host._save_preference", side_effect=PermissionError()):
            self.assertTrue(self.host.set_enabled(True))
            self.wait("error")
        self.assertEqual(self.host.status().problem, "preference")
        self.assertEqual(self.servers[0].close_count, 1)
        self.assertFalse(self.host.status().configured)
