"""One on-demand helper for capture attribution and a guarded Windows IME cycle."""
from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
import hashlib
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Sequence

READY_CYCLE_RESULTS = frozenset({"ready", "ready_conversion_changed", "ready_english_reopened"})
PROBE_EXECUTABLE = Path(__file__).with_name("WeTypeMicProbe.exe")
_DEFAULT_PROBE_EXECUTABLE = PROBE_EXECUTABLE
_PROBE_SOURCE_NAMES = ("AudioProbe.cs", "Profiles.cs", "MicBridge.cs")
_PROBE_COMPILER_FLAGS = ("/nologo", "/target:exe", "/platform:x64", "/optimize+")
_PROBE_STAMP_NAME = "WeTypeMicProbe.source.sha256"
_GUI_CARETBLINKING = 0x01
_log = logging.getLogger(__name__)
_lock = threading.RLock()
_build_lock = threading.Lock()
_process = None
_lines = None
_quarantined = False


def _rc003_root() -> Path:
    return Path(__file__).resolve().parents[3]


def probe_source_files(rc003_root: Path | None = None) -> tuple[Path, ...]:
    base = (rc003_root or _rc003_root()) / "build" / "wetype_probe"
    return tuple(base / name for name in _PROBE_SOURCE_NAMES)


def source_probe_executable(rc003_root: Path | None = None) -> Path:
    return (rc003_root or _rc003_root()) / ".build" / "wetype_probe" / "WeTypeMicProbe.exe"


