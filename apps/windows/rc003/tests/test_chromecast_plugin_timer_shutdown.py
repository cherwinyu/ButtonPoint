from __future__ import annotations

import threading
import unittest
from unittest import mock

from motedeck import chromecast_voice_host

from . import test_chromecast_voice_host as harness


class PluginTimerShutdownTests(unittest.TestCase):
    setUp = harness.PluginVoiceTests.setUp
    _host = harness.PluginVoiceTests._host
    _begin = harness.PluginVoiceTests._begin
    _forward = harness.PluginVoiceTests._forward

    def test_stop_does_not_acknowledge_a_cancelled_but_live_callback(self):
        host = self._host()
        entered = threading.Event()
        resume = threading.Event()
        released = threading.Event()
        reply = self.client.voice_host

        def record_reply(attempt, result):
            reply(attempt, result)
            if result == "released":
                released.set()

        self.client.voice_host = record_reply
        timers = []
        deliver = host._deliver_plugin_hold
        timer_type = threading.Timer

        def delayed_delivery(token):
            entered.set()
            if resume.wait(10):
                deliver(token)

        def real_timer(*args, **kwargs):
            timer = timer_type(*args, **kwargs)
            timers.append(timer)
            return timer

        host._deliver_plugin_hold = delayed_delivery
        with mock.patch.object(chromecast_voice_host, "TAP_MAX_SECONDS", 0), \
             mock.patch.object(chromecast_voice_host, "_STOP_TIMEOUT_SECONDS", 0.2,
                               create=True), \
             mock.patch.object(chromecast_voice_host.threading, "Timer", real_timer):
            host.start(self.client)
            try:
                host.enqueue(harness._host_start_event(1))
                self.assertTrue(entered.wait(2))
                # A normal release revokes the callback token but the real
                # Timer thread has already entered. Exiting must drain it.
                host.enqueue(harness._host_stop_event(1))
                self.assertTrue(released.wait(2))
                host.request_stop()
                host.thread.join(2)
                self.assertFalse(host.thread.is_alive())
                with self.assertRaises(RuntimeError):
                    host.stop()
                self.assertTrue(timers[0].is_alive())
                self.assertTrue(host.closed)
            finally:
                resume.set()
                # Let the production stop path perform the timer join. A
                # regression cannot leave the worker parked even on failure.
                host.stop()
                for timer in timers:
                    timer.join(2)

        self.assertFalse(timers[0].is_alive())
        self.assertEqual(self.begun, 0)
        self.assertEqual(self.sent, [])
