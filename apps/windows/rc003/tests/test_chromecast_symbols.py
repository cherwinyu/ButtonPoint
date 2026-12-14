"""Symbol lookup regressions with a temporary cache and no real network or HID."""

from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from motedeck import chromecast_hid_tap_windows as symbols


class SymbolDownloadTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        cancel = threading.Event()
        self.cancel = cancel

    def lookup(self):
        return symbols._ensure_pdb(self.cache / "module.dll", cancelled=self.cancel)

    def test_proxy_404_falls_back_direct_and_keeps_verified_payload(self):
        data = b"Microsoft C/C++ MSF 7.00" + bytes(100_000)
        routes = []

        def fetch(_url, destination, proxy, _cancelled):
            routes.append(proxy)
            destination.write_bytes(data if not proxy else b"proxy-generated error")
            return (404, False) if proxy else (200, True)

        with (
            patch.object(symbols, "_pdb_identity", return_value=("test.pdb", "P1")),
            patch.object(symbols, "_symbol_cache", return_value=self.cache),
            patch.object(symbols, "_system_proxy", return_value="http://127.0.0.1:7777"),
            patch.object(symbols, "_fetch_pdb", side_effect=fetch),
        ):
            self.assertEqual(self.lookup().read_bytes(), data)
            self.assertEqual(self.lookup().read_bytes(), data)
        self.assertEqual(routes, ["http://127.0.0.1:7777", ""])
        self.assertEqual(list(self.cache.rglob("*.tmp")), [])

    def test_transient_direct_error_retries_and_exact_404_is_cached(self):
        with (
            patch.object(symbols, "_pdb_identity", return_value=("test.pdb", "P2")),
            patch.object(symbols, "_symbol_cache", return_value=self.cache),
            patch.object(symbols, "_system_proxy", return_value=""),
            patch.object(symbols, "_fetch_pdb", side_effect=[(503, False), (404, False)]) as fetch,
        ):
            for _ in range(3):
                with self.assertRaisesRegex(symbols.TapError, "^hid_symbol_unavailable$"):
                    self.lookup()
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(list(self.cache.rglob("*.tmp")), [])

    def test_cancellation_does_not_try_direct_or_publish_partials(self):
        def fetch(_url, destination, _proxy, cancelled):
            destination.write_bytes(b"partial")
            cancelled.set()
            return 200, True

        with (
            patch.object(symbols, "_pdb_identity", return_value=("test.pdb", "P3")),
            patch.object(symbols, "_symbol_cache", return_value=self.cache),
            patch.object(symbols, "_system_proxy", return_value="http://127.0.0.1:7777"),
            patch.object(symbols, "_fetch_pdb", side_effect=fetch) as downloader,
        ):
            with self.assertRaisesRegex(symbols.TapError, "^hid_symbol_unavailable$"):
                self.lookup()
        self.assertEqual(downloader.call_count, 1)
        self.assertFalse(any(path.is_file() for path in self.cache.rglob("*")))

    def test_system_proxy_uses_https_mapping_and_never_infers_pac(self):
        for enabled, server, expected in (
            (1, "http=proxy:80;https=proxy-https:80", "http://proxy-https:80"),
            (1, "proxy", "http://proxy"),
            (1, "http://proxy/path.pac", ""),
            (1, "http://proxy:bogus", ""),
            (1, "http://@proxy", ""),
            (0, "proxy", ""),
        ):
            registry = SimpleNamespace(
                HKEY_CURRENT_USER=1,
                OpenKey=Mock(),
                QueryValueEx=Mock(side_effect=[(enabled, 4), (server, 1)]),
            )
            registry.OpenKey.return_value = nullcontext()
            with self.subTest(enabled=enabled, server=server), patch.dict(sys.modules, {"winreg": registry}):
                self.assertEqual(symbols._system_proxy(), expected)

    def test_direct_request_disables_config_and_explicitly_bypasses_proxy(self):
        process = Mock(returncode=0)
        process.communicate.return_value = (b"404\nhttps://msdl.microsoft.com/test", None)
        process.__enter__ = Mock(return_value=process)
        process.__exit__ = Mock(return_value=False)
        with patch.object(symbols.subprocess, "Popen", return_value=process) as launch:
            result = symbols._fetch_pdb("https://msdl.microsoft.com/test", self.cache / "temp", "", self.cancel)
        self.assertEqual(result, (404, False))
        command = launch.call_args.args[0]
        self.assertEqual(command[1], "--disable")
        self.assertEqual(command[command.index("--noproxy") + 1], "*")

    def test_curl_stop_kills_only_its_child(self):
        process = Mock(returncode=None)
        process.__enter__ = Mock(return_value=process)
        process.__exit__ = Mock(return_value=False)

        def communicate(*, timeout=None):
            if timeout is not None:
                self.cancel.set()
                raise symbols.subprocess.TimeoutExpired("curl", timeout)
            return b"", None

        process.communicate.side_effect = communicate
        with patch.object(symbols.subprocess, "Popen", return_value=process):
            with self.assertRaisesRegex(symbols.TapError, "^hid_symbol_unavailable$"):
                symbols._fetch_pdb("https://msdl.microsoft.com/test", self.cache / "temp", "", self.cancel)
        process.kill.assert_called_once_with()

    def test_known_build_requires_exact_module_digest(self):
        path = self.cache / "module.dll"
        path.write_bytes(b"same file version, controlled bytes")
        old_digest = symbols._TESTED_SHA256
        new_digest = "63633289822aa0157adb32e0ec062bf0f3cb31db25bdfc92eb8e39cea0a5475a"
        section = SimpleNamespace(Characteristics=0x20000000, VirtualAddress=0x10000,
                                  Misc_VirtualSize=0x10000, SizeOfRawData=0x10000)
        image = Mock(sections=[section])
        for digest, expected in [(old_digest, 0x12FCC), (new_digest, 0x18DAC), ("f" * 64, 0x10001)]:
            with (
                self.subTest(digest=digest),
                patch.object(symbols.hashlib, "sha256", return_value=Mock(hexdigest=lambda: digest)),
                patch.object(symbols, "_resolve_pdb_symbol", return_value=0x10001) as fallback,
                patch("pefile.PE", return_value=image),
            ):
                self.assertEqual(symbols.callback_rva(path), expected)
                self.assertEqual(fallback.call_count, int(digest == "f" * 64))


if __name__ == "__main__":
    unittest.main()
