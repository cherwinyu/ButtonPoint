"""HID input continuity using only simulated reports and a local pipe."""
import asyncio
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from motedeck import chromecast_hid_worker as worker
from motedeck.chromecast_buttons import HidButtonReceiver
from motedeck.chromecast_channel import Channel, SessionIdentity


def report(code, stamp):
    return ("report", bytes([code, 0, 0, 0, 0, 0, 0, 0]).hex(), stamp)


class HidRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def run_reports(self, batches, *, stop=True, source_checks=None):
        identity = SessionIdentity.create("a" * 64)
        commands = Channel(identity, commands=True)
        events = Channel(identity, commands=False)
        frames = []
        incoming = [commands.encode("start", mode="run", voice=False)]
        pipe = SimpleNamespace(read=lambda: incoming.pop(0) if incoming else None,
                               write=lambda raw: frames.append(events.decode(raw)))
        now = [100.]
        remaining = iter(batches)

        def poll():
            try:
                now[0], batch = next(remaining)
            except StopIteration:
                if stop:
                    incoming.append(commands.encode("stop"))
                else:
                    now[0] += 11
                return []
            return batch

        device = SimpleNamespace(open=AsyncMock(), changed=asyncio.Event(),
                                 close_voice=AsyncMock(), close=Mock())
        tap = Mock()
        tap.poll.side_effect = poll
        tap.source_alive.return_value = True
        if source_checks:
            tap.source_alive.side_effect = source_checks
        with (patch.object(worker, "_selected", return_value=True),
              patch.object(worker, "inspect_peer"), patch.object(worker, "verify_peer"),
              patch.object(worker, "time", SimpleNamespace(monotonic=lambda: now[0])),
              patch.object(worker, "SelectedDevice", return_value=device) as open_device,
              patch.object(worker, "HidTap", return_value=tap)):
            result = await asyncio.wait_for(worker.receive(identity, SimpleNamespace(pid=1), pipe), 3)

        self.assertEqual(result, 0)
        open_device.assert_called_once_with(identity.entity)
        tap.start.assert_called_once_with()
        tap.close.assert_called_once_with()
        device.close.assert_called_once_with()
        self.assertEqual([frame["seq"] for frame in frames], list(range(1, len(frames) + 1)))
        self.assertEqual(sum(frame["type"] == "ready" for frame in frames), 1)
        return ([(f["button"], f["action"]) for f in frames if f["type"] == "edge"],
                (frames[-1]["type"], frames[-1]["reason"]))

    async def test_stop_cancels_owned_symbol_lookup_before_terminal_receipt(self):
        identity = SessionIdentity.create("a" * 64)
        commands = Channel(identity, commands=True)
        events = Channel(identity, commands=False)
        incoming = [commands.encode("start", mode="run", voice=False)]
        frames = []
        started, cancelled, finished = (threading.Event() for _ in range(3))

        def slow_symbol_lookup():
            started.set()
            if cancelled.wait(1):
                finished.set()

        def write(raw):
            frame = events.decode(raw)
            if frame["type"] == "stopped":
                self.assertTrue(finished.is_set())
            frames.append(frame)

        def read():
            if incoming:
                return incoming.pop(0)
            if started.is_set() and not commands.closed:
                return commands.encode("stop")
            return None

        pipe = SimpleNamespace(read=read, write=write)
        device = SimpleNamespace(open=AsyncMock(), changed=asyncio.Event(),
                                 close_voice=AsyncMock(), close=Mock())
        tap = Mock()
        tap.start.side_effect = slow_symbol_lookup
        tap.cancel_start.side_effect = cancelled.set
        with (patch.object(worker, "_selected", return_value=True),
              patch.object(worker, "inspect_peer"), patch.object(worker, "verify_peer"),
              patch.object(worker, "SelectedDevice", return_value=device),
              patch.object(worker, "HidTap", return_value=tap)):
            result = await asyncio.wait_for(worker.receive(identity, SimpleNamespace(pid=1), pipe), 2)

        self.assertEqual(result, 0)
        self.assertEqual(frames[-1]["type"], "stopped")
        self.assertFalse(any(frame["type"] == "ready" for frame in frames))
        tap.cancel_start.assert_called_once_with()
        tap.close.assert_called_once_with()

    async def test_late_release_cancels_then_only_live_neutral_rearms(self):
        edges, terminal = await self.run_reports([
            (100., [("hook_ready", "", 100.), report(7, 100.)]),
            # The delayed release cannot execute an action. Even recent queued
            # neutral/press reports that predate cancellation cannot rearm.
            (102., [report(0, 100.1), report(0, 101.8), report(5, 101.9)]),
            (102.2, [report(5, 102.1), report(0, 102.15), report(3, 102.2)]),
            (102.3, [report(0, 102.3)]),
        ])
        self.assertEqual(edges, [("ok", "down"), ("ok", "cancel"),
                                 ("up", "down"), ("up", "up")])
        self.assertEqual(terminal, ("stopped", "stopped"))

    async def test_stop_and_lost_lease_during_resync(self):
        for stop, terminal in ((True, ("stopped", "stopped")), (False, ("error", "peer_lost"))):
            with self.subTest(stop=stop):
                edges, ending = await self.run_reports([
                    (100., [("hook_ready", "", 100.), report(7, 100.)]),
                    (102., [report(0, 100.5)]),
                ], stop=stop)
                self.assertEqual(edges, [("ok", "down"), ("ok", "cancel")])
                self.assertEqual(ending, terminal)

    async def test_future_timestamp_and_detached_source_remain_terminal(self):
        for fault, reason in ((report(0, 101.), "capture_lost"),
                              (("error", "hid_host_detached", 0.), "hid_capture_failed")):
            with self.subTest(reason=reason):
                edges, terminal = await self.run_reports([
                    (100., [("hook_ready", "", 100.), report(7, 100.), fault]),
                ])
                self.assertEqual(edges, [("ok", "down"), ("ok", "cancel")])
                self.assertEqual(terminal, ("error", reason))

    async def test_rearm_checks_current_source_before_forwarding_next_press(self):
        edges, terminal = await self.run_reports([
            (100., [("hook_ready", "", 100.), report(7, 100.)]),
            (102., [report(0, 100.1)]),
            (102.2, [report(0, 102.1), report(3, 102.2)]),
        ], source_checks=[True, True, False])
        self.assertEqual(edges, [("ok", "down"), ("ok", "cancel")])
        self.assertEqual(terminal, ("error", "hid_source_unconfirmed"))


