"""Selected-device connection notifications drive at most one recovery edge."""

import asyncio
import logging
import unittest
from types import SimpleNamespace
from unittest import mock

from motedeck import rc003_connection_events_windows as events, remote_selection


class ConnectionEventsTests(unittest.IsolatedAsyncioTestCase):
    async def test_partial_updates_and_removals_only_wake_the_selected_remote(self):
        selected = "89a86ad0-4ed7-462a-a25d-f098b3913cd7"
        other = "77a43a6b-e767-4819-a9ea-d4ed9481d7bc"
        connected = mock.Mock()
        disconnected = mock.Mock()
        monitor = events.RC003ConnectionEvents(
            selected_key=remote_selection.container_key(selected),
            loop=asyncio.get_running_loop(), on_connected=connected,
            on_disconnected=disconnected,
            on_unavailable=mock.Mock(),
            logger=logging.getLogger(__name__),
        )
        watcher = mock.Mock()
        monitor._watcher = watcher
        monitor._unbox_boolean = bool

        def report(device, state=None, container=None):
            properties = {}
            if container is not None:
                properties[events._CONTAINER] = container
            if state is not None:
                properties[events._CONNECTED] = state
            monitor._changed(watcher, SimpleNamespace(id=device, properties=properties))

        # Patch identity conversion so tests also run without Windows WinRT.
        with mock.patch.object(remote_selection, "candidate_key", side_effect=lambda info:
                               remote_selection.container_key(info.properties[events._CONTAINER])):
            report("other", True, other)
            report("other", True)
            report("selected", False, selected)
            await asyncio.sleep(0)
            connected.assert_not_called()
            disconnected.assert_not_called()

            report("selected", True)
            report("selected", True)
            report("selected")
            await asyncio.sleep(0)
            connected.assert_called_once_with()

            report("selected", False)
            report("selected", True)
            monitor._removed(watcher, SimpleNamespace(id="selected"))
            report("selected", True)
            report("selected-next-id", True, selected)
            await asyncio.sleep(0)
            self.assertEqual(connected.call_count, 3)
            self.assertEqual(disconnected.call_count, 2)

            report("selected-next-id", False)
            report("selected-next-id", True)
            monitor.close()
            await asyncio.sleep(0)
            self.assertEqual(connected.call_count, 3)
            self.assertEqual(disconnected.call_count, 2)
            watcher.stop.assert_called_once_with()

    async def test_unexpected_stop_invalidates_readiness_and_discards_queued_updates(self):
        online, offline, unavailable = mock.Mock(), mock.Mock(), mock.Mock()
        monitor = events.RC003ConnectionEvents(
            selected_key="selected", loop=asyncio.get_running_loop(),
            on_connected=online, on_disconnected=offline, on_unavailable=unavailable,
            logger=logging.getLogger(__name__),
        )
        watcher = mock.Mock()
        monitor._watcher = watcher
        monitor._apply(watcher, "selected", True, True)
        monitor._stopped(watcher, None)
        asyncio.get_running_loop().call_soon(monitor._apply, watcher, "selected", True, True)
        await asyncio.sleep(0)
        online.assert_called_once_with()
        offline.assert_not_called()
        unavailable.assert_called_once_with()
        watcher.stop.assert_not_called()
