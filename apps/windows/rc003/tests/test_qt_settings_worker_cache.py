"""Qt cache release must respect settings-worker completion, not join timeout."""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tests.qt_test_bootstrap import QT_TEST_BOOTSTRAP

ROOT = Path(__file__).resolve().parents[1]

class SettingsWorkerCacheTests(unittest.TestCase):
    def run_child(self, script):
        environment = dict(os.environ, PYTHONPATH=str(ROOT / "src"),
                           QT_QPA_PLATFORM="offscreen")
        completed = subprocess.run([sys.executable, "-c", QT_TEST_BOOTSTRAP + script],
                                   cwd=ROOT, env=environment, capture_output=True,
                                   text=True, timeout=20)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn("Exception in thread", completed.stderr)
        self.assertNotIn("NameError", completed.stderr)
        return completed

    def test_timeout_retains_globals_and_late_completion_allows_retry(self):
        result = self.run_child(SCRIPT)
        self.assertIn("pending-preserved-and-retry-released", result.stdout)

    def test_admitted_not_started_thread_blocks_clear_and_failed_start_forgets(self):
        self.run_child(ADMISSION_SCRIPT)

    def test_diagnostics_refresh_admission_timeout_start_failure_and_retry(self):
        self.run_child("MODE = 'refresh'\n" + DIAGNOSTICS_SCRIPT)

    def test_vb_cable_admission_timeout_start_failure_and_retry(self):
        self.run_child("MODE = 'vb'\n" + DIAGNOSTICS_SCRIPT)

SCRIPT = r'''
import ctypes
if not hasattr(ctypes,"WINFUNCTYPE"): ctypes.WINFUNCTYPE=ctypes.CFUNCTYPE
import os, threading, sys, tempfile, json
from unittest import mock
from pathlib import Path
os.environ["RC003_DISABLE_LIVE_INPUT"]="1"
os.environ["LOCALAPPDATA"]=tempfile.mkdtemp()
from PySide6.QtWidgets import QApplication
app=QApplication.instance() or QApplication([])
from motedeck import qt_settings_app as q
classes=q._load_qt_classes()
with mock.patch.object(q.audio_output,"enumerate_output_endpoints",return_value=[]), mock.patch.object(q.startup_windows,"read_startup_state",return_value=q.startup_windows.StartupState(False)):
    controller=classes["SettingsController"](classes["ButtonMappingModel"](), background_task_runner=lambda *_:None)
controller._background_task_runner=None
entered=threading.Event(); release=threading.Event(); errors=[]
old=threading.excepthook
threading.excepthook=lambda args: errors.append(type(args.exc_value).__name__+":"+str(args.exc_value))
controller._start_background_task(lambda:(entered.set(),release.wait(5)), "blocked-settings-repro")
assert entered.wait(1)
threads=list(controller._background_threads)
with mock.patch.object(q,"_SETTINGS_BACKGROUND_JOIN_TIMEOUT_SECONDS",.01):
    settled=controller.shutdownBackgroundTasks()
module=sys.modules["motedeck.qt_settings_controller"]
result=q._release_qt_classes_cache()
preserved="_app" in module.__dict__
release.set()
for thread in threads:thread.join(1)
threading.excepthook=old
assert settled is False
assert result is False and preserved is True
assert errors == [], errors
assert q._settings_worker_threads == set()
assert q._release_qt_classes_cache() is True
assert q._qt_classes_cache is None
print("pending-preserved-and-retry-released")
'''

