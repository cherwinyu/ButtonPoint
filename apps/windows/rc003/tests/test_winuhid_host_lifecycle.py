import json
import threading
import unittest
from unittest.mock import Mock, patch
from motedeck import winuhid_host_windows as host


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.shutdown_patch = patch.object(host, "_shutdown_requested", threading.Event())
        self.shutdown_patch.start()
        self.addCleanup(self.shutdown_patch.stop)
    def client(self, reply=None, exited=True):
        c = host.WinUHidHost()
        c._pipe = Mock()
        c._pipe.read.return_value = host.encode_message(reply or {"ok": True, "event": "shutdown_complete"})
        c._process = Mock()
        c._process.wait.return_value = exited
        c._ready = True
        return c

    def test_ack_and_process_exit_both_observed(self):
        c = self.client(); p = c._process; pipe = c._pipe
        c.close()
        self.assertTrue(c.shutdown_acknowledged)
        p.wait.assert_called_once(); p.close.assert_called_once()
        pipe.close.assert_called_once()
        self.assertIsNone(c._process)
        self.assertFalse(c.running)

    def test_ack_is_not_exit_and_owner_is_retained(self):
        c = self.client(exited=False); p = c._process
        with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError): c.close()
        self.assertIs(c._process, p); p.close.assert_not_called()
        with patch.object(host, '_launch_host') as launch:
            with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError): c.ensure_started()
            launch.assert_not_called()
        p.wait.return_value = True
        c.close(); self.assertIsNone(c._process)

    def test_old_ack_not_claimed_as_cleanup_ack_but_exit_can_confirm(self):
        c = self.client({"ok": True}); c.close()
        self.assertFalse(c.shutdown_acknowledged)
        self.assertIsNone(c._process)

    def test_broken_pipe_still_waits_for_exit(self):
        c = self.client(); p = c._process
        c._pipe.write.side_effect = host.pipe_windows.PipeError('broken')
        c.close(); p.wait.assert_called_once()

    def test_invalid_ack_waits_for_exit(self):
        c = self.client(); c._pipe.read.return_value = b'[]'
        c.close(); self.assertFalse(c.shutdown_acknowledged)

    def test_query_failure_retains_owner(self):
        c = self.client(); p = c._process; p.wait.side_effect = OSError('denied')
        with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError): c.close()
        self.assertIs(c._process,p)

    def test_reset_does_not_forget_unconfirmed_owner(self):
        c = self.client(exited=False)
        with patch.object(host,'_client',c):
            with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError): host.reset_host()
            self.assertIs(host._client,c)

    def test_shutdown_does_not_create_a_host(self):
        with patch.object(host, '_client', None), patch.object(host, '_launch_host') as launch:
            host.shutdown_host()
            launch.assert_not_called()

    def test_shutdown_keeps_failed_owner_and_clears_successful_owner(self):
        c = self.client(exited=False)
        with patch.object(host, '_client', c):
            with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError):
                host.shutdown_host()
            self.assertIs(host._client, c)
            c._process.wait.return_value = True
            host.shutdown_host()
            self.assertIsNone(host._client)

    def test_shutdown_rejects_new_cached_host_and_old_client_relaunch(self):
        c = self.client()
        with patch.object(host, '_client', c):
            host.shutdown_host()
            with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError): host.ensure_host()
            with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError): c.ensure_started()

    def test_close_pending_uac_is_bounded_and_late_approval_never_sends_input(self):
        c = host.WinUHidHost(); entered = threading.Event(); release = threading.Event()
        process = Mock(); process.pid = 321; process.wait.return_value = True
        pipe = Mock(); errors = []
        def launch(args):
            entered.set(); release.wait(2); return process
        def request():
            try: c.request({'op': 'key_down', 'tokens': ['a']})
            except host.winuhid_windows.WinUHidUnavailableError as exc: errors.append(exc)
        with patch.object(host, '_launch_host', side_effect=launch), patch.object(host.pipe_windows, 'inspect_peer', return_value=Mock(pid=1,born=1,sid='sid',session=1)), patch.object(host.pipe_windows, 'Pipe', return_value=pipe), patch.object(host, 'SHUTDOWN_TIMEOUT_SECONDS', .02):
            t = threading.Thread(target=request); t.start()
            self.assertTrue(entered.wait(1))
            try:
                with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError): c.close()
            finally:
                release.set(); t.join(2)
            self.assertFalse(t.is_alive()); self.assertTrue(errors)
            self.assertFalse(c.running); pipe.write.assert_not_called()
            self.assertIs(c._process, process)
            c.close(); self.assertIsNone(c._process)

    def test_broken_request_reaps_old_process_and_can_restart_without_shutdown(self):
        c = self.client(); old = c._process
        c._pipe.write.side_effect = host.pipe_windows.PipeError('broken')
        with self.assertRaises(host.winuhid_windows.WinUHidUnavailableError):
            c.request({'op': 'key_down', 'tokens': ['a']})
        self.assertFalse(c._closing.is_set())
        process = Mock(pid=321); pipe = Mock(); pipe.peer_pid.return_value = 321
        pipe.read.side_effect = [host.encode_message({'event':'ready'}),host.encode_message({'ok':True})]
        with patch.object(host, '_launch_host', return_value=process) as launch, patch.object(host.pipe_windows, 'inspect_peer', return_value=Mock(pid=1,born=1,sid='sid',session=1)), patch.object(host.pipe_windows, 'Pipe', return_value=pipe), patch('motedeck.chromecast_pipe_windows.verify_worker_peer'):
            self.assertTrue(c.request({'op':'key_down','tokens':['a']})['ok'])
        old.wait.assert_called_once(); old.close.assert_called_once()
        launch.assert_called_once(); self.assertTrue(c.running)
        self.assertIs(c._process,process)
        self.assertFalse(c._closing.is_set())

    def test_handle_wait_uses_exact_launch_handle(self):
        k = Mock(); k.GetProcessId.return_value = 123; k.WaitForSingleObject.return_value = 258
        p = host._LaunchedHost(k, 77)
        self.assertFalse(p.wait(.1)); k.WaitForSingleObject.assert_called_with(77,100)
        k.WaitForSingleObject.return_value = 0
        self.assertTrue(p.wait(0)); p.close(); self.assertIsNone(p.handle)

    def test_host_ack_follows_both_device_closes(self):
        events=[]; pipe=Mock(); keyboard=Mock(); mouse=Mock()
        pipe.read.return_value=host.encode_message({'op':'shutdown'})
        pipe.write.side_effect=lambda b: events.append(json.loads(b).get('event'))
        keyboard.close.side_effect=lambda:events.append('keyboard_close')
        mouse.close.side_effect=lambda:events.append('mouse_close')
        args=host._HostArguments('a'*32,1,1,'sid',1)
        with patch.object(host.pipe_windows,'Pipe',return_value=pipe), patch.object(host,'_server_matches',return_value=True), patch.object(host.winuhid_windows,'WinUHidKeyboard',return_value=keyboard), patch.object(host.winuhid_windows,'WinUHidMouse',return_value=mouse), patch.object(host.winuhid_windows,'driver_interface_version',return_value=1):
            self.assertEqual(host._run(args),host.EXIT_OK)
        self.assertEqual(events,['ready','keyboard_close','mouse_close','shutdown_complete'])

    def test_cleanup_failure_never_sends_success_ack_and_closes_mouse(self):
        pipe=Mock(); keyboard=Mock(); mouse=Mock()
        pipe.read.return_value=host.encode_message({'op':'shutdown'})
        keyboard.close.side_effect=OSError('close failed')
        args=host._HostArguments('a'*32,1,1,'sid',1)
        with patch.object(host.pipe_windows,'Pipe',return_value=pipe), patch.object(host,'_server_matches',return_value=True), patch.object(host.winuhid_windows,'WinUHidKeyboard',return_value=keyboard), patch.object(host.winuhid_windows,'WinUHidMouse',return_value=mouse), patch.object(host.winuhid_windows,'driver_interface_version',return_value=1):
            with self.assertRaises(OSError):host._run(args)
        mouse.close.assert_called_once()
        self.assertEqual(len(pipe.write.call_args_list),1)

if __name__ == '__main__':unittest.main()