def probe_sources_digest(sources: Sequence[Path]) -> str:
    hasher = hashlib.sha256()
    for flag in _PROBE_COMPILER_FLAGS:
        hasher.update(flag.encode("utf-8"))
        hasher.update(b"\0")
    for source in sources:
        hasher.update(source.name.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(source.read_bytes())
        hasher.update(b"\0")
    return hasher.hexdigest()


def _csharp_compiler() -> Path:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    return windir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"


def _compile_probe(sources: Sequence[Path], target: Path, digest: str) -> Path:
    compiler = _csharp_compiler()
    if not compiler.is_file():
        raise FileNotFoundError(str(compiler))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_exe = target.with_name(f".{target.stem}.{os.getpid()}.{uuid.uuid4().hex}.tmp.exe")
    cmd = [
        str(compiler),
        *_PROBE_COMPILER_FLAGS,
        f"/out:{tmp_exe}",
        *(str(source) for source in sources),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        if result.returncode != 0 or not tmp_exe.is_file():
            detail = (result.stderr or result.stdout or "").strip()
            raise OSError(f"WeTypeMicProbe compile failed ({result.returncode}): {detail[:240]}")
        try:
            os.replace(tmp_exe, target)
        except PermissionError:
            # Close our own idle probe if it is holding the binary open, then retry once.
            close_probe()
            try:
                os.replace(tmp_exe, target)
            except PermissionError:
                if target.is_file():
                    _log.warning("wetype_probe rebuild deferred: executable is in use path=%s", target)
                    return target
                raise
        stamp = target.with_name(_PROBE_STAMP_NAME)
        tmp_stamp = stamp.with_name(f".{stamp.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        try:
            tmp_stamp.write_text(digest + "\n", encoding="ascii")
            os.replace(tmp_stamp, stamp)
        finally:
            tmp_stamp.unlink(missing_ok=True)
        _log.info("wetype_probe compiled path=%s sha256=%s", target, digest[:12])
        return target
    finally:
        tmp_exe.unlink(missing_ok=True)


def ensure_probe_executable(*, force_rebuild: bool = False, rc003_root: Path | None = None) -> Path:
    """Return a ready ``WeTypeMicProbe.exe``, auto-building in source checkouts.

    Frozen builds always use the bundled executable beside this module and never
    invoke a compiler. Source checkouts on Windows compile and refresh the probe
    under ``apps/windows/rc003/.build/wetype_probe/`` whenever missing or when
    any C# source file changes (for example after ``git pull``), keeping the
    checked-in ``src/`` tree free of generated ``.exe`` files.
    """

    if rc003_root is None and PROBE_EXECUTABLE != _DEFAULT_PROBE_EXECUTABLE:
        if PROBE_EXECUTABLE.is_file():
            return PROBE_EXECUTABLE
        raise FileNotFoundError(PROBE_EXECUTABLE.name)

    if getattr(sys, "frozen", False):
        if PROBE_EXECUTABLE.is_file():
            return PROBE_EXECUTABLE
        raise FileNotFoundError(PROBE_EXECUTABLE.name)

    if os.name != "nt":
        if PROBE_EXECUTABLE.is_file():
            return PROBE_EXECUTABLE
        raise FileNotFoundError(PROBE_EXECUTABLE.name)

    sources = probe_source_files(rc003_root)
    if not all(source.is_file() for source in sources):
        if PROBE_EXECUTABLE.is_file():
            return PROBE_EXECUTABLE
        raise FileNotFoundError(PROBE_EXECUTABLE.name)

    target = source_probe_executable(rc003_root)
    stamp = target.with_name(_PROBE_STAMP_NAME)
    digest = probe_sources_digest(sources)
    with _build_lock:
        if not force_rebuild and target.is_file() and stamp.is_file():
            try:
                if stamp.read_text(encoding="ascii").strip() == digest:
                    _cleanup_legacy_source_probe(target, rc003_root)
                    return target
            except OSError:
                pass
        try:
            built = _compile_probe(sources, target, digest)
            _cleanup_legacy_source_probe(built, rc003_root)
            return built
        except OSError as exc:
            if PROBE_EXECUTABLE.is_file():
                _log.warning("wetype_probe auto-build failed (%s); falling back to %s", exc, PROBE_EXECUTABLE)
                return PROBE_EXECUTABLE
            raise


def _cleanup_legacy_source_probe(active_target: Path, rc003_root: Path | None) -> None:
    """Remove any stale legacy probe left inside ``src/`` by older builds."""
    if rc003_root is not None:
        return
    if active_target.resolve() == _DEFAULT_PROBE_EXECUTABLE.resolve():
        return
    try:
        _DEFAULT_PROBE_EXECUTABLE.unlink(missing_ok=True)
    except OSError:
        pass


def _responses(stream, result):
    try:
        with stream:
            for line in stream:
                result.put(line.strip())
    finally:
        result.put("eof")


def _release():
    global _process, _lines, _quarantined
    if _process is not None:
        try:
            _process.stdin.close()
        except OSError:
            pass
        if _process.poll() is None:
            # A timed-out cycle may still be restoring the profile. Keep
            # ownership until Windows confirms that this child has exited.
            _quarantined = True
            return
    _process = _lines = None
    _quarantined = False


def _request(command: str, *, timings: dict[str, float] | None = None) -> str:
    global _process, _lines, _quarantined
    if os.name != "nt":
        return "unknown"
    started = time.monotonic()
    with _lock:
        acquired = time.monotonic()
        if timings is not None:
            timings["probe_lock_ms"] = (acquired - started) * 1000
        try:
            if _process is None or _process.poll() is not None:
                _release()
                executable = ensure_probe_executable()
                _process = subprocess.Popen([str(executable), "--keep-idle"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                            creationflags=subprocess.CREATE_NO_WINDOW)
                _lines = queue.Queue()
                threading.Thread(target=_responses, args=(_process.stdout, _lines),
                                 name="WeType probe replies", daemon=True).start()
            if _quarantined:
                return "unknown"
            _process.stdin.write(command + "\n")
            _process.stdin.flush()
            sent = time.monotonic()
            if timings is not None:
                timings["probe_setup_ms"] = (sent - acquired) * 1000
            try:
                return _lines.get(timeout=3.0)
            finally:
                if timings is not None:
                    timings["probe_reply_ms"] = (time.monotonic() - sent) * 1000
        except (OSError, ValueError, queue.Empty):
            # Closing the private pipe lets an in-flight cycle finish restoring
            # the selected profile. Never recycle a possibly stale response.
            _quarantined = True
            if _process is not None:
                try:
                    _process.stdin.close()
                except OSError:
                    pass
            return "unknown"


def close_probe() -> None:
    with _lock:
        try:
            _release()
        except OSError:
            pass


atexit.register(close_probe)


def read_mic(*, timings: dict[str, float] | None = None) -> str:
    state = _request("mic") if timings is None else _request("mic", timings=timings)
    return state if state in ("idle", "other", "cable") else "unknown"


def probe_responds() -> bool:
    return _request("ping") == "pong"


def warm_probe() -> None:
    # Process startup and the first image signature checks can outlast the
    # cache notice window. Discard this reading. Each hold requests fresh state.
    threading.Thread(target=read_mic, name="WeType probe warmup", daemon=True).start()


class _Gui(ctypes.Structure):
    _fields_ = [("size",wintypes.DWORD), ("flags",wintypes.DWORD)] + [
        (key, wintypes.HWND) for key in ("active","focus","capture","menu","move","caret")
    ] + [("bounds",wintypes.RECT)]


def _target():
    if os.name != "nt":
        return None
    user = ctypes.WinDLL("user32")
    user.GetForegroundWindow.restype = wintypes.HWND
    hwnd = user.GetForegroundWindow()
    if not hwnd:
        return None
    tid = user.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
    gui = _Gui()
    gui.size = ctypes.sizeof(gui)
    if not tid or not user.GetGUIThreadInfo(tid, ctypes.byref(gui)):
        return None
    # The caret changes visibility while the same editor keeps keyboard focus.
    if not gui.focus or gui.flags & ~_GUI_CARETBLINKING:
        return None
    return hwnd, gui.focus


def cycle_status_if_safe(authorized: Callable[[], bool]) -> str:
    target = _target()
    if target is None or not authorized() or target != _target():
        return "target_or_permission_changed"
    state, _, modes = _request("cycle %d %d" % target).partition(" ")
    if modes:
        _log.info("wetype_ime_cycle result=%s %s", state, modes)
    if state in ("restore_unconfirmed", "unknown", "eof"):
        _log.warning("WeType IME return unconfirmed (%s)", state)
    elif state == "ready_conversion_changed":
        _log.info("WeType retained the input language with different conversion flags")
    elif state not in READY_CYCLE_RESULTS:
        _log.info("WeType short switch skipped (%s)", state)
    if state in READY_CYCLE_RESULTS and (target != _target() or not authorized()):
        return "target_or_permission_changed_after_restore"
    return state


def cycle_if_safe(authorized: Callable[[], bool]) -> bool:
    return cycle_status_if_safe(authorized) in READY_CYCLE_RESULTS
