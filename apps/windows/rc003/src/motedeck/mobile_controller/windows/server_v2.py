"""Continuous v2 accept. Each connection has its own decoder, session, and queue."""

from __future__ import annotations

import socket
import threading
import time

from ..control.protocol_v2 import SERVICE_UUID, Decoder, ProtocolError, canonical_address
from .control_service import ControlService

__all__ = ["SERVICE_UUID", "ServerV2", "SocketStream", "adapt_stream", "release_stream"]

# Match the phone's initial control connection budget. An accepted socket
# has no session lease until its complete hello has been admitted.
HELLO_TIMEOUT_SECONDS = 8.0


def release_stream(stream) -> None:
    """Unblock a connection's reads and writes. Production and tests share this closer."""

    wake = getattr(stream, "release_readers", None)
    if callable(wake):
        wake()
        return
    conn = getattr(stream, "conn", None)
    if conn is not None:
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass
        return
    close = getattr(stream, "close", None)
    if callable(close):
        try:
            close()
        except OSError:
            pass


def adapt_stream(stream):
    """Accepted sockets and test doubles close through the same adapter."""

    if isinstance(stream, socket.socket):
        return SocketStream(stream)
    return stream


class SocketStream:
    def __init__(self, conn) -> None:
        self.conn = conn

    def recv(self, size):
        try:
            return self.conn.recv(size)
        except OSError:
            return b""

    def sendall(self, data) -> None:
        self.conn.sendall(data)

    def close(self) -> None:
        release_stream(self)


