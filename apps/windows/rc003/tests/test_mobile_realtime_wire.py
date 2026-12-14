"""Actual framed protocol -> PhoneDictation -> shared core, with a fake IME.

Socket pairs exercise the production message handler. They are not RFCOMM,
Windows audio, recognition, or physical device acceptance evidence.
"""
import base64
import hashlib
import os
import socket
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from motedeck.audio_playback import EndpointPlaybackSink
from motedeck.mobile_controller.windows.protocol import Decoder, InvalidMessage, encode
from motedeck.mobile_controller.windows.server import MobileServer
from motedeck.mobile_controller.windows.voice import PhoneDictation, VoiceError


class Session:
    def __init__(self, root, profile, allowed):
        self.allowed = allowed
        self.audio = []
        self.written = threading.Event()
        self.ready = threading.Event()
        self.ready.set()
        self.prepare_entered = threading.Event()
        self.draining = threading.Event()
        self.drain_release = threading.Event()
        self.drain_release.set()
        self.aborted = threading.Event()
        self.closed = threading.Event()
        self.cleanup_allowed = threading.Event()
        self.cleanup_allowed.set()
        self.write_entered = threading.Event()
        self.write_allowed = threading.Event()
        self.write_allowed.set()

    def check(self):
        if not self.allowed():
            raise VoiceError("voice_cancelled")

    def prepare(self):
        self.prepare_entered.set()
        self.ready.wait(2)
        self.check()

    def start_stream(self):
        self.check()

    def write_frame(self, pcm):
        self.write_entered.set()
        self.write_allowed.wait(2)
        self.check()
        self.audio.append(pcm)
        self.written.set()

    def deliver(self, pcm):
        self.write_frame(bytes(pcm))

    def drain(self):
        self.draining.set()
        self.drain_release.wait(2)
        self.check()

    def request_abort(self):
        self.aborted.set()
        self.ready.set()
        self.drain_release.set()
        self.write_allowed.set()

    def close(self):
        if not self.cleanup_allowed.is_set():
            raise VoiceError("voice_cleanup_unconfirmed")
        self.closed.set()


class CallbackSession(Session):
    """Keep the real writer, resampler, output ring and drain; replace the IME."""

    def __init__(self, *args):
        super().__init__(*args)
        self.verified_phone_end_ns = None
        self.sink = EndpointPlaybackSink("QA cable", "Windows WASAPI")

    def start_stream(self):
        self.sink.use_streaming_callback(verified_end_ns=self.verified_phone_end_ns)
        self.sink.open()

    def write_frame(self, pcm):
        self.check()
        self.sink.write(np.frombuffer(pcm, dtype="<i2"))
        self.written.set()

    def check(self):
        super().check()
        self.sink.check_continuity()

    def drain(self):
        self.sink.drain(check=self.check)

    def request_abort(self):
        self.sink.request_abort()
        super().request_abort()

    def close(self):
        self.sink.close(discard_pending=self.aborted.is_set())
        super().close()


