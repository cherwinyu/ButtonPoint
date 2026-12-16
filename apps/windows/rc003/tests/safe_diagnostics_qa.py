"""Opt-in fail-closed runner for reviewed metadata/async tests on a live PC.
Not a general test sandbox. Never use this runner for native integration tests.
"""
from __future__ import annotations
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import traceback
import threading
from unittest import mock

MODULES = ("test_voice_host_diagnostics", "test_input_environment_diagnostics",
           "test_pr13_diagnostic_ownership", "test_gatt_connect_deadline_contract",
           "test_voice_gatt_recovery_timeout", "test_connection_supervisor",
           "test_voice_gesture", "test_voice_controller", "test_mouse_handoff_recovery",
           "test_mouse_control", "test_mouse_input_owner", "test_mouse_input_owner_wiring",
           "test_voice_release_observation_retry", "test_taskbar_preservation")
NATIVE_SKIPS = {
 "test_real_com_handler_emits_timing_metadata_and_marks_rate_limits": "real UI Automation COM callback excluded on interactive desktop",
 "test_native_own_process": "native process-token census excluded on interactive desktop",
 "test_native_census_does_not_open_recording_stream": "native capture census excluded on interactive desktop",
 "test_existing_sta_apartment_is_usable_without_unbalanced_uninitialize": "native COM import/apartment excluded on interactive desktop",
}

