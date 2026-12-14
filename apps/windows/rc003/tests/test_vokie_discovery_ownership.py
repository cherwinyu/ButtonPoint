"""Stop/start publication must serialize token ownership checks and deletion."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock
from motedeck import vokie_bridge as bridge

class DiscoveryOwnershipRaceTests(unittest.TestCase):
    def test_new_publisher_cannot_interleave_token_check_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            old=SimpleNamespace(_config_root=root,_port=1234,_token='old')
            new=SimpleNamespace(_config_root=root,_port=1235,_token='new')
            bridge.VokieBridge._write_discovery(old)
            path=bridge.discovery_path(root)
            read=threading.Event(); release=threading.Event(); attempted=threading.Event(); done=threading.Event()
            original=Path.read_text
            def paused_read(self,*args,**kwargs):
                data=original(self,*args,**kwargs)
                if self==path and threading.current_thread().name=='old-cleanup':
                    read.set()
                    if not release.wait(3): raise RuntimeError('fixture timeout')
                return data
            def publish():
                attempted.set()
                bridge.VokieBridge._write_discovery(new)
                done.set()
            cleanup=threading.Thread(target=lambda:bridge.VokieBridge._remove_discovery(old),name='old-cleanup')
            writer=threading.Thread(target=publish)
            with mock.patch.object(Path,'read_text',paused_read):
                cleanup.start()
                self.assertTrue(read.wait(2))
                writer.start()
                try:
                    self.assertTrue(attempted.wait(2))
                    self.assertFalse(done.wait(.1),'publisher must wait for owner cleanup lock')
                finally:
                    release.set();cleanup.join(3);writer.join(3)
            self.assertFalse(cleanup.is_alive());self.assertFalse(writer.is_alive())
            self.assertTrue(done.is_set())
            self.assertEqual(json.loads(path.read_text())['token'],'new')
