"""On-demand, text-free commit receipts for opted-in Chromium editors."""
import ctypes
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
from socketserver import TCPServer

PORT = 47862
EXTENSION = "chrome-extension://gaififabedeiiecobalnafnjffaodoam"
_log = logging.getLogger("motedeck.wetype_commit_witness")
HOLD_CODES = {"ralt":"AltRight", "lalt":"AltLeft", "rctrl":"ControlRight", "lctrl":"ControlLeft"}
_HOLD_VKS = {"ralt":0xA5, "lalt":0xA4, "rctrl":0xA3, "lctrl":0xA2}


class GuiThreadInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD)] + [
        (key, wintypes.HWND) for key in ("active", "focus", "capture", "menu", "move", "caret")
    ] + [("rect", wintypes.RECT)]

class LastInput(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("tick", wintypes.DWORD)]

def last_input_tick():
    """Opaque Windows session input timestamp. Comparison is equality only."""
    if os.name != "nt":
        return None
    info = LastInput(size=ctypes.sizeof(LastInput))
    return info.tick if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)) else None


def focus_sample():
    """Keep a positive no-focus observation distinct from an unsafe or failed query."""
    if os.name != "nt":
        return None
    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = wintypes.HWND
    window = user.GetForegroundWindow()
    if not window:
        return None
    pid = wintypes.DWORD()
    thread_id = user.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(pid))
    info = GuiThreadInfo(size=ctypes.sizeof(GuiThreadInfo))
    if (not thread_id or not pid.value or not user.GetGUIThreadInfo(thread_id, ctypes.byref(info))
            or info.flags & 0x1E or user.GetForegroundWindow() != window
            or (not info.focus and info.active != window)):
        return None
    return window, pid.value, info.focus


def target():
    sample = focus_sample()
    return sample if sample and sample[2] else None


def browser(pid):
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        name = ctypes.create_unicode_buffer(1024)
        length = wintypes.DWORD(len(name))
        if not kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, name, ctypes.byref(length)):
            return False
        return os.path.basename(name.value).lower() in ("msedge.exe", "chrome.exe")
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(1)
        return conn, address



def receipt_admission(path, headers) -> bool:
    """Return True when a POST may be accepted as a commit receipt."""
    return (
        path == "/receipt"
        and headers.get("Host") == f"127.0.0.1:{PORT}"
        and headers.get("Origin") == EXTENSION
        and headers.get("X-ClickPilot-Witness") == "1"
        and headers.get("Content-Type") == "application/json"
    )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *unused):
        pass

    def do_POST(self):
        try:
            if not receipt_admission(self.path, self.headers):
                self.send_error(403)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 768:
                self.send_error(400)
                return
            event = json.loads(self.rfile.read(length))
            reply = self.server.witness.receive(event) if isinstance(event, dict) else None
            body = json.dumps(reply).encode("ascii")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ValueError, OSError):
            self.close_connection = True


class OutputLease:
    """Retention-only reference. It cannot authorize sending a key or audio."""
    def __init__(self, witness):
        self._witness = witness
        self._lock = threading.Lock()

    def output_visible(self):
        with self._lock:
            w = self._witness
            return w is not None and w._output_visible()

    def close(self):
        with self._lock:
            w, self._witness = self._witness, None
        if w is not None:
            w._drop_reference()


