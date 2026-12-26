"""Mobile Controller service. Only authenticated Bluetooth peers reach the
Windows action backend; the protocol never exposes general keyboard injection.
"""
import base64
import binascii
import hmac
import logging
import queue
import re
import secrets
import socket
import threading
import time

from .arbiter import InputArbiter
from .devices import device_key
from .protocol import Decoder, InvalidMessage, PCM_LIMIT, encode, load_actions
from .rfcomm import SERVICE_UUID as UUID
from .voice_ledger import STREAMING_CAPABILITY, STREAMING_MODE, VoiceLedger

try:  # QA-only ledger tag; the controller package also runs without the host app.
    from motedeck.cursor_ledger import current_cursor_ledger, set_tag as _ledger_tag
except ImportError:
    def current_cursor_ledger():
        return None

    def _ledger_tag(_value):
        return None

LOG = logging.getLogger(__name__)
LEASE_SECONDS = 1.65
VOICE_SECONDS = 60
VOICE_FRAME_BYTES_PER_SEC = 32000
VOICE_BURST = 9600
_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,64}")
_RESUME_TOKEN = re.compile(r"[0-9a-f]{64}")


class MobileServer:
    def __init__(self, listener, backend, devices, voice=None, *, clock=time.monotonic, resume_token=None):
        from motedeck.realtime_dictation import realtime_qa_enabled
        self.listener, self.devices = listener, devices
        self._dictation = voice if callable(getattr(voice, "begin", None)) else None
        self._realtime_qa = realtime_qa_enabled()
        self.arbiter = InputArbiter(backend, None if self._dictation is not None else voice)
        self.capabilities = {"voice": voice is not None and getattr(voice, "available", True) is True,
                             "drag": getattr(backend, "drag_available", True) is True,
                             STREAMING_CAPABILITY: False}
        self.clock = clock
        self.actions = load_actions()
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._peer = None  # one mobile controller alongside the physical RC003
        self._thread = None
        self._needs_listener_close = False
        self._cleanup_pending = None
        self._resume_token = resume_token
        self._activity = (False, "idle")
        self.control = None
        self._control_factory = None
        self._v2 = None

    @property
    def activity(self):
        with self._lock:
            return self._activity

    def _set_activity(self, active, voice_phase="idle"):
        with self._lock:
            self._activity = (active, voice_phase)

    @property
    def running(self):
        with self._lock:
            return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def start(self):
        with self._lock:
            if self._thread is not None or self._needs_listener_close:
                raise RuntimeError("already_started")
            self._stop.clear()
            self.listener.listen()
            self._needs_listener_close = True
            self._attach_control_locked()
            self._thread = threading.Thread(target=self._serve, name="buttonpoint-mobile", daemon=True)
            self._thread.start()

    @staticmethod
    def _close_peer(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    def _attach_control_locked(self):
        factory = self._control_factory
        if factory is None or self.control is not None:
            return
        local = getattr(self.listener, "local_identity", None)
        if not callable(local):
            return
        try:
            self.control = factory(local())
        except Exception:
            LOG.error("control service was not attached")
            return
        from ..control.hub import publish
        publish(self.control)
        try:
            from ..control.protocol_v2 import SERVICE_UUID
            from .rfcomm import RFCOMMListener
            from .server_v2 import ServerV2
            self._v2 = ServerV2(self.control, clock=self.clock)
            self._v2.start(RFCOMMListener(SERVICE_UUID))
        except Exception:
            LOG.error("v2 listener was not started")
            self.control.surface.code = "v2_listener_failed"

    def close(self):
        self._stop.set()
        v2 = self._v2
        if v2 is not None:
            v2.close()
        if self.control is not None:
            from ..control.hub import clear
            clear(self.control)
        log_start = time.perf_counter_ns()
        if self._dictation is not None:
            self._dictation.cancel_active()
        audio_cancel_ns = time.perf_counter_ns()
        with self._lock:
            if self._peer:
                self._close_peer(self._peer[1])
            peer_closed_ns = time.perf_counter_ns()
            if self._needs_listener_close:
                try:
                    self.listener.close()
                except OSError:
                    LOG.error("Mobile SDP or socket teardown incomplete")
                else:
                    self._needs_listener_close = False
            worker = self._thread
            listener_closed = not self._needs_listener_close
            listener_closed_ns = time.perf_counter_ns()
        if worker is not None and worker is not threading.current_thread():
            worker.join(2.0)
        with self._lock:
            if worker is not None and worker.is_alive():
                LOG.warning("phone receiver worker still running stop_begin_ns=%d pending_ns=%d",
                            log_start, time.perf_counter_ns())
                return False
            self._thread = None
        worker_exited_ns = time.perf_counter_ns()
        voice_closed = self._dictation is None or self._dictation.cleanup()
        inputs_closed = self._retry_cleanup()
        LOG.info("phone receiver close begin_ns=%d cancel_requested_ns=%d peer_close_returned_ns=%d "
                 "listener_close_returned_ns=%d worker_exited_ns=%d cleanup_returned_ns=%d "
                 "listener_closed=%s voice_closed=%s input_cleanup=%s",
                 log_start, audio_cancel_ns, peer_closed_ns, listener_closed_ns, worker_exited_ns,
                 time.perf_counter_ns(), listener_closed, voice_closed, inputs_closed)
        return inputs_closed and voice_closed and listener_closed

    def invalidate(self, device_id):
        with self._lock:
            if self._peer and self._peer[0] == device_id:
                self._close_peer(self._peer[1])
            v2 = self._v2
        # Grant checks can re-enter the host. Do not hold the listener lock.
        if v2 is not None:
            v2.invalidate(device_id)

    def _retry_cleanup(self):
        source = self._cleanup_pending
        if source is not None:
            try:
                self.arbiter.cleanup(source)
            except Exception:
                return False
            self._cleanup_pending = None
        return True

    def _serve(self):
        bad_accepts = 0
        while not self._stop.is_set():
            if not self._retry_cleanup():
                self._stop.wait(0.1)
                continue
            try:
                peer, address = self.listener.accept()
                bad_accepts = 0
            except TimeoutError:
                continue
            except OSError as exc:
                if self._stop.is_set():
                    break
                bad_accepts += 1
                LOG.info("phone rfcomm stage=accept_failed exception=%s ns=%d",
                         type(exc).__name__, time.perf_counter_ns())
                if bad_accepts >= 3:
                    LOG.error("Mobile listener repeatedly failed")
                    break
                self._stop.wait(0.1)
                continue
            try:
                address = device_key(address.upper().replace(":", ""))
                peer.settimeout(0.18)
                with self._lock:
                    self._peer = (address, peer)
                LOG.info("phone rfcomm stage=accepted ns=%d", time.perf_counter_ns())
                self.handle(peer, address)
            except (OSError, EOFError, ValueError) as exc:
                LOG.info("phone rfcomm stage=peer_ended exception=%s ns=%d",
                         type(exc).__name__, time.perf_counter_ns())
            except Exception as exc:
                LOG.error("Mobile connection closed after handler failure: %s", type(exc).__name__)
            finally:
                self._close_peer(peer)
                with self._lock:
                    self._peer = None

    def handle(self, peer, address):
        decoder = Decoder()
        deadline = self.clock() + LEASE_SECONDS
        job = None
        submitted = False
        recording = False
        ledger = None
        voice_mode = None
        used_voice_requests = set()
        ledger_error = None
        cleanup_reported = False
        qa_attempt = 0
        input_seen = False

        def respond(kind, **payload):
            peer.sendall(encode({"v": 1, "type": kind, **payload}))

        def check(deadline, grant=None, limit=None):
            if self._stop.is_set():
                raise EOFError
            if self.clock() >= deadline:
                raise InvalidMessage("lease_expired")
            if limit is not None and self.clock() >= limit:
                raise InvalidMessage("voice_expired")
            if grant is not None and self.devices.lease(address) != grant:
                raise PermissionError("device_state")

        def executed_input():
            nonlocal input_seen
            if not input_seen:
                input_seen = True
                LOG.info("phone rfcomm stage=first_native_input ns=%d", time.perf_counter_ns())

        def poll_voice():
            nonlocal job, voice_request, voice_started, recording, ledger, ledger_error, voice_mode
            nonlocal cleanup_reported, submitted
            if job is None:
                return
            try:
                kind, code = job.events.get_nowait()
            except queue.Empty:
                # A cleanup-debt error is emitted before the core eventually
                # closes, and there is intentionally no later success event.
                if cleanup_reported and job.closed.is_set():
                    if ledger is not None:
                        LOG.info("realtime_phone attempt=%s phase=cleanup_closed monotonic=%.6f",
                                 qa_attempt, self.clock())
                    job = voice_request = ledger = ledger_error = voice_mode = None
                    cleanup_reported = False
                return
            if kind == "voice_ready":
                if not submitted and not job.cancelled.is_set():
                    recording = True
                    voice_started = self.clock()
                    self._set_activity(True, "recording")
                    if ledger is not None:
                        LOG.info("realtime_phone attempt=%s phase=ready monotonic=%.6f",
                                 qa_attempt, voice_started)
                    respond(kind, request=voice_request,
                            **({"mode": voice_mode} if ledger is not None else {}))
                return
            details = {}
            if ledger is not None:
                details = {"mode": voice_mode, "cancelled": job.cancelled.is_set(),
                           "audio": ledger.summary()}
                # The worker reports audio delivery separately from recognition.
                # A source/receive match never certifies where WeType inserts text.
                audio = getattr(job, "audio_summary", None)
                if isinstance(audio, dict):
                    details["playback"] = dict(audio)
                if ledger_error is not None:
                    details["validation_error"] = ledger_error
                    kind = "voice_error"
                    if code != "voice_cleanup_unconfirmed":
                        code = ledger_error
                elif kind == "voice_done" and not details["cancelled"] and not ledger.finished:
                    kind, code = "voice_error", "voice_source_end_missing"
            if code is not None:
                if code not in {"voice_busy", "voice_route_unavailable", "voice_focus_changed",
                                "voice_profile_unavailable", "voice_cleanup_unconfirmed", "voice_limit",
                                "voice_sample_metadata", "voice_sample_sequence", "voice_sample_mismatch",
                                "voice_duplicate_end", "voice_data_after_end", "voice_cancelled",
                                "voice_backpressure", "voice_drain_timeout", "voice_playback_backlog",
                                "voice_playback_gap", "voice_source_end_missing", "voice_not_recording",
                                "voice_drain_unconfirmed"}:
                    code = "voice_unavailable_or_busy"
                respond(kind, request=voice_request, code=code, **details)
            else:
                respond(kind, request=voice_request, **details)
            if ledger is not None:
                phase = ("cleanup_blocked" if code == "voice_cleanup_unconfirmed"
                         and not job.closed.is_set() else "terminal")
                LOG.info("realtime_phone attempt=%s phase=%s monotonic=%.6f kind=%s code=%s details=%s",
                         qa_attempt, phase, self.clock(), kind, code, details)
            if code == "voice_cleanup_unconfirmed" and not job.closed.is_set():
                # Keep CANCEL routed to the owner while native cleanup is still
                # pending. Neither a new request nor a new mode can replace it.
                cleanup_reported, submitted, recording = True, True, False
                return
            job = voice_request = None
            ledger = ledger_error = voice_mode = None
            cleanup_reported = False
            recording = False
            self._set_activity(True)

        def reject_stream(code):
            nonlocal submitted, recording, ledger_error
            # The worker keeps cleanup ownership. Do not free a failed request
            # for a new source before its key, writer and route are released.
            ledger_error = ledger_error or code
            submitted, recording = True, False
            job.end(cancel=True)

        def receive(deadline, grant=None, limit=None):
            def keep_alive():
                check(deadline, grant, limit)
                poll_voice()

            while True:
                try:
                    message = decoder.receive(peer, check=keep_alive)
                except (socket.timeout, BlockingIOError):
                    continue
                check(deadline, grant, limit)
                return message

        hello = receive(deadline)
        manual = {"v": 1, "type": "hello"}
        resume = hello.get("resume_token")
        if hello != manual and not (self._resume_token is not None and isinstance(resume, str)
                                   and _RESUME_TOKEN.fullmatch(resume)
                                   and hello == {**manual, "resume_token": resume}):
            raise InvalidMessage("hello")
        # SDP is registered before the host can publish its listening phase.
        # An already accepted client must not confuse that interval with denial.
        starting = getattr(self.devices, "starting", None)
        if starting is not None:
            while starting():
                check(deadline)
                self._stop.wait(.02)
        check(deadline)
        self.devices.observe(address)
        grant = self.devices.lease(address)
        if grant is None:
            LOG.info("phone rfcomm stage=authorization_rejected ns=%d", time.perf_counter_ns())
            respond("denied")
            return
        token = self._resume_token(address, grant) if self._resume_token is not None else None
        if resume is not None and (token is None or not hmac.compare_digest(token, resume)):
            LOG.info("phone rfcomm stage=recovery_rejected ns=%d", time.perf_counter_ns())
            respond("denied")
            return
        LOG.info("phone rfcomm stage=authorized resumed=%s ns=%d", resume is not None, time.perf_counter_ns())
        session = secrets.token_hex(16)
        source = f"{address}:{session}"
        sequence = 0
        factory = getattr(type(self.arbiter.backend), "new_owned_pointer", None)
        pointer = factory(self.arbiter.backend) if factory else None
        ledger = current_cursor_ledger() if pointer is not None else None
        gesture = None
        last_gesture = 0
        voice_request = None
        voice_started = 0.0
        voice_bytes = 0

        def voice_admitted():
            return (not self._stop.is_set() and self.clock() < deadline
                    and self.devices.lease(address) == grant)

        def check_session():
            check(deadline, grant, recording_limit())

        def input_operation(operation):
            def submit():
                check_session()
                return operation()
            guarded = getattr(self.devices, "execute_input", None)
            return submit() if guarded is None else guarded(address, grant, submit)

        def recording_limit():
            return voice_started + VOICE_SECONDS + (1 if job else 0) if recording else None

        try:
            if self._dictation is not None:
                self.capabilities["voice"] = self._dictation.available
            self.capabilities[STREAMING_CAPABILITY] = bool(
                self._realtime_qa and self._dictation is not None and self.capabilities["voice"])
            extra = {"resume_token": token} if token is not None else {}
            check_session()
            if self.control is not None:
                self.control.attach_v1(address)
            respond("ready", session=session, profile=self.devices.profile(address), capabilities={**self.capabilities, **({"pointer_gesture": True} if pointer else {})}, **extra)
            LOG.info("phone rfcomm stage=ready ns=%d", time.perf_counter_ns())
            self._set_activity(True)
            deadline = self.clock() + LEASE_SECONDS
            while True:
                msg = receive(deadline, grant=grant, limit=recording_limit())
                seq = msg.get("seq")
                if msg.get("session") != session or type(seq) is not int or seq != sequence + 1 or seq > 2**53 - 1:
                    raise InvalidMessage("session_sequence")
                sequence = seq
                deadline = self.clock() + LEASE_SECONDS
                kind = msg["type"]

                def deny_v1():
                    if self.control is None or kind not in {
                        "action", "move", "scroll", "drag",
                        "voice_start", "voice_data", "voice_end", "voice_cancel",
                    }:
                        return False
                    code = self.control.allow_v1_execute(address, kind)
                    if not code:
                        return False
                    if kind.startswith("voice"):
                        respond("voice_error", request=msg.get("request"), code=code)
                    else:
                        respond("error", code=code)
                    return True

                if deny_v1():
                    continue
                if kind == "ping":
                    respond("pong")
                    continue
                if kind == "config_get":
                    respond("profile", profile=self.devices.profile(address))
                    continue
                if kind == "config_update":
                    try:
                        profile = self.devices.update_profile(address, msg.get("revision"), msg.get("bindings"))
                    except ValueError as exc:
                        respond("error", code=str(exc))
                    else:
                        respond("profile", profile=profile)
                    continue
                if kind in {"pointer_begin", "pointer_end", "pointer_cancel"}:
                    ident = msg.get("gesture")
                    if pointer is None or type(ident) is not int or not 0 < ident <= seq:
                        raise InvalidMessage("pointer_gesture")
                    if ledger is not None:
                        ledger.record_w2(event=kind, seq=seq, gesture=ident)
                    if kind == "pointer_begin":
                        if ident <= last_gesture:
                            raise InvalidMessage("pointer_gesture_order")
                        input_operation(lambda: self.arbiter.backend.run_owned_pointer(pointer.begin))
                        gesture = last_gesture = ident
                    elif ident == gesture:
                        pointer.cancel()
                        gesture = None
                    continue
                if gesture is not None and kind in {"action", "scroll", "drag"}:
                    pointer.cancel()
                    gesture = None
                if kind == "action":
                    ident = msg.get("id")
                    if type(ident) is not str or ident not in self.actions:
                        raise InvalidMessage("unknown_action")
                    ident = self.devices.profile(address)["bindings"].get(ident, ident)
                    if "expected" in msg:
                        expected = msg["expected"]
                        if type(expected) is not str or expected not in self.actions:
                            raise InvalidMessage("unknown_action")
                        if ident != expected:
                            respond("error", code="action_mapping_changed")
                            continue
                    try:
                        if ident in {"window.switch_app", "keyboard.escape"}:
                            self.arbiter.action(source, ident, check_session=check_session)
                        else:
                            input_operation(lambda: self.arbiter.action(source, ident))
                            if ident in {"keyboard.enter", "pointer.click.left"}:
                                executed_input()
                    except (OSError, ValueError, RuntimeError) as exc:
                        reason = getattr(exc, "code", None)
                        if reason == "cleanup_unconfirmed":
                            # This native tap reported ambiguous compensation.
                            # Never issue general key-up against another source
                            # or continue accepting a new phone action.
                            self._stop.set()
                            respond("error", code="input_cleanup_unconfirmed")
                            return
                        check_session()
                        code = "action_unavailable"
                        if ident == "window.switch_app" and reason == "task_view_open_failed":
                            code = reason
                        respond("error", code=code)
                    continue
                if kind in {"move", "scroll"}:
                    x, y = msg.get("dx"), msg.get("dy")
                    bound = 128 if kind == "move" else 8
                    if type(x) is not int or type(y) is not int or max(abs(x), abs(y)) > bound:
                        raise InvalidMessage("motion_range")
                    move = self.arbiter.move if kind == "move" else self.arbiter.scroll
                    _ledger_tag(seq)
                    if "gesture" in msg:
                        ident = msg["gesture"]
                        if pointer is None or kind != "move" or type(ident) is not int:
                            raise InvalidMessage("pointer_gesture")
                        if ident != gesture:
                            if ledger is not None:
                                ledger.record_w2(event="move", seq=seq, gesture=ident, dx=x, dy=y,
                                                 reason="gesture_inactive")
                            continue

                        def trace_move(**fields):
                            ledger.record_w2(event="move", seq=seq, gesture=ident, dx=x, dy=y, **fields)

                        if not input_operation(lambda: self.arbiter.backend.run_owned_pointer(
                            lambda: pointer.move(x, y, trace_move) if ledger is not None else pointer.move(x, y)
                        )):
                            pointer.cancel()
                            gesture = None
                            continue
                    else:
                        if gesture is not None:
                            pointer.cancel()
                            gesture = None
                        input_operation(lambda: move(source, x, y))
                    if x or y:
                        executed_input()
                    continue
                if kind == "drag":
                    enabled = msg.get("enabled")
                    if enabled is True and not self.capabilities["drag"]:
                        respond("error", code="drag_unavailable")
                        continue
                    if type(enabled) is not bool:
                        raise InvalidMessage("drag_state")
                    try:
                        input_operation(lambda: self.arbiter.drag(source, enabled))
                    except (OSError, ValueError, RuntimeError):
                        respond("error", code="drag_unavailable")
                    continue
                if kind not in {"voice_start", "voice_data", "voice_end", "voice_cancel"}:
                    raise InvalidMessage("unknown_type")
                req = msg.get("request")
                if not isinstance(req, str) or not _TOKEN.fullmatch(req):
                    raise InvalidMessage("invalid_voice_request")
                if kind == "voice_start":
                    profile = msg.get("profile")
                    if profile is not None and (not isinstance(profile, str) or not _TOKEN.fullmatch(profile)):
                        raise InvalidMessage("voice_profile")
                    mode = msg.get("mode")
                    if mode not in (None, "streaming_v1", STREAMING_MODE):
                        respond("voice_error", request=req, code="voice_mode_unsupported")
                        continue
                    streaming = mode == STREAMING_MODE
                    if streaming and not self.capabilities[STREAMING_CAPABILITY]:
                        respond("voice_error", request=req, code="voice_mode_unavailable")
                        continue
                    if req in used_voice_requests:
                        respond("voice_error", request=req, code="voice_request_reused")
                        continue
                    if len(used_voice_requests) >= 4096:
                        raise InvalidMessage("voice_request_limit")
                    if self._dictation is not None:
                        try:
                            if job is not None:
                                code = "voice_cleanup_unconfirmed" if job.cleanup_pending else "voice_busy"
                                respond("voice_error", request=req, code=code)
                                continue
                            options = {"streaming": True} if streaming else {}
                            job = self._dictation.begin(source, profile or "current", voice_admitted, **options)
                            if self.control is not None:
                                bound = self.control.note_v1_capture(address, job)
                                if bound:
                                    end = getattr(job, "end", None)
                                    if callable(end):
                                        end(cancel=True)
                                    job = None
                                    respond("voice_error", request=req, code=bound)
                                    continue
                            self._set_activity(True, "preparing")
                        except (ValueError, RuntimeError) as exc:
                            code = getattr(exc, "code", None)
                            if code != "voice_cleanup_unconfirmed":
                                code = "voice_busy"
                            respond("voice_error", request=req, code=code)
                        else:
                            voice_request, voice_bytes, submitted = req, 0, False
                            voice_mode = STREAMING_MODE if streaming else None
                            ledger = VoiceLedger() if streaming else None
                            ledger_error = None
                            cleanup_reported = False
                            used_voice_requests.add(req)
                            if streaming:
                                qa_attempt += 1
                        continue
                    try:
                        self.arbiter.start_voice(source, req, profile or "current")
                    except (OSError, ValueError, RuntimeError):
                        respond("voice_error", request=req, code="voice_unavailable_or_busy")
                    else:
                        voice_started = self.clock()
                        recording = True
                        voice_request = req
                        used_voice_requests.add(req)
                        voice_bytes = 0
                        respond("voice_ready", request=req)
                elif req != voice_request:
                    # A late network completion may not affect a fresh request.
                    respond("voice_error", request=req, code="voice_not_current")
                elif kind == "voice_data":
                    if job is not None and not recording:
                        if ledger is not None and submitted:
                            reject_stream("voice_data_after_end")
                            continue
                        raise InvalidMessage("voice_not_recording")
                    value = msg.get("pcm")
                    if type(value) is not str or len(value) > (4 * ((PCM_LIMIT + 2) // 3)):
                        raise InvalidMessage("voice_frame")
                    try:
                        pcm = base64.b64decode(value, validate=True)
                    except binascii.Error as exc:
                        raise InvalidMessage("voice_frame") from exc
                    if not 2 <= len(pcm) <= PCM_LIMIT or len(pcm) % 2:
                        raise InvalidMessage("voice_frame")
                    if ledger is not None:
                        try:
                            ledger.accept(msg, pcm)
                        except InvalidMessage as exc:
                            reject_stream(str(exc))
                            continue
                        if ledger.frames == 1:
                            LOG.info("realtime_phone attempt=%s phase=first_data monotonic=%.6f samples=%s",
                                     qa_attempt, self.clock(), ledger.samples)
                    voice_bytes += len(pcm)
                    budget = VOICE_BURST + max(0, self.clock() - voice_started) * VOICE_FRAME_BYTES_PER_SEC
                    if voice_bytes > budget:
                        raise InvalidMessage("voice_rate")
                    if job is not None:
                        try:
                            job.write(pcm)
                        except RuntimeError as exc:
                            if ledger is not None and getattr(exc, "code", None) != "voice_not_current":
                                reject_stream(getattr(exc, "code", "voice_unavailable_or_busy"))
                                continue
                            if getattr(exc, "code", None) != "voice_not_current":
                                raise
                            # The worker owns its precise error and teardown.
                            # In-flight frames can arrive before its reply.
                            poll_voice()
                    else:
                        self.arbiter.write_voice(source, req, pcm)
                else:
                    if job is not None:
                        if kind == "voice_end" and ledger is not None:
                            if ledger_error is not None:
                                job.end(cancel=True)
                                continue
                            if not recording and not submitted:
                                reject_stream("voice_not_recording")
                                continue
                            try:
                                ledger.finish(msg)
                            except InvalidMessage as exc:
                                reject_stream(str(exc))
                                continue
                            job.confirm_phone_end()
                            LOG.info("realtime_phone attempt=%s phase=end_verified monotonic=%.6f audio=%s",
                                     qa_attempt, self.clock(), ledger.summary())
                        submitted = True
                        recording = False
                        self._set_activity(True, "cancelling" if kind == "voice_cancel" else "processing")
                        job.end(cancel=kind == "voice_cancel")
                        if kind == "voice_cancel":
                            job.retry.set()
                        continue
                    self.arbiter.end_voice(source, req, cancel=kind == "voice_cancel")
                    voice_request = None
                    recording = False
                    respond("voice_done", request=req)
        finally:
            self._set_activity(False)
            if job is not None:
                job.end(cancel=True)
            self._cleanup_pending = source
            self._retry_cleanup()
