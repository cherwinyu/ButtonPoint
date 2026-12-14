"""Shared shortcut ownership and deferred releases.

Device gestures stay in their device policy. Application callbacks supply status,
configuration and the existing recovery policy; this owner retains one set of
keys and release timers under the original locks.

The RC003 voice shortcut is no longer tied to any input method: a hold gesture
simply replays the shortcut the user recorded, so the only delivery path here is
the recorded key replay.  The target application may still reject injected keys,
which is what the Interception injection mode (``injection_backend``) is for.
"""
from __future__ import annotations
import threading
from dataclasses import dataclass
from typing import Callable, Optional, Tuple
from . import hotkey, injection_backend, voice_controller, win32_input

_VOICE_HOTKEY_RELEASE_RETRY_INITIAL_SECONDS = 0.1
_VOICE_HOTKEY_RELEASE_RETRY_MAX_SECONDS = 2.0
# Observe at 100, 200 and 400 ms intervals. Later presses can recheck, but
# a background timer must not own Ctrl indefinitely.
_RIGHT_CTRL_LAST_RETRY_DELAY = 4 * _VOICE_HOTKEY_RELEASE_RETRY_INITIAL_SECONDS
_VOICE_HOTKEY_BACKEND_MARKED = "marked_keybd_event"
# Injected keys never auto-repeat, so the recorded shortcut of a held voice key
# is re-sent here at the typematic rate.  The first repeat starts at the same
# 0.55 s boundary the tap/hold gesture uses, so a tap never looks like a hold.
_VOICE_HOTKEY_REPEAT_INITIAL_DELAY_SECONDS = 0.550
# Input methods such as WeType mute every other playback session while their
# voice UI is up, which silently drops our audio into the virtual cable.  The
# mute guard polls our own playback session at this rate during a hold and
# unmutes it again when something external muted it.
_VOICE_MUTE_GUARD_POLL_SECONDS = 0.05


class IntervalWake:
    """One waiter for a hold. Later schedules reuse it instead of spawning timers."""

    def __init__(self, spawn=None, wait=None):
        self._spawn = spawn or self._spawn_thread
        self._wait = wait or self._wait_event
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callback = None
        self._delay = None
        self._stopped = False
        self._thread = None
        self.starts = 0

    @staticmethod
    def _spawn_thread(target):
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread

    @staticmethod
    def _wait_event(delay, event):
        return event.wait(delay)

    def schedule(self, delay, callback) -> None:
        with self._lock:
            self._stopped = False
            self._delay = float(delay)
            self._callback = callback
            if self._thread is None:
                self.starts += 1
                self._thread = self._spawn(self._loop)

    def cancel(self) -> None:
        with self._lock:
            self._stopped = True
            self._callback = None
        self._event.set()

    def _loop(self) -> None:
        while True:
            with self._lock:
                if self._stopped:
                    self._thread = None
                    return
                delay = self._delay
                callback = self._callback
                self._event.clear()
            if callback is None or delay is None:
                with self._lock:
                    self._thread = None
                return
            woke_early = self._wait(delay, self._event)
            if woke_early:
                continue
            with self._lock:
                if self._stopped or self._callback is not callback:
                    continue
                self._callback = None
            try:
                callback()
            except Exception:
                with self._lock:
                    self._stopped = True
                    self._thread = None
                return

@dataclass(frozen=True)
class ShortcutServices:
    configured_backend: Callable
    resume_tracking: Callable
    set_result: Callable
    current_state: Callable
    request_cleanup: Callable
    prepare_mute_guard: Callable