class Witness:
    def __init__(self, origin, focus=target, clipboard=None, ctrl=None, last_input=last_input_tick,
                 *, hold_key, hold_stamp=None):
        self.origin = origin
        self.hold_code = HOLD_CODES[hold_key]
        self.hold_stamp = hold_stamp or (lambda: physical_stamp((_HOLD_VKS[hold_key],)))
        self.hold_at_arm = self.hold_stamp()
        self.focus = focus
        self.cv = threading.Condition()
        self.started = time.monotonic()
        self.released_at = None
        self.client = self.token = None
        self.lost = self.applied = False
        self.retained_output = False
        self._owner_open = True
        self._references = 1
        self.last_input = last_input
        self.release_input_tick = None
        self.composition_retained = False
        self.last_seen = self.asked = self.answered = 0
        self.rev = -1
        self.heartbeats = 0
        self.lost_reason = None
        self.clipboard = clipboard or ctypes.windll.user32.GetClipboardSequenceNumber
        self.ctrl = ctrl or physical_ctrl_stamp
        self.previous_sequence = self.ctrl_at_release = None
        self.edit_stage = 0
        self.edit_stage_at = 0.0

    def released(self):
        with self.cv:
            if self._owner_open and self.released_at is None:
                self.released_at = time.monotonic()
                if self.hold_at_arm is None or self.hold_stamp() != self.hold_at_arm:
                    self.lost = True
                    self.lost_reason = "physical_hold_key"
                if not self.lost and self.client and self.released_at - self.last_seen >= .65:
                    self.lost = True
                    self.lost_reason = "stale_at_release"
                self.previous_sequence = self.clipboard()
                self.ctrl_at_release = self.ctrl()
                self.release_input_tick = self.last_input()
                self._log_health("released")

    def _log_health(self, stage):
        age = round((time.monotonic()-self.last_seen)*1000) if self.last_seen else None
        _log.info("wetype_commit_witness %s bound=%s heartbeats=%s last_seen_ms=%s applied=%s retained=%s loss=%s",
                  stage, bool(self.client), self.heartbeats, age, self.applied, self.retained_output, self.lost_reason)

    def same_target_fast(self):
        with self.cv:
            return self._owner_open and self._active_target()

    def _active_target(self):
        now = time.monotonic()
        with self.cv:
            if self.focus() != self.origin:
                self.lost = True
                self.lost_reason = "native_focus"
            return bool(self.client and not self.lost and now - self.last_seen < .65)

    def same_target(self):
        with self.cv:
            return self._owner_open and self._checked_target() and self._owner_open

    def _checked_target(self):
        if not self._active_target():
            return False
        with self.cv:
            self.asked += 1
            requested = self.asked
            ok = self.cv.wait_for(lambda: self.lost or self.answered >= requested, timeout=.42)
            return ok and self._active_target()

    def committed(self):
        with self.cv:
            return self._owner_open and self.applied and self.same_target_fast()

    def writing(self):
        with self.cv:
            if self.applied or not self.same_target_fast():
                return False
            # Live browser receipt: composition started, or its end/paste
            # event is still inside the extension's terminal write window.
            if self.edit_stage & 128:
                return time.monotonic() - self.edit_stage_at < .4
            if self.edit_stage & 64:
                return time.monotonic() - self.edit_stage_at < 1.5
            return bool(self.edit_stage & 16)

    def retain(self):
        with self.cv:
            if not self._owner_open or self.lost:
                return None
            self._references += 1
            return OutputLease(self)

    def _output_visible(self):
        with self.cv:
            if not self.retained_output or not self._active_target():
                return False
        if not self._checked_target():
            return False
        with self.cv:
            return (self.retained_output and self._active_target() and
                    (not self.composition_retained or self.release_input_tick == self.last_input()))

    def output_visible(self):
        with self.cv:
            return self._owner_open and self._output_visible() and self._owner_open

    def receive(self, event):
        with self.cv:
            now = time.monotonic()
            if self.focus() != self.origin:
                self.lost = True
                self.lost_reason = "native_focus"
            if self.lost:
                return None
            if event.get("op") == "bind":
                if self.client or self.released_at is not None or now-self.started > 2:
                    return None
                if (event.get("holdCode") != self.hold_code or self.hold_at_arm is None
                        or self.hold_stamp() != self.hold_at_arm):
                    return None
                client = event.get("client")
                if not isinstance(client, str) or not 16 <= len(client) <= 160:
                    return None
                self.client = client
                self.token = secrets.token_urlsafe(32)
                self.last_seen = now
                return {"token": self.token, "check": self.asked}
            if (not self.token or event.get("client") != self.client or
                    not secrets.compare_digest(str(event.get("token","")), self.token)):
                return None
            if event.get("op") == "lost":
                self.lost = True
                self.lost_reason = str(event.get("reason")) if event.get("reason") in (
                    "target","no_composition","other_key_after_end","other_key_before_end","late_composition",
                    "unpaired_composition","unexpected_paste","unexpected_edit","transport_expired") else "browser"
                self.cv.notify_all()
                return None
            gap = now - self.last_seen
            if gap >= (.65 if self.released_at is not None else 4):
                self.lost = True
                self.lost_reason = "transport_expired"
                self.cv.notify_all()
                return None
            rev, ack = event.get("rev"), event.get("ack")
            if (event.get("op") != "live" or type(rev) is not int or rev <= self.rev
                    or type(ack) is not int or not 0 <= ack <= self.asked):
                return None
            if gap >= .65:
                _log.info("wetype_commit_witness heartbeat_resumed gap_ms=%d released=%s",
                          round((now-self.last_seen)*1000), self.released_at is not None)
            self.rev, self.answered, self.last_seen = rev, ack, now
            self.heartbeats += 1
            stage = event.get("stage")
            if type(stage) is int and 0 <= stage <= 255 and stage != self.edit_stage:
                self.edit_stage, self.edit_stage_at = stage, now
            if self.released_at is not None and event.get("applied") is True:
                # WeType on NB4 pastes through an unattributed temporary clipboard.
                # A physical Ctrl+V must not qualify as the IME's terminal write.
                if not self.applied and self.previous_sequence and self.clipboard() != self.previous_sequence:
                    if event.get("pasteKey") is not True or not self.ctrl_at_release or self.ctrl() != self.ctrl_at_release:
                        self.lost = True
                        self.lost_reason = "physical_ctrl"
                    else:
                        self.applied = True
            # This independent receipt only controls preservation of this
            # utterance. It never widens committed() for the next utterance.
            has_output_lease = self._references > int(self._owner_open)
            self.composition_retained = (event.get("retainedComposition") is True and has_output_lease
                and self.released_at is not None and self.release_input_tick is not None
                and self.last_input() == self.release_input_tick)
            self.retained_output = (self.applied and event.get("retained") is True) or self.composition_retained
            self.cv.notify_all()
            return {"check": self.asked}

    def close(self):
        with self.cv:
            if not self._owner_open:
                return
            self._owner_open = False
        self._drop_reference()

    def _drop_reference(self):
        with self.cv:
            self._references -= 1
            if self._references:
                return
            self._log_health("closed")
            self.lost = True
            self.cv.notify_all()
        registry.remove(self)

