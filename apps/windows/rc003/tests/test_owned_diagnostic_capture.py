import ctypes as C
import json
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch
from motedeck import owned_diagnostic_capture as capture
from motedeck import owned_diagnostic_process as owned
from motedeck import chromecast_diagnostics_windows as chromecast
from tests import test_owned_diagnostic_process as devnull_tests


class NativeCaptureTests(unittest.TestCase):
    def api(self):
        api=devnull_tests.NativeContractTests().api();api.__class__=capture.CaptureJobApi
        api.read_handle=api.read_event=api.pending_read=None
        api.k.CreateFileW.side_effect=[101,102,103,202]
        api.k.CreateNamedPipeW.return_value=201
        api.k.CreateEventW.return_value=301
        api.k.ConnectNamedPipe.return_value=1
        return api

    def test_only_write_end_inherited_and_parent_closes_child_end(self):
        api=self.api()
        def create(exe,command,psec,tsec,inherit,flags,env,cwd,startup,info):
            self.assertTrue(inherit)
            self.assertEqual(startup._obj.startup.stdout,202)
            self.assertEqual(api.attrs[owned.HANDLE_LIST],[101,202,103])
            self.assertNotIn(201,api.attrs[owned.HANDLE_LIST]);self.assertNotIn(99,api.attrs[owned.HANDLE_LIST])
            info._obj.pid=42;info._obj.process=501;info._obj.thread=502;return 1
        api.k.CreateProcessW.side_effect=create
        self.assertEqual(api.create(99,['C:\\python.exe'],None,True),(42,501))
        self.assertEqual(api.closed,[102,502,101,202,103])
        self.assertTrue(api.k.CreateNamedPipeW.call_args.args[1]&0x40000000)
        self.assertIsNone(api.k.CreateNamedPipeW.call_args.args[-1])
        self.assertEqual(api.read_handle,201)
        api.close_read();self.assertIsNone(api.read_handle);self.assertIsNone(api.read_event)

    def test_connection_failure_closes_every_stream(self):
        api=self.api();api.k.ConnectNamedPipe.return_value=0
        with patch.object(C,'get_last_error',return_value=5,create=True):
            with self.assertRaises(OSError):api.create(99,['C:\\python.exe'],None,True)
        self.assertEqual(set(api.closed),{101,102,103,201,202,301});api.k.CreateProcessW.assert_not_called()

    def test_overlapped_read_keeps_buffer_until_completion(self):
        api=self.api();api.read_handle=201;api.read_event=301
        api.k.ResetEvent.return_value=1;api.k.ReadFile.return_value=0
        with patch.object(C,'get_last_error',return_value=997,create=True):
            self.assertEqual(api.read_available(10),(b'',False))
        operation,buffer=api.pending_read
        api.k.GetOverlappedResult.return_value=0
        with patch.object(C,'get_last_error',return_value=996,create=True):
            self.assertEqual(api.read_available(10),(b'',False))
        self.assertIs(api.pending_read[1],buffer)
        def complete(handle,overlapped,read,wait):
            self.assertFalse(wait);buffer.value=b'abc';read._obj.value=3;return 1
        api.k.GetOverlappedResult.side_effect=complete
        self.assertEqual(api.read_available(10),(b'abc',False));self.assertIsNone(api.pending_read)

    def test_cancel_timeout_retains_native_buffer_and_handles_for_retry(self):
        api=self.api();api.read_handle=201;api.read_event=301
        operation=capture._Overlapped();operation.event=301
        buffer=C.create_string_buffer(10);api.pending_read=(operation,buffer)
        api.k.CancelIoEx.return_value=1;api.k.WaitForSingleObject.return_value=258
        with self.assertRaises(OSError):api.close_read()
        self.assertIs(api.pending_read[1],buffer);self.assertEqual(api.closed,[])
        api.k.WaitForSingleObject.return_value=0;api.k.GetOverlappedResult.return_value=0
        with patch.object(C,'get_last_error',return_value=995,create=True):api.close_read()
        self.assertIsNone(api.pending_read);self.assertEqual(api.closed,[201,301])


class CaptureLifecycleTests(unittest.TestCase):
    def setUp(self):
        for name,value in (('_pending',set()),('_closing',threading.Event())):
            p=patch.object(owned,name,value);p.start();self.addCleanup(p.stop)
    def process(self,chunks,code=0,max_output=65536):
        api=Mock();api.read_available.side_effect=chunks
        job=Mock();job.spawn.return_value=42;job.poll.return_value=code;job.active_count.return_value=0
        return capture.OwnedCapturedDiagnosticProcess(['/fake/python'],_api=api,_job_factory=lambda:job,max_output=max_output),api,job
    def test_valid_bytes_are_preserved_until_eof_and_exit(self):
        payload=b'\xef\xbb\xbf'+json.dumps({'value':'test'}).encode()
        p,a,j=self.process([(payload[:5],False),(payload[5:],False),(b'',True)])
        self.assertEqual(p.communicate(1),(payload,None));p.close();a.close_read.assert_called_once()
    def test_oversize_never_returns_truncated_success(self):
        p,a,j=self.process([(b'12345',False)],max_output=4)
        with self.assertRaises(capture.OutputLimitExceeded):p.communicate(1)
        p.close();self.assertNotIn(p,owned._pending)
    def test_missing_eof_is_bounded(self):
        p,a,j=self.process([(b'',False)])
        with self.assertRaises(subprocess.TimeoutExpired):p.communicate(0)
        p.close()
    def test_root_exit_terminates_surviving_pipe_writer_descendants(self):
        p,a,j=self.process([(b'{}',False),(b'',True)])
        j.active_count.return_value=1
        j.terminate.side_effect=lambda **kw:setattr(j.active_count,'return_value',0)
        self.assertEqual(p.communicate(1),(b'{}',None));j.terminate.assert_called_once();p.close()
    def test_read_handle_close_failure_retains_owner(self):
        p,a,j=self.process([(b'',True)]);a.close_read.side_effect=OSError('pending')
        with self.assertRaises(OSError):p.close()
        self.assertIn(p,owned._pending)
        a.close_read.side_effect=None;p.close();self.assertNotIn(p,owned._pending)
    def test_concurrent_close_unblocks_capture_with_explicit_failure(self):
        p,a,j=self.process(None,code=None);entered=threading.Event();closed=threading.Event();errors=[]
        def read(limit):
            entered.set()
            if closed.is_set():raise OSError('closed')
            return b'',False
        a.read_available.side_effect=read;a.close_read.side_effect=closed.set
        def communicate():
            try:p.communicate(1)
            except OSError as exc:errors.append(exc)
        t=threading.Thread(target=communicate);t.start();self.assertTrue(entered.wait(1));p.close();t.join(2)
        self.assertFalse(t.is_alive());self.assertTrue(errors)
    def test_chromecast_preserves_json_contract_and_size_error(self):
        for output,error,expected in ((b'\xef\xbb\xbf{"ok":1}',None,{'ok':1}),(None,capture.OutputLimitExceeded('large'),{'error':'query_size_limit'})):
            child=Mock();child.returncode=0
            child.communicate.return_value=(output,None);child.communicate.side_effect=error
            with patch.object(chromecast,'_closing',False),patch.object(chromecast,'_child',None),patch.object(capture,'OwnedCapturedDiagnosticProcess',return_value=child):
                self.assertEqual(chromecast._environment(),expected)
            child.close.assert_called_once()
