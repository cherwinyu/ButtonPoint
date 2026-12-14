"""Run the shipped Gadget DLL and script in a disposable child, never WUDFHost."""

import json
import lzma
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

from motedeck import frida_hid_tap_runtime as runtime


@unittest.skipUnless(os.name == "nt", "Windows Gadget runtime")
class GadgetLifecycleTests(unittest.TestCase):
    def test_real_script_reconnects_after_eof_and_reloads_twice_in_same_host(self):
        archive = runtime.gadget_archive_path()
        self.assertEqual(runtime.sha256_file(archive), runtime.GADGET_ARCHIVE_SHA256)
        # Windows 上宿主进程释放后 DLL 可能仍被短暂锁定，清理失败不应让用例失败。
        with tempfile.TemporaryDirectory(
            prefix="rc003-gadget-lifecycle-", ignore_cleanup_errors=True
        ) as raw, socket.socket() as server:
            root = Path(raw)
            dll = root / runtime.GADGET_DLL_NAME
            dll.write_bytes(lzma.decompress(archive.read_bytes()))
            self.assertEqual(runtime.sha256_file(dll), runtime.GADGET_DLL_SHA256)
            server.bind(("127.0.0.1", 0))
            server.listen(4)
            server.settimeout(10)
            config = json.loads(runtime.gadget_config_text())
            self.assertEqual(config["interaction"]["on_change"], "reload")
            config["interaction"]["parameters"]["port"] = server.getsockname()[1]
            (root / runtime.GADGET_CONFIG_NAME).write_text(json.dumps(config), encoding="utf-8")
            script = root / runtime.GADGET_SCRIPT_NAME

            def replace_script(revision):
                # Only the reported diagnostic revision changes. The socket,
                # hooks, init/dispose and timers are the production code.
                source = runtime.GADGET_SCRIPT.replace(
                    f"const HID_DIAGNOSTIC_REVISION = {runtime.HID_DIAGNOSTIC_REVISION};",
                    f"const HID_DIAGNOSTIC_REVISION = {revision};",
                )
                temporary = script.with_suffix(".tmp")
                temporary.write_text(source, encoding="utf-8")
                os.replace(temporary, script)

            def accept_ready():
                connection, _address = server.accept()
                connection.settimeout(10)
                self.addCleanup(connection.close)
                data = b""
                while b"\n" not in data:
                    chunk = connection.recv(4096)
                    self.assertTrue(chunk, "Gadget closed before handshake")
                    data += chunk
                ready = json.loads(data.split(b"\n", 1)[0])
                self.assertEqual(ready["kind"], "ready")
                self.assertTrue(ready["hook_installed"])
                return connection, ready

            replace_script(1)
            # Run the DLL in one directly owned process. The Windows venv
            # redirector adds another process between the pipe and the DLL.
            host_python = Path(sys.base_exec_prefix) / "python.exe"
            child = subprocess.Popen(
                [
                    str(host_python), "-u", "-c",
                    "import ctypes,sys; ctypes.WinDLL(sys.argv[1]); "
                    "print('Gadget test host loaded'); sys.stdin.read(); "
                    "print('Gadget test host received shutdown')",
                    str(dll),
                ],
                stdin=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            try:
                connection, ready = accept_ready()
                host = ready["pid"]
                self.assertEqual(ready["diagnostic_revision"], 1)
                # No pending writes: this specifically exercises read()'s EOF.
                connection.shutdown(socket.SHUT_RDWR)
                connection.close()
                connection, ready = accept_ready()
                self.assertEqual((ready["pid"], ready["diagnostic_revision"]), (host, 1))
                for revision in (2, 3):
                    replace_script(revision)
                    self.assertEqual(connection.recv(4096), b"", "dispose did not close old connection")
                    connection.close()
                    connection, ready = accept_ready()
                    self.assertEqual((ready["pid"], ready["diagnostic_revision"]), (host, revision))
            finally:
                # Keep the last accepted socket open until the host exits. Closing
                # it before EOF would invite another reconnect during DLL shutdown.
                server.close()
                child.stdin.close()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    raise
            self.assertEqual(child.returncode, 0)


if __name__ == "__main__":
    unittest.main()
