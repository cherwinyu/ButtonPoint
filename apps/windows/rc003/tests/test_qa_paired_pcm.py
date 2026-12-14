import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from sounddevice import CallbackAbort, CallbackFlags, CallbackStop

from motedeck.audio_pcm_output_buffer import PcmOutputBuffer
from motedeck.audio_playback import EndpointPlaybackSink

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from qa_paired_pcm import PcmTrace, RenderProbe, analyze, clock_summary, compare_single_insertion


WHEN = SimpleNamespace(inputBufferAdcTime=1., currentTime=2., outputBufferDacTime=3.)


class PairedPcmTests(unittest.TestCase):
    def test_fill_then_capture_start_and_short_eof_including_padding(self):
        ring = PcmOutputBuffer(1000, 2, CallbackStop, CallbackAbort)
        trace = PcmTrace("same", "render", 1000, 2, "int16")
        callback = trace.output_callback(ring.render)
        output = np.full((16, 2), 700, dtype=np.int16)
        callback(output, 16, WHEN, CallbackFlags())
        expected = np.column_stack((np.arange(19) + 50, -np.arange(19) - 90))
        ring.put(expected)
        ring.eof = True
        callback(output, 16, WHEN, CallbackFlags())
        with self.assertRaises(CallbackStop):
            callback(output, 16, WHEN, CallbackFlags())
        output.fill(12345)
        np.testing.assert_array_equal(trace.pcm()[:16], np.zeros((16, 2)))
        np.testing.assert_array_equal(trace.pcm()[16:35], expected)
        np.testing.assert_array_equal(trace.pcm()[35:], np.zeros((13, 2)))
        actual, problems = trace.target(19)
        self.assertEqual(problems, [])
        np.testing.assert_array_equal(actual, expected)
        self.assertEqual(trace.blocks[2].outcome, "CallbackStop")
        self.assertEqual(trace.blocks[2].target_frames, 3)

    def test_confirmed_short_tail_requires_checked_drain_and_persisted_proof(self):
        rate, size = 48_000, 480
        count = 6 * size + 27
        target = np.random.default_rng(76).integers(90, 6400, size=(count, 2), dtype=np.int16)
        now, verified = 1_000_000_000, None
        ring = PcmOutputBuffer(rate, 2, CallbackStop, CallbackAbort, verified_end_ns=lambda: verified)
        ring.started = True
        render = PcmTrace("one", "render", rate, 2, "int16")
        cable = PcmTrace("one", "cable", rate, 2, "int16")
        callback = render.output_callback(ring.render)
        output = np.zeros((size, 2), dtype=np.int16)
        flags = CallbackFlags()
        with patch("qa_paired_pcm.time.perf_counter_ns", side_effect=lambda: now):
            cable.input_callback(output, size, WHEN, flags)
            ring.put(target)
            for offset in range(0, count, size):
                now += 10_000_000
                if offset + size < count:
                    callback(output, size, WHEN, flags)
                else:
                    with self.assertRaises(CallbackStop):
                        callback(output, size, WHEN, flags)
                cable.input_callback(output, size, WHEN, flags)
            self.assertFalse(render.blocks[render.count - 1].eof)
            self.assertIn("missing_normal_eof", render.target_coverage(count))
            raw = render.blocks[render.count - 1]
            render.blocks[render.count - 1] = raw._replace(eof=True)
            self.assertIn("missing_normal_eof", render.target_coverage(count))
            render.blocks[render.count - 1] = raw
            verified = now + 6_531_000
            now += 10_000_000
            self.assertIn("missing_normal_eof", render.target_coverage(count))
            sink = EndpointPlaybackSink("qa")
            sink._stream, sink._ready, sink._output_buffer = object(), True, ring
            ring.completed.set()
            sink.drain()
            cable.input_callback(bytes(output.nbytes), size, WHEN, flags)
        self.assertEqual(render.target_coverage(count), [])
        np.testing.assert_array_equal(render.target(count)[0], target)
        with tempfile.TemporaryDirectory() as directory:
            out, recorded = Path(directory) / "render", Path(directory) / "cable"
            render.export(out, stream_closed=True, clock_samples=[], expected_target_frames=count)
            cable.export(recorded, stream_closed=True, clock_samples=[])
            self.assertEqual(analyze(out, recorded, count)["status"], "CONTINUOUS")
            meta_path = out.with_suffix(".json")
            meta = json.loads(meta_path.read_text())
            self.assertFalse(meta["blocks"][-1][meta["block_fields"].index("eof")])
            receipt = meta.pop("confirmed_tail")
            self.assertEqual((receipt["target_frames"], receipt["padding_frames"]), (27, 453))
            for altered in (None, receipt | {"verified_end_ns": receipt["deadline_ns"] + 1},
                            receipt | {"written_position": count - 1},
                            receipt | {"padding_frames": 452},
                            receipt | {"drain_confirmed_ns": verified - 1}):
                with self.subTest(altered=altered):
                    meta_path.write_text(json.dumps(meta if altered is None else meta | {"confirmed_tail": altered}))
                    self.assertEqual(analyze(out, recorded, count)["status"], "INCOMPLETE")

    def test_cancel_gap_unexpected_exception_and_probe_failure(self):
        for state in ("cancelled", "gap", "exception", "probe_failure"):
            with self.subTest(state=state):
                ring = PcmOutputBuffer(1000, 2, CallbackStop, CallbackAbort)
                trace = PcmTrace("same", "render", 1000, 2, "int16")
                ring.started = True
                ring.cancelled = state in {"cancelled", "probe_failure"}
                output = np.ones((16, 2), dtype=np.int16)
                if state == "exception":
                    output.setflags(write=False)
                if state == "probe_failure":
                    with patch.object(trace, "_copy", side_effect=RuntimeError):
                        with self.assertRaises(CallbackAbort):
                            trace.output_callback(ring.render)(output, 16, WHEN, CallbackFlags())
                    self.assertEqual(trace.problem, "probe_error")
                    continue
                error = ValueError if state == "exception" else CallbackAbort
                with self.assertRaises(error):
                    trace.output_callback(ring.render)(output, 16, WHEN, CallbackFlags())
                self.assertEqual(trace.blocks[0].outcome,
                                 "exception" if state == "exception" else "CallbackAbort")
                self.assertEqual(trace.blocks[0].gap, state == "gap")
                self.assertIn("aborted_or_exception", trace.target(16)[1])
                self.assertEqual(len(trace.target(16)[0]), 0)

    def test_input_copies_native_interleaved_bytes_and_flags(self):
        trace = PcmTrace("same", "cable", 1000, 2, "float32")
        pcm = np.array([[.25, -.35], [.51, .01]], dtype=np.float32)
        trace.input_callback(pcm.tobytes(), 2, WHEN, CallbackFlags(2))
        np.testing.assert_array_equal(trace.pcm(), pcm)
        self.assertEqual(trace.blocks[0].adc_time, WHEN.inputBufferAdcTime)
        self.assertIn("portaudio_status", trace.coverage_problems())

    def test_capacity_or_missing_block_never_overwrites_prefix(self):
        for capacity, max_blocks in ((.004, 10), (1, 1)):
            trace = PcmTrace("same", "cable", 1000, 2, "int16", seconds=capacity,
                             max_blocks=max_blocks)
            pcm = np.arange(8, dtype=np.int16).reshape(4, 2)
            trace.input_callback(pcm.tobytes(), 4, WHEN, CallbackFlags())
            trace.input_callback(bytes(16), 4, WHEN, CallbackFlags())
            np.testing.assert_array_equal(trace.pcm(), pcm)
            self.assertEqual(trace.rejected_block.offset, 4)
            self.assertIn("capacity_exceeded", trace.coverage_problems())
            trace.blocks[0] = None
            self.assertIn("missing_or_reordered_block", trace.coverage_problems())

    def test_output_factory_uses_original_callback_and_restores_it(self):
        original = lambda **kw: SimpleNamespace(**kw)
        sd = SimpleNamespace(OutputStream=original, query_devices=lambda index: {
            "name": "CABLE Input (VB-Audio Virtual Cable)"})
        probe = RenderProbe("same")
        ring = PcmOutputBuffer(1000, 2, CallbackStop, CallbackAbort)
        with probe.intercept(sd):
            stream = sd.OutputStream(device=5, samplerate=1000, channels=2, dtype="int16",
                                     callback=ring.render)
            ring.eof = True
            ring.put(np.array([[8, 18]], dtype=np.int16))
            with self.assertRaises(CallbackStop):
                stream.callback(np.zeros((4, 2), dtype=np.int16), 4, WHEN, CallbackFlags())
            np.testing.assert_array_equal(probe.trace.target(1)[0], [[8, 18]])
        self.assertIs(sd.OutputStream, original)

    def test_export_only_after_close_and_never_replace_an_existing_capture(self):
        trace = PcmTrace("same", "cable", 1000, 2, "int16")
        trace.input_callback(bytes(16), 4, WHEN, CallbackFlags())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cable"
            with self.assertRaises(RuntimeError):
                trace.export(path, stream_closed=False, clock_samples=[])
            trace.export(path, stream_closed=True, clock_samples=[])
            record = json.loads(path.with_suffix(".json").read_text())
            self.assertEqual(record["session"], "same")
            self.assertEqual(path.with_suffix(".pcm").read_bytes(), bytes(16))
            with self.assertRaises(FileExistsError):
                trace.export(path, stream_closed=True, clock_samples=[])

    def test_both_channels_discriminate_continuity_and_preserve_insert(self):
        rng = np.random.default_rng(76)
        expected = rng.integers(30, 800, size=(2000, 2), dtype=np.int16)
        lead, tail = np.zeros((40, 2), dtype=np.int16), np.zeros((80, 2), dtype=np.int16)
        continuous = np.concatenate((lead, expected, tail))
        self.assertEqual(compare_single_insertion(expected, continuous, 40)["status"], "CONTINUOUS")
        damaged = continuous.copy()
        damaged[1250, 1] *= -1
        self.assertEqual(compare_single_insertion(expected, damaged, 40)["status"], "DIFFERENT")
        inserted = np.full((37, 2), -3, dtype=np.int16)
        recorded = np.concatenate((lead, expected[:800], inserted, expected[800:], tail))
        result = compare_single_insertion(expected, recorded, 40)
        self.assertEqual(result["status"], "INSERTION")
        self.assertEqual(result["matches"], [{"frames": 37, "splice_frame_range": [800, 800],
                                               "insert_peak": 3}])
        self.assertEqual(compare_single_insertion(expected, recorded[:1800], 40)["status"], "INCOMPLETE")

    def test_clock_summary_uses_brackets_and_requires_span(self):
        pairs = [(second * 10**9 + 100, second, second * 10**9 + 500) for second in (1, 2, 3)]
        self.assertEqual(clock_summary(pairs)["observed_offset_envelope_ns"], [100, 500])
        self.assertEqual(clock_summary(pairs[1:])["status"], "INCOMPLETE")
        pairs[2] = (3 * 10**9 + 501, 3, 3 * 10**9 + 1000)
        self.assertEqual(clock_summary(pairs)["status"], "OFFSET_NOT_CONSTANT_IN_BRACKETS")

    def test_analyze_full_software_trace_and_reject_wrong_session(self):
        rate, channels, block = 48000, 2, 480
        rng = np.random.default_rng(76)
        target = rng.integers(90, 6400, size=(560181, channels), dtype=np.int16)
        ring = PcmOutputBuffer(rate, channels, CallbackStop, CallbackAbort)
        render = PcmTrace("one", "render", rate, channels, "int16")
        cable = PcmTrace("one", "cable", rate, channels, "int16")
        receive = cable.input_callback
        output = np.empty((block, channels), dtype=np.int16)
        callback = render.output_callback(ring.render)
        pad = bytes(output.nbytes)
        for _ in range(10):
            receive(pad, block, WHEN, CallbackFlags())
        callback(output, block, WHEN, CallbackFlags())
        ring.started = True
        for index in range(0, len(target), block):
            part = target[index:index + block]
            ring.put(part)
            ring.eof = index + block >= len(target)
            try:
                callback(output, block, WHEN, CallbackFlags())
            except CallbackStop:
                self.assertTrue(ring.eof)
            receive(output.tobytes(), block, WHEN, CallbackFlags())
        receive(pad, block, WHEN, CallbackFlags())
        with tempfile.TemporaryDirectory() as directory:
            actual, captured = Path(directory) / "render", Path(directory) / "cable"
            render.export(actual, stream_closed=True, clock_samples=[],
                          expected_target_frames=len(target))
            cable.export(captured, stream_closed=True, clock_samples=[])
            self.assertEqual(analyze(actual, captured, len(target))["status"], "CONTINUOUS")
            meta_path = captured.with_suffix(".json")
            meta = json.loads(meta_path.read_text())
            meta["session"] = "another"
            meta_path.write_text(json.dumps(meta))
            self.assertEqual(analyze(actual, captured, len(target))["reason"],
                             "wrong session or incompatible PCM format")
