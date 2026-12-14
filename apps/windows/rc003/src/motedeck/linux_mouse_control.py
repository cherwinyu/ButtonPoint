"""In-process pointer service using the existing remote_pointer engine.

Mousemaster is a Windows executable. Linux does not spawn a pretend process;
its status receipt refers to the actual input-owner ticket instead.
"""

from . import mouse_control


class _Port:
    requires_input_owner = True


class LinuxMouseSupervisor(mouse_control.Supervisor):
    def __init__(self, root, **_kwargs):
        super().__init__(root, _Port())

    def start(self, *, automatic=False):
        from . import linux_input
        from .mouse_input_owner import registry

        with self._lock:
            if self._runtime.state == "invalid_config":
                return "invalid_config"
            ticket = getattr(self, "_input_ticket", None)
            if ticket is not None and not registry.ticket_is_current(ticket):
                if self.stop() != "stopped":
                    return self.snapshot().state
            try:
                linux_input._get_device()
                self._settings.validated()
            except (OSError, ValueError) as exc:
                return self._fail_locked(
                    "permission_denied",
                    "Linux uinput 不可用；未申请提权：" + type(exc).__name__,
                )
        if not self._activate_owned_input():
            return self._input_owner_failure()
        try:
            self._enable_mouse_directions()
        except mouse_control.ConfigValidationError as exc:
            complete = self._restore_mouse_directions()
            with self._lock:
                return self._fail_locked(
                    "invalid_config" if complete else "stop_failed", str(exc)
                )
        with self._lock:
            self._runtime.state = "running"
            self._runtime.message = "Linux 原生指针引擎正在运行。"
            self._publish_locked()
            return "running"

    def poll(self):
        from .mouse_input_owner import registry

        with self._lock:
            if self._runtime.state == "running" and not registry.ticket_is_active(
                getattr(self, "_input_ticket", None)
            ):
                return self._fail_locked(
                    "input_owner_unavailable", "输入桥已失联，指针路由已停用。"
                )
            return self._runtime.state

    def stop(self, *, panic=False):
        with self._lock:
            self._runtime.state = "stopping"
            self._publish_locked()
        if not self._restore_mouse_directions():
            with self._lock:
                return self._fail_locked("stop_failed", "指针释放未确认，保留所有权。")
        with self._lock:
            self._runtime.state = "stopped"
            self._runtime.message = "Linux 指针引擎已停止。"
            self._input_ticket = None
            self._publish_locked()
            return "stopped"
