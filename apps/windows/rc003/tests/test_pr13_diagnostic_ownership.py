"""Fake-only diagnostic shutdown ownership regressions; no native resources."""
import threading
import time
import unittest
from unittest import mock
from motedeck import voice_edit_diagnostics_worker as edit
from motedeck import voice_host_diagnostics_windows as host

def event(name, **fields):
    return dict(event=name, attempt_id="a", gesture_id="g", provider="recorded_hotkey", wall_time=100, **fields)

class DiagnosticOwnershipTests(unittest.TestCase):
    def test_edit_close_reports_pending_until_actual_thread_exit(self):
        entered, release = threading.Event(), threading.Event()
        def query(_): entered.set(); release.wait(3); return dict(status="captured")
        worker = edit.AsyncEditableProbe(lambda: mock.Mock(sample=query))
        try:
            worker.sample(42); self.assertTrue(entered.wait(1))
            owner = worker.thread
            self.assertIs(worker.close(), False)
            self.assertIs(worker.thread, owner)
            self.assertEqual(worker.sample(42)["status"], "diagnostics_stopped")
            self.assertIs(worker.close(), False)
        finally:
            release.set(); worker.thread.join(2)
        self.assertIs(worker.close(), True)
        self.assertIsNone(worker.result)

    def test_host_retains_gate_while_edit_child_has_not_exited(self):
        entered, release = threading.Event(), threading.Event()
        def query(_): entered.set(); release.wait(3); return dict(status="captured")
        worker = host.VoiceHostDiagnostics(lambda *a, **k: None,
            host=lambda: dict(capture=dict(complete=True)),
            edit_factory=lambda: mock.Mock(sample=query))
        replacement = None
        try:
            worker.accept(event("attempt_started"))
            worker.accept(event("voice_gesture_diag", phase="before_press", foreground_pid=42))
            self.assertTrue(entered.wait(1))
            self.assertIs(worker.close(), False)
            replacement = host.VoiceHostDiagnostics(lambda *a, **k: None, host=lambda: {})
            replacement.accept(event("attempt_started"))
            self.assertIsNone(replacement.thread)
            self.assertTrue(worker.thread.is_alive())
        finally:
            release.set(); worker.thread.join(2)
            if replacement is not None: replacement.close()
        self.assertIs(worker.close(), True)

    def test_host_close_reports_blocked_capture_without_replacement(self):
        entered, release = threading.Event(), threading.Event()
        def query(): entered.set(); release.wait(3); return {}
        worker = host.VoiceHostDiagnostics(lambda *a, **k: None, host=query)
        try:
            worker.accept(event("attempt_started")); self.assertTrue(entered.wait(1))
            start = time.monotonic()
            self.assertIs(worker.close(), False)
            self.assertLess(time.monotonic() - start, .8)
        finally:
            release.set(); worker.thread.join(2)
        self.assertIs(worker.close(), True)

    def test_close_before_start_is_complete_and_never_opens_factory(self):
        factory = mock.Mock()
        worker = edit.AsyncEditableProbe(factory)
        self.assertIs(worker.close(), True)
        self.assertEqual(worker.sample(42)["status"], "diagnostics_stopped")
        factory.assert_not_called()
        host_worker = host.VoiceHostDiagnostics(lambda *a, **k: None, host=factory)
        self.assertIs(host_worker.close(), True)
        host_worker.accept(event("attempt_started"))
        self.assertIsNone(host_worker.thread)

    def test_worker_can_request_own_close_without_joining_itself(self):
        finished = threading.Event(); results = []; worker = None
        def query(_):
            results.append(worker.close()); finished.set()
            return dict(status="captured")
        worker = edit.AsyncEditableProbe(lambda: mock.Mock(sample=query))
        worker.sample(42)
        self.assertTrue(finished.wait(1))
        worker.thread.join(2)
        self.assertEqual(results, [False])
        self.assertIs(worker.close(), True)

    def test_trace_close_retains_pending_host_and_reports_incomplete(self):
        import tempfile
        from pathlib import Path
        from motedeck import diagnostic_trace, voice_interaction_diagnostics_windows as context
        entered, release = threading.Event(), threading.Event()
        owned = []
        def query(): entered.set(); release.wait(3); return {}
        real = host.VoiceHostDiagnostics
        def factory(emit):
            worker = real(emit, host=query)
            owned.append(worker)
            return worker
        timeline = mock.Mock(deadline=0, poll=lambda: None)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(context, "ContextTimeline", return_value=timeline), \
             mock.patch.object(host, "VoiceHostDiagnostics", side_effect=factory):
            writer = diagnostic_trace.DiagnosticTrace(Path(tmp), enabled=True)
            try:
                writer.begin_attempt("g", "recorded_hotkey")
                self.assertTrue(entered.wait(1))
                self.assertIs(writer.close(timeout=.05), False)
                self.assertTrue(owned[0].thread.is_alive())
                self.assertIs(writer.close(timeout=.05), False)
                release.set(); owned[0].thread.join(2)
                self.assertIs(writer.close(timeout=1), True)
                self.assertEqual(writer._host_cleanup_owners, [])
            finally:
                release.set(); writer.close()