class VoiceShortcutSession:
    def __init__(self, *, hotkey_text, logger, trace, services):
        self.services = services
        self.logger = logger
        self.trace = trace
        self.lock = threading.Lock()
        self.controller = voice_controller.VoiceController()
        self.hotkey: Optional[hotkey.HotkeySpec] = (
            hotkey.HotkeySpec.parse(hotkey_text) if str(hotkey_text).strip() else None
        )
        self.pending_tokens: Optional[Tuple[str, ...]] = None
        self.active_backend: Optional[str] = None
        self.pending_backend: Optional[str] = None
        # Injection backend the pending hold was started with.  The release has
        # to use the same one, otherwise an Interception key-down would be
        # released through SendInput and stay stuck.
        self.pending_inject_mode: Optional[str] = None
        self.retry_timer: Optional[object] = None
        self.retry_token: Optional[object] = None
        self.retry_delay = (
            _VOICE_HOTKEY_RELEASE_RETRY_INITIAL_SECONDS
        )
        self.retry_stopping = False
        self._right_ctrl: Optional[win32_input.RightCtrlRelease] = None
        self._right_ctrl_released = False
        self.repeat_timer: Optional[object] = None
        self.repeat_token: Optional[object] = None
        self.repeat_stopping = True
        self.mute_guard = None
        self.mute_guard_timer: Optional[object] = None
        self.mute_guard_token: Optional[object] = None
        self.mute_guard_stopping = True
        self.mute_wake: Optional[IntervalWake] = None
        self.repeat_wake: Optional[IntervalWake] = None
        self.wake_factory: Optional[Callable[[], IntervalWake]] = None
        self.timer_factory = threading.Timer
        # Optional bounded diagnostic. Never required for the key to be sent.
        self.gesture_diag = None

    def _gesture_diag(self, phase: str, *, native_call_returned: bool = False) -> None:
        diag = self.gesture_diag
        if diag is None:
            return
        try:
            if phase == "before_press":
                context = {}
                current = getattr(self.trace, "current_context", None)
                if callable(current):
                    context = current() or {}
                diag.note_before_press(context)
            elif phase == "after_native_down":
                diag.note_after_native_down(native_call_returned=native_call_returned)
            elif phase == "after_native_up":
                diag.note_after_native_up(native_call_returned=native_call_returned)
        except Exception:
            return

    def recorded_tokens(self) -> Tuple[str, ...]:
        """Tokens for the recorded shortcut, or () when the user has not set one."""

        spec = self.hotkey
        if spec is None:
            return ()
        return tuple(spec.modifiers) + (spec.key,)

    def apply(
        self,
        action: voice_controller.VoiceHostAction,
        *,
        backend_override: Optional[str] = None,
        tokens_override: Optional[Tuple[str, ...]] = None,
        cancelled=None,
        voice_slot: Optional[int] = None,
        inject_mode: Optional[str] = None,
        require_tracked_hold: bool = True,
    ) -> bool:
        backend = backend_override or self.services.configured_backend()
        tokens = tokens_override or self.recorded_tokens()
        if action == voice_controller.VoiceHostAction.KEY_DOWN:
            if self.pending_tokens == ("rctrl",):
                self.logger.warning("voice press blocked while right Ctrl release is pending")
                return False
            self._right_ctrl_released = False
            self.cancel_release_retry()
        if action == voice_controller.VoiceHostAction.KEY_UP:
            if self.pending_tokens == ("rctrl",):
                tokens, inject_mode = self.pending_tokens, self.pending_inject_mode
            elif self.pending_tokens is None and (self._right_ctrl_released or tokens == ("rctrl",)):
                # A safety timer may settle a slot override before controller
                # cleanup. The default shortcut was never pressed in that case.
                return True
            # Stop the typematic re-sends before the release edge goes out.
            self._stop_hold_repeat_locked()
            self._stop_mute_guard_locked()
            # The release must go out on the same injection mode the press used.
            if inject_mode is None:
                inject_mode = self.pending_inject_mode
        trace_context = {
            **self.trace.current_context(),
            "action": str(action.value),
        }
        self.trace.emit(
            "voice_hotkey_requested",
            **trace_context,
            backend=str(backend),
            inject_mode=str(inject_mode),
            tokens=list(tokens),
            source="voice_controller",
        )
        try:
            if action == voice_controller.VoiceHostAction.KEY_DOWN:
                # Arm before the injection: input methods that mute other
                # playback (WeType) do so as soon as the hotkey arrives, and
                # the guard only tracks sessions that are still unmuted.
                self._prepare_mute_guard_locked()
                self.pending_tokens = tokens
                self.pending_backend = backend
                self.pending_inject_mode = inject_mode
                self._gesture_diag("before_press")
                self._right_ctrl = None
                if (tokens == ("rctrl",) and require_tracked_hold
                        and injection_backend.normalize_inject_mode(inject_mode)
                        == injection_backend.INJECT_MODE_SENDINPUT):
                    self._right_ctrl = win32_input.RightCtrlRelease.begin()
                self.send_action(
                    action, tokens, inject_mode, require_tracked_hold=require_tracked_hold
                )
                self.active_backend = backend
                self._start_hold_repeat_locked()
                self._gesture_diag("after_native_down", native_call_returned=True)
                self._start_mute_guard_polling_locked()
            if action == voice_controller.VoiceHostAction.KEY_UP:
                self._send_release(tokens, inject_mode)
                self._released()
            return True
        except win32_input.Win32InputUnavailableError:
            self._gesture_diag(
                "after_native_down"
                if action == voice_controller.VoiceHostAction.KEY_DOWN
                else "after_native_up",
                native_call_returned=False,
            )
            self._stop_hold_repeat_locked()
            self._stop_mute_guard_locked()
            if action == voice_controller.VoiceHostAction.KEY_DOWN:
                self.pending_tokens = None
                self.pending_backend = None
                self.pending_inject_mode = None
                self.active_backend = None
                self._right_ctrl = None
            elif self._right_ctrl is not None:
                self.schedule_release_retry()
            self.logger.info("voice hotkey action skipped: no usable voice input backend")
            return False
        except win32_input.InputCleanupIncompleteError:
            self._gesture_diag(
                "after_native_down"
                if action == voice_controller.VoiceHostAction.KEY_DOWN
                else "after_native_up",
                native_call_returned=False,
            )
            self._stop_hold_repeat_locked()
            self._stop_mute_guard_locked()
            self.pending_tokens = tokens
            self.pending_backend = backend
            self.pending_inject_mode = inject_mode
            self.schedule_release_retry()
            self.logger.exception(
                "voice hotkey action failed and safety key-up remains pending"
            )
            return False
        except OSError:
            self._gesture_diag(
                "after_native_down"
                if action == voice_controller.VoiceHostAction.KEY_DOWN
                else "after_native_up",
                native_call_returned=False,
            )
            self._stop_hold_repeat_locked()
            self._stop_mute_guard_locked()
            if action == voice_controller.VoiceHostAction.KEY_DOWN:
                self.pending_tokens = None
                self.pending_backend = None
                self.pending_inject_mode = None
                self.active_backend = None
                self._right_ctrl = None
            elif self._right_ctrl is not None:
                self.schedule_release_retry()
            self.logger.exception("voice hotkey action failed to fully deliver")
            return False

    @staticmethod
    def send_action(
        action: voice_controller.VoiceHostAction,
        tokens: Tuple[str, ...],
        inject_mode: Optional[str] = None,
        *,
        require_tracked_hold: bool = True,
    ) -> None:
        backend = injection_backend.backend_for(inject_mode)
        if action == voice_controller.VoiceHostAction.KEY_DOWN:
            if require_tracked_hold:
                backend.key_down(tokens)
            else:
                backend.key_down(tokens, require_tracked_hold=False)
        else:
            backend.key_up(tokens)

    def _start_hold_repeat_locked(self) -> None:
        """Do not typematic-repeat a hold-to-talk shortcut.

        Injected keys never auto-repeat, and an earlier path re-sent the
        recorded shortcut at the typematic rate after 0.55 s. That is unlike
        a physical ralt/rctrl hold and breaks 按住说话 IMEs (WeChat and
        others): the first hold can still start talk, then the repeated
        KEY_DOWNs cancel the second session. WinUHid already skipped this
        because a release+press looks like letting go. The same rule now
        applies to every injection backend: one KEY_DOWN on press, one
        KEY_UP on release.
        """

        self._stop_hold_repeat_locked()

    def _schedule_repeat_locked(self, delay: float) -> None:
        token = self.repeat_token
        if token is None or self.repeat_stopping:
            return
        if self.timer_factory is threading.Timer:
            try:
                if self.repeat_wake is None:
                    self.repeat_wake = (
                        self.wake_factory() if self.wake_factory is not None else IntervalWake()
                    )
                self.repeat_timer = self.repeat_wake
                self.repeat_wake.schedule(delay, lambda: self._repeat_tick(token))
            except Exception:
                self._abandon_repeat_wake_locked()
                self.logger.exception("voice hotkey repeat timer failed")
            return
        try:
            timer = self.timer_factory(
                delay,
                lambda: self._repeat_tick(token),
            )
            timer.daemon = True
            self.repeat_timer = timer
            timer.start()
        except Exception:
            self.repeat_timer = None
            self.repeat_stopping = True
            self.logger.exception("voice hotkey repeat timer failed")

    def _repeat_tick(self, token: object) -> None:
        # Holding the session lock keeps a release edge from interleaving with
        # a repeated key-down, which would leave the key stuck down.
        with self.lock:
            if self.repeat_token is not token or self.repeat_stopping:
                return
            self.repeat_timer = None
            tokens = self.pending_tokens
            inject_mode = self.pending_inject_mode
            if tokens is None:
                self.repeat_stopping = True
                return
            try:
                injection_backend.backend_for(inject_mode).key_repeat(tokens)
            except Exception:
                self.repeat_stopping = True
                self.logger.exception(
                    "voice hotkey repeat failed; holding stopped"
                )
                return
            self._schedule_repeat_locked(win32_input.keyboard_repeat_interval())

    def _stop_hold_repeat_locked(self) -> None:
        self.repeat_stopping = True
        timer = self.repeat_timer
        self.repeat_timer = None
        self.repeat_token = None
        wake = self.repeat_wake
        self.repeat_wake = None
        if wake is not None and wake is not timer:
            wake.cancel()
        if timer is not None:
            cancel = getattr(timer, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception:
                    pass

    def _prepare_mute_guard_locked(self) -> None:
        """Arm the playback mute guard before the hotkey is injected.

        Input methods such as WeType mute every other playback session while
        their voice UI is up, which silently drops our audio into the virtual
        cable.  Arming has to happen before the injection because the guard
        only tracks sessions that are still unmuted at prepare time.  Any
        failure here is silent: a missing guard must never break the hotkey.
        """

        self._stop_mute_guard_locked()
        try:
            guard = self.services.prepare_mute_guard()
        except Exception:
            guard = None
            self.logger.exception("voice playback mute guard prepare failed")
        self.mute_guard = guard

    def _start_mute_guard_polling_locked(self) -> None:
        if self.mute_guard is None:
            return
        self.mute_guard_stopping = False
        self.mute_guard_token = object()
        self._schedule_mute_guard_locked()

    def _schedule_mute_guard_locked(self) -> None:
        token = self.mute_guard_token
        if token is None or self.mute_guard_stopping:
            return
        if self.timer_factory is threading.Timer:
            try:
                if self.mute_wake is None:
                    self.mute_wake = (
                        self.wake_factory() if self.wake_factory is not None else IntervalWake()
                    )
                self.mute_guard_timer = self.mute_wake
                self.mute_wake.schedule(
                    _VOICE_MUTE_GUARD_POLL_SECONDS,
                    lambda: self._mute_guard_tick(token),
                )
            except Exception:
                self._abandon_mute_wake_locked()
                self.logger.exception("voice playback mute guard timer failed")
            return
        try:
            timer = self.timer_factory(
                _VOICE_MUTE_GUARD_POLL_SECONDS,
                lambda: self._mute_guard_tick(token),
            )
            timer.daemon = True
            self.mute_guard_timer = timer
            timer.start()
        except Exception:
            self.mute_guard_timer = None
            self.mute_guard_stopping = True
            self.logger.exception("voice playback mute guard timer failed")

    def _mute_guard_tick(self, token: object) -> None:
        # The COM round-trip runs without the session lock so a release edge
        # is never blocked behind an audio enumeration.
        with self.lock:
            if self.mute_guard_token is not token or self.mute_guard_stopping:
                return
            self.mute_guard_timer = None
            guard = self.mute_guard
            if guard is None:
                self.mute_guard_stopping = True
                return
        try:
            result = guard.restore_if_muted()
        except Exception:
            with self.lock:
                if self.mute_guard_token is token:
                    self.mute_guard_stopping = True
            self.logger.exception("voice playback mute guard polling failed")
            return
        if result == "restored":
            self.logger.warning(
                "voice playback was muted externally during the hold; restored"
            )
        with self.lock:
            if self.mute_guard_token is not token or self.mute_guard_stopping:
                return
            if result == "session_changed":
                # The endpoint session was rebuilt (device change): re-arm
                # from scratch and keep polling while the hold lasts.
                try:
                    guard = self.services.prepare_mute_guard()
                except Exception:
                    guard = None
                    self.logger.exception(
                        "voice playback mute guard re-prepare failed"
                    )
                self.mute_guard = guard
                if guard is None:
                    self.mute_guard_stopping = True
                    return
            self._schedule_mute_guard_locked()

    def _abandon_repeat_wake_locked(self) -> None:
        self.repeat_stopping = True
        self.repeat_timer = None
        self.repeat_token = None
        wake = self.repeat_wake
        self.repeat_wake = None
        if wake is not None:
            cancel = getattr(wake, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception:
                    pass

    def _abandon_mute_wake_locked(self) -> None:
        self.mute_guard_stopping = True
        self.mute_guard_timer = None
        self.mute_guard_token = None
        self.mute_guard = None
        wake = self.mute_wake
        self.mute_wake = None
        if wake is not None:
            cancel = getattr(wake, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception:
                    pass

    def _stop_mute_guard_locked(self) -> None:
        self.mute_guard_stopping = True
        timer = self.mute_guard_timer
        self.mute_guard_timer = None
        self.mute_guard_token = None
        self.mute_guard = None
        wake = self.mute_wake
        self.mute_wake = None
        if wake is not None and wake is not timer:
            wake.cancel()
        if timer is not None:
            cancel = getattr(timer, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception:
                    pass

    def cancel_release_retry(
        self,
        *,
        reset_delay: bool = True,
    ) -> None:
        timer = self.retry_timer
        self.retry_timer = None
        self.retry_token = None
        if reset_delay:
            self.retry_delay = (
                _VOICE_HOTKEY_RELEASE_RETRY_INITIAL_SECONDS
            )
        if timer is not None:
            cancel = getattr(timer, "cancel", None)
            if callable(cancel):
                cancel()

    def schedule_release_retry(self) -> None:
        if self._right_ctrl is not None and self.retry_delay > _RIGHT_CTRL_LAST_RETRY_DELAY:
            self.logger.warning("right Ctrl release unconfirmed after bounded retries; retaining ownership")
            return
        if (
            self.retry_stopping
            or self.pending_tokens is None
            or self.retry_timer is not None
        ):
            return
        token = object()
        try:
            timer = self.timer_factory(
                self.retry_delay,
                lambda: self._retry_release(token),
            )
            timer.daemon = True
            self.retry_token = token
            self.retry_timer = timer
            timer.start()
        except Exception:
            if self.retry_token is token:
                self.retry_token = None
                self.retry_timer = None
            self.logger.exception("voice hotkey safety-release timer failed")

    def _retry_release(self, token: object) -> None:
        with self.lock:
            if self.retry_token is not token:
                return
            self.retry_token = None
            self.retry_timer = None
            if (
                self.retry_stopping
                or self.pending_tokens is None
            ):
                return
            self.retry_delay = min(
                _VOICE_HOTKEY_RELEASE_RETRY_MAX_SECONDS,
                max(
                    _VOICE_HOTKEY_RELEASE_RETRY_INITIAL_SECONDS,
                    self.retry_delay * 2.0,
                ),
            )
            self.release_pending()

    def _send_release(self, tokens, inject_mode):
        def send():
            self.send_action(voice_controller.VoiceHostAction.KEY_UP, tokens, inject_mode)

        if self._right_ctrl is not None and tokens == ("rctrl",):
            self._right_ctrl.release(send)
        else:
            send()

    def _released(self):
        self._right_ctrl_released = self.pending_tokens == ("rctrl",)
        self.pending_tokens = None
        self.pending_backend = None
        self.pending_inject_mode = None
        self.active_backend = None
        self._right_ctrl = None
        self.cancel_release_retry()
        self.services.resume_tracking()
        self._gesture_diag("after_native_up", native_call_returned=True)

    def release_pending(self) -> bool:
        tokens = self.pending_tokens
        if tokens is None:
            return True
        self._stop_hold_repeat_locked()
        self._stop_mute_guard_locked()
        try:
            self._send_release(tokens, self.pending_inject_mode)
        except (win32_input.Win32InputUnavailableError, OSError):
            self.logger.exception("voice hotkey safety release failed")
            self.schedule_release_retry()
            return False
        self._released()
        self.logger.info("voice hotkey safety release completed")
        return True
