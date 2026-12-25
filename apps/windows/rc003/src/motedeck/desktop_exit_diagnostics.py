"""Persist Windows desktop exit evidence through the existing app logger."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import uuid

from . import __version__, atomic_files, config, logging_setup, private_profile, single_instance


_active = None
_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,96}")


def _utc(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _exception_fields(error_type, tb) -> tuple[str, str]:
    name = error_type.__name__
    frames = []
    while tb is not None:
        frame = tb.tb_frame
        module = frame.f_globals.get("__name__", "")
        function = frame.f_code.co_name
        if (
            isinstance(module, str) and module.startswith("motedeck.") and _TOKEN.fullmatch(module)
            and _TOKEN.fullmatch(function)
        ):
            frames.append(f"{module}.{function}:{tb.tb_lineno}")
        tb = tb.tb_next
    return (name if _TOKEN.fullmatch(name) else "unknown", ",".join(frames[-6:]) or "none")


class _DesktopRun:
    def __init__(self, root: Path, session: int, *, start_hidden: bool):
        self.directory = logging_setup.log_dir(root)
        self.marker = self.directory / f"desktop-run-s{session}.json"
        self.logger = logging_setup.get_logger(root)
        self._write_failed = False
        try:
            parent_pid = os.getppid()
        except OSError:
            parent_pid = None
        self.state = {
            "pid": os.getpid(),
            "parent_pid": parent_pid,
            "run_id": uuid.uuid4().hex[:12],
            "version": __version__,
            "build": "frozen" if getattr(sys, "frozen", False) else "source",
            "mode": "background" if start_hidden else "settings",
            "started_at": int(time.time()),
            "last_seen": None,
            "last_event": "starting",
            "exit_source": "unknown",
            "visibility": "unknown",
            "exit_code": None,
            "outcome": "running",
            "exception_type": None,
        }

    def _log(self, event, *, level="info", **fields) -> bool:
        try:
            details = " ".join(f"{key}={value}" for key, value in fields.items())
            getattr(self.logger, level)(
                "desktop_lifecycle %s run_id=%s pid=%s %s",
                event, self.state["run_id"], self.state["pid"], details,
            )
        except Exception:
            return False  # Diagnostics must never affect desktop behavior.
        return True

    def _flush(self) -> bool:
        try:
            return logging_setup.flush_application_logs(self.directory)
        except Exception:
            return False

    def recover(self) -> None:
        try:
            with self.marker.open("rb") as stream:
                previous = json.loads(stream.read(4096))
            tokens = ("run_id", "version", "mode", "last_event", "exit_source", "visibility", "outcome")
            if not all(isinstance(previous[key], str) and _TOKEN.fullmatch(previous[key]) for key in tokens):
                raise ValueError("invalid lifecycle marker")
            pid, started, last_seen, code = (
                previous[key] for key in ("pid", "started_at", "last_seen", "exit_code")
            )
            if not all(type(value) is int for value in (pid, started, last_seen)):
                raise ValueError("invalid lifecycle marker")
            if not 0 < pid < 2**32:
                raise ValueError("invalid process id")
            if code is not None and (type(code) is not int or not -(2**31) <= code < 2**32):
                raise ValueError("invalid exit code")
            parent_pid = previous.get("parent_pid")
            if type(parent_pid) is not int or not 0 < parent_pid < 2**32:
                parent_pid = None
            build = previous.get("build")
            if build not in ("source", "frozen"):
                build = "unknown"
            exception_type = previous.get("exception_type")
            if not isinstance(exception_type, str) or not _TOKEN.fullmatch(exception_type):
                exception_type = None
            missing_terminal = previous["outcome"] == "running"
            logged = self._log(
                "previous_run", level="warning" if missing_terminal else "info",
                previous_run_id=previous["run_id"], previous_pid=pid,
                previous_version=previous["version"], previous_mode=previous["mode"],
                previous_started_utc=_utc(started), previous_last_seen_utc=_utc(last_seen),
                previous_last_event=previous["last_event"],
                previous_exit_source=previous["exit_source"], previous_visibility=previous["visibility"],
                previous_exit_code=code,
                previous_outcome="missing_exit_record" if missing_terminal else previous["outcome"],
                previous_parent_pid=parent_pid, previous_build=build,
                previous_exception_type=exception_type,
            )
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            logged = self._log("previous_marker_unreadable", level="warning")
        if not logged or not self._flush():
            # Keep the previous evidence if app.log cannot accept its recovery.
            self.marker = None

    def _last_marker_write(self) -> str | None:
        timestamp = self.state["last_seen"]
        return _utc(timestamp) if timestamp is not None else None

    def _checkpoint(self, checkpoint="heartbeat") -> str:
        if self.marker is None:
            return "preserved_previous"
        timestamp = int(time.time())
        try:
            atomic_files.write_text_atomic(self.marker, json.dumps({**self.state, "last_seen": timestamp}))
        except OSError as error:
            if not self._write_failed:
                self._log(
                    "marker_write_failed", level="warning", checkpoint=checkpoint,
                    error_type=type(error).__name__, errno=error.errno,
                    winerror=getattr(error, "winerror", None), last_marker_write_utc=self._last_marker_write(),
                )
            self._write_failed = True
            return "write_failed"

        self.state["last_seen"] = timestamp
        if self._write_failed:
            self._write_failed = False
            self._log("marker_write_recovered", checkpoint=checkpoint, last_marker_write_utc=self._last_marker_write())
        return "written"

    def record(self, event, *, exit_source=None, exit_code=None, visibility=None):
        if exit_source is not None:
            self.state["exit_source"] = exit_source
        if exit_code is not None:
            self.state["exit_code"] = exit_code
        if visibility is not None:
            self.state["visibility"] = visibility
        else:
            self.state["last_event"] = event
        self._checkpoint(event)
        self._log(
            event, exit_source=self.state["exit_source"],
            exit_code=self.state["exit_code"], visibility=self.state["visibility"],
        )

    def report_exception(self, origin, error_type, tb):
        try:
            name, frames = _exception_fields(error_type, tb)
        except Exception:
            name, frames = "unknown", "none"
        if origin == "desktop":
            self.state["exception_type"] = name
        self._log("python_exception", level="error", origin=origin, error_type=name, frames=frames)
        self._flush()

    def finish(self, outcome: str) -> None:
        self.state["outcome"] = outcome
        marker_status = self._checkpoint("finish")
        logged = self._log(
            "exit", outcome=outcome, exit_source=self.state["exit_source"],
            last_event=self.state["last_event"], exit_code=self.state["exit_code"],
            marker_status=marker_status, last_marker_write_utc=self._last_marker_write(),
        )
        flushed = self._flush()
        # Keep a successfully written terminal marker until the next run. The
        # asynchronous logger can drop individual lines when its queue is full.
        # When only the log accepted the terminal record, clear the stale running
        # marker so recovery does not mistake it for an interruption.
        if marker_status == "write_failed" and logged and flushed:
            try:
                self.marker.unlink(missing_ok=True)
            except OSError:
                self._log("marker_cleanup_failed", level="warning")


def record(event, **fields):
    if _active is not None:
        _active.record(event, **fields)


def heartbeat_callback():
    return _active._checkpoint if _active is not None else None


@contextmanager
def track_desktop_run(*, start_hidden: bool):
    """Called only after the desktop owns the application mutex."""
    global _active
    if sys.platform != "win32" or not private_profile.is_active():
        yield
        return
    try:
        run = _DesktopRun(config.config_root(), single_instance.current_process_session_id(),
                          start_hidden=start_hidden)
        run.recover()
        marker_status = run._checkpoint("start")
        run._log("start", version=__version__, mode=run.state["mode"], build=run.state["build"],
                 parent_pid=run.state["parent_pid"], marker_status=marker_status)
    except Exception:
        yield
        return

    previous_sys_hook, previous_thread_hook = sys.excepthook, threading.excepthook

    def sys_hook(error_type, error, tb):
        run.report_exception("python_callback", error_type, tb)
        previous_sys_hook(error_type, error, tb)

    def thread_hook(args):
        if not issubclass(args.exc_type, SystemExit):
            run.report_exception("worker_thread", args.exc_type, args.exc_traceback)
        previous_thread_hook(args)

    _active = run
    sys.excepthook, threading.excepthook = sys_hook, thread_hook
    outcome = "returned"
    try:
        yield
    except BaseException as error:
        outcome = "exception"
        run.report_exception("desktop", type(error), error.__traceback__)
        raise
    finally:
        _active = None
        if sys.excepthook is sys_hook:
            sys.excepthook = previous_sys_hook
        if threading.excepthook is thread_hook:
            threading.excepthook = previous_thread_hook
        run.finish(outcome)
