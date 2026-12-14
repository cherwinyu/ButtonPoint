"""Fake-only bridge-generation/engine lifecycle regressions; no native desktop."""
import json
import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from motedeck import mouse_control as m
from motedeck.mouse_input_owner import InputOwnerRegistry
from tests.test_mouse_control import FakePort

class OwnedFakePort(FakePort):
    requires_input_owner = True
    def __init__(self):
        super().__init__(); self.owned=set(); self.stops=0; self.fail_stop=0; self.query_fail=0
    def spawn(self,*args,**kwargs):
        pid=super().spawn(*args,**kwargs); self.owned.add(pid); return pid
    def adopt(self, pid):
        self.owned.add(pid)

    def stop_owned(self):
        self.stops+=1
        if self.fail_stop:
            self.fail_stop-=1; raise OSError("fake pending job cleanup")
        for pid in self.owned: self.procs[pid]["alive"]=False
        self.owned.clear()
    def owned_active_count(self): return sum(self.procs[p]["alive"] for p in self.owned)
    def poll(self,pid):
        if self.query_fail:
            self.query_fail-=1; raise OSError("fake transient process query")
        return super().poll(pid)

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.exe=self.root/"mousemaster.exe"; self.exe.write_bytes(b"FAKE ONLY")
        self.registry=InputOwnerRegistry()
        self.patches=[mock.patch("motedeck.mouse_input_owner.registry",self.registry),mock.patch.object(m,"_engine_active",False),mock.patch.object(m,"_engine_ticket",None)]
        for p in self.patches: p.start(); self.addCleanup(p.stop)
        self.port=OwnedFakePort();self.sup=m.Supervisor(self.root,self.port,handoff_polls=0)
        self.sup.save_settings(m.MouseSettings(executable_path=str(self.exe),auto_start_with_app=True))
        self.service=None
    def owner(self,activate=lambda:True):
        owner=object();self.registry.register(owner,lambda:True,activate);return owner
    def retire(self,owner):
        self.assertTrue(m.release_registered_input_owner(owner,1));self.assertTrue(self.registry.unregister(owner))
    def start(self, *, clock=time.monotonic):
        self.service = m.MouseControlService(self.sup, clock=clock)
        self.addCleanup(self.close_service)
        self.service.request_start(automatic=True)
    def close_service(self):
        if self.service is not None:self.assertTrue(self.service.shutdown(3))
    def wait(self,predicate,seconds=4):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if predicate():return
            time.sleep(.01)
        self.fail("fake lifecycle did not converge: "+str(self.sup.snapshot()))
    def running(self):return self.sup.snapshot().state=="running" and m.is_engine_active()
    def test_generation_handoff_transient_activation_recovers_without_new_notification(self):
        a=self.owner();self.start();self.wait(self.running);self.retire(a)
        calls=[]
        def activate(): calls.append(1);return len(calls)>1
        self.owner(activate)
        self.wait(lambda:len(self.port.launched)>=2 and self.running())
        self.assertGreaterEqual(len(calls),2);self.assertEqual(self.port.owned_active_count(),1)
    def test_generation_handoff_mutex_conflict_reprobes_without_touching_foreign_process(self):
        a=self.owner();self.start();self.wait(self.running);self.retire(a);self.port.mutex=True
        self.owner();self.wait(lambda:self.sup.snapshot().state=="external_running")
        stops=self.port.stops;self.port.mutex=False
        self.wait(lambda:len(self.port.launched)>=2 and self.running())
        self.assertEqual(self.port.stops,stops)
    def test_transient_query_failure_restores_current_owner(self):
        self.owner();self.start();self.wait(self.running);self.port.query_fail=1
        self.wait(lambda:self.sup.snapshot().state=="query_failed")
        self.wait(self.running);self.assertEqual(len(self.port.launched),1)
    def test_failed_old_job_cleanup_retries_owned_job_before_replacement(self):
        a=self.owner();self.start();self.wait(self.running);self.retire(a);self.port.fail_stop=1
        self.owner();self.wait(lambda:self.port.stops>=2 and len(self.port.launched)>=2 and self.running())
        self.assertEqual(self.port.owned_active_count(),1)
    def test_recovery_exhaustion_is_bounded_and_explicit(self):
        self.owner(lambda:False);self.start()
        self.wait(lambda:self.sup.snapshot().state=="recovery_failed",6)
        attempts=getattr(self.service,"_recovery_attempts",0);time.sleep(.5)
        self.assertEqual(getattr(self.service,"_recovery_attempts",0),attempts)
        self.assertLessEqual(attempts,4);self.assertFalse(m.is_engine_active());self.assertEqual(self.port.launched,[])
    def test_stop_cancels_pending_recovery(self):
        self.owner(lambda:False);self.start();self.wait(lambda:self.sup.snapshot().state=="input_owner_unavailable")
        self.service.request_stop();self.wait(lambda:self.sup.snapshot().state=="stopped")
        self.owner_calls=0;time.sleep(.7);self.assertEqual(self.sup.snapshot().state,"stopped")
    def test_persistent_snapshot_and_logs_identify_owner_and_process(self):
        self.owner()
        with self.assertLogs("motedeck.mouse_control",level="INFO") as log:
            self.start();self.wait(self.running)
        status=json.loads((self.root/"runtime-status.json").read_text())
        self.assertEqual(status["state"],"running");self.assertTrue(status["engine_active"])
        self.assertEqual(status["owner_generation"],self.registry.generation)
        self.assertEqual(status["owned_pids"],list(self.sup.snapshot().owned_pids))
        self.assertTrue(any("mouse_lifecycle" in x for x in log.output))
    def test_waiting_for_the_windows_desktop_keeps_the_launch_budget(self):
        self.owner()
        self.port.cursor_available = mock.Mock(return_value=False)
        clock = mock.Mock(return_value=100.0)
        self.start(clock=clock)
        self.wait(lambda: self.service._next_retry_at == 101)
        self.assertEqual(self.sup.snapshot().state, "desktop_wait")
        self.assertEqual(self.port.spawn_attempts, 0)
        self.assertEqual(self.service._recovery_attempts, 0)

        for now in range(101, 107):
            clock.return_value = now
            self.wait(lambda: self.service._next_retry_at == now + 1)
            self.assertEqual(self.service._recovery_attempts, 0)

        self.port.cursor_available.return_value = True
        clock.return_value = 107
        self.wait(self.running)
        self.assertEqual(self.port.spawn_attempts, 1)
        self.assertEqual(self.service._recovery_attempts, 1)

    def test_owned_exit_retries_on_one_bounded_schedule(self):
        self.port.die = True
        self.owner()
        clock = mock.Mock(return_value=100.0)
        self.start(clock=clock)
        previous = 100.0
        for attempts, delay in enumerate((5, 15, 30), start=1):
            deadline = previous + delay
            self.wait(lambda: self.sup.snapshot().retry_at == deadline)
            self.assertEqual(self.port.spawn_attempts, attempts)
            self.assertFalse(m.is_engine_active())
            self.service.request_start(automatic=True)
            clock.return_value = deadline - 1
            time.sleep(.24)  # The real worker polls every 200 ms.
            self.assertEqual(self.port.spawn_attempts, attempts)

            clock.return_value = deadline
            self.wait(lambda: self.port.spawn_attempts == attempts + 1)
            previous = deadline

        self.wait(lambda: self.sup.snapshot().state == "recovery_failed")
        self.assertIsNone(self.sup.snapshot().retry_at)
        self.assertEqual(self.port.spawn_attempts, 4)
        self.assertEqual(self.port.owned_active_count(), 0)

    def test_uiaccess_exit_diagnostics_and_delayed_recovery(self):
        self.port.uiaccess = True
        self.port.last_wake_at = lambda: 1795178572.25
        self.owner()
        clock = mock.Mock(return_value=100.0)
        with self.assertLogs("motedeck.mouse_control", level="INFO") as log:
            self.start(clock=clock)
            self.wait(lambda: self.sup.snapshot().owned_pids == (11,) and self.running())
            self.port.procs[11].update(alive=False, code=73)
            self.wait(lambda: self.sup.snapshot().retry_at == 105)
            self.assertEqual(self.port.spawn_attempts, 1)
            clock.return_value = 105
            self.wait(lambda: self.sup.snapshot().owned_pids == (13,) and self.running())

        events = [json.loads(line.split("mouse_lifecycle ", 1)[1])
                  for line in log.output if '"event": "process_exit"' in line]
        self.assertEqual(
            [(event["pid"], event["process_role"], event["exit_code"]) for event in events],
            [(10, "launcher", 0), (11, "uiaccess_successor", 73), (12, "launcher", 0)],
        )
        for event in events:
            self.assertGreaterEqual(event["observed_ms"], 0)
            self.assertEqual(event["last_windows_wake_at"], 1795178572.25)
        self.assertIsNone(self.sup.snapshot().retry_at)

    def test_first_engine_exit_gets_full_budget_after_activation_retries(self):
        self.port.uiaccess = True
        activate = mock.Mock(side_effect=[False, False, False, True, True])
        self.owner(activate)
        clock = mock.Mock(return_value=100.0)
        self.start(clock=clock)
        for attempts, deadline in enumerate((100.25, 101.0, 102.5), start=1):
            self.wait(lambda: self.service._next_retry_at == deadline)
            self.assertEqual(activate.call_count, attempts)
            clock.return_value = deadline

        self.wait(lambda: self.sup.snapshot().owned_pids == (11,) and self.running())
        self.assertEqual(activate.call_count, 4)
        self.port.procs[11].update(alive=False, code=73)
        self.wait(lambda: self.sup.snapshot().retry_at == 107.5)
        self.assertEqual(self.port.spawn_attempts, 1)
        clock.return_value = 107.5
        self.wait(lambda: self.sup.snapshot().owned_pids == (13,) and self.running())

    def test_post_exit_cleanup_failure_keeps_the_exit_retry_and_ownership(self):
        self.port.uiaccess = True
        self.owner()
        clock = mock.Mock(return_value=100.0)
        self.start(clock=clock)
        self.wait(lambda: self.sup.snapshot().owned_pids == (11,) and self.running())
        self.port.fail_stop = 1
        self.port.procs[11].update(alive=False, code=73)
        self.wait(lambda: self.sup.snapshot().retry_at == 105)
        self.assertEqual(self.sup.snapshot().state, "stop_failed")
        self.assertEqual(self.sup.snapshot().owned_pids, (11,))
        self.assertEqual(self.port.spawn_attempts, 1)
        self.assertFalse(m.is_engine_active())

        clock.return_value = 105
        self.wait(lambda: self.sup.snapshot().owned_pids == (13,) and self.running())
        self.assertEqual(self.port.owned, {12, 13})
        self.assertEqual(self.port.stops, 2)

    def test_mouse_stop_cancels_a_pending_engine_exit_retry(self):
        self.port.die = True
        self.owner()
        clock = mock.Mock(return_value=100.0)
        self.start(clock=clock)
        self.wait(lambda: self.sup.snapshot().retry_at == 105)
        self.service.request_stop()
        clock.return_value = 200
        self.wait(lambda: self.sup.snapshot().state == "stopped")
        self.assertIsNone(self.sup.snapshot().retry_at)
        self.assertEqual(self.port.spawn_attempts, 1)

    def test_bridge_retirement_clears_retry_until_a_new_owner_is_ready(self):
        self.port.die = True
        owner = self.owner()
        clock = mock.Mock(return_value=100.0)
        self.start(clock=clock)
        self.wait(lambda: self.sup.snapshot().retry_at == 105)
        self.retire(owner)
        clock.return_value = 200
        self.wait(lambda: self.sup.snapshot().retry_at is None)
        self.assertEqual(self.port.spawn_attempts, 1)
        self.port.die = False
        self.owner()
        self.wait(self.running)
        self.assertEqual(self.port.spawn_attempts, 2)

    def test_missing_owner_does_not_launch_or_spin(self):
        self.start();self.wait(lambda:self.sup.snapshot().state=="input_owner_unavailable")
        time.sleep(.7);self.assertEqual(self.port.spawn_attempts,0)
        self.owner();self.wait(self.running)

    def test_linked_start_waits_for_owner_and_starts_without_another_request(self):
        self.service = m.MouseControlService(self.sup)
        self.addCleanup(self.close_service)
        self.service.request_start(automatic=True, wait_for_owner=True)
        self.assertEqual(self.service._queue, [])
        self.assertEqual(self.service._recovery_attempts, 0)
        self.assertEqual(self.port.spawn_attempts, 0)
        owner = self.owner()
        self.wait(self.running)
        self.assertEqual(len(self.port.launched), 1)
        self.retire(owner)
        self.assertFalse(m.is_engine_active())

    def test_stopping_the_mouse_cancels_waiting_for_the_bridge(self):
        self.service = m.MouseControlService(self.sup)
        self.addCleanup(self.close_service)
        self.service.request_start(automatic=True, wait_for_owner=True)
        self.service.request_stop()
        self.owner()
        self.assertEqual(self.service._queue.count("start"), 0)
        self.assertEqual(self.port.spawn_attempts, 0)

    def test_new_generation_reopens_exhausted_budget_but_not_duplicate_notification(self):
        a=self.owner(lambda:False);self.start();self.wait(lambda:self.sup.snapshot().state=="recovery_failed",6)
        attempts=self.service._recovery_attempts;self.service._owner_ready();time.sleep(.3)
        self.assertEqual(self.service._recovery_attempts,attempts)
        self.retire(a);self.owner();self.wait(self.running)
    def test_foreign_process_is_never_stopped_or_adopted(self):
        self.port.external=[m.ProcessInfo(999,"mousemaster.exe")];self.owner();self.start()
        self.wait(lambda:self.sup.snapshot().state=="recovery_failed",6)
        self.assertEqual(self.port.stops,0);self.assertEqual(self.port.launched,[])

    def _exercise_bridge_failure(self, error):
        import asyncio
        from motedeck.app_runtime_status import RuntimeStatusMixin
        class Bridge(RuntimeStatusMixin):
            def __init__(bridge, fail):
                bridge._event_loop=None;bridge._chromecast_real=False;bridge._logger=logging.getLogger("fake-bridge")
                bridge._diagnostic_trace=mock.Mock();bridge._voice_gesture_diag=mock.Mock()
                bridge._quiesce_mouse_input_owner=lambda:True;bridge._resume_mouse_input_owner=lambda:True
                bridge._publish_voice_mic_blocked_from_mapping=lambda:None
                bridge._set_runtime_voice_active_slot=lambda slot:None;bridge._active_voice_slot=lambda:1
                bridge._start_input_channels=lambda:None;bridge._stop_input_channels=lambda:None
                bridge._start_preset_switching=lambda:None
                async def heartbeat(): await asyncio.Event().wait()
                async def preset_stop(): pass
                async def run():
                    while not self.running():await asyncio.sleep(.01)
                    raise error
                bridge._runtime_status_heartbeat=heartbeat;bridge._stop_preset_switching=preset_stop
                bridge._supervisor=mock.Mock(run_forever=run)
        a=Bridge(True);self.start()
        async def fail_bridge():
            a._event_loop=asyncio.get_running_loop()
            with self.assertRaisesRegex(type(error),"fake bridge"):await a.run_forever()
        asyncio.run(fail_bridge())
        self.assertFalse(self.registry.available());self.assertFalse(m.is_engine_active())
        b=Bridge(False);b._register_mouse_input_owner()
        try:
            self.wait(lambda:len(self.port.launched)>=2 and self.running())
            self.assertEqual(self.port.owned_active_count(),1)
        finally:
            b._mouse_input_release_allowed=True;self.assertTrue(b._finish_bridge_cleanup(timeout=1))
    def test_diagnostic_sink_failure_does_not_change_input_ownership(self):
        with mock.patch.object(m._MOUSE_LOG,"info",side_effect=RuntimeError("fake log sink")):
            self.owner();self.start();self.wait(self.running)
            self.assertEqual(self.port.owned_active_count(),1)

    def test_bridge_exception_cleanup_then_new_owner_restores_mouse(self):
        self._exercise_bridge_failure(RuntimeError("fake bridge exception"))
    def test_bridge_cancellation_cleanup_then_new_owner_restores_mouse(self):
        import asyncio
        self._exercise_bridge_failure(asyncio.CancelledError("fake bridge cancellation"))
    def test_explicit_manual_start_renews_exhausted_same_owner_budget(self):
        enabled=[];self.owner(lambda:bool(enabled));self.start()
        self.wait(lambda:self.sup.snapshot().state=="recovery_failed",6)
        enabled.append(True);self.service.request_start();self.wait(self.running)
        self.assertEqual(self.port.owned_active_count(),1)
