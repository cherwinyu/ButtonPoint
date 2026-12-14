"""Shared source lifecycle tests; no real microphone, key or IME is used."""
from __future__ import annotations

import hashlib
import os
import threading
import unittest
from unittest.mock import patch

from motedeck.audio_pcm_output_buffer import PcmOutputBuffer
from motedeck.audio_playback import EndpointPlaybackSink
from motedeck.mobile_controller.windows.ime_session import WeTypeSession
from motedeck.mobile_controller.windows.voice import PhoneDictation, VoiceError
from motedeck.realtime_dictation import (
    MAX_PENDING_BYTES, RealtimeDictationCore, RealtimeDictationJob, realtime_qa_enabled,
)


class Session:
    def __init__(self, root, profile, allowed):
        self.allowed = allowed
        self.frames = []
        self.played = threading.Event()
        self.abort_requested = threading.Event()
        self.drains = self.closes = 0

    def check(self):
        if not self.allowed():
            raise VoiceError("voice_cancelled")

    def prepare(self):
        self.check()

    def start_stream(self):
        self.check()

    def write_frame(self, pcm):
        self.check()
        self.frames.append(pcm)
        self.played.set()

    def drain(self):
        self.check()
        self.drains += 1

    def request_abort(self):
        self.abort_requested.set()

    def close(self):
        self.closes += 1


