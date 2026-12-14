"""Bounded QA-only capture for a continuous RFCOMM dictation window."""

from collections import deque
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import threading
import time

import numpy as np

from qa_paired_pcm import PcmTrace, _read_capture, compare_single_insertion, normal_render_stop, sample_clock

RATE = 48000
TARGET_FRAMES = 560181
DISK_RESERVE = 512 * 1024**2


class FirstFailure:
    def __init__(self):
        self.events = {}

    def record(self, reason, session=None):
        self.events.setdefault("first", (time.perf_counter_ns(), reason, session))

    @property
    def first(self):
        return self.events.get("first")


class Exporter:
    """One producer and one disk worker. Submitting never waits for the worker."""

    def __init__(self, directory, failure, limit=4):
        self.directory = Path(directory)
        self.failure = failure
        self.pending = deque()
        self.limit = limit
        self.peak = 0
        self.saved = 0
        self.stopping = False
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.thread.start()

    def submit(self, item):
        if len(self.pending) >= self.limit:
            self.failure.record("export_queue_capacity", item[0].session)
            return False
        self.pending.append(item)
        self.peak = max(self.peak, len(self.pending))
        return True

    def _work(self):
        while self.pending or not self.stopping:
            try:
                trace, name, pairs, expected, metadata, replenish = self.pending.popleft()
            except IndexError:
                time.sleep(.005)
                continue
            try:
                if shutil.disk_usage(self.directory).free < DISK_RESERVE:
                    raise OSError("reserved disk space exhausted")
                path = self.directory / name
                trace._export(path, pairs, expected)
                with path.with_suffix(".seal").open("x", encoding="utf-8") as file:
                    json.dump(metadata, file)
                self.saved += 1
            except Exception as exc:
                self.failure.record(f"export_{type(exc).__name__}", trace.session)
            finally:
                if replenish is not None:
                    replenish()

    def close(self, timeout=12):
        self.stopping = True
        self.thread.join(timeout)
        if self.thread.is_alive():
            self.failure.record("export_shutdown_timeout")


class ContinuousCable:
    """Detach completed segments from one active input stream, retaining a global frame axis."""

    def __init__(self, exporter, failure, *, rate=RATE, segment_seconds=1, slots=4, max_segments=400):
        self.exporter, self.failure = exporter, failure
        self.rate = rate
        self.segment_frames = int(rate * segment_seconds)
        self.segment_seconds = segment_seconds
        self.max_segments = max_segments
        self.free = deque(self._segment() for _ in range(slots))
        self.trace = self.free.popleft()
        self.pairs = []
        self.total = self.index = 0

    def _segment(self):
        return PcmTrace("continuous", "cable", self.rate, 2, "int16",
                        seconds=self.segment_seconds + .25, max_blocks=int(512 * self.segment_seconds))

    def callback(self, pcm, frames, when, status):
        trace = self.trace
        if trace is None:
            return
        trace.input_callback(pcm, frames, when, status)
        if trace.problem or status.input_underflow or status.input_overflow:
            self.failure.record(trace.problem or "cable_driver_status", self.index)
            return
        if trace.frames >= self.segment_frames:
            self._detach()

    def _detach(self, *, rotate=True):
        trace = self.trace
        if trace is None or not trace.count:
            return
        # The callback never writes to this object again. The next segment owns distinct storage.
        can_rotate = rotate and self.free and self.index + 1 < self.max_segments
        self.trace = self.free.popleft() if can_rotate else None
        pairs, self.pairs = tuple(self.pairs), []
        number = self.index
        self.index += 1
        metadata = {"index": number, "global_frame": self.total,
                    "first_ns": trace.blocks[0].start_ns, "last_ns": trace.blocks[trace.count-1].start_ns}
        self.total += trace.frames
        self.exporter.submit((trace, f"cable-{number:04d}", pairs, None, metadata,
                              lambda: self.free.append(self._segment())))
        if rotate and self.trace is None:
            self.failure.record("cable_duration_capacity" if self.index == self.max_segments else "cable_pool_capacity", number)

    def stop_after_close(self):
        self._detach(rotate=False)


