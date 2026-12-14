"""U03: Win32 bindings are reused, and periodic Chromecast evidence stays off."""

from __future__ import annotations

import logging
import sys
import unittest
from unittest import mock

from motedeck import chromecast_pipe_windows, pipe_windows
from motedeck.chromecast_client import Client


class PipeApiCacheTests(unittest.TestCase):
    def tearDown(self) -> None:
        for module in (chromecast_pipe_windows, pipe_windows):
            module._API = getattr(self, "_saved_api", {}).get(module, module._API)

    @unittest.skipUnless(sys.platform == "win32", "native Win32 bindings")
    def test_repeated_calls_reuse_the_same_bindings(self) -> None:
        saved = {}
        try:
            for module in (chromecast_pipe_windows, pipe_windows):
                with self.subTest(module=module.__name__):
                    saved[module] = module._API
                    module._API = None
                    first = module.api()
                    second = module.api()
                    self.assertIs(first, second)
                    self.assertEqual(len(first), 2)
        finally:
            for module, previous in saved.items():
                module._API = previous

    def test_warm_cache_does_not_reload_the_libraries(self) -> None:
        saved = {}
        try:
            for module in (chromecast_pipe_windows, pipe_windows):
                with self.subTest(module=module.__name__):
                    saved[module] = module._API
                    sentinel = ("kernel-stand-in", "advapi-stand-in")
                    module._API = sentinel
                    with mock.patch.object(module.sys, "platform", "win32"), mock.patch.object(
                        module.C, "WinDLL", create=True
                    ) as windll:
                        self.assertIs(module.api(), sentinel)
                        windll.assert_not_called()
        finally:
            for module, previous in saved.items():
                module._API = previous

    def test_evidence_log_follows_the_trace_switch(self) -> None:
        enabled = {"value": False}
        client = Client("ab" * 32, mode="detect", on_edge=lambda _edge: None,
                        trace_enabled=lambda: enabled["value"])
        event = {"seq": 3, "record": {"state": "idle"}}
        logger = logging.getLogger("motedeck")
        with self.assertLogs("motedeck", level="INFO") as silent:
            logger.info("anchor")
            client._observe_evidence(event)
        self.assertFalse(any("Chromecast evidence" in line for line in silent.output))
        enabled["value"] = True
        with self.assertLogs("motedeck", level="INFO") as traced:
            client._observe_evidence(event)
        self.assertTrue(any("Chromecast evidence" in line and "seq=3" in line for line in traced.output))


if __name__ == "__main__":
    unittest.main()
