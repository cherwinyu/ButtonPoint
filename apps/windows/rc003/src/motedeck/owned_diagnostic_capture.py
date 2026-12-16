"""Bounded byte capture for read-only diagnostics in an atomic owned Job.

Never returns truncated output as a valid result. No reader thread, temporary
output file, inherited Job handle, or unowned Popen fallback is used.
"""
from __future__ import annotations
import ctypes as C
import subprocess
import time
import uuid
from . import owned_diagnostic_process as managed
from . import owned_job_windows as jobs


class OutputLimitExceeded(ValueError):
    pass


class _Overlapped(C.Structure):
    _fields_ = [('internal', jobs.SIZE_T), ('internal_high', jobs.SIZE_T),
                ('offset', jobs.DWORD), ('offset_high', jobs.DWORD), ('event', jobs.HANDLE)]


class CaptureJobApi(managed.DevnullJobApi):
    def __init__(self):
        super().__init__()
        self.read_handle = None
        self.read_event = None
        self.pending_read = None
        for name, (args, result) in {
            'CreateNamedPipeW': ([C.c_wchar_p, jobs.DWORD, jobs.DWORD, jobs.DWORD, jobs.DWORD, jobs.DWORD, jobs.DWORD, C.c_void_p], jobs.HANDLE),
            'ConnectNamedPipe': ([jobs.HANDLE, C.POINTER(_Overlapped)], jobs.BOOL),
            'CreateEventW': ([C.c_void_p, jobs.BOOL, jobs.BOOL, C.c_wchar_p], jobs.HANDLE),
            'ResetEvent': ([jobs.HANDLE], jobs.BOOL),
            'ReadFile': ([jobs.HANDLE, C.c_void_p, jobs.DWORD, C.POINTER(jobs.DWORD), C.POINTER(_Overlapped)], jobs.BOOL),
            'GetOverlappedResult': ([jobs.HANDLE, C.POINTER(_Overlapped), C.POINTER(jobs.DWORD), jobs.BOOL], jobs.BOOL),
            'CancelIoEx': ([jobs.HANDLE, C.POINTER(_Overlapped)], jobs.BOOL),
            'WaitForSingleObject': ([jobs.HANDLE, jobs.DWORD], jobs.DWORD),
        }.items():
            fn = getattr(self.k, name)
            fn.argtypes, fn.restype = args, result

    def _open_standard_handles(self):
        handles = super()._open_standard_handles()
        read = write = event = None
        try:
            # Named pipe is private to this launch; only its write handle is
            # inherited. The parent read end is explicitly overlapped, never
            # synchronous PeekNamedPipe on a multi-threaded process.
            name = r"\\.\pipe\ButtonPoint.Diagnostic." + uuid.uuid4().hex
            read = self.k.CreateNamedPipeW(name, 0x40000000 | 0x00080000 | 1,
                                          8, 1, 4096, 4096, 0, None)
            if read in (None, C.c_void_p(-1).value):
                raise OSError(C.get_last_error(), 'CreateNamedPipeW')
            self.read_handle = read
            event = self.require(self.k.CreateEventW(None, True, False, None), 'CreateEventW')
            self.read_event = event
            security = managed._Security(C.sizeof(managed._Security), None, True)
            write = self.k.CreateFileW(name, 0x40000000, 0, C.byref(security), 3, 0, None)
            if write in (None, C.c_void_p(-1).value):
                raise OSError(C.get_last_error(), 'CreateFileW capture writer')
            connected = _Overlapped(); connected.event = event
            if not self.k.ConnectNamedPipe(read, C.byref(connected)):
                # The same-process writer connected before this call.
                error = C.get_last_error()
                if error == 997:
                    self.pending_read = (connected, C.create_string_buffer(0))
                if error != 535:  # ERROR_PIPE_CONNECTED
                    raise OSError(error, 'ConnectNamedPipe')
            self.close_handle(handles[1])
            handles[1] = write
            return handles
        except BaseException:
            for handle in set(handles + [write]):
                if handle not in (None, C.c_void_p(-1).value):
                    try:
                        self.close_handle(handle)
                    except OSError:
                        pass
            # Keep OVERLAPPED storage alive until cancellation is confirmed.
            # A failed close retains API fields and registry ownership for retry.
            self.close_read()
            raise

    def read_available(self, limit: int):
        """Poll an overlapped read without blocking; retain buffers until done."""
        if self.pending_read is None:
            self.require(self.k.ResetEvent(self.read_event), 'ResetEvent')
            buffer = C.create_string_buffer(min(4096, max(1, limit)))
            operation = _Overlapped(); operation.event = self.read_event
            read = jobs.DWORD()
            if self.k.ReadFile(self.read_handle, buffer, len(buffer), C.byref(read), C.byref(operation)):
                return buffer.raw[:read.value], False
            error = C.get_last_error()
            if error == 109:
                return b'', True
            if error != 997:  # ERROR_IO_PENDING
                raise OSError(error, 'ReadFile overlapped')
            self.pending_read = (operation, buffer)
            return b'', False
        operation, buffer = self.pending_read
        read = jobs.DWORD()
        if not self.k.GetOverlappedResult(self.read_handle, C.byref(operation), C.byref(read), False):
            error = C.get_last_error()
            if error == 996:  # ERROR_IO_INCOMPLETE
                return b'', False
            self.pending_read = None
            if error == 109:
                return b'', True
            raise OSError(error, 'GetOverlappedResult')
        self.pending_read = None
        return buffer.raw[:read.value], False

    def retry_handle_closes(self):
        failed = getattr(self, '_failed_closes', ())
        if self.read_handle in failed or self.read_event in failed:
            self.close_read()
        super().retry_handle_closes()

    def close_read(self):
        if self.pending_read is not None:
            operation, buffer = self.pending_read
            cancelled = self.k.CancelIoEx(self.read_handle, C.byref(operation))
            if not cancelled and C.get_last_error() != 1168:  # ERROR_NOT_FOUND: raced completion
                raise OSError(C.get_last_error(), 'CancelIoEx')
            if self.k.WaitForSingleObject(self.read_event, 500) != 0:
                raise OSError('Diagnostic overlapped read cancellation unconfirmed')
            transferred = jobs.DWORD()
            if not self.k.GetOverlappedResult(self.read_handle, C.byref(operation), C.byref(transferred), False):
                error = C.get_last_error()
                if error not in (995, 109):  # aborted/broken, both completed IO
                    raise OSError(error, 'Diagnostic read cancellation completion')
            self.pending_read = None
        if self.read_handle is not None:
            self.close_handle(self.read_handle)
            self.read_handle = None
        if self.read_event is not None:
            self.close_handle(self.read_event)
            self.read_event = None