def main():
    sandbox = Path(tempfile.mkdtemp(prefix="buttonpoint-safe-diagnostics-"))
    for key in ("LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        os.environ[key] = str(sandbox / key)
        Path(os.environ[key]).mkdir()
    os.environ.update(REMOTE_MIC_ISOLATED_TEST="1", QT_QPA_PLATFORM="offscreen",
                      RC003_DISABLE_LIVE_INPUT="1", RC003_ALLOW_LIVE_INPUT_TESTS="0")
    threads_before = set(threading.enumerate())
    violations = []
    violation_sites = []
    def blocked(name):
        def deny(*args, **kwargs):
            violations.append(name)
            violation_sites.append([f"{Path(f.filename).name}:{f.lineno}:{f.name}" for f in traceback.extract_stack(limit=9)[:-1]])
            raise AssertionError("native boundary forbidden: " + name)
        return deny
    class DLL:
        def __getattr__(self, name):
            value = blocked(name)
            setattr(self, name, value)
            return value
    class Loader:
        def __init__(self): self.dlls = {}
        def __getattr__(self, name):
            return self.dlls.setdefault(name, DLL())
        def __getitem__(self, name): return self.__getattr__(name)
        def LoadLibrary(self, *args): return blocked("LoadLibrary")(*args)
    for name in ("WinDLL", "OleDLL", "CDLL", "PyDLL"):
        setattr(ctypes, name, blocked(name))
    for name in ("windll", "oledll", "cdll", "pydll"):
        setattr(ctypes, name, Loader())
    for name in ("Popen", "run", "call", "check_call", "check_output"):
        setattr(subprocess, name, blocked("subprocess." + name))
    for name in ("kill", "killpg", "abort", "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe"):
        if hasattr(os, name): setattr(os, name, blocked("os." + name))
    import socket
    import multiprocessing.connection
    # Windows asyncio uses the stdlib authenticated fallback socketpair.
    # Permit ONLY a connection to a fresh listener made in this same factory
    # call/thread; arbitrary loopback/service connections remain forbidden.
    pair_context = threading.local()
    original_pair, original_bind = socket.socketpair, socket.socket.bind
    original_listen, original_connect = socket.socket.listen, socket.socket.connect
    def guarded_pair(*args, **kwargs):
        if getattr(pair_context, "active", False):
            return blocked("nested socketpair")()
        pair_context.active, pair_context.address = True, None
        try:
            return original_pair(*args, **kwargs)
        finally:
            pair_context.active, pair_context.address = False, None
    def guarded_bind(sock, address):
        if (getattr(pair_context, "active", False) and isinstance(address, tuple)
                and address[0] in {"127.0.0.1", "::1"} and address[1] == 0):
            return original_bind(sock, address)
        return blocked("socket.bind")(sock, address)
    def guarded_listen(sock, *args, **kwargs):
        if getattr(pair_context, "active", False):
            pair_context.address = sock.getsockname()[:2]
            return original_listen(sock, *args, **kwargs)
        return blocked("socket.listen")(sock, *args, **kwargs)
    def guarded_connect(sock, address):
        if (getattr(pair_context, "active", False)
                and address == getattr(pair_context, "address", None)):
            return original_connect(sock, address)
        return blocked("socket.connect")(sock, address)
    socket.socketpair = guarded_pair
    socket.socket.bind, socket.socket.listen = guarded_bind, guarded_listen
    socket.create_connection = blocked("socket.create_connection")
    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = blocked("socket.connect_ex")
    multiprocessing.connection.Client = blocked("multiprocessing.connection.Client")
    os.system = blocked("os.system")
    os.startfile = blocked("os.startfile")
    # Verify the UI/input/focus entry points are already denied, without loading any DLL.
    for name in ("CreateWindowExW", "SetWindowPos", "ShowWindow", "SendInput", "SetForegroundWindow"):
        try: getattr(ctypes.windll.user32, name)()
        except AssertionError: pass
        else: raise AssertionError("guard missing: " + name)
    assert violations == ["CreateWindowExW", "SetWindowPos", "ShowWindow", "SendInput", "SetForegroundWindow"]
    violations.clear()
    violation_sites.clear()
    from motedeck import voice_mode_toast_windows as toast, input_method_watch_windows as watch
    patches = []
    # Metadata defaults also touch the live desktop/process census. Tests that
    # exercise these boundaries supply their own fakes; all other callers get
    # explicitly unknown, isolated data, never a native fallback.
    from motedeck import voice_gesture_diag as gesture_diag, voice_response_diagnostics_windows as response
    for module, name, value in ((gesture_diag, "list_known_ime_processes", []),
            (response, "window_activity", {"status": "isolated_test", "windows": []}),
            (response, "microphone_history", {"status": "isolated_test", "entries": []})):
        patcher = mock.patch.object(module, name, return_value=value)
        patcher.start(); patches.append(patcher)
    for cls, names in ((toast.VoiceModeToast, ("show", "show_level", "hide", "hide_level", "update_level", "stop")),
                       (watch.InputMethodWatch, ("arm", "watch", "cancel", "stop"))):
        for name in names:
            if hasattr(cls, name):
                patcher = mock.patch.object(cls, name, return_value=True if name == "stop" else None)
                patcher.start(); patches.append(patcher)
    modules = sys.argv[1:] or list(MODULES)
    allowed = {"tests." + m for m in MODULES}
    extra_selectors = {"test_win32_input_batching.RightAltReleasePostconditionTests"}
    if not all(m in allowed or m.split(".")[0] in MODULES or m in extra_selectors
               or m.removeprefix("tests.") in extra_selectors for m in modules):
        raise ValueError("Only statically audited test modules are permitted")
    names = [m if m.startswith("tests.") else "tests." + m for m in modules]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    def isolate(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite): isolate(item)
            elif item._testMethodName in NATIVE_SKIPS:
                cls = type(item); name = item._testMethodName
                setattr(cls, name, unittest.skip(NATIVE_SKIPS[name])(getattr(cls, name)))
    isolate(suite)
    print("GUARD: all DLL loaders and subprocess launch blocked; Win32 UI self-check passed; toast/watcher mocked", flush=True)
    print("SANDBOX:", sandbox, flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    leftovers = [t.name for t in threading.enumerate()
                 if t not in threads_before and t.is_alive()]

    report = dict(run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                  skipped=[(str(t), reason) for t, reason in result.skipped],
                  forbidden_native_calls=violations, violation_sites=violation_sites, owned_threads_still_alive=leftovers, sandbox=str(sandbox))
    print("SAFE_QA_REPORT=" + json.dumps(report), flush=True)
    return 0 if result.wasSuccessful() and not violations and not leftovers else 1

if __name__ == "__main__":
    raise SystemExit(main())
