"""Portable declaration-only setup for real offscreen Qt subprocesses.

This supplies the callback *type factory* needed to import Windows declarations
on POSIX. It neither provides Win32 APIs nor emulates a Windows desktop; tests
must explicitly mock each native service they do not exercise.
"""
QT_TEST_BOOTSTRAP = '''import ctypes, sys, os, tempfile
os.environ["XDG_CACHE_HOME"] = os.path.join(tempfile.gettempdir(), "buttonpoint-qt-test-cache")
os.environ["XDG_CONFIG_HOME"] = os.environ.get("LOCALAPPDATA", os.path.join(tempfile.gettempdir(), "buttonpoint-qt-test-config"))
os.makedirs(os.environ["XDG_CONFIG_HOME"], exist_ok=True)
os.makedirs(os.environ["XDG_CACHE_HOME"], exist_ok=True)
if sys.platform != "win32" and not hasattr(ctypes, "WINFUNCTYPE"):
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
'''


import os
import signal
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch


def without_mouse_status_disk_writes():
    """Keep the offscreen worker and shutdown acknowledgement independent of disk latency."""
    from motedeck import mouse_control

    write = mouse_control.atomic_write_text

    def write_other_files(path, text):
        if Path(path).name != "runtime-status.json":
            return write(path, text)

    return patch.object(mouse_control, "atomic_write_text", new=write_other_files)


def run_isolated_probe(command, *, env, timeout, text=True, encoding=None, capture_output=True, **kwargs):
    """Run a Qt probe and, on POSIX, kill the whole process group if it times out."""
    if sys.platform == "win32":
        return subprocess.run(
            command,
            env=env,
            timeout=timeout,
            text=text,
            encoding=encoding,
            capture_output=capture_output,
            **kwargs,
        )
    popen_kwargs = dict(env=env, start_new_session=True, text=text, **kwargs)
    if encoding is not None:
        popen_kwargs["encoding"] = encoding
    if capture_output:
        popen_kwargs["stdout"] = subprocess.PIPE
        popen_kwargs["stderr"] = subprocess.PIPE
    proc = subprocess.Popen(command, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise exc
    return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)
