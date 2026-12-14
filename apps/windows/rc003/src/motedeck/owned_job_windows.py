"""Fail-closed Windows process ownership, bound through JOB_LIST at creation.

No PID/name-based termination or breakaway fallback. Windows 10+ only.
Job handles are unnamed and non-inheritable so owner death closes the last
handle and kills descendants, including in-job CreateProcessAsUser respawns.
"""
from __future__ import annotations
import ctypes as C
import subprocess
import sys
import threading
import time

DWORD = C.c_uint32
HANDLE = C.c_void_p
SIZE_T = C.c_size_t
BOOL = C.c_int32
JOB_LIST = 0x0002000D
KILL_ON_JOB_CLOSE = 0x2000
EXTENDED_STARTUPINFO_PRESENT = 0x00080000

class _BasicLimits(C.Structure):
    _fields_ = [('process_time', C.c_int64), ('job_time', C.c_int64),
                ('flags', DWORD), ('min_ws', SIZE_T), ('max_ws', SIZE_T),
                ('active_limit', DWORD), ('affinity', SIZE_T),
                ('priority', DWORD), ('scheduling', DWORD)]

class _Io(C.Structure):
    _fields_ = [(name, C.c_uint64) for name in
                ('read_ops', 'write_ops', 'other_ops', 'read_bytes', 'write_bytes', 'other_bytes')]

class _Limits(C.Structure):
    _fields_ = [('basic', _BasicLimits), ('io', _Io),
                ('process_mem', SIZE_T), ('job_mem', SIZE_T),
                ('peak_process', SIZE_T), ('peak_job', SIZE_T)]

class _Startup(C.Structure):
    _fields_ = [('cb', DWORD), ('reserved', C.c_wchar_p),
                ('desktop', C.c_wchar_p), ('title', C.c_wchar_p),
                *[(n, DWORD) for n in ('x','y','width','height','cols','rows','fill','flags')],
                ('show', C.c_uint16), ('reserved_size', C.c_uint16),
                ('reserved_ptr', C.c_void_p), ('stdin', HANDLE),
                ('stdout', HANDLE), ('stderr', HANDLE)]

class _StartupEx(C.Structure):
    _fields_ = [('startup', _Startup), ('attributes', C.c_void_p)]

class _Process(C.Structure):
    _fields_ = [('process', HANDLE), ('thread', HANDLE), ('pid', DWORD), ('tid', DWORD)]

class NotJobMemberError(OSError):
    """Positive non-membership, unlike a failed membership query."""