class HidReportTests(unittest.TestCase):
    def test_malformed_or_reordered_reports_still_stop_during_resync(self):
        for value, stamp, reason in ((bytes([255]) + bytes(7), 102., "unknown_key_report"),
                                     (bytes(8), 99., "source_time_reversed")):
            with self.subTest(reason=reason):
                receiver = HidButtonReceiver("entity", "run")
                receiver.confirm_source()
                receiver.feed(bytes(8), 100., received_at=101.01)
                self.assertEqual(receiver.feed(value, stamp, received_at=102.), [])
                self.assertTrue(receiver.stopped)
                self.assertEqual(receiver.reason, reason)

    def test_cancel_routes_to_host_without_running_release_binding(self):
        from motedeck.app_chromecast_voice import ChromecastVoiceMixin

        receiver = HidButtonReceiver("entity", "run")
        receiver.confirm_source()
        key = bytes([7]) + bytes(7)
        self.assertEqual(receiver.feed(key, 100., received_at=101.)[0].action, "down")
        cancel, = receiver.feed(bytes(8), 100.1, received_at=101.2)
        host = Mock()
        ChromecastVoiceMixin._route_chromecast_edge(host, cancel)
        host._cancel_input_gestures_for_buttons.assert_called_once_with(
            {"ok"}, reason="chromecast_cancel", block_until_release=False)
        host._on_button_event.assert_not_called()
