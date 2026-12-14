"""Portable ownership contract tests; not native Windows acceptance."""
import unittest
from motedeck.owned_job_windows import OwnedJob, NotJobMemberError

class Api:
    def __init__(self):
        self.events=[]; self.members={101,102}; self.active=2; self.fail_create=False; self.fail_stop=False
    def new_job(self): self.events.append('new'); return 7
    def create(self,job,argv,cwd,hide):
        self.events.append(('create',job))
        if self.fail_create: raise OSError('outer job incompatible')
        return 101,1001
    def open_member(self,job,pid):
        if pid not in self.members: raise NotJobMemberError('external')
        return pid+900
    def poll(self,handle): return None
    def active_count(self,job): return self.active
    def terminate(self,job):
        self.events.append(('terminate',job))
        if self.fail_stop: raise OSError('denied')
        self.active=0
    def close_handle(self,handle): self.events.append(('close',handle))

class OwnershipTests(unittest.TestCase):
    def make(self):
        api=Api(); job=OwnedJob(api); job.spawn(['mousemaster.exe'],'.'); return api,job
    def test_creation_receives_existing_owned_job(self):
        api,job=self.make(); self.assertEqual(api.events,['new',('create',7)])
        self.assertEqual(job.handles,{101:1001})
    def test_respawn_adopted_only_by_membership(self):
        api,job=self.make();job.adopt(102);self.assertIn(102,job.handles)
        with self.assertRaises(OSError):job.adopt(999)
        self.assertNotIn(999,job.handles)
    def test_external_is_never_terminated(self):
        api,job=self.make();self.assertFalse(job.contains(999));self.assertNotIn(('terminate',999),api.events)
    def test_unknown_membership_propagates_and_retains_job(self):
        api,job=self.make()
        def denied(*args):raise OSError('query denied')
        api.open_member=denied
        with self.assertRaises(OSError):job.contains(102)
        self.assertEqual(job.job,7)
        self.assertNotIn(('terminate',7),api.events)

    def test_launch_failure_closes_job_no_unmanaged_fallback(self):
        api=Api();api.fail_create=True;job=OwnedJob(api)
        with self.assertRaises(OSError):job.spawn(['x'],'.')
        self.assertEqual(api.events,['new',('create',7),('close',7)]);self.assertIsNone(job.job)
    def test_stop_failure_retains_ownership_for_retry(self):
        api,job=self.make();api.fail_stop=True
        with self.assertRaises(OSError):job.terminate()
        self.assertEqual(job.job,7);self.assertIn(101,job.handles)
        api.fail_stop=False;job.terminate();job.close();self.assertIsNone(job.job)
    def test_timeout_does_not_discard_job(self):
        api,job=self.make();api.terminate=lambda _:None
        with self.assertRaises(OSError):job.terminate(timeout=0)
        self.assertEqual(job.job,7)
    def test_close_job_before_process_handles_idempotently(self):
        api,job=self.make();job.adopt(102);job.close();job.close()
        self.assertEqual(api.events[-3:],[('close',7),('close',1001),('close',1002)])
    def test_no_second_spawn_in_same_job(self):
        api,job=self.make()
        with self.assertRaises(OSError):job.spawn(['x'],'.')
        self.assertEqual(api.events.count(('create',7)),1)


# These tests exercise the real Windows kernel with disposable Python children.
# They do not establish Mousemaster UIAccess/elevated-token acceptance.
import os
import subprocess
import sys
import time
from motedeck.owned_job_windows import WindowsJobApi

@unittest.skipUnless(sys.platform == 'win32', 'requires real Windows Job APIs')
class NativeJobTests(unittest.TestCase):
    def test_stop_owned_leaves_external_process_alive(self):
        external=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])
        job=OwnedJob()
        try:
            pid=job.spawn([sys.executable,'-c','import time; time.sleep(30)'],os.getcwd())
            self.assertTrue(job.contains(pid))
            self.assertFalse(job.contains(external.pid))
            job.terminate();self.assertEqual(job.active_count(),0)
            self.assertIsNone(external.poll())
        finally:
            job.close();external.terminate();external.wait(timeout=10)

    def test_owner_death_closes_last_job_handle(self):
        code='''import sys,time,os
from motedeck.owned_job_windows import OwnedJob
j=OwnedJob()
pid=j.spawn([sys.executable,'-c','import time;time.sleep(30)'],os.getcwd())
print(pid,flush=True)
sys.stdin.read()
'''
        owner=subprocess.Popen([sys.executable,'-c',code],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        api=WindowsJobApi(); handle=None
        try:
            import queue
            import threading
            ready=queue.Queue()
            threading.Thread(target=lambda: ready.put(owner.stdout.readline()), daemon=True).start()
            pid=int(ready.get(timeout=10).strip())
            handle=api.require(api.k.OpenProcess(0x1000|0x100000,False,pid),'test OpenProcess')
            self.assertIsNone(api.poll(handle))
            owner.terminate();owner.wait(timeout=10)
            end=time.monotonic()+10
            while api.poll(handle) is None and time.monotonic()<end:time.sleep(.02)
            self.assertIsNotNone(api.poll(handle))
        finally:
            if owner.poll() is None:owner.terminate();owner.wait(timeout=10)
            if handle:api.close_handle(handle)
            owner.stdin.close();owner.stdout.close()

if __name__=='__main__': unittest.main()
