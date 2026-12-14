"""AST-only fake QA: no repository imports, GUI, input, audio or device access."""
import ast
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
# Standalone/discovery defaults to the source beside this tests directory.
# --source allows the same sealed regressions to prove the pre-fix version red.
source_path = Path(__file__).resolve().parents[1] / 'src/motedeck/app_runtime_status.py'
if '--source' in sys.argv:
    index = sys.argv.index('--source')
    source_path = Path(sys.argv[index + 1])
    del sys.argv[index:index + 2]
SOURCE = source_path.read_text(encoding='utf-8')
tree=ast.parse(SOURCE)
cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='RuntimeStatusMixin')
method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='_component_health_voice_fields')
import time
from typing import Optional
ns={'Optional':Optional,'time':time,'bridge_runtime_status':NS(VOICE_RUNTIME_HOST_START_FAILED='failed',VOICE_RUNTIME_HOST_STOP_FAILED='stop_failed',VOICE_RUNTIME_OUTPUT_OPEN_FAILED='output_failed',VOICE_RUNTIME_HOST_UNCONFIRMED='unconfirmed')};exec(compile(ast.Module(body=[method],type_ignores=[]),'<isolated-health-method>','exec'),ns)
read=ns[method.name]
setter=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='_set_runtime_voice_result')
exec(compile(ast.Module(body=[setter],type_ignores=[]),'<isolated-result-setter>','exec'),ns)
class QA(unittest.TestCase):
    def fake(self,lock=None):
        obj=NS(_voice_shortcut=NS(lock=lock),_physical_voice_button_is_down_locked=lambda:True,
          _ime_voice_key_up_after_preroll=False,_ime_voice_pending_confirm_release=False,
          _ime_voice_preroll_playing=False,_ime_voice_flush_thread=None,
          _voice_pcm_forwarding_enabled=True,_ime_voice_delivery_token=object(),
          _voice_press_snapshot=NS(owner=17),_ime_voice_capture_samples=120)
        return obj
    def bounded(self,call):
        result=[];errors=[]
        def run():
            try:result.append(call())
            except BaseException as e:errors.append(e)
        t=threading.Thread(target=run,daemon=True);t.start();t.join(1.0)
        self.assertFalse(t.is_alive(),'observer blocked past 1 second')
        self.assertFalse(errors,errors)
        return result[0]
    def test_same_thread_holds_lock(self):
        def call():
            lock=threading.Lock()
            with lock:return read(self.fake(lock))
        fields=self.bounded(call)
        self.assertIsNone(fields['voice_physical_down'])
        self.assertEqual(fields['recognition_observed'],'unknown')
    def test_other_thread_holds_lock(self):
        lock=threading.Lock()
        with lock:
            fields=self.bounded(lambda:read(self.fake(lock)))
            self.assertIsNone(fields['voice_hotkey_held'])
    def test_success_fields_unchanged(self):
        obj=self.fake(threading.Lock());fields=read(obj)
        self.assertEqual(fields,{'voice_physical_down':True,'voice_should_capture':True,
          'voice_output_pending':True,'voice_output_advancing':True,'voice_generation':17,
          'callback_generation':None,'voice_released':False,'voice_legal_tail_complete':False,
          'voice_hotkey_held':True,'voice_frames_received':True,
          'recognition_observed':'unknown','insertion_observed':'unknown'})
    def test_exception_releases_lock(self):
        lock=threading.Lock();obj=self.fake(lock)
        def broken():raise ValueError('fake')
        obj._physical_voice_button_is_down_locked=broken
        self.assertIsNone(read(obj)['voice_physical_down'])
        self.assertTrue(lock.acquire(blocking=False));lock.release()
    def test_success_releases_lock(self):
        lock=threading.Lock();read(self.fake(lock))
        self.assertTrue(lock.acquire(blocking=False));lock.release()
    def test_no_business_mutation(self):
        obj=self.fake(threading.Lock());before=dict(vars(obj));read(obj)
        self.assertEqual(vars(obj),before)
    def test_missing_lock_compatibility(self):
        obj=self.fake();self.assertTrue(read(obj)['voice_physical_down'])
    def test_release_tail_semantics_unchanged(self):
        obj=self.fake(threading.Lock());obj._physical_voice_button_is_down_locked=lambda:False
        obj._ime_voice_key_up_after_preroll=True;obj._ime_voice_preroll_playing=True
        fields=read(obj)
        self.assertTrue(fields['voice_released']);self.assertTrue(fields['voice_output_pending'])
        self.assertFalse(fields['voice_legal_tail_complete'])
    def test_ack_failure_result_under_owned_lock_does_not_freeze_input(self):
        def call():
            lock=threading.Lock();obj=self.fake(lock)
            obj._runtime_status_lock=threading.Lock()
            obj._publish_runtime_status=lambda:None
            obj._logger=NS(warning=lambda *a,**kw:None)
            obj._observe_component_health=lambda **kw:read(obj)
            # Actual failure-state setter called while voice owner retains lock.
            with lock:ns['_set_runtime_voice_result'](obj,'failed')
            self.assertTrue(lock.acquire(blocking=False));lock.release()
            self.assertEqual(obj._runtime_voice_state,'failed')
            return read(obj)
        self.assertTrue(self.bounded(call)['voice_physical_down'])
    def test_busy_fields_unknown_and_business_state_unchanged(self):
        lock=threading.Lock();obj=self.fake(lock);before=dict(vars(obj))
        with lock:
            fields=self.bounded(lambda:read(obj))
            self.assertTrue(lock.locked())
            self.assertEqual(vars(obj),before)
            for key,value in fields.items():
                if key.endswith('_observed'):
                    self.assertEqual(value,'unknown')
                else:
                    self.assertIsNone(value, key)
    def test_acquire_exception_does_not_release_unowned_lock(self):
        class BrokenLock:
            seen = None
            def acquire(self, *, blocking):
                self.seen=blocking
                raise RuntimeError('fake acquisition error')
            def release(self):raise AssertionError('release without acquisition')
        lock=BrokenLock();fields=read(self.fake(lock))
        self.assertIs(lock.seen,False)
        self.assertIsNone(fields['voice_physical_down'])
    def test_all_observer_triggers_share_reader(self):
        methods={n.name:n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
        def calls(node,name):
            return [n for n in ast.walk(node) if isinstance(n,ast.Call)
                and isinstance(n.func,ast.Attribute) and n.func.attr==name]
        observations=[n for n in ast.walk(cls) if isinstance(n,ast.Call)
            and isinstance(n.func,ast.Attribute) and n.func.attr=='_observe_component_health']
        self.assertEqual(len(observations),3)
        self.assertEqual(len(calls(methods['_observe_component_health'],'_component_health_snapshot')),1)
        self.assertEqual(len(calls(methods['_component_health_snapshot'],'_component_health_voice_fields')),1)
if __name__=='__main__':unittest.main(verbosity=2)