class WindowsJobApi:
    def __init__(self):
        if sys.platform != 'win32':
            raise OSError('Owned jobs require Windows 10 or later')
        self.k = C.WinDLL('kernel32', use_last_error=True)
        signatures = {
            'CreateJobObjectW': ([C.c_void_p, C.c_wchar_p], HANDLE),
            'SetInformationJobObject': ([HANDLE, C.c_int, C.c_void_p, DWORD], BOOL),
            'InitializeProcThreadAttributeList': ([C.c_void_p, DWORD, DWORD, C.POINTER(SIZE_T)], BOOL),
            'UpdateProcThreadAttribute': ([C.c_void_p, DWORD, SIZE_T, C.c_void_p, SIZE_T, C.c_void_p, C.c_void_p], BOOL),
            'DeleteProcThreadAttributeList': ([C.c_void_p], None),
            'CreateProcessW': ([C.c_wchar_p, C.c_wchar_p, C.c_void_p, C.c_void_p, BOOL, DWORD, C.c_void_p, C.c_wchar_p, C.POINTER(_StartupEx), C.POINTER(_Process)], BOOL),
            'CloseHandle': ([HANDLE], BOOL),
            'OpenProcess': ([DWORD, BOOL, DWORD], HANDLE),
            'IsProcessInJob': ([HANDLE, HANDLE, C.POINTER(BOOL)], BOOL),
            'GetExitCodeProcess': ([HANDLE, C.POINTER(DWORD)], BOOL),
            'TerminateJobObject': ([HANDLE, DWORD], BOOL),
            'QueryInformationJobObject': ([HANDLE, C.c_int, C.c_void_p, DWORD, C.c_void_p], BOOL),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(self.k, name)
            fn.argtypes, fn.restype = args, result

    def require(self, result, operation):
        if not result:
            raise OSError(C.get_last_error(), operation)
        return result

    def new_job(self):
        job = self.require(self.k.CreateJobObjectW(None, None), 'CreateJobObjectW')
        try:
            limits = _Limits()
            limits.basic.flags = KILL_ON_JOB_CLOSE
            self.require(self.k.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)), 'SetInformationJobObject')
            return job
        except BaseException:
            self.close_handle(job)
            raise

    def create(self, job, argv, cwd, hide_console):
        size = SIZE_T()
        self.k.InitializeProcThreadAttributeList(None, 1, 0, C.byref(size))
        if not size.value:
            raise OSError('Job-list attribute initialization unavailable')
        buffer = C.create_string_buffer(size.value)
        self.require(self.k.InitializeProcThreadAttributeList(buffer, 1, 0, C.byref(size)), 'InitializeProcThreadAttributeList')
        try:
            jobs = (HANDLE * 1)(job)
            self.require(self.k.UpdateProcThreadAttribute(buffer, 0, JOB_LIST, jobs, C.sizeof(jobs), None, None), 'UpdateProcThreadAttribute JOB_LIST')
            startup = _StartupEx()
            startup.startup.cb = C.sizeof(startup)
            startup.attributes = C.cast(buffer, C.c_void_p)
            info = _Process()
            command = C.create_unicode_buffer(subprocess.list2cmdline(argv))
            flags = EXTENDED_STARTUPINFO_PRESENT | (0x08000000 if hide_console else 0x10)
            # No inherited job handle; no CREATE_BREAKAWAY_FROM_JOB; no
            # post-create AssignProcessToJobObject race or downgrade path.
            self.require(self.k.CreateProcessW(argv[0], command, None, None, False,
                         flags, None, cwd, C.byref(startup), C.byref(info)), 'CreateProcessW with JOB_LIST')
            try:
                self.close_handle(info.thread)
            except BaseException:
                self.close_handle(info.process)
                raise
            return int(info.pid), info.process
        finally:
            self.k.DeleteProcThreadAttributeList(buffer)

    def open_member(self, job, pid):
        handle = self.require(self.k.OpenProcess(0x1000 | 0x100000, False, pid), 'OpenProcess query')
        try:
            member = BOOL()
            self.require(self.k.IsProcessInJob(handle, job, C.byref(member)), 'IsProcessInJob')
            if not member.value:
                raise NotJobMemberError('Refusing external process')
            return handle
        except BaseException:
            self.close_handle(handle)
            raise

    def poll(self, handle):
        code = DWORD()
        self.require(self.k.GetExitCodeProcess(handle, C.byref(code)), 'GetExitCodeProcess')
        return None if code.value == 259 else int(code.value)

    def active_count(self, job):
        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION: 4 LARGE_INTEGER + 4 DWORD.
        data = C.create_string_buffer(48)
        self.require(self.k.QueryInformationJobObject(job, 1, data, len(data), None), 'QueryInformationJobObject')
        return DWORD.from_buffer(data, 40).value

    def terminate(self, job):
        self.require(self.k.TerminateJobObject(job, 1), 'TerminateJobObject')

    def close_handle(self, handle):
        if handle:
            self.require(self.k.CloseHandle(handle), 'CloseHandle')

class OwnedJob:
    def __init__(self, api=None):
        self.api = api if api is not None else WindowsJobApi()
        self.job = self.api.new_job()
        self.handles = {}
        self.lock = threading.RLock()

    def spawn(self, argv, cwd, hide_console=True):
        with self.lock:
            if not self.job or self.handles:
                raise OSError('Job is closed or has already launched')
            try:
                pid, handle = self.api.create(self.job, list(argv), cwd, hide_console)
                self.handles[pid] = handle
                return pid
            except BaseException:
                self.close()
                raise

    def adopt(self, pid):
        with self.lock:
            if not self.job:
                raise OSError('Job closed')
            if pid not in self.handles:
                self.handles[pid] = self.api.open_member(self.job, pid)

    def contains(self, pid):
        try:
            self.adopt(pid)
            return True
        except NotJobMemberError:
            return False

    def poll(self, pid):
        with self.lock:
            self.adopt(pid)
            return self.api.poll(self.handles[pid])

    def active_count(self):
        with self.lock:
            return self.api.active_count(self.job) if self.job else 0

    def terminate(self, timeout=2.0):
        with self.lock:
            if not self.job:
                return
            self.api.terminate(self.job)
            deadline = time.monotonic() + timeout
            while self.api.active_count(self.job):
                if time.monotonic() >= deadline:
                    raise OSError('Owned job termination not confirmed')
                time.sleep(.02)

    def close(self):
        with self.lock:
            # Close job first: even if a process-handle close fails, owner
            # death/normal cleanup must not accidentally disarm kill-on-close.
            if self.job:
                self.api.close_handle(self.job)
                self.job = None
            for pid, handle in list(self.handles.items()):
                self.api.close_handle(handle)
                del self.handles[pid]
