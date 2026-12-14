"""Exercise overlapping input and voice faults through the receiver's wire contract."""
import asyncio
from collections import deque
from contextlib import ExitStack
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from motedeck import chromecast_hid_worker as worker
from motedeck.chromecast_channel import Channel, SessionIdentity
from motedeck.chromecast_voice import GET_CAPABILITIES


class ReceiverRecoveryIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        identity = SessionIdentity.create("a" * 64)
        self.commands = Channel(identity, commands=True)
        self.events = Channel(identity, commands=False)
        self.inbox = deque([self.commands.encode("start", mode="run", voice=True)])
        self.outbox = []
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.pipe = SimpleNamespace(read=lambda: self.inbox.popleft() if self.inbox else None,
                                    write=self._receive)
        self.clock_offset = 0.0
        stack.enter_context(mock.patch.object(worker, "time", SimpleNamespace(monotonic=self._now)))
        self.reports = deque([("hook_ready", "", 0)])
        self.tap = mock.Mock()
        self.tap.source_alive.return_value = True
        self.tap.poll.side_effect = self._poll_input
        self.device = mock.Mock(voice_attributes={1: "control", 2: "audio"}, voice_evidence={})
        self.device.changed = asyncio.Event()
        self.device.open = mock.AsyncMock()
        self.opening_task = None
        self.device.open_voice = mock.AsyncMock(side_effect=self._open_voice)
        self.device.reset_voice = mock.AsyncMock()
        self.device.close_voice = mock.AsyncMock()
        self.notifications = deque()
        self.device.poll_voice.side_effect = lambda: (
            [self.notifications.popleft()] if self.notifications else [])
        self.device.write_voice = mock.AsyncMock(side_effect=self._write_voice)
        self.selected = stack.enter_context(mock.patch.object(worker, "_selected", return_value=True))
        stack.enter_context(mock.patch.object(worker, "inspect_peer"))
        stack.enter_context(mock.patch.object(worker, "verify_peer"))
        stack.enter_context(mock.patch.object(worker, "SelectedDevice", return_value=self.device))
        stack.enter_context(mock.patch.object(worker, "HidTap", return_value=self.tap))
        stack.enter_context(mock.patch.object(worker.config, "config_path", return_value="unused"))
        stack.enter_context(mock.patch.object(worker.config, "load_config", return_value={}))
        self.identity = identity

    async def _open_voice(self, **kwargs):
        if self.device.open_voice.await_count == 1:
            self.opening_task = asyncio.current_task()
            raise TimeoutError

    def _write_voice(self, command):
        self.assertEqual(command, GET_CAPABILITIES)
        self.notifications.append((1, bytes.fromhex("0b0100020300f001001a"), time.monotonic()))

    def _receive(self, payload):
        self.outbox.append(self.events.decode(payload))

    def _now(self):
        return time.monotonic() + self.clock_offset

    def _poll_input(self):
        if not self.reports:
            return []
        kind, payload, age = self.reports.popleft()
        return [(kind, payload, self._now() - age)]

    def _report(self, code, *, age=0):
        self.reports.append(("report", bytes([code] + [0] * 7).hex(), age))

    async def _until(self, predicate):
        async def wait():
            while not predicate():
                if self.task.done():
                    last = self.outbox[-1] if self.outbox else {}
                    self.fail(f"Receiver ended before expected event ({last.get('reason')})")
                await asyncio.sleep(.01)

        await asyncio.wait_for(wait(), 5)

    async def _start(self):
        self.task = asyncio.create_task(worker.receive(self.identity, SimpleNamespace(pid=1), self.pipe))
        self.addAsyncCleanup(self._stop)
        await self._until(lambda: self.device.open_voice.await_count == 1)

    async def _stop(self):
        if not self.task.done() and not self.commands.closed:
            self.inbox.append(self.commands.encode("stop"))
        await asyncio.wait_for(self.task, 2)

    def _edges(self):
        return [(e["button"], e["action"]) for e in self.outbox if e["type"] == "edge"]

    async def test_buttons_resynchronize_during_voice_retry_on_same_connection(self):
        reset_completed = asyncio.Event()
        self.device.reset_voice.side_effect = reset_completed.wait
        await self._start()
        self._report(7)
        await self._until(lambda: bool(self._edges()))
        self.clock_offset += 2
        self._report(0, age=1.5)
        self._report(0)
        self._report(7)
        self._report(0)
        await self._until(lambda: len(self._edges()) >= 4)
        self.assertEqual(self._edges(), [("ok", action) for action in ("down", "cancel", "down", "up")])
        self.assertEqual(self.device.open_voice.await_count, 1)
        reset_completed.set()
        await self._until(lambda: any(e.get("event") == "available" and e["data"] == "ready"
                                      for e in self.outbox))
        await self._stop()
        self.assertEqual(self.task.result(), 0)
        self.assertEqual(self.device.open_voice.await_count, 2)
        self.assertEqual(sum(e["type"] == "ready" for e in self.outbox), 1)
        self.assertEqual(self.outbox[-1]["type"], "stopped")
        self.tap.start.assert_called_once()
        self.device.open.assert_awaited_once()

    async def test_stop_during_voice_retry_releases_held_input(self):
        await self._start()
        self._report(7)
        await self._until(lambda: bool(self._edges()))
        await self._stop()
        self.assertEqual(self.task.result(), 0)
        self.assertEqual(self._edges(), [("ok", "down"), ("ok", "cancel")])
        self.assertEqual(self.device.open_voice.await_count, 1)
        self.assertEqual(self.outbox[-1]["type"], "stopped")
        self.assertTrue(self.opening_task.cancelled())
        self.assertFalse(any(e.get("event") == "available" and e["data"] == "ready"
                             for e in self.outbox))
        self.device.close.assert_called_once()

    async def test_device_change_during_voice_retry_disposes_old_connection(self):
        await self._start()
        self.device.changed.set()
        await asyncio.wait_for(self.task, 1)
        self.assertEqual(self.device.open_voice.await_count, 1)
        self.assertEqual((self.outbox[-1]["type"], self.outbox[-1]["reason"]),
                         ("error", "radio_ambiguous"))
        self.assertTrue(self.opening_task.cancelled())
        self.assertFalse(any(e.get("event") == "available" and e["data"] == "ready"
                             for e in self.outbox))
        self.device.close.assert_called_once()

    async def test_selection_change_during_retry_stops_before_next_probe(self):
        await self._start()
        self.selected.return_value = False
        self.clock_offset += 1.1
        await asyncio.wait_for(self.task, 1)
        self.assertEqual(self.device.open_voice.await_count, 1)
        self.assertEqual((self.outbox[-1]["type"], self.outbox[-1]["reason"]),
                         ("error", "source_unconfirmed"))
        self.assertTrue(self.opening_task.cancelled())
        self.device.close.assert_called_once()
