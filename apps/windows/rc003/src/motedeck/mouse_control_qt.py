# Copyright (C) 2026 MoteDeck contributors
# Copyright (C) 2026 the private mouse-control customization
# SPDX-License-Identifier: GPL-3.0-only
"""Qt surface for the mouse-control page. Process waits stay off the UI thread."""

from __future__ import annotations

import logging
import math
import sys
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot

from . import mouse_control
from .mouse_control import ConfigValidationError, MouseSettings


def _local_file(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith("file:"):
        return QUrl(text).toLocalFile()
    return text


class MouseControlController(QObject):
    changed = Signal()
    cleanupFailed = Signal(str)

    def __init__(
        self, parent=None, *, root: Path | None = None, follow_bridge: bool = False
    ) -> None:
        super().__init__(parent)
        directory = Path(root) if root is not None else mouse_control.mouse_control_dir()
        if sys.platform == "win32":
            from .mouse_control_windows import WindowsProcessPort

            port = WindowsProcessPort()
            pause = lambda: time.sleep(0.05)
        else:
            port = _UnsupportedPort()
            pause = None
        self._follow_bridge = follow_bridge and (sys.platform == "win32" or sys.platform.startswith("linux"))
        self._manually_stopped = False
        self._supervisor = mouse_control.Supervisor(
            directory, port, pause=pause, discover_on_start=self._follow_bridge
        )
        if sys.platform.startswith("linux"):
            from .linux_mouse_control import LinuxMouseSupervisor
            self._supervisor = LinuxMouseSupervisor(directory)
        self._service = mouse_control.MouseControlService(self._supervisor)
        self._view = self._supervisor.snapshot()
        self._routing_active = mouse_control.is_engine_active()
        self._retry_seconds: int | None = None
        self._cleanup_pending = False
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self._follow_remote_bridge()

    def _follow_remote_bridge(self) -> None:
        if (
            self._follow_bridge
            and not self._manually_stopped
            and self._view.state != "invalid_config"
        ):
            self._service.request_start(automatic=True, wait_for_owner=True)

    def begin_close(self) -> None:
        self._service.begin_close()

    def shutdown(self, timeout: float = 0.2) -> bool:
        try:
            complete = self._service.shutdown(timeout=timeout)
        except Exception:
            logging.getLogger(__name__).exception("Mousemaster shutdown failed")
            complete = False
        self._cleanup_pending = not complete
        if complete:
            self._timer.stop()
            self.refresh()
        else:
            message = "鼠标组件清理尚未确认，仍保留所有权；不能报告退出成功。"
            # Do not acquire Supervisor's lock here: a stuck worker may hold it.
            self._view = replace(self._view, state="cleanup_pending", message=message)
            self.changed.emit()
            self.cleanupFailed.emit(message)
            logging.getLogger(__name__).warning(message)
        return complete

    @Slot()
    def refresh(self) -> None:
        if self._cleanup_pending:
            return
        view = self._supervisor.snapshot()
        routing_active = mouse_control.is_engine_active()
        retry_seconds = None
        if view.retry_at is not None:
            retry_seconds = max(1, math.ceil(view.retry_at - time.monotonic()))
        if (view, routing_active, retry_seconds) != (self._view, self._routing_active, self._retry_seconds):
            self._view = view
            self._routing_active = routing_active
            self._retry_seconds = retry_seconds
            self.changed.emit()

    @Slot()
    def start(self) -> None:
        self._manually_stopped = False
        self._service.request_start()

    @Slot()
    def stop(self) -> None:
        self._manually_stopped = True
        self._service.request_stop()

    @Slot()
    def panic(self) -> None:
        self._manually_stopped = True
        self._service.request_panic()

    @Slot(str)
    def setExecutablePath(self, value: str) -> None:
        path = _local_file(value)
        view = self._supervisor.snapshot()
        saved = self._apply(
            MouseSettings(
                executable_path=path,
                auto_start_with_app=view.auto_start_with_app,
                hide_console=view.hide_console,
                initial_velocity=view.initial_velocity,
                max_velocity=view.max_velocity,
                acceleration=view.acceleration,
            )
        )
        if saved and not self._routing_active:
            self._follow_remote_bridge()

    @Slot(bool)
    def setAutoStart(self, enabled: bool) -> None:
        if not enabled:
            self._service.cancel_automatic_start()
        view = self._supervisor.snapshot()
        self._apply(
            MouseSettings(
                executable_path=view.executable_path,
                auto_start_with_app=bool(enabled),
                hide_console=view.hide_console,
                initial_velocity=view.initial_velocity,
                max_velocity=view.max_velocity,
                acceleration=view.acceleration,
            )
        )
        # This is a start-with-ButtonPoint option only. It never registers a
        # Windows boot entry. Turning it on also starts the engine now so the
        # user does not have to relaunch the app just to test.
        if enabled:
            self._service.request_start(automatic=True)

    @Slot(bool)
    def setHideConsole(self, enabled: bool) -> None:
        view = self._supervisor.snapshot()
        self._apply(
            MouseSettings(
                executable_path=view.executable_path,
                auto_start_with_app=view.auto_start_with_app,
                hide_console=bool(enabled),
                initial_velocity=view.initial_velocity,
                max_velocity=view.max_velocity,
                acceleration=view.acceleration,
            )
        )

    @Slot(str, str, str)
    def applySpeeds(self, initial: str, maximum: str, acceleration: str) -> None:
        view = self._supervisor.snapshot()
        try:
            settings = MouseSettings(
                executable_path=view.executable_path,
                auto_start_with_app=view.auto_start_with_app,
                hide_console=view.hide_console,
                initial_velocity=initial,
                max_velocity=maximum,
                acceleration=acceleration,
            ).validated()
        except ConfigValidationError as exc:
            self._supervisor.report(str(exc), state="invalid_config")
            self.refresh()
            return
        self._apply(settings)

    @Slot()
    def restoreSpeedDefaults(self) -> None:
        try:
            self._supervisor.restore_speed_defaults()
        except ConfigValidationError as exc:
            self._supervisor.report(str(exc), state="invalid_config")
        self.refresh()

    @Slot()
    def restoreBackup(self) -> None:
        try:
            self._supervisor.restore_last_backup()
        except ConfigValidationError as exc:
            self._supervisor.report(str(exc), state="invalid_config")
        self.refresh()

    @Slot(str)
    def importProperties(self, value: str) -> None:
        path = _local_file(value)
        try:
            self._supervisor.import_properties(Path(path))
            self._supervisor.report("已导入配置到私有目录，原文件没有改动。")
        except (ConfigValidationError, OSError) as exc:
            message = str(exc) if isinstance(exc, ConfigValidationError) else "导入失败，原文件未修改。"
            self._supervisor.report(message, state="invalid_config")
        self.refresh()

    @Slot()
    def discoverExecutable(self) -> None:
        found = mouse_control.discover_executables()
        if len(found) == 1:
            self.setExecutablePath(found[0])
            return
        if not found:
            message = "没有在常见位置发现 mousemaster.exe，请手动选择。"
        else:
            message = "发现多个 mousemaster.exe，请手动选择其中一个。"
        self._supervisor.report(message)
        self.refresh()

    def note_session(self, event: str) -> None:
        self._service.request_session(event)

    def _apply(self, settings: MouseSettings) -> bool:
        try:
            self._supervisor.save_settings(settings)
        except ConfigValidationError as exc:
            self._supervisor.report(str(exc), state="invalid_config")
            self.refresh()
            return False
        self.refresh()
        return True

    def _status_text(self) -> str:
        if self._retry_seconds is not None and not self._cleanup_pending:
            return f"鼠标引擎已退出，{self._retry_seconds} 秒后自动重试。"
        return self._view.message

    statusText = Property(str, _status_text, notify=changed)
    state = Property(str, lambda self: self._view.state, notify=changed)
    retryPending = Property(
        bool, lambda self: self._view.retry_at is not None or self._view.state == "desktop_wait",
        notify=changed,
    )
    statusOk = Property(bool, lambda self: self._view.state == "running", notify=changed)
    routingActive = Property(bool, lambda self: self._routing_active, notify=changed)
    executablePath = Property(str, lambda self: self._view.executable_path, notify=changed)
    initialVelocity = Property(str, lambda self: str(self._view.initial_velocity), notify=changed)
    maxVelocity = Property(str, lambda self: str(self._view.max_velocity), notify=changed)
    acceleration = Property(str, lambda self: str(self._view.acceleration), notify=changed)
    autoStartWithApp = Property(bool, lambda self: self._view.auto_start_with_app, notify=changed)
    hideConsole = Property(bool, lambda self: self._view.hide_console, notify=changed)
    directionSummary = Property(
        str,
        lambda self: "上 ↑ · 下 ↓ · 左 ← · 右 →",
        constant=True,
    )
    exitSummary = Property(
        str,
        lambda self: "Ctrl + Alt + Shift + F12",
        constant=True,
    )


class _UnsupportedPort:
    """Desktop development off Windows can edit config but cannot own the engine."""

    def snapshot(self):
        return []

    def spawn(self, argv, cwd, hide_console=True):
        raise OSError("Mousemaster 只能在 Windows 上启动。")

    def poll(self, pid):
        return 1

    def terminate(self, pid):
        raise OSError("当前系统不能结束 Mousemaster。")

    def mutex_exists(self, name):
        return False

    def send_exit_combo(self):
        raise OSError("当前系统不能发送退出组合键。")
