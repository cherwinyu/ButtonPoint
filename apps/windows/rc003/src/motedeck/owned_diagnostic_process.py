"""Disposable read-only diagnostics with atomic Windows Job ownership.

All three standard streams are NUL. Only those handles are inherited; the
anonymous kill-on-close Job is never inherited. No Popen-then-assign fallback.
This adapter must not be used for installer, driver or device-reset transactions.
"""
from __future__ import annotations
import ctypes as C
import os
import subprocess
import threading
import time
from . import owned_job_windows as jobs

HANDLE_LIST = 0x00020002
STARTF_USESTDHANDLES = 0x100


class _Security(C.Structure):
    _fields_ = [('length', jobs.DWORD), ('descriptor', C.c_void_p), ('inherit', jobs.BOOL)]


class DevnullJobApi(jobs.WindowsJobApi):
    def __init__(self):
        super().__init__()
        self.k.CreateFileW.argtypes = [C.c_wchar_p, jobs.DWORD, jobs.DWORD,
                                      C.POINTER(_Security), jobs.DWORD, jobs.DWORD, jobs.HANDLE]
        self.k.CreateFileW.restype = jobs.HANDLE

    def close_handle(self, handle):
        failed = getattr(self, '_failed_closes', None)
        if failed is None:
            self._failed_closes = failed = set()
        try:
            super().close_handle(handle)
        except OSError:
            if handle:
                failed.add(handle)
            raise
        failed.discard(handle)

    def retry_handle_closes(self):
        errors = []
        for handle in tuple(getattr(self, '_failed_closes', ())):
            try:
                self.close_handle(handle)
            except OSError as exc:
                errors.append(exc)
        if errors:
            raise OSError('Diagnostic native handle cleanup remains pending')

    def _open_standard_handles(self):
        handles = []
        security = _Security(C.sizeof(_Security), None, True)
        try:
            for access in (0x80000000, 0x40000000, 0x40000000):
                handle = self.k.CreateFileW('NUL', access, 3, C.byref(security), 3, 0, None)
                if handle in (None, C.c_void_p(-1).value):
                    raise OSError(C.get_last_error(), 'CreateFileW NUL')
                handles.append(handle)
            return handles
        except BaseException:
            for handle in handles:
                try:
                    self.close_handle(handle)
                except OSError:
                    pass  # Retained by close_handle for explicit retry.
            raise

    def create(self, job, argv, cwd, hide_console):
        """Atomically attach Job and whitelist exactly three NUL handles."""
        std = []
        buffer = None
        initialized = False
        created_handle = None
        try:
            std = self._open_standard_handles()
            size = jobs.SIZE_T()
            self.k.InitializeProcThreadAttributeList(None, 2, 0, C.byref(size))
            if not size.value:
                raise OSError('Diagnostic handle-list initialization unavailable')
            buffer = C.create_string_buffer(size.value)
            self.require(self.k.InitializeProcThreadAttributeList(buffer, 2, 0, C.byref(size)),
                         'InitializeProcThreadAttributeList')
            initialized = True
            job_list = (jobs.HANDLE * 1)(job)
            handles = (jobs.HANDLE * 3)(*std)
            self.require(self.k.UpdateProcThreadAttribute(buffer, 0, jobs.JOB_LIST,
                         job_list, C.sizeof(job_list), None, None), 'JOB_LIST')
            self.require(self.k.UpdateProcThreadAttribute(buffer, 0, HANDLE_LIST,
                         handles, C.sizeof(handles), None, None), 'HANDLE_LIST')
            startup = jobs._StartupEx()
            startup.startup.cb = C.sizeof(startup)
            startup.startup.flags = STARTF_USESTDHANDLES
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = std
            startup.attributes = C.cast(buffer, C.c_void_p)
            info = jobs._Process()
            command = C.create_unicode_buffer(subprocess.list2cmdline(argv))
            flags = jobs.EXTENDED_STARTUPINFO_PRESENT | 0x08000000
            self.require(self.k.CreateProcessW(argv[0], command, None, None, True,
                         flags, None, cwd, C.byref(startup), C.byref(info)),
                         'CreateProcessW diagnostic JOB_LIST+HANDLE_LIST')
            try:
                self.close_handle(info.thread)
            except BaseException:
                self.close_handle(info.process)
                raise
            created_handle = info.process
            return int(info.pid), info.process
        finally:
            if initialized:
                self.k.DeleteProcThreadAttributeList(buffer)
            # Try every handle even if one close fails.
            error = None
            for handle in std:
                try:
                    self.close_handle(handle)
                except OSError as exc:
                    error = exc
            if error is not None:
                if created_handle:
                    self.close_handle(created_handle)
                raise error


_registry_lock = threading.RLock()
_pending = set()
_closing = threading.Event()


class OwnedDiagnosticProcess:
    def __init__(self, args, *, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 stdin=subprocess.DEVNULL, creationflags=0, owner="diagnostic", _job_factory=None):
        if (stdout, stderr, stdin) != (subprocess.DEVNULL,) * 3:
            raise ValueError('Owned diagnostics support DEVNULL only')
        if not args or not os.path.isabs(args[0]):
            raise ValueError('Diagnostic executable must be an absolute path')
        self.owner = str(owner)
        self.cleanup_pending = False
        retry_pending(self.owner)
        self.args = list(args)
        self.returncode = None
        self._lock = threading.RLock()
        factory = _job_factory or (lambda: jobs.OwnedJob(api=DevnullJobApi()))
        with _registry_lock:
            if _closing.is_set():
                raise OSError('Diagnostic process shutdown already requested')
            self._job = factory()
            _pending.add(self)
            try:
                self.pid = self._job.spawn(self.args, cwd=None, hide_console=True)
            except BaseException:
                self.close()
                raise

    def poll(self):
        with self._lock:
            if self.returncode is None:
                self.returncode = self._job.poll(self.pid)
            return self.returncode

    def wait(self, timeout=None):
        if timeout is None:
            raise ValueError('Diagnostic waits must be bounded')
        deadline = time.monotonic() + max(0, timeout)
        while True:
            result = self.poll()
            if result is not None:
                return result
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(self.args, timeout)
            time.sleep(.01)

    def terminate(self):
        self._job.terminate(timeout=0.5)

    kill = terminate

    def close(self):
        """Confirm the whole tree stopped, then close ownership handles.

        Retain in the registry if cleanup is unconfirmed, so parent lifetime
        still owns the Job and a later coordinator can retry.
        """
        with self._lock:
            try:
                if self._job.active_count():
                    self._job.terminate(timeout=2.0)
                if self._job.active_count():
                    raise OSError('Diagnostic descendants remain alive')
                self._job.close()
                retry_handles = getattr(self._job.api, 'retry_handle_closes', None)
                if callable(retry_handles):
                    retry_handles()
            except OSError:
                self.cleanup_pending = True
                raise
            self.cleanup_pending = False
            with _registry_lock:
                _pending.discard(self)


def retry_pending(owner: str) -> None:
    """Reap only failed instances of this diagnostic owner before another run."""
    with _registry_lock:
        pending = tuple(p for p in _pending if p.owner == owner and p.cleanup_pending)
    for process in pending:
        process.close()  # Failure blocks replacement; never touches other owners.


def begin_shutdown() -> None:
    with _registry_lock:
        _closing.set()


def shutdown_diagnostics() -> None:
    begin_shutdown()
    with _registry_lock:
        pending = tuple(_pending)
    failed = []
    for process in pending:
        try:
            process.close()
        except OSError:
            failed.append(process)
    if failed:
        raise OSError('Read-only diagnostic process cleanup remains pending')
