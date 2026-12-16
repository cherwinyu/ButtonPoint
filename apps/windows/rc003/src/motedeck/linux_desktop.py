"""Same-user Qt local IPC and single-instance Linux desktop entry."""

from __future__ import annotations
from .linux_instance import runtime_dir


def server_path():
    from . import dev_session
    import hashlib

    # Isolated QA copies never address the user's resident application.
    key = (
        hashlib.sha256(str(dev_session.isolated_root()).encode()).hexdigest()[:16]
        if dev_session.is_isolated()
        else "resident"
    )
    return str(runtime_dir() / ("desktop-" + key + ".sock"))


def request(command):
    if command not in ("show", "exit"):
        raise ValueError("unknown desktop command")
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtNetwork import QLocalSocket

    _application = QCoreApplication.instance() or QCoreApplication([])

    socket = QLocalSocket()
    socket.connectToServer(server_path())
    if not socket.waitForConnected(1000):
        return False
    socket.write((command + "\n").encode())
    socket.flush()
    if not socket.waitForReadyRead(1500):
        socket.abort()
        return False
    result = bytes(socket.readAll()) == b"accepted\n"
    socket.disconnectFromServer()
    return result


def install(app, window, controller):
    from PySide6.QtNetwork import QLocalServer

    server = QLocalServer(app)
    path = server_path()
    # Caller already holds ApplicationInstanceGuard. Only stale socket remains.
    QLocalServer.removeServer(path)
    if not server.listen(path):
        raise OSError("ButtonPoint local control socket unavailable")
    clients = set()

    def connected():
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            clients.add(socket)
            socket.setReadBufferSize(32)

            def read(socket=socket):
                if not socket.canReadLine():
                    return
                data = bytes(socket.readLine(32))
                if data == b"show\n":
                    window.showNormal()
                    window.raise_()
                    window.requestActivate()
                elif data == b"exit\n":
                    controller.requestApplicationExit()
                else:
                    socket.abort()
                    return
                socket.write(b"accepted\n")
                socket.flush()
                socket.disconnectFromServer()

            def closed(socket=socket):
                clients.discard(socket)
                socket.deleteLater()

            socket.readyRead.connect(read)
            socket.disconnected.connect(closed)
            read()

    server.newConnection.connect(connected)
    app.aboutToQuit.connect(server.close)
    return server


def run(*, start_hidden=False, start_bridge=False, activate_duplicate=True):
    from . import qt_settings_app, single_instance

    try:
        with single_instance.ApplicationInstanceGuard():
            return qt_settings_app.run_settings_window(
                start_hidden=start_hidden,
                start_bridge=start_bridge,
                install_control=install,
            )
    except single_instance.DuplicateInstanceError:
        return 0 if not activate_duplicate or request("show") else 1


def request_exit(*, timeout=20.0):
    """An accepted socket request is not an exit receipt; wait for both owners."""
    import time
    from . import single_instance

    deadline = time.monotonic() + timeout
    if not single_instance.application_instance_running():
        return 1 if single_instance.bridge_instance_running() else 0
    if not request("exit"):
        return 1
    while time.monotonic() < deadline:
        if (
            not single_instance.application_instance_running()
            and not single_instance.bridge_instance_running()
        ):
            return 0
        time.sleep(0.05)
    return 1