class RenderSeries:
    def __init__(self, exporter, failure):
        self.exporter, self.failure = exporter, failure
        self.context = threading.local()
        self.active = None
        self.ordinal = 0

    @contextmanager
    def generation(self, job):
        self.ordinal += 1
        entry = {
            "ordinal": self.ordinal, "job": id(job), "trace": None, "stream": None,
            "started_ns": time.perf_counter_ns(), "pairs": [],
        }
        self.context.entry = self.active = entry
        try:
            yield
        finally:
            self.context.entry = None
            if self.active is entry:
                self.active = None
            trace, stream = entry["trace"], entry["stream"]
            if trace is not None:
                if stream is not None and not stream.closed:
                    self.failure.record("render_stream_not_closed", entry["ordinal"])
                else:
                    metadata = {key: entry[key] for key in ("ordinal", "job", "started_ns")}
                    self.exporter.submit((trace, f'render-{entry["ordinal"]:03d}', tuple(entry["pairs"]),
                                          TARGET_FRAMES, metadata, None))

    @contextmanager
    def intercept(self, sd):
        from motedeck.audio_pcm_output_buffer import PcmOutputBuffer

        original = sd.OutputStream

        def construct(*args, **kwargs):
            callback = kwargs.get("callback")
            if not isinstance(getattr(callback, "__self__", None), PcmOutputBuffer):
                return original(*args, **kwargs)
            entry = getattr(self.context, "entry", None)
            if entry is None or entry["trace"] is not None:
                self.failure.record("render_stream_generation", entry and entry["ordinal"])
                return original(*args, **kwargs)
            if sd.query_devices(kwargs["device"])["name"] != "CABLE Input (VB-Audio Virtual Cable)":
                raise ValueError("the QA render probe requires the explicit VB-CABLE endpoint")
            trace = PcmTrace(str(entry["ordinal"]), "render", kwargs["samplerate"],
                             kwargs["channels"], kwargs["dtype"])
            entry["trace"] = trace
            kwargs["callback"] = trace.output_callback(callback)
            entry["stream"] = original(*args, **kwargs)
            return entry["stream"]

        sd.OutputStream = construct
        try:
            yield
        finally:
            sd.OutputStream = original

    def poll(self):
        entry = self.active
        if not entry or not entry["stream"] or entry["stream"].closed:
            return
        if entry["trace"].problem:
            self.failure.record(entry["trace"].problem, entry["ordinal"])
        if len(entry["pairs"]) < 100:
            try:
                entry["pairs"].append(sample_clock(entry["stream"]))
            except Exception:
                # The job may close the stream concurrently with this optional clock sample.
                pass


def candidate_reference(source):
    from array import array

    from motedeck.audio_playback import EndpointPlaybackSink
    from motedeck.voice_pcm_gain import apply_gain

    class OfflineBuffer:
        def __init__(self):
            self.chunks = []

        def put(self, chunk):
            self.chunks.append(chunk.copy())
            return True

    sink = EndpointPlaybackSink("offline")
    sink._stream = object()
    sink._output_buffer = buffer = OfflineBuffer()
    sink._output_sample_rate_hz, sink._output_channels = RATE, 2
    for offset in range(0, len(source), 320):
        chunk = array("h", source[offset:offset + 320].tolist())
        sink.write(apply_gain(chunk, 1.0))
    return np.concatenate(buffer.chunks, axis=0)


def check_pair(target, reference, cable, *, rate=RATE):
    """Cable is already restricted to this generation's QPC-bracketed interval."""
    if target.shape != reference.shape:
        return {"status": "TARGET_COVERAGE"}
    difference = np.abs(target.astype(np.int32) - reference.astype(np.int32))
    if np.any(difference > 1):
        return {"status": "SOURCE_RENDER_MISMATCH", "frames_over_one_lsb": int(np.any(difference > 1, axis=1).sum())}
    if len(cable) < len(target):
        return {"status": "CABLE_COVERAGE"}
    informative = np.flatnonzero(np.max(np.abs(target[:rate].astype(np.int32)), axis=1) > 64)
    if not len(informative):
        return {"status": "UNIDENTIFIABLE_SOURCE"}
    offset = int(informative[0])
    anchor = target[offset:offset + 192].astype(np.int32)
    # The window limits anchor starts. A valid anchor may extend past it.
    candidates = cable[offset:offset + rate]
    beginnings = [int(i) for i in np.flatnonzero(np.all(np.abs(candidates - anchor[0]) <= 1, axis=1))
                  if i + len(target) <= len(cable)
                  and np.all(np.abs(cable[offset + i:offset + i + len(anchor)] - anchor) <= 1)]
    if len(beginnings) != 1:
        return {"status": "CABLE_ONSET_NOT_UNIQUE", "matches": len(beginnings)}
    return compare_single_insertion(target, cable, beginnings[0]) | {"cable_local_offset": beginnings[0]}