ADMISSION_SCRIPT = r'''
import ctypes
if not hasattr(ctypes,"WINFUNCTYPE"): ctypes.WINFUNCTYPE=ctypes.CFUNCTYPE
import os, threading, sys, tempfile, json
from unittest import mock
from pathlib import Path
os.environ["RC003_DISABLE_LIVE_INPUT"]="1"
os.environ["LOCALAPPDATA"]=tempfile.mkdtemp()
from PySide6.QtWidgets import QApplication
app=QApplication.instance() or QApplication([])
from motedeck import qt_settings_app as q
classes=q._load_qt_classes()
with mock.patch.object(q.audio_output,"enumerate_output_endpoints",return_value=[]), mock.patch.object(q.startup_windows,"read_startup_state",return_value=q.startup_windows.StartupState(False)):
    controller=classes["SettingsController"](classes["ButtonMappingModel"](), background_task_runner=lambda *_:None)

controller._background_task_runner=None
thread = threading.Thread(target=lambda: None)
q._register_settings_worker(thread)
assert not thread.is_alive()
assert q._release_qt_classes_cache() is False
q._forget_settings_worker(thread)
with mock.patch.object(q.threading, "Thread") as factory:
    factory.return_value.start.side_effect = RuntimeError("start failed")
    try:
        controller._start_background_task(lambda:None, "cannot-start")
        raise AssertionError("expected failed start")
    except RuntimeError as exc:
        assert str(exc) == "start failed"
assert q._settings_worker_threads == set()
assert not controller._background_threads
assert controller.shutdownBackgroundTasks() is True
assert q._release_qt_classes_cache() is True
assert q._qt_classes_cache is None
q._load_qt_classes()
q._register_settings_worker(thread)
q._forget_settings_worker(thread)
assert q._release_qt_classes_cache() is True
'''

DIAGNOSTICS_SCRIPT = r'''

import ctypes
if not hasattr(ctypes,"WINFUNCTYPE"): ctypes.WINFUNCTYPE=ctypes.CFUNCTYPE
import os, threading, sys, tempfile, json
from unittest import mock
from pathlib import Path
os.environ["RC003_DISABLE_LIVE_INPUT"]="1"
os.environ["LOCALAPPDATA"]=tempfile.mkdtemp()
from PySide6.QtWidgets import QApplication
app=QApplication.instance() or QApplication([])
from motedeck import qt_settings_app as q
classes=q._load_qt_classes()
with mock.patch.object(q.audio_output,"enumerate_output_endpoints",return_value=[]), mock.patch.object(q.startup_windows,"read_startup_state",return_value=q.startup_windows.StartupState(False)):
    controller=classes["SettingsController"](classes["ButtonMappingModel"](), background_task_runner=lambda *_:None)

q._diagnostics_shutdown_event.clear()
controller._refresh_bridge_status = lambda: False
diag=classes["DiagnosticsController"](controller,Path(os.environ["LOCALAPPDATA"]),auto_refresh=False)
action=diag.refreshDiagnostics if MODE=="refresh" else diag.testVbCableChannel
with mock.patch.object(q.threading,"Thread") as factory:
    factory.return_value.start.side_effect=RuntimeError("start failed")
    action()
assert not q._diagnostics_threads
assert not diag._is_refreshing
assert not diag._vb_cable_test_running
assert not q._vb_cable_test_active_event.is_set()
entered=threading.Event(); release=threading.Event(); errors=[]
old_hook=threading.excepthook
threading.excepthook=lambda args:errors.append(repr(args.exc_value))
def blocked(*a,**kw):
    entered.set()
    assert release.wait(5)
    return None
real_start=threading.Thread.start
def checked_start(thread):
    # Already admitted, but not yet running: join must not treat this as exit.
    assert thread in q._diagnostics_threads
    q._join_diagnostics_threads_at_exit()
    assert q._release_qt_classes_cache() is False
    real_start(thread)
with mock.patch.object(q.windows_diagnostics,"run_diagnostics",side_effect=blocked),      mock.patch.object(q.windows_diagnostics,"check_vb_cable_loopback_isolated",side_effect=blocked),      mock.patch.object(threading.Thread,"start",checked_start):
    action()
    assert entered.wait(1)
    threads=list(q._diagnostics_threads)
    q._begin_diagnostics_shutdown()
    with mock.patch.object(q,"_DIAGNOSTICS_THREAD_JOIN_TIMEOUT_SECONDS",.01):
        q._join_diagnostics_threads_at_exit()
    assert q._release_qt_classes_cache() is False
    module=sys.modules["motedeck.qt_settings_diagnostics_panel"]
    assert "_app" in module.__dict__
    release.set()
    for thread in threads:thread.join(1)
assert not q._diagnostics_threads
assert errors == [], errors
threading.excepthook=old_hook
assert controller.shutdownBackgroundTasks() is True
assert q._release_qt_classes_cache() is True
assert q._qt_classes_cache is None
'''