class RealtimeDictationTests(unittest.TestCase):
    def core(self, factory=Session):
        self.sessions = []

        def create(*args):
            session = factory(*args)
            self.sessions.append(session)
            return session

        core = RealtimeDictationCore(None, session_factory=create)
        self.addCleanup(core.cleanup)
        return core

    def ready(self, core, source="phone", **kwargs):
        job = core.begin(source, "current", lambda: True, **kwargs)
        self.assertEqual(job.events.get(timeout=2), ("voice_ready", None))
        return job

    def test_phone_actual_backend_uses_the_shared_core_when_requested(self):
        backend = PhoneDictation(None, session_factory=Session)
        self.addCleanup(backend.cleanup)
        job = backend.begin("phone", "current", lambda: True, streaming=True)
        self.assertIsInstance(job, RealtimeDictationJob)
        self.assertEqual(job.events.get(timeout=2), ("voice_ready", None))
        job.write(b"\x01\x00")
        self.assertTrue(job.session.played.wait(2))
        self.assertFalse(job.release.is_set())
        job.end(cancel=False)
        self.assertTrue(job.closed.wait(2))
        self.assertTrue(job.audio_summary["drained"])

    def test_callback_gap_aborts_even_without_more_data_or_end(self):
        import numpy as np
        from types import SimpleNamespace

        class CallbackAbort(Exception):
            pass

        class CallbackSession(Session):
            def __init__(self, *args):
                super().__init__(*args)
                self.sink = EndpointPlaybackSink("test")
                self.ring = PcmOutputBuffer(100, 1, RuntimeError, CallbackAbort)
                self.sink._output_buffer = self.ring
                self.admitted = self.allowed
                self.target = (1, 2, 3)
                self.hold = SimpleNamespace(check=lambda: None)
                self.capture_observer = SimpleNamespace(status=lambda: "cable")
                self.capture_ready = self.streaming = True

            def check(self):
                WeTypeSession.check(self)

            def write_frame(self, pcm):
                self.ring.put(np.frombuffer(pcm, dtype="int16").reshape(-1, 1))
                super().write_frame(pcm)

        target = "motedeck.mobile_controller.windows.ime_session.focused_target"
        patcher = patch(target, return_value=(1, 2, 3))
        patcher.start()
        self.addCleanup(patcher.stop)
        job = self.ready(self.core(CallbackSession))
        job.write(b"\x01\x00" * 6)
        session = self.sessions[0]
        self.assertTrue(session.played.wait(1))
        period = np.empty((4, 1), dtype="int16")
        status = SimpleNamespace(output_underflow=False)
        session.ring.render(period, 4, None, status)
        with self.assertRaises(CallbackAbort):
            session.ring.render(period, 4, None, status)

        self.assertEqual(job.events.get(timeout=1), ("voice_error", "voice_playback_gap"))
        self.assertTrue(job.closed.wait(1))
        self.assertTrue(session.abort_requested.is_set())
        self.assertEqual(session.closes, 1)
        self.assertEqual(session.drains, 0)
        self.assertFalse(job.audio_summary["drained"])

    def test_pcm_plays_before_release_and_end_drains_only_unwritten_tail(self):
        job = self.ready(self.core())
        pcm = [b"\x11\x00" * 320, b"\x22\x00" * 319, b"\x33\x00"]
        job.write(pcm[0])
        self.assertTrue(self.sessions[0].played.wait(2))
        self.assertEqual(self.sessions[0].frames, pcm[:1])
        self.assertFalse(job.release.is_set())
        for frame in pcm[1:]:
            job.write(frame)
        job.end(cancel=False)
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].frames, pcm)
        self.assertEqual(self.sessions[0].drains, 1)
        summary = job.audio_summary
        self.assertEqual(summary["received_samples"], 640)
        self.assertEqual(summary["written_samples"], 640)
        self.assertEqual(summary["received_pcm_sha256"], hashlib.sha256(b"".join(pcm)).hexdigest())
        self.assertEqual(job.events.get_nowait(), ("voice_done", None))

    def test_normal_end_rejects_new_data_while_cancellation_still_aborts_drain(self):
        draining, release_drain = threading.Event(), threading.Event()
        self.addCleanup(release_drain.set)

        class SlowDrain(Session):
            def drain(self):
                draining.set()
                release_drain.wait(2)
                super().drain()

            def request_abort(self):
                super().request_abort()
                release_drain.set()

        core = self.core(SlowDrain)
        job = self.ready(core)
        job.write(b"\x11\x00")
        job.end(cancel=False)
        self.assertTrue(draining.wait(2))
        with self.assertRaisesRegex(VoiceError, "voice_not_current"):
            job.write(b"\x22\x00")
        job.end(cancel=True)
        job.end(cancel=False)
        self.assertTrue(self.sessions[0].abort_requested.is_set())
        self.assertTrue(job.closed.wait(2))
        self.assertTrue(job.audio_summary["cancelled"])
        self.assertFalse(job.audio_summary["drained"])
        self.assertEqual(self.sessions[0].drains, 0)

    def test_cancel_before_drain_result_is_published(self):
        job = self.ready(self.core())

        def admitted():
            # Cancel during the final admission query, before the worker has
            # acquired the lock to publish its drain result.
            if self.sessions[0].drains:
                job.end(cancel=True)
            return True

        job.admitted = admitted
        job.end(cancel=False)
        self.assertTrue(job.closed.wait(2))
        self.assertTrue(job.audio_summary["cancelled"])
        self.assertFalse(job.audio_summary["drained"])

    def test_ring_gap_after_last_write_fails_drain_without_reporting_completion(self):
        class CallbackGapDuringDrain(Session):
            def drain(self):
                sink = EndpointPlaybackSink("test endpoint")
                sink._ready = True
                sink._stream = object()
                sink._output_buffer = PcmOutputBuffer(48000, 1, StopIteration, RuntimeError)
                sink._output_buffer.gap = True
                sink._output_buffer.completed.set()
                sink.drain()

        job = self.ready(self.core(CallbackGapDuringDrain))
        job.write(b"\x11\x00")
        job.end(cancel=False)
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(job.events.get_nowait(), ("voice_error", "voice_playback_gap"))
        self.assertFalse(job.audio_summary["drained"])

    def test_both_sources_use_one_owner_until_cleanup_acknowledges(self):
        cleanup_allowed = threading.Event()
        self.addCleanup(cleanup_allowed.set)

        class FailedClose(Session):
            def close(self):
                if not cleanup_allowed.is_set():
                    raise OSError("retained native resource")
                super().close()

        core = self.core(FailedClose)
        phone = self.ready(core)
        with self.assertRaisesRegex(VoiceError, "voice_busy"):
            core.begin("rc003", "current", lambda: True, allow_preroll=True)
        phone.end(cancel=True)
        self.assertEqual(phone.events.get(timeout=2), ("voice_error", "voice_cleanup_unconfirmed"))
        self.assertFalse(phone.closed.is_set())
        with self.assertRaisesRegex(VoiceError, "voice_cleanup_unconfirmed"):
            core.begin("rc003", "current", lambda: True, allow_preroll=True)
        cleanup_allowed.set()
        phone.retry.set()
        self.assertTrue(phone.closed.wait(2))
        self.assertTrue(phone.events.empty())  # No late success replacing the error.
        remote = self.ready(core, "rc003", allow_preroll=True)
        self.assertNotEqual(remote.generation, phone.generation)
        self.assertEqual(remote.audio_summary["received_samples"], 0)

    def test_remote_preroll_waits_for_virtual_capture_ready_and_preserves_short_tail(self):
        preparing, prepared = threading.Event(), threading.Event()
        self.addCleanup(prepared.set)

        class PrepareGate(Session):
            def start_stream(self):
                preparing.set()
                prepared.wait(2)
                super().start_stream()

        core = self.core(PrepareGate)
        job = core.begin("rc003", "current", lambda: True, allow_preroll=True)
        self.assertTrue(preparing.wait(2))
        job.write(b"\x12\x00" * 17)
        self.assertTrue(job.events.empty())
        self.assertEqual(self.sessions[0].frames, [])
        # Physical PTT can be released while the route is still preparing.
        job.end(cancel=False)
        prepared.set()
        self.assertEqual(job.events.get(timeout=2), ("voice_ready", None))
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].frames, [b"\x12\x00" * 17])
        self.assertEqual(job.audio_summary["written_samples"], 17)
        self.assertTrue(job.audio_summary["drained"])

    def test_cancel_during_prepare_discards_remote_preroll(self):
        preparing, prepared = threading.Event(), threading.Event()
        self.addCleanup(prepared.set)

        class PrepareGate(Session):
            def prepare(self):
                preparing.set()
                prepared.wait(2)
                super().prepare()

        core = self.core(PrepareGate)
        job = core.begin("rc003", "current", lambda: True, allow_preroll=True)
        self.assertTrue(preparing.wait(2))
        job.write(b"\x12\x00")
        job.end(cancel=True)
        prepared.set()
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].frames, [])
        self.assertEqual(self.sessions[0].drains, 0)
        self.assertEqual(job.events.get_nowait(), ("voice_done", None))

    def test_preroll_overflow_fails_instead_of_becoming_an_utterance_buffer(self):
        preparing, prepared = threading.Event(), threading.Event()
        self.addCleanup(prepared.set)

        class PrepareGate(Session):
            def prepare(self):
                preparing.set()
                prepared.wait(2)
                super().prepare()

        job = self.core(PrepareGate).begin("rc003", "current", lambda: True,
                                          allow_preroll=True)
        self.assertTrue(preparing.wait(2))
        for _ in range(MAX_PENDING_BYTES // 640):
            job.write(bytes(640))
        with self.assertRaisesRegex(VoiceError, "voice_playback_backlog"):
            job.write(bytes(2))
        prepared.set()
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].frames, [])
        self.assertEqual(job.events.get_nowait(), ("voice_error", "voice_playback_backlog"))

    def test_native_callback_ring_is_included_in_admission_budget(self):
        class FullNativeRing(Session):
            def buffered_bytes(self):
                return MAX_PENDING_BYTES

        job = self.ready(self.core(FullNativeRing))
        with self.assertRaisesRegex(VoiceError, "voice_playback_backlog"):
            job.write(bytes(2))
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(job.audio_summary["received_samples"], 0)
        self.assertEqual(self.sessions[0].frames, [])

    def test_invalid_pcm_is_terminal_and_does_not_drain(self):
        job = self.ready(self.core())
        with self.assertRaisesRegex(VoiceError, "invalid_pcm16"):
            job.write(bytes(3))
        self.assertTrue(job.closed.wait(2))
        self.assertEqual(self.sessions[0].drains, 0)
        self.assertEqual(job.events.get_nowait(), ("voice_error", "invalid_pcm16"))

    def test_admission_revocation_aborts_even_if_session_does_not_recheck_it(self):
        admitted = threading.Event()
        admitted.set()

        class NoSessionAdmissionCheck(Session):
            def check(self):
                pass

        core = self.core(NoSessionAdmissionCheck)
        job = core.begin("phone", "current", admitted.is_set)
        self.assertEqual(job.events.get(timeout=2), ("voice_ready", None))
        admitted.clear()
        self.assertTrue(job.closed.wait(2))
        admitted.set()
        self.assertFalse(job.allowed())
        self.assertTrue(job.audio_summary["cancelled"])
        self.assertFalse(job.audio_summary["drained"])
        self.assertTrue(self.sessions[0].abort_requested.is_set())

    def test_summary_never_exposes_transport_owner_identity(self):
        core = self.core()
        job = self.ready(core, source="private-address:private-session")
        self.assertEqual(job.audio_summary["source_kind"], "phone")
        self.assertNotIn("private", repr(job.audio_summary))

    def test_session_cancellation_error_never_reports_normal_completion(self):
        revoked = threading.Event()

        class SessionCancellation(Session):
            def check(self):
                if revoked.is_set():
                    raise VoiceError("voice_cancelled")
                super().check()

        job = self.ready(self.core(SessionCancellation))
        revoked.set()
        self.assertTrue(job.closed.wait(2))
        self.assertTrue(job.audio_summary["cancelled"])
        self.assertFalse(job.audio_summary["drained"])

    def test_qa_gate_defaults_off_and_requires_exact_opt_in(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(realtime_qa_enabled())
            for value in ("0", "true", "yes", ""):
                os.environ["CLICKPILOT_REALTIME_DICTATION_QA"] = value
                self.assertFalse(realtime_qa_enabled())
            os.environ["CLICKPILOT_REALTIME_DICTATION_QA"] = "1"
            self.assertTrue(realtime_qa_enabled())