def generation_pair(render_path, cable_directory, phase, reference):
    """Associate by product job identity and same-machine callback time before matching PCM."""
    path = Path(render_path)
    owner = json.loads(path.with_suffix(".seal").read_text())
    if owner["job"] != phase["job"] or owner["ordinal"] != phase["ordinal"]:
        return {"status": "WRONG_GENERATION"}
    meta, rows, samples = _read_capture(path, "render")
    if meta["rate_hz"] != RATE or meta["channels"] != 2:
        return {"status": "RENDER_FORMAT"}
    target_rows = [row for row in rows if row.target_frames]
    if not target_rows:
        return {"status": "TARGET_COVERAGE"}
    first, tail = target_rows[0], target_rows[-1]
    receipt = meta.get("confirmed_tail")
    confirmation_required = meta.get("tail_confirmation_required", False)
    if not normal_render_stop(rows[-1], RATE, receipt, samples, confirmation_required=confirmation_required):
        return {"status": "RENDER_TERMINAL"}
    # With deferred confirmation the last target callback may precede wire END.
    last_end = tail.start_ns if receipt is None else receipt["deadline_ns"]
    if not phase["begin_ns"] <= owner["started_ns"] <= first.start_ns < phase["end_ns"] <= last_end:
        return {"status": "WRONG_PHASE"}
    target = np.concatenate([samples[r.offset:r.offset + r.target_frames] for r in target_rows])
    # The independent callback clocks use host QPC. Bound the acoustic identity window
    # before correlating. A preceding identical sentence must never qualify.
    low = max(first.start_ns - 100_000_000, phase["begin_ns"])
    high = tail.start_ns + 450_000_000
    slices = []
    start = previous = None
    for seal in sorted(Path(cable_directory).glob("cable-*.seal")):
        info = json.loads(seal.read_text())
        if info["last_ns"] < low or info["first_ns"] > high:
            continue
        cable_meta, blocks, pcm = _read_capture(seal, "cable")
        if cable_meta["rate_hz"] != RATE or cable_meta["channels"] != 2:
            return {"status": "CABLE_FORMAT"}
        for row in blocks:
            if low <= row.start_ns <= high:
                position = info["global_frame"] + row.offset
                if previous is not None and position != previous:
                    return {"status": "CABLE_FRAME_DISCONTINUITY"}
                if start is None:
                    start = position
                previous = position + row.frames
                slices.append(pcm[row.offset:row.offset + row.frames])
    if not slices:
        return {"status": "CABLE_COVERAGE"}
    result = check_pair(target, reference, np.concatenate(slices))
    if "cable_local_offset" in result:
        result["cable_global_target_start"] = start + result["cable_local_offset"]
    return result | {"render_first_ns": first.start_ns, "render_last_ns": tail.start_ns,
                     "cable_search_ns": [low, high], "cable_global_slice": [start, previous]}


def capture(directory):
    import sounddevice as sd

    path = Path(directory)
    apis = sd.query_hostapis()
    index, = [i for i, device in enumerate(sd.query_devices())
              if device["name"] == "CABLE Output (VB-Audio Virtual Cable)"
              and apis[device["hostapi"]]["name"] == "Windows WASAPI"
              and device["max_input_channels"] >= 2
              and device["default_samplerate"] == RATE]
    failure = FirstFailure()
    exporter = Exporter(path, failure)
    recorder = ContinuousCable(exporter, failure)
    stream = None
    try:
        stream = sd.RawInputStream(device=index, samplerate=RATE, channels=2, dtype="int16",
                                   callback=recorder.callback)
        with stream:
            deadline = time.monotonic() + 400
            while not recorder.trace.count and time.monotonic() < deadline - 398:
                time.sleep(.01)
            if not recorder.trace.count:
                failure.record("cable_callback_not_ready")
            else:
                (path / "cable-ready").touch(exist_ok=False)
            while not failure.first and not (path / "stop-cable").exists():
                if time.monotonic() > deadline:
                    failure.record("cable_deadline")
                    break
                trace, pairs = recorder.trace, recorder.pairs
                bracket = sample_clock(stream)
                if recorder.trace is trace and len(pairs) < 16:
                    pairs.append(bracket)
                for _ in range(10):
                    if failure.first or (path / "stop-cable").exists():
                        break
                    time.sleep(.02)
    except Exception as error:
        failure.record(f"cable_{type(error).__name__}")
    finally:
        if stream is None or stream.closed:
            recorder.stop_after_close()
        else:
            failure.record("cable_stream_not_closed")
        exporter.close()
        (path / "cable-result.json").write_text(json.dumps(
            {"failure": failure.first, "export_peak": exporter.peak,
             "sealed": recorder.index, "saved": exporter.saved, "frames": recorder.total}))
    return int(failure.first is not None)


if __name__ == "__main__":
    import sys
    raise SystemExit(capture(sys.argv[1]))
