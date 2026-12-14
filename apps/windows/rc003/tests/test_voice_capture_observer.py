"""Capture-route authorization is bounded and cannot be revived by late COM results."""
import threading
import time
import unittest

from motedeck.voice_capture_observer import CaptureRouteObserver


class CaptureRouteObserverTests(unittest.TestCase):
    def start(self, query):
        observer = CaptureRouteObserver(query, {22: "wetype.exe"}, "virtual", {22})
        self.addCleanup(observer.close, 1.)
        return observer

    def test_refresh_timeout_revokes_prior_authorization_and_discards_late_success(self):
        entered, unblock = threading.Event(), threading.Event()
        calls = []

        def query(processes, endpoint, *, routed):
            calls.append((processes, endpoint, routed))
            if len(calls) > 1:
                entered.set()
                unblock.wait(2)
            return "cable"

        observer = self.start(query)
        self.addCleanup(unblock.set)
        observer.wait(1)
        self.assertEqual(observer.status(), "cable")
        self.assertTrue(entered.wait(1))
        time.sleep(observer.QUERY_LIMIT + .02)
        self.assertEqual(observer.status(), "failed")
        self.assertFalse(observer.close())
        unblock.set()
        self.assertTrue(observer.close(1.))
        self.assertEqual(observer.status(), "failed")
        self.assertEqual(calls, [({22: "wetype.exe"}, "virtual", {22})] * 2)

    def test_wrong_route_is_terminal_and_never_authorizes_new_frames(self):
        observer = self.start(lambda *args, **kwargs: "other")
        observer.wait(1)
        self.assertEqual(observer.status(), "failed")
        self.assertTrue(observer.close(1.))

    def test_query_error_is_terminal(self):
        def query(*args, **kwargs):
            raise OSError("Core Audio unavailable")

        observer = self.start(query)
        observer.wait(1)
        self.assertEqual(observer.status(), "failed")
