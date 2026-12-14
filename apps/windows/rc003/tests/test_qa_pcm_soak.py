import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from sounddevice import CallbackAbort, CallbackFlags, CallbackStop
from motedeck.audio_pcm_output_buffer import PcmOutputBuffer
from motedeck.audio_playback import EndpointPlaybackSink

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from qa_paired_pcm import PcmTrace
from qa_pcm_soak import (ContinuousCable, Exporter, FirstFailure, RATE, RenderSeries,
                         TARGET_FRAMES, capture, check_pair, generation_pair)


STAMP = SimpleNamespace(inputBufferAdcTime=1., currentTime=2., outputBufferDacTime=3.)
FLAGS = CallbackFlags()


class PcmSoakTests(unittest.TestCase):
    def test_two_real_buffer_callbacks_and_third_abort_with_continuous_input(self):
        failure = FirstFailure()
        submitted = []

        def submit(item):
            submitted.append(item)
            if item[-1]:
                item[-1]()
            return True

        export = SimpleNamespace(submit=submit)
        input_stream = ContinuousCable(export, failure, segment_seconds=20)
        render = RenderSeries(export, failure)
        sd = SimpleNamespace(
            OutputStream=lambda **kwargs: SimpleNamespace(closed=False, **kwargs),
            query_devices=lambda _: {"name": "CABLE Input (VB-Audio Virtual Cable)"},
        )
        source = np.random.default_rng(76).integers(200, 3000, (TARGET_FRAMES, 2), dtype=np.int16)
        zero = np.zeros((480, 2), dtype=np.int16)
        now = 1_000_000_000
        phases = []

        def input_block(pcm):
            nonlocal now
            t = now
            now += 10_000_000
            with patch("qa_paired_pcm.time.perf_counter_ns", return_value=t):
                input_stream.callback(pcm, len(pcm), STAMP, FLAGS)

        jobs = [object(), object(), object()]
        with render.intercept(sd):
            for ordinal, job in enumerate(jobs, 1):
                begin = now
                for _ in range(20):
                    input_block(zero)
                with patch("qa_pcm_soak.time.perf_counter_ns", return_value=now), render.generation(job):
                    verified = None
                    ring = PcmOutputBuffer(RATE, 2, CallbackStop, CallbackAbort,
                                           verified_end_ns=(lambda: verified) if ordinal == 2 else None)
                    ring.started = True
                    stream = sd.OutputStream(device=0, samplerate=RATE, channels=2,
                                             dtype="int16", callback=ring.render)
                    output = np.empty_like(zero)
                    for position in range(0, TARGET_FRAMES, 480):
                        part = source[position:position + 480]
                        ring.eof = ordinal != 2 and position + len(part) == TARGET_FRAMES
                        if ordinal == 3 and position == 480:
                            failure.record("product_abort", ordinal)
                            ring.cancelled = True
                            with self.assertRaises(CallbackAbort):
                                stream.callback(output, 480, STAMP, FLAGS)
                            break
                        ring.put(part)
                        with patch("qa_paired_pcm.time.perf_counter_ns", return_value=now):
                            try:
                                stream.callback(output, 480, STAMP, FLAGS)
                            except CallbackStop:
                                self.assertEqual(ring.eof, ordinal != 2)
                        input_block(output)
                    if ordinal == 2:
                        verified = now - 3_469_000  # END is 6.531 ms after the last callback.
                        sink = EndpointPlaybackSink("qa")
                        sink._stream, sink._ready, sink._output_buffer = stream, True, ring
                        ring.completed.set()
                        with patch("qa_pcm_soak.time.perf_counter_ns", return_value=now):
                            sink.drain()
                    phases.append({"ordinal": ordinal, "job": id(job), "begin_ns": begin,
                                   "end_ns": verified if ordinal == 2 else now - 15_000_000})
                    stream.closed = True
                for _ in range(15):
                    input_block(zero)
        input_stream.stop_after_close()
        failure.record("late_failure", 3)
        self.assertEqual(failure.first[1:], ("product_abort", 3))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for trace, name, pairs, expected, meta, _ in submitted:
                path = root / name
                trace._export(path, pairs, expected)
                path.with_suffix(".seal").write_text(json.dumps(meta))
            first = generation_pair(root / "render-001", root, phases[0], source)
            second = generation_pair(root / "render-002", root, phases[1], source)
            self.assertEqual(first["status"], "CONTINUOUS")
            self.assertEqual(second["status"], "CONTINUOUS")
            second_meta = root / "render-002.json"
            meta = json.loads(second_meta.read_text())
            receipt = meta.pop("confirmed_tail")
            shifted_end = phases[1] | {"end_ns": receipt["deadline_ns"] + 1}
            self.assertEqual(generation_pair(second_meta, root, shifted_end, source)["status"], "WRONG_PHASE")
            second_meta.write_text(json.dumps(meta))
            self.assertEqual(generation_pair(second_meta, root, phases[1], source)["status"], "RENDER_TERMINAL")
            self.assertLess(second["cable_global_slice"][0], 20 * RATE)
            self.assertGreater(second["cable_global_slice"][1], 20 * RATE)
            self.assertEqual(generation_pair(root / "render-001", root, phases[1], source)["status"],
                             "WRONG_GENERATION")
            shifted = phases[0] | {"begin_ns": phases[1]["begin_ns"]}
            self.assertEqual(generation_pair(root / "render-001", root, shifted, source)["status"],
                             "WRONG_PHASE")
            self.assertTrue(all(np.array_equal(t.target(TARGET_FRAMES)[0], source)
                                for t, n, *_ in submitted if n in ("render-001", "render-002")))
            third = json.loads((root / "render-003.json").read_text())
            self.assertEqual(third["coverage"], "INCOMPLETE")
            self.assertIn("aborted_or_exception", third["coverage_problems"])
            self.assertEqual(third["frames"], 960)

    def test_same_wrong_samples_at_both_boundaries_fail_source_reference(self):
        expected = np.full((300, 2), 800, dtype=np.int16)
        wrong = expected.copy()
        wrong[12, 1] = 920
        self.assertEqual(check_pair(wrong, expected, wrong),
                         {"status": "SOURCE_RENDER_MISMATCH", "frames_over_one_lsb": 1})

    def test_slow_worker_does_not_block_producer_and_capacity_is_explicit(self):
        entered, unblock = threading.Event(), threading.Event()
        first = FirstFailure()

        def delay_export(*_):
            entered.set()
            unblock.wait(5)

        with tempfile.TemporaryDirectory() as directory, patch.object(PcmTrace, "_export", delay_export):
            worker = Exporter(directory, first, limit=1)
            try:
                trace = PcmTrace("render-1", "render", 1000, 2, "int16")
                self.assertTrue(worker.submit((trace, "a", [], None, {}, None)))
                self.assertTrue(entered.wait(2))
                self.assertTrue(worker.submit((trace, "b", [], None, {}, None)))
                self.assertFalse(worker.submit((trace, "c", [], None, {}, None)))
                self.assertEqual(first.first[1:], ("export_queue_capacity", "render-1"))
                self.assertFalse(unblock.is_set())
            finally:
                unblock.set()
                worker.close()
        self.assertEqual(worker.peak, 1)

    def test_pool_exhaustion_retains_detached_prefix(self):
        queued = []
        exporter = SimpleNamespace(submit=queued.append)
        failure = FirstFailure()
        cable = ContinuousCable(exporter, failure, rate=100, slots=2)
        pcm = np.arange(200, dtype=np.int16).reshape(100, 2)
        retired_pairs = cable.pairs
        retired_pairs.append((1, 1, 2))
        cable.callback(pcm, 100, STAMP, FLAGS)
        retired_pairs.append((3, 2, 4))
        cable.callback(pcm * 2, 100, STAMP, FLAGS)
        cable.callback(pcm * 3, 100, STAMP, FLAGS)
        self.assertEqual(failure.first[1:], ("cable_pool_capacity", 1))
        np.testing.assert_array_equal(queued[0][0].pcm(), pcm)
        np.testing.assert_array_equal(queued[1][0].pcm(), pcm * 2)
        self.assertEqual([item[4]["global_frame"] for item in queued], [0, 100])
        self.assertEqual(queued[0][2], ((1, 1, 2),))

    def test_failed_input_close_never_seals_the_active_partial_segment(self):
        class StillOpen:
            closed = False

            def __init__(self, *, callback, **_):
                self.callback = callback

            def __enter__(self):
                self.callback(bytes(480 * 4), 480, STAMP, FLAGS)
                return self

            def __exit__(self, *_):
                raise OSError("mock close failure")

        endpoint = dict(name="CABLE Output (VB-Audio Virtual Cable)", hostapi=0,
                        max_input_channels=2, default_samplerate=RATE)
        fake_sd = SimpleNamespace(
            query_hostapis=lambda: [{"name": "Windows WASAPI"}],
            query_devices=lambda: [endpoint], RawInputStream=StillOpen)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"sounddevice": fake_sd}):
            out = Path(directory)
            (out / "stop-cable").touch()
            self.assertEqual(capture(out), 1)
            result = json.loads((out / "cable-result.json").read_text())
            self.assertEqual(result["failure"][1], "cable_OSError")
            self.assertEqual(result["sealed"], 0)
            self.assertEqual(list(out.glob("cable-*.pcm")), [])
