import ctypes as C
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch
from motedeck import owned_diagnostic_process as owned
from motedeck import windows_diagnostics as diagnostics


class NativeContractTests(unittest.TestCase):
    def api(self, fail=None):
        api = owned.DevnullJobApi.__new__(owned.DevnullJobApi)
        api.k = Mock(); api.closed=[]; api.attrs={}; api.launches=[]
        api.k.CreateFileW.side_effect=[101,102,103]
        def init(buffer,count,flags,size):
            self.assertEqual(count,2); size._obj.value=128; return 1
        api.k.InitializeProcThreadAttributeList.side_effect=init
        def update(buffer,flags,key,value,size,prev,ret):
            api.attrs[key]=list(value)
            return int(key != fail)
        api.k.UpdateProcThreadAttribute.side_effect=update
        def create(exe,command,psec,tsec,inherit,flags,env,cwd,startup,info):
            self.assertTrue(inherit)
            self.assertTrue(flags & owned.jobs.EXTENDED_STARTUPINFO_PRESENT)
            self.assertEqual(startup._obj.startup.flags,owned.STARTF_USESTDHANDLES)
            self.assertEqual([startup._obj.startup.stdin,startup._obj.startup.stdout,startup._obj.startup.stderr],[101,102,103])
            api.launches.append(exe)
            info._obj.pid=42;info._obj.process=501;info._obj.thread=502
            return 1
        api.k.CreateProcessW.side_effect=create
        api.close_handle=lambda h:api.closed.append(h)
        def require(value,operation):
            if not value:raise OSError(operation)
            return value
        api.require=require
        return api

    def test_atomic_job_and_only_three_nul_inherited(self):
        api=self.api()
        self.assertEqual(api.create(99,['C:\\python.exe','probe.py'],None,True),(42,501))
        self.assertEqual(api.attrs[owned.jobs.JOB_LIST],[99])
        self.assertEqual(api.attrs[owned.HANDLE_LIST],[101,102,103])
        self.assertNotIn(99,api.attrs[owned.HANDLE_LIST])
        self.assertEqual(api.closed,[502,101,102,103])
        api.k.DeleteProcThreadAttributeList.assert_called_once()

    def test_attribute_failure_has_no_unowned_launch_and_closes_nul(self):
        for attribute in (owned.jobs.JOB_LIST,owned.HANDLE_LIST):
            api=self.api(attribute)
            with self.assertRaises(OSError):api.create(99,['C:\\python.exe'],None,True)
            self.assertEqual(api.launches,[]);self.assertEqual(api.closed,[101,102,103])

    def test_create_process_failure_closes_every_nul_handle(self):
        api=self.api();api.k.CreateProcessW.side_effect=None;api.k.CreateProcessW.return_value=0
        with self.assertRaises(OSError):api.create(99,['C:\\python.exe'],None,True)
        self.assertEqual(api.closed,[101,102,103])
        api.k.DeleteProcThreadAttributeList.assert_called_once()

    def test_thread_close_failure_also_releases_process_and_all_nul(self):
        api=self.api()
        def close(h):
            api.closed.append(h)
            if h==502:raise OSError('thread close')
        api.close_handle=close
        with self.assertRaises(OSError):api.create(99,['C:\\python.exe'],None,True)
        self.assertEqual(api.closed,[502,501,101,102,103])

    def test_nul_close_failure_does_not_drop_returned_process_handle(self):
        api=self.api()
        def close(h):
            api.closed.append(h)
            if h==101:raise OSError('NUL close')
        api.close_handle=close
        with self.assertRaises(OSError):api.create(99,['C:\\python.exe'],None,True)
        self.assertEqual(api.closed,[502,101,102,103,501])


class ManagedDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.registry=patch.object(owned,'_pending',set());self.registry.start();self.addCleanup(self.registry.stop)
        self.closing=patch.object(owned,'_closing',threading.Event());self.closing.start();self.addCleanup(self.closing.stop)
    def process(self,active=1,returncode=None):
        job=Mock();job.spawn.return_value=7;job.active_count.return_value=active;job.poll.return_value=returncode
        job.terminate.side_effect=lambda **kw:setattr(job.active_count,'return_value',0)
        p=owned.OwnedDiagnosticProcess(['/fake/python'],_job_factory=lambda:job)
        return p,job
    def test_root_exit_still_reaps_descendants(self):
        p,j=self.process(returncode=0)
        self.assertEqual(p.poll(),0)
        p.close();j.terminate.assert_called_once();j.close.assert_called_once()
        self.assertNotIn(p,owned._pending)
    def test_unconfirmed_tree_retains_owner_for_retry(self):
        p,j=self.process();j.terminate.side_effect=OSError('timeout')
        with self.assertRaises(OSError):p.close()
        self.assertIn(p,owned._pending);j.close.assert_not_called()
        j.active_count.return_value=0
        owned.shutdown_diagnostics();self.assertNotIn(p,owned._pending)
    def test_pipe_or_relative_executable_rejected_before_job(self):
        factory=Mock()
        for kwargs in ({'stdout':subprocess.PIPE},{'stderr':subprocess.PIPE}):
            with self.assertRaises(ValueError):owned.OwnedDiagnosticProcess(['/fake/python'],_job_factory=factory,**kwargs)
        with self.assertRaises(ValueError):owned.OwnedDiagnosticProcess(['python'],_job_factory=factory)
        factory.assert_not_called()
    def test_bounded_wait_times_out(self):
        p,j=self.process()
        with self.assertRaises(subprocess.TimeoutExpired):p.wait(0)
        p.close()
    def test_result_reader_only_after_owned_tree_confirmed(self):
        p,j=self.process(returncode=0);events=[]
        j.terminate.side_effect=lambda **kw:(events.append('tree_stop'),setattr(j.active_count,'return_value',0))
        def read(*a):events.append('read');return 'ok'
        with patch.object(diagnostics.sys,'platform','win32'),patch.object(diagnostics.subprocess,'CREATE_NO_WINDOW',0,create=True),patch.object(owned,'OwnedDiagnosticProcess',return_value=p):
            result=diagnostics._run_ble_diagnostics_subprocess(['/fake/python'],result_path='existing-verdict',cancel_event=threading.Event(),timeout=1,result_reader=read)
        self.assertEqual(result,'ok');self.assertEqual(events,['tree_stop','read'])
    def test_cleanup_failure_never_reads_verdict(self):
        p,j=self.process(returncode=0);j.terminate.side_effect=OSError('timeout');read=Mock()
        with patch.object(diagnostics.sys,'platform','win32'),patch.object(diagnostics.subprocess,'CREATE_NO_WINDOW',0,create=True),patch.object(owned,'OwnedDiagnosticProcess',return_value=p):
            with self.assertRaises(diagnostics.BleDiscoverySubprocessShutdownUnconfirmedError):
                diagnostics._run_ble_diagnostics_subprocess(['/fake/python'],result_path='existing-verdict',cancel_event=threading.Event(),timeout=1,result_reader=read)
        read.assert_not_called();self.assertIn(p,owned._pending)
    def test_pre_cancel_does_not_create_owned_process(self):
        cancel=threading.Event();cancel.set()
        with patch.object(owned,'OwnedDiagnosticProcess') as spawn:
            with self.assertRaises(diagnostics.BleDiscoveryCancelledError):
                diagnostics._run_ble_diagnostics_subprocess(['/fake/python'],result_path='existing-verdict',cancel_event=cancel,timeout=1)
        spawn.assert_not_called()

    def test_shutdown_prevents_late_probe_spawn(self):
        owned.shutdown_diagnostics();factory=Mock()
        with self.assertRaises(OSError):owned.OwnedDiagnosticProcess(['/fake/python'],_job_factory=factory)
        factory.assert_not_called()

    def test_failed_same_owner_blocks_replacement_and_other_owner_is_untouched(self):
        p,j=self.process();j.terminate.side_effect=OSError('unconfirmed')
        with self.assertRaises(OSError):p.close()
        factory=Mock()
        with self.assertRaises(OSError):owned.OwnedDiagnosticProcess(['/fake/python'],_job_factory=factory)
        factory.assert_not_called()
        other=Mock();other.spawn.return_value=8;other.active_count.return_value=0
        q=owned.OwnedDiagnosticProcess(['/fake/python'],owner='different-probe',_job_factory=lambda:other)
        q.close();self.assertIn(p,owned._pending)
        j.active_count.return_value=0
        fresh=Mock();fresh.spawn.return_value=9;fresh.active_count.return_value=0
        r=owned.OwnedDiagnosticProcess(['/fake/python'],_job_factory=lambda:fresh)
        self.assertNotIn(p,owned._pending);r.close()

    def test_audio_probes_confirm_tree_before_reading_existing_verdict(self):
        for function,reader in ((diagnostics._run_vb_cable_loopback_subprocess,'_read_vb_cable_loopback_result'),(diagnostics._run_output_endpoint_preflight_subprocess,'_read_output_endpoint_preflight_result')):
            with self.subTest(probe=function.__name__):
                p,j=self.process(returncode=0);events=[]
                j.terminate.side_effect=lambda **kw:(events.append('tree_stop'),setattr(j.active_count,'return_value',0))
                with patch.object(diagnostics.sys,'platform','win32'),patch.object(diagnostics.subprocess,'CREATE_NO_WINDOW',0,create=True),patch.object(owned,'OwnedDiagnosticProcess',return_value=p),patch.object(diagnostics,reader,side_effect=lambda *args:events.append('read') or True):
                    self.assertTrue(function(['/fake/python'],result_path='existing-verdict',cancel_event=threading.Event(),timeout=1))
                self.assertEqual(events,['tree_stop','read'])