class OwnedCapturedDiagnosticProcess(managed.OwnedDiagnosticProcess):
    def __init__(self, args, *, owner='captured-diagnostic', max_output=65536, _api=None, _job_factory=None):
        self._capture_api = _api if _api is not None else CaptureJobApi()
        self.max_output = max_output
        self._output = bytearray()
        factory = _job_factory or (lambda: jobs.OwnedJob(api=self._capture_api))
        super().__init__(args, owner=owner, _job_factory=factory)

    def communicate(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                chunk, eof = self._capture_api.read_available(self.max_output + 1 - len(self._output))
                self._output.extend(chunk)
                if len(self._output) > self.max_output:
                    raise OutputLimitExceeded('Diagnostic output exceeds size limit')
                returncode = self.poll()
            if eof and returncode is not None:
                return bytes(self._output), None
            # A root that has exited cannot leave writers running forever.
            if returncode is not None and self._job.active_count():
                self._job.terminate(timeout=min(0.5, max(0, deadline-time.monotonic())))
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(self.args, timeout, output=bytes(self._output))
            if not chunk:
                time.sleep(.01)

    def close(self):
        with self._lock:
            try:
                super().close()
                self._capture_api.close_read()
            except OSError:
                self.cleanup_pending = True
                with managed._registry_lock:
                    managed._pending.add(self)
                raise
