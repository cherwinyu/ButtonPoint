"""Track source-owned phone holds and a single voice reservation.

Backend must preserve ownership of physical input already held outside this
arbiter. Never release an input if the backend declined its acquisition.
"""
import threading


class InputArbiter:
    def __init__(self, backend, voice=None):
        self.backend, self.voice = backend, voice
        self._lock = threading.RLock()
        self._drag = set()
        self._voice = None

    def action(self, source, ident, *, check_session=None):
        with self._lock:
            if self._drag and ident == "pointer.click.left":
                raise ValueError("left_is_held")
            if ident in ("window.switch_app", "keyboard.escape") and check_session is not None:
                self.backend.action(ident, source=source, check_session=check_session)
            else:
                self.backend.action(ident)

    def move(self, source, dx, dy):
        with self._lock:
            self.backend.move(dx, dy)

    def scroll(self, source, dx, dy):
        with self._lock:
            self.backend.scroll(dx, dy)

    def drag(self, source, enabled):
        with self._lock:
            if enabled and source not in self._drag:
                if not self._drag:
                    try:
                        self.backend.button("left", True)
                    except Exception:
                        if getattr(self.backend, "cleanup_pending", False):
                            self._drag.add(source)
                        raise
                self._drag.add(source)
            elif not enabled and source in self._drag:
                if len(self._drag) == 1:
                    self.backend.button("left", False)
                self._drag.remove(source)

    def start_voice(self, source, request, profile):
        with self._lock:
            if self.voice is None:
                raise ValueError("voice_unavailable")
            if self._voice is not None:
                raise ValueError("voice_busy")
            self.voice.start(source, profile)
            self._voice = (source, request)

    def write_voice(self, source, request, pcm):
        with self._lock:
            if self._voice != (source, request):
                raise ValueError("voice_not_current")
            self.voice.write(source, pcm)

    def end_voice(self, source, request, *, cancel):
        with self._lock:
            if self._voice != (source, request):
                raise ValueError("voice_not_current")
            self.voice.end(source, cancel=cancel)
            self._voice = None

    def cleanup(self, source):
        # Always attempt pointer release even if voice teardown fails.
        with self._lock:
            try:
                if self._voice is not None and self._voice[0] == source:
                    self.end_voice(*self._voice, cancel=True)
            finally:
                try:
                    self.drag(source, False)
                finally:
                    cleanup = getattr(self.backend, "cleanup_task_view", None)
                    if cleanup is not None:
                        cleanup(source)
