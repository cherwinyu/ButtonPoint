"""Hardware-free regression tests for late approval during receiver stop."""
import threading
import unittest
from unittest import mock

from motedeck import chromecast_client as client_module


class PendingElevationStopTests(unittest.TestCase):
    def test_pending_uac_cancel_is_fast_but_never_confirms_exit(self):
        with mock.patch.object(client_module.SessionIdentity, "create", return_value=mock.Mock()):
            client = client_module.Client("test-device", mode="run", on_edge=lambda edge: None)
        client.thread = mock.Mock()
        client.thread.is_alive.return_value = True
        client._launch_pending.set()
        with self.assertRaisesRegex(RuntimeError, "已请求取消"):
            client.stop()
        self.assertTrue(client.cancel.is_set())
        self.assertFalse(client.cleanup_confirmed)
        client.thread.join.assert_not_called()

    def test_live_handle_clears_any_stale_confirmation(self):
        with mock.patch.object(client_module.SessionIdentity, "create", return_value=mock.Mock()):
            client = client_module.Client("test-device", mode="run", on_edge=lambda edge: None)
        client._process = 123
        client._kernel = mock.Mock()
        client._kernel.WaitForSingleObject.return_value = 258
        client.cleanup_confirmed = client.exit_succeeded = True
        client._confirm_exit()
        self.assertFalse(client.cleanup_confirmed)
        self.assertFalse(client.exit_succeeded)
        self.assertEqual(client._process, 123)
        client._kernel.CloseHandle.assert_not_called()

    def test_late_approval_retains_unconfirmed_child(self):
        entered_launch = threading.Event()
        approve_launch = threading.Event()
        pipe = mock.Mock()
        pipe.connect.side_effect = client_module.PipeError("pipe_connect_cancelled")
        kernel = mock.Mock()
        kernel.WaitForSingleObject.return_value = 258  # WAIT_TIMEOUT: still alive
        incoming = mock.Mock()
        incoming.cancel_pending.return_value = None

        def launch(*args):
            entered_launch.set()
            if not approve_launch.wait(2):
                raise RuntimeError("test launch approval timed out")
            return 123

        with mock.patch.object(client_module.SessionIdentity, "create", return_value=mock.Mock()), \
             mock.patch.object(client_module, "Pipe", return_value=pipe), \
             mock.patch.object(client_module, "Channel", return_value=incoming), \
             mock.patch.object(client_module, "inspect_peer"), \
             mock.patch.object(client_module, "api", return_value=(kernel, None)), \
             mock.patch.object(client_module, "launch_worker", side_effect=launch):
            client = client_module.Client("test-device", mode="run", on_edge=lambda edge: None)
            worker = threading.Thread(target=client._run)
            # The old safe path joins; release the simulated UAC approval at
            # that exact boundary. The unsafe shortcut skips join, so its
            # late approval is released in finally instead. No timeout race.
            owner_thread = mock.Mock(wraps=worker)

            def join_after_approval(timeout=None):
                approve_launch.set()
                worker.join(timeout)

            owner_thread.join.side_effect = join_after_approval
            client.thread = owner_thread
            worker.start()
            try:
                self.assertTrue(entered_launch.wait(2))
                # May return promptly or conservatively report cleanup pending.
                # Neither outcome may turn a later live child into confirmed cleanup.
                try:
                    client.stop()
                except RuntimeError:
                    pass
            finally:
                approve_launch.set()
                worker.join(2)
            self.assertFalse(client.thread.is_alive())
            self.assertEqual(client._process, 123)
            self.assertFalse(client.exit_succeeded)
            self.assertFalse(client.cleanup_confirmed,
                             "late child is alive; cleanup must not remain confirmed")
            with self.assertRaises(RuntimeError):
                client.stop()


if __name__ == "__main__":
    unittest.main()
