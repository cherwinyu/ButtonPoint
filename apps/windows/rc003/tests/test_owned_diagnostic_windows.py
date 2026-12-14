"""Native Windows-only proof: parent crash closes Job and kills descendants."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


@unittest.skipUnless(sys.platform == 'win32', 'requires native Windows Job support')
class NativeDiagnosticOwnershipTests(unittest.TestCase):
    def test_parent_crash_kills_child_and_grandchild(self):
        self._parent_crash(False)

    def test_capture_parent_crash_kills_child_and_grandchild(self):
        self._parent_crash(True)

    def _parent_crash(self, capture):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); ids=root/'ids.json'; release=root/'release'
            child=root/'child.py'; parent=root/'parent.py'
            child.write_text('import subprocess,sys,json,time\nfrom pathlib import Path\np=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"])\ntarget=Path(sys.argv[1]);temp=target.with_suffix(".tmp");temp.write_text(json.dumps([__import__("os").getpid(),p.pid]));temp.replace(target)\ntime.sleep(60)\n')
            module,kind=('owned_diagnostic_capture','OwnedCapturedDiagnosticProcess') if capture else ('owned_diagnostic_process','OwnedDiagnosticProcess')
            parent.write_text(f'import os,sys,time\nfrom pathlib import Path\nfrom motedeck.{module} import {kind}\np={kind}([sys.executable,sys.argv[1],sys.argv[2]])\nwhile not Path(sys.argv[3]).exists(): time.sleep(.01)\nos._exit(0)\n')
            environment=dict(os.environ)
            environment['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'src')
            p=subprocess.Popen([sys.executable,str(parent),str(child),str(ids),str(release)],env=environment)
            handles=[]
            k=ctypes.WinDLL('kernel32',use_last_error=True)
            k.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.c_uint32];k.OpenProcess.restype=ctypes.c_void_p
            k.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32];k.WaitForSingleObject.restype=ctypes.c_uint32
            k.CloseHandle.argtypes=[ctypes.c_void_p];k.CloseHandle.restype=ctypes.c_int
            try:
                deadline = time.monotonic() + 10
                while True:
                    try:
                        processes = json.loads(ids.read_text(encoding="utf-8"))
                        break
                    except (FileNotFoundError, PermissionError) as error:
                        # A name can be visible before the newly renamed file
                        # can be opened on Windows. Wait for the readable payload.
                        if time.monotonic() >= deadline or p.poll() is not None:
                            self.fail(f"native diagnostic failed to publish process IDs: {error}")
                        time.sleep(.02)
                for pid in processes:
                    handle=k.OpenProcess(0x100000,False,pid)
                    self.assertTrue(handle);handles.append(handle)
                release.touch();p.wait(timeout=5)
                for handle in handles:self.assertEqual(k.WaitForSingleObject(handle,5000),0)
            finally:
                if p.poll() is None:p.kill();p.wait(timeout=5)
                for handle in handles:k.CloseHandle(handle)

    def test_native_capture_preserves_bytes_and_rejects_oversize(self):
        from motedeck.owned_diagnostic_capture import OwnedCapturedDiagnosticProcess, OutputLimitExceeded
        p=OwnedCapturedDiagnosticProcess([sys.executable,'-c','import sys; sys.stdout.buffer.write(b"{\\"ok\\":1}")'])
        try:
            output,unused=p.communicate(5)
            self.assertEqual(output,b'{"ok":1}')
        finally:p.close()
        p=OwnedCapturedDiagnosticProcess([sys.executable,'-c','import sys; sys.stdout.write("x"*1000000)'],max_output=1024)
        try:
            with self.assertRaises(OutputLimitExceeded):p.communicate(5)
        finally:p.close()

    def test_native_capture_timeout_retains_then_cancels_overlapped_read(self):
        from motedeck.owned_diagnostic_capture import OwnedCapturedDiagnosticProcess
        p=OwnedCapturedDiagnosticProcess([sys.executable,'-c','import time; time.sleep(60)'])
        try:
            with self.assertRaises(subprocess.TimeoutExpired):p.communicate(.05)
        finally:p.close()
        self.assertEqual(p._job.active_count(),0)
        self.assertIsNone(p._capture_api.pending_read)