def physical_stamp(keys):
    # Reuse the host's existing hardware-only modifier tracker. Never install a hook.
    tracker = sys.modules.get("motedeck.voice_key_physicalizer_windows")
    try:
        with tracker._PHYSICAL_KEY_STATE_LOCK:
            if (not tracker._PHYSICAL_TRACKER_ACTIVE or tracker._PHYSICAL_TRACKER_DRAINING
                    or tracker._PHYSICAL_KEYS_DOWN.intersection(keys)):
                return None
            return (tracker._PHYSICAL_TRACKER_GENERATION, tracker._PHYSICAL_TRACKER_INSTALLATION_EPOCH,
                    *(tracker._PHYSICAL_KEY_REVISIONS.get(vk, 0) for vk in keys))
    except (AttributeError, TypeError):
        return None

def physical_ctrl_stamp():
    return physical_stamp((0xA2, 0xA3))

class Registry:
    def __init__(self):
        self.lock = threading.Lock()
        self.items = []
        self.server = None

    def add(self, witness):
        with self.lock:
            if len(self.items) >= 2:
                return False
            if self.server is None:
                try:
                    self.server = Server(("127.0.0.1", PORT), Handler)
                except OSError:
                    return False
                self.server.witness = self
                threading.Thread(target=self.server.serve_forever, args=(.04,), daemon=True).start()
            self.items.append(witness)
            return True

    def receive(self, event):
        with self.lock:
            for item in reversed(self.items):
                if (event.get("op")=="bind" and not item.client) or item.client == event.get("client"):
                    return item.receive(event)
            return None

    def remove(self, item):
        with self.lock:
            if item in self.items: self.items.remove(item)
            if not self.items and self.server:
                self.server.shutdown()
                self.server.server_close()
                self.server = None

registry = Registry()

def watch(previous=None, *, hold_key):
    """Arm only for the agreed WeType hold. No UI activation or content reads."""
    if hold_key not in HOLD_CODES:
        return None
    origin = target()
    if not origin or not browser(origin[1]):
        return None
    witness = Witness(origin, hold_key=hold_key)
    return witness if registry.add(witness) else None