class RealtimeWireTest(unittest.TestCase):
    def open(self, *, enabled=True, configure=lambda session: None, session_factory=Session):
        self.env = patch.dict(os.environ, {"CLICKPILOT_REALTIME_DICTATION_QA": "1" if enabled else "0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.sessions = []
        def factory(*args):
            session = session_factory(*args)
            configure(session)
            self.sessions.append(session)
            return session
        self.voice = PhoneDictation(None, session_factory=factory)
        self.voice._available = True
        self.grant = 7
        registry = SimpleNamespace(observe=lambda _: None, lease=lambda _: self.grant,
                                   profile=lambda _: {"revision": 1, "bindings": {}})
        self.server = MobileServer(None, None, registry, self.voice)
        self.client, self.peer = socket.socketpair()
        self.client.settimeout(2)
        self.peer.settimeout(.02)
        self.decoder, self.seq, self.errors = Decoder(), 0, []
        def serve():
            try:
                self.server.handle(self.peer, "001122AABBCC")
            except (EOFError, OSError, InvalidMessage, PermissionError) as exc:
                self.errors.append(exc)
        self.worker = threading.Thread(target=serve, daemon=True)
        self.worker.start()
        self.addCleanup(self.close)
        self.client.sendall(encode(dict(v=1, type="hello")))
        ready = self.decoder.receive(self.client)
        self.session_id = ready["session"]
        return ready

    def close(self):
        self.server._stop.set()
        self.voice.cancel_active()
        for session in self.sessions:
            session.ready.set()
            session.drain_release.set()
            session.write_allowed.set()
            session.cleanup_allowed.set()
        self.client.close()
        self.peer.close()
        self.worker.join(2)
        self.voice.cleanup()

    def send(self, kind, **fields):
        self.seq += 1
        self.client.sendall(encode(dict(v=1, type=kind, seq=self.seq,
                                       session=self.session_id, **fields)))

    def receive(self):
        return self.decoder.receive(self.client)

    def start(self, request="A"):
        self.send("voice_start", request=request, mode="streaming_v2")
        ready = self.receive()
        self.assertEqual((ready["type"], ready["mode"]), ("voice_ready", "streaming_v2"))
        return self.sessions[-1]

    def data(self, pcm, *, frame=0, offset=0, request="A"):
        self.send("voice_data", request=request, frame_seq=frame, sample_offset=offset,
                  sample_count=len(pcm) // 2, pcm=base64.b64encode(pcm).decode("ascii"))

    def finish(self, pcm, frames=1, *, request="A", **overrides):
        fields = dict(request=request, frame_count=frames, total_samples=len(pcm) // 2,
                      source_cutoff_samples=len(pcm) // 2,
                      pcm_sha256=hashlib.sha256(pcm).hexdigest())
        self.send("voice_end", **{**fields, **overrides})

    def test_actual_entry_writes_before_end_then_drains_partial_tail_once(self):
        self.assertTrue(self.open()["capabilities"]["voice_streaming_v2"])
        session = self.start()
        first, tail = b"\x01\x80" * 320, b"\xff\x7f" * 137
        self.data(first)
        self.assertTrue(session.written.wait(1), "production entry still buffers until END")
        self.assertFalse(session.draining.is_set())
        self.assertEqual(session.audio, [first])
        self.data(tail, frame=1, offset=320)
        self.finish(first + tail, 2)
        done = self.receive()
        self.assertEqual(done["type"], "voice_done")
        self.assertFalse(done["cancelled"])
        self.assertTrue(done["audio"]["source_verified"])
        self.assertEqual(done["audio"]["received_samples"], 457)
        self.assertEqual(done["playback"]["written_samples"], 457)
        self.assertTrue(done["playback"]["drained"])
        self.assertEqual(b"".join(session.audio), first + tail)
        self.assertTrue(session.closed.is_set())

    def test_default_off_cannot_silently_acknowledge_v2_as_legacy(self):
        self.assertFalse(self.open(enabled=False)["capabilities"]["voice_streaming_v2"])
        self.send("voice_start", request="A", mode="streaming_v2")
        self.assertEqual(self.receive()["code"], "voice_mode_unavailable")
        self.assertEqual(self.sessions, [])
        self.send("voice_start", request="legacy")
        self.assertEqual(self.receive()["type"], "voice_ready")
        self.send("voice_data", request="legacy", pcm="AQA=")
        self.send("ping")
        self.assertEqual(self.receive()["type"], "pong")
        self.assertEqual(self.sessions[0].audio, [])
        self.send("voice_end", request="legacy")
        self.assertEqual(self.receive()["type"], "voice_done")
        self.assertEqual(self.sessions[0].audio, [b"\x01\x00"])

    def render_phone_tail_before_end(self):
        # Drive PortAudio in callback order on a controlled Windows-clock axis.
        self.now_ns = 1_000_000_000
        clock = patch("time.perf_counter_ns", lambda: self.now_ns)
        clock.start()
        self.addCleanup(clock.stop)
        sd = Mock()
        sd.CallbackStop = type("CallbackStop", (Exception,), {})
        sd.CallbackAbort = type("CallbackAbort", (Exception,), {})
        sd.query_hostapis.return_value = [{"name": "Windows WASAPI"}]
        sd.query_devices.return_value = [dict(name="QA cable", hostapi=0, max_output_channels=2,
                                              default_samplerate=48000)]
        device = patch.dict("sys.modules", sounddevice=sd)
        device.start()
        self.addCleanup(device.stop)
        self.open(session_factory=CallbackSession)
        session = self.start()
        first = np.full(960, 300, dtype="<i2").tobytes()
        tail = np.full(9, 1200, dtype="<i2").tobytes()
        self.data(first)
        self.assertTrue(session.written.wait(1))
        session.written.clear()
        self.data(tail, frame=1, offset=960)
        self.assertTrue(session.written.wait(1))

        stream = sd.OutputStream.call_args.kwargs
        status = SimpleNamespace(output_underflow=False)
        out = np.empty((480, 2), dtype=np.int16)
        for _ in range(6):
            stream["callback"](out, 480, None, status)
            self.assertTrue((out == 300).all())
            self.now_ns += 10_000_000
        ring = session.sink._output_buffer
        self.assertEqual(ring.buffered, 27)
        with self.assertRaises(sd.CallbackStop):
            stream["callback"](out, 480, None, status)
        stream["finished_callback"]()
        expected = [600, 900] + [1200] * 25 + [0] * 453
        np.testing.assert_array_equal(out[:, 0], expected)
        np.testing.assert_array_equal(out[:, 1], expected)
        self.assertEqual((ring.written, ring.played), (2907, 2907))
        self.assertFalse(session.closed.is_set())
        self.assertIsNone(session.verified_phone_end_ns())
        self.assertIsNone(ring.confirmed_tail)
        return session, first + tail, ring

    def test_verified_end_after_partial_callback_drains_tail_once(self):
        session, pcm, ring = self.render_phone_tail_before_end()
        callback_ns = self.now_ns
        self.now_ns += 6_531_000
        self.finish(pcm, frames=2)
        done = self.receive()
        self.assertEqual(done["type"], "voice_done")
        self.assertFalse(done["cancelled"])
        self.assertTrue(done["audio"]["source_verified"])
        self.assertEqual(done["playback"]["written_samples"], 969)
        self.assertTrue(done["playback"]["drained"])
        self.assertEqual(session.verified_phone_end_ns(), self.now_ns)
        position, target, padding, deadline, verified, drained = ring.confirmed_tail
        self.assertEqual((position, target, padding), (2907, 27, 453))
        self.assertEqual(deadline - callback_ns, 10_000_000)
        self.assertEqual(verified - callback_ns, 6_531_000)
        self.assertLess(verified, deadline)
        self.assertGreaterEqual(drained, verified)

    def test_more_data_after_partial_callback_still_fails_without_end(self):
        session, _, ring = self.render_phone_tail_before_end()
        self.data(b"\x01\x00", frame=2, offset=969)
        failure = self.receive()
        self.assertEqual((failure["type"], failure["code"]), ("voice_error", "voice_playback_gap"))
        self.assertFalse(failure["playback"]["drained"])
        self.assertFalse(failure["audio"]["source_verified"])
        self.assertTrue(session.aborted.is_set())
        self.assertIsNone(ring.confirmed_tail)

    def test_invalid_end_after_partial_callback_never_confirms_tail(self):
        session, pcm, ring = self.render_phone_tail_before_end()
        self.finish(pcm, frames=2, pcm_sha256="0" * 64)
        failure = self.receive()
        self.assertEqual((failure["type"], failure["code"]), ("voice_error", "voice_sample_mismatch"))
        self.assertFalse(failure["audio"]["source_verified"])
        self.assertFalse(failure["playback"]["drained"])
        self.assertIsNone(session.verified_phone_end_ns())
        self.assertIsNone(ring.confirmed_tail)

    def test_partial_callback_without_more_messages_times_out_on_periodic_check(self):
        session, _, ring = self.render_phone_tail_before_end()
        self.now_ns += 10_000_001
        failure = self.receive()
        self.assertEqual((failure["type"], failure["code"]), ("voice_error", "voice_playback_gap"))
        self.assertFalse(failure["playback"]["drained"])
        self.assertFalse(failure["audio"]["source_verified"])
        self.assertTrue(session.aborted.is_set())
        self.assertIsNone(ring.confirmed_tail)

    def test_release_before_recording_finishes_with_a_verified_empty_source(self):
        self.open()
        session = self.start()
        self.finish(b"", 0)
        done = self.receive()
        self.assertEqual(done["type"], "voice_done")
        self.assertFalse(done["cancelled"])
        self.assertTrue(done["audio"]["source_verified"])
        self.assertEqual(done["audio"]["received_frames"], 0)
        self.assertEqual(done["audio"]["received_samples"], 0)
        self.assertTrue(done["playback"]["drained"])
        self.assertEqual(session.audio, [])
        self.assertTrue(session.closed.is_set())

    def test_end_cannot_certify_a_dropped_final_source_frame(self):
        self.open()
        session = self.start()
        self.data(b"\x01\x00")
        self.finish(b"\x01\x00\x02\x00", 2)
        failure = self.receive()
        self.assertEqual((failure["type"], failure["code"]),
                         ("voice_error", "voice_sample_mismatch"))
        self.assertFalse(failure["audio"]["source_verified"])
        self.assertTrue(session.aborted.is_set())
        self.assertFalse(session.draining.is_set())

    def test_cancel_after_end_aborts_drain_and_never_reports_normal_success(self):
        self.open(configure=lambda session: session.drain_release.clear())
        session = self.start()
        self.data(b"\x01\x00")
        self.finish(b"\x01\x00")
        self.assertTrue(session.draining.wait(1))
        self.send("ping")
        self.assertEqual(self.receive()["type"], "pong")
        self.send("voice_cancel", request="A")
        done = self.receive()
        self.assertEqual(done["type"], "voice_done")
        self.assertTrue(done["cancelled"])
        self.assertFalse(done["playback"]["drained"])
        self.assertTrue(session.aborted.is_set())

    def test_cancel_while_preparing_never_delivers_late_ready(self):
        self.open(configure=lambda session: session.ready.clear())
        self.send("voice_start", request="A", mode="streaming_v2")
        self.send("ping")
        self.assertEqual(self.receive()["type"], "pong")
        self.send("voice_cancel", request="A")
        done = self.receive()
        self.assertEqual(done["type"], "voice_done")
        self.assertTrue(done["cancelled"])
        self.assertEqual(self.sessions[0].audio, [])

    def test_sample_sequence_error_cancels_same_job_and_keeps_control_connection(self):
        self.open()
        self.start()
        self.data(bytes(2), frame=1)
        self.assertEqual(self.receive()["code"], "voice_sample_sequence")
        self.send("ping")
        self.assertEqual(self.receive()["type"], "pong")

    def test_used_request_is_rejected_and_old_data_cannot_reach_new_job(self):
        self.open()
        self.start()
        self.send("voice_cancel", request="A")
        self.assertTrue(self.receive()["cancelled"])
        self.send("voice_start", request="A", mode="streaming_v2")
        self.assertEqual(self.receive()["code"], "voice_request_reused")
        new = self.start("B")
        self.data(bytes(2), request="A")
        self.assertEqual(self.receive()["code"], "voice_not_current")
        self.assertEqual(new.audio, [])
        self.data(b"\x07\x00", request="B")
        self.assertTrue(new.written.wait(1))
        self.finish(b"\x07\x00", request="B")
        self.assertFalse(self.receive()["cancelled"])

    def test_auth_generation_loss_aborts_stream_without_normal_completion(self):
        self.open()
        session = self.start()
        self.data(bytes(2))
        self.assertTrue(session.written.wait(1))
        self.grant += 1
        self.worker.join(1)
        self.assertFalse(self.worker.is_alive())
        self.assertTrue(session.aborted.wait(1))
        self.assertTrue(any(isinstance(error, PermissionError) for error in self.errors))

    def test_duplicate_end_during_drain_cancels_instead_of_double_finishing(self):
        self.open(configure=lambda session: session.drain_release.clear())
        session = self.start()
        self.data(bytes(2))
        self.finish(bytes(2))
        self.assertTrue(session.draining.wait(1))
        self.finish(bytes(2))
        self.assertEqual(self.receive()["code"], "voice_duplicate_end")
        self.assertTrue(session.aborted.is_set())

    def test_data_after_end_is_not_added_to_the_draining_utterance(self):
        self.open(configure=lambda session: session.drain_release.clear())
        session = self.start()
        self.data(bytes(2))
        self.finish(bytes(2))
        self.assertTrue(session.draining.wait(1))
        self.data(b"\x03\x00", frame=1, offset=1)
        self.assertEqual(self.receive()["code"], "voice_data_after_end")
        self.assertEqual(session.audio, [bytes(2)])

    def test_end_before_ready_aborts_preparation_instead_of_starting_empty_audio(self):
        self.open(configure=lambda session: session.ready.clear())
        self.send("voice_start", request="A", mode="streaming_v2")
        self.send("ping")
        self.assertEqual(self.receive()["type"], "pong")
        self.finish(b"", 0)
        self.assertEqual(self.receive()["code"], "voice_not_recording")
        self.assertEqual(self.sessions[0].audio, [])

    def test_request_reuse_is_rejected_across_modes_in_both_directions(self):
        self.open()
        self.start("A")
        self.send("voice_cancel", request="A")
        self.assertTrue(self.receive()["cancelled"])
        self.send("voice_start", request="A")
        self.assertEqual(self.receive()["code"], "voice_request_reused")
        self.send("voice_start", request="B")
        self.assertEqual(self.receive()["type"], "voice_ready")
        self.send("voice_cancel", request="B")
        self.assertEqual(self.receive()["type"], "voice_done")
        self.send("voice_start", request="B", mode="streaming_v2")
        self.assertEqual(self.receive()["code"], "voice_request_reused")

    def test_cleanup_debt_retains_cancel_owner_then_retires_without_false_success(self):
        self.open(configure=lambda session: session.cleanup_allowed.clear())
        session = self.start()
        self.data(bytes(2))
        self.finish(bytes(2))
        self.assertEqual(self.receive()["code"], "voice_cleanup_unconfirmed")
        old_job = self.voice._job
        self.send("voice_start", request="B", mode="streaming_v2")
        self.assertEqual(self.receive()["code"], "voice_cleanup_unconfirmed")
        self.send("voice_cancel", request="A")
        self.send("ping")
        # CANCEL still routes to A, instead of producing voice_not_current.
        self.assertEqual(self.receive()["type"], "pong")
        self.assertTrue(old_job.cancelled.is_set())
        session.cleanup_allowed.set()
        old_job.retry.set()
        self.assertTrue(old_job.closed.wait(1))
        self.start("C")
        # The next response is C's ready, with no invented success for old A.

    def test_playback_backpressure_reports_voice_error_and_preserves_control(self):
        self.open(configure=lambda session: session.write_allowed.clear())
        session = self.start()
        self.data(bytes(2))
        self.assertTrue(session.write_entered.wait(1))
        # Respect the real ingress-rate budget while the fake native writer is
        # stalled, then exceed the separate 500 ms pending-output budget.
        time.sleep(.32)
        for i in range(9):
            self.data(bytes(1920), frame=i + 1, offset=1 + i * 960)
        self.assertEqual(self.receive()["code"], "voice_playback_backlog")
        self.send("ping")
        self.assertEqual(self.receive()["type"], "pong")
        self.assertTrue(session.aborted.is_set())


if __name__ == "__main__":
    unittest.main()