class ServerV2:
    def __init__(self, service: ControlService, *, clock=time.monotonic) -> None:
        self.service = service
        self.clock = clock
        self.sessions = set()
        self._sessions_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._listener = None

    def start(self, listener) -> None:
        if self._thread is not None:
            raise RuntimeError("already_started")
        self._listener = listener
        listener.listen()
        self._stop.clear()
        self._thread = threading.Thread(target=self._accept, name="buttonpoint-mobile-v2", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        listener = self._listener
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass
        with self._sessions_lock:
            live = tuple(self.sessions)
        for session in live:
            session.close()

    def invalidate(self, phone_id: str) -> None:
        """Retire old grants and unfinished handshakes on pause or revocation."""
        with self._sessions_lock:
            matches = [session for session in self.sessions if session.phone_id == phone_id]
        if not matches:
            return
        # Never hold the session registry while consulting the host or
        # closing a socket. A later approval may already have reconnected.
        grant = self.service.devices.lease(phone_id)
        for session in matches:
            link = session.link
            if link is None or grant is None or link.grant != grant:
                session.close()

    def open(self, stream, phone_id: str) -> "Session":
        session = Session(self, stream, canonical_address(phone_id))
        with self._sessions_lock:
            if not self._stop.is_set():
                self.sessions.add(session)
                return session
        # A blocking accept may have returned after shutdown took its snapshot.
        session.close()
        return session

    def _accept(self) -> None:
        while not self._stop.is_set():
            self._accept_one()

    def _accept_one(self) -> None:
        # End this frame before blocking on the next accept. Otherwise the
        # idle listener keeps the last session and its transport alive.
        try:
            stream, phone = self._listener.accept()
        except TimeoutError:
            return
        except OSError:
            # A disconnected radio may fail immediately on every accept.
            # Stop must still wake the listener during the retry delay.
            self._stop.wait(0.1)
            return
        try:
            phone_id = canonical_address(phone)
        except ProtocolError:
            try:
                stream.close()
            except OSError:
                pass
            return
        session = self.open(adapt_stream(stream), phone_id)
        if not session._closed:
            threading.Thread(
                target=session.run, name=f"buttonpoint-v2-{phone_id}", daemon=True
            ).start()


class Session:
    def __init__(self, server: ServerV2, stream, phone_id: str) -> None:
        self.server = server
        self.stream = stream
        self.phone_id = phone_id
        self.decoder = Decoder()
        self.link = None
        self._closed = False
        self._running = False
        self._local_stop = threading.Event()
        self._hello_deadline = server.clock() + HELLO_TIMEOUT_SECONDS

    def _expire_hello(self) -> bool:
        if self.link is None and self.server.clock() >= self._hello_deadline:
            self.close()
            return True
        return False

    def pump(self) -> None:
        while not self._closed:
            try:
                chunk = self.stream.recv(8192)
            except (BlockingIOError, TimeoutError):
                return
            if not chunk:
                self.close()
                return
            try:
                frames = self.decoder.feed(chunk)
            except ProtocolError:
                self.close()
                return
            for message in frames:
                self._dispatch(message)
            if not frames:
                return

    def run(self) -> None:
        """Block in recv. A side thread still applies leases and the single writer."""

        if self._closed:
            return
        self._running = True
        self._deadline = threading.Thread(target=self._apply_deadlines, name="buttonpoint-v2-deadline", daemon=True)
        self._writer = threading.Thread(target=self._write_queued, name="buttonpoint-v2-writer", daemon=True)
        self._deadline.start()
        self._writer.start()
        try:
            while not self._closed and not self.server._stop.is_set():
                try:
                    chunk = self.stream.recv(8192)
                except TimeoutError:
                    continue
                except OSError:
                    self.close()
                    return
                if not chunk:
                    self.close()
                    return
                try:
                    frames = self.decoder.feed(chunk)
                except ProtocolError:
                    self.close()
                    return
                for message in frames:
                    self._dispatch(message)
                    if self._closed:
                        return
        except Exception:
            self.close()
        finally:
            self._local_stop.set()
            if self.link is not None:
                self.link.wake.set()
            for thread in (getattr(self, "_writer", None), getattr(self, "_deadline", None)):
                if thread is not None and thread is not threading.current_thread():
                    thread.join(1)

    def _apply_deadlines(self) -> None:
        while not self._closed and not self._local_stop.is_set():
            try:
                if self._expire_hello():
                    return
                self.server.service.pump_deadlines()
            except Exception:
                return
            self._local_stop.wait(0.01)

    def _write_queued(self) -> None:
        while not self._closed and not self._local_stop.is_set():
            link = self.link
            if link is None:
                self._local_stop.wait(0.01)
                continue
            link.writer_active = True
            link.wake.wait(0.05)
            try:
                self.server.service.flush_link(link)
            except Exception:
                self.close()
                return

    def close(self) -> None:
        with self.server._sessions_lock:
            if self._closed:
                return
            self._closed = True
            self.server.sessions.discard(self)
        # The service may call back into close. Never hold the registry lock
        # during service or transport cleanup.
        self._local_stop.set()
        try:
            if self.link is not None and not self.link.closed:
                self.server.service.close_link(self.link)
        finally:
            release_stream(self.stream)

    def _dispatch(self, message: dict) -> None:
        # A blocking read can return buffered frames after shutdown closed the
        # stream. In particular, a late hello must not replace a current link.
        if self._closed or self.server._stop.is_set() or self._expire_hello():
            return
        service = self.server.service
        try:
            if self.link is None:
                if message.get("type") != "hello":
                    self.close()
                    return
                link = service.accept_hello(self.phone_id, message)
                if link.closed:
                    # A terminal hello has no session writer. Drain the denial before
                    # closing the stream, without publishing the link to that thread.
                    link.writer_active = True
                    link.deliver = self.stream.sendall
                    try:
                        if not self._closed and not self.server._stop.is_set():
                            service.flush_link(link)
                    finally:
                        self.link = link
                        self.close()
                    return
                link.deliver = self.stream.sendall
                link.on_close = self.close
                link.writer_active = self._running
                self.link = link
                # Shutdown can finish while accept_hello is still running.
                if self._closed:
                    service.close_link(link)
                    return
                if link.closed:
                    self.close()
                    return
                if self._running:
                    self.link.wake.set()
                else:
                    service.flush_link(self.link)
                if self.link.closed:
                    self.close()
                return
            service.receive(self.link, message)
        except ProtocolError:
            self.close()
            return
        if self.link is not None and not self.link.writer_active:
            service.flush_link(self.link)
