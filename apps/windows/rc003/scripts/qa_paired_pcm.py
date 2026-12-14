"""Private QA probe for one session. Product code does not load this module."""

from __future__ import annotations

import hashlib
import json
import math
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

import numpy as np


class Block(NamedTuple):
    offset: int
    frames: int
    target_offset: int
    target_frames: int
    start_ns: int
    render_end_ns: int
    adc_time: float
    current_time: float
    dac_time: float
    flags: int
    outcome: str
    started: bool
    eof: bool
    cancelled: bool
    gap: bool


TAIL_FIELDS = ("written_position", "target_frames", "padding_frames",
               "deadline_ns", "verified_end_ns", "drain_confirmed_ns")


def normal_render_stop(row, rate, receipt, pcm, *, confirmation_required=False):
    if row is None or row.outcome != "CallbackStop" or row.cancelled or row.gap:
        return False
    if row.eof and not confirmation_required and receipt is None:
        return True
    # Preserve the callback's original EOF bit. This second form of normal
    # ending requires a separate, same-ring receipt produced by successful drain.
    if rate <= 0 or not isinstance(receipt, dict) or any(type(receipt.get(k)) is not int for k in TAIL_FIELDS):
        return False
    position, target, padding, deadline, verified, drained = (receipt[k] for k in TAIL_FIELDS)
    period = row.frames * 1_000_000_000 // rate
    return (row.started and 0 < target == row.target_frames < row.frames
            and padding == row.frames - target and position == row.target_offset + target
            and row.start_ns <= deadline - period <= row.render_end_ns
            and 0 < verified <= deadline and drained >= max(verified, row.render_end_ns)
            and 0 <= row.offset <= len(pcm) - row.frames
            and not np.any(pcm[row.offset + target:row.offset + row.frames]))


class PcmTrace:
    """One callback writer. Inspect and export only after its stream stops."""

    def __init__(self, session, direction, rate, channels, dtype, *, seconds=20, max_blocks=4096):
        if not session or direction not in {"render", "cable"}:
            raise ValueError("expected a session and a render or cable boundary")
        self.session, self.direction = session, direction
        self.rate, self.channels, self.dtype = rate, channels, np.dtype(dtype)
        self.frame_bytes = channels * self.dtype.itemsize
        self.storage = bytearray(int(rate * seconds) * self.frame_bytes)
        self.data = memoryview(self.storage)
        self.blocks = [None] * max_blocks
        self.probe_ns = [0] * max_blocks
        self.count = self.frames = self.seen = 0
        self.problem = None
        self.rejected_block = None
        self._render_ring = None

    def _copy(self, pcm, frames, when, status, start_ns, render_end_ns, *,
              target_offset=-1, target_frames=0, outcome="returned",
              started=False, eof=False, cancelled=False, gap=False):
        flags = (status.input_underflow | status.input_overflow << 1
                 | status.output_underflow << 2 | status.output_overflow << 3
                 | status.priming_output << 4)
        row = Block(self.seen, frames, target_offset, target_frames, start_ns, render_end_ns,
                    when.inputBufferAdcTime, when.currentTime, when.outputBufferDacTime, flags,
                    outcome, started, eof, cancelled, gap)
        self.seen += frames
        if self.problem is not None:
            return
        raw = memoryview(pcm).cast("B")
        end = self.seen * self.frame_bytes
        if len(raw) != frames * self.frame_bytes:
            self.problem = "callback_size_mismatch"
        elif end > len(self.data) or self.count == len(self.blocks):
            self.problem = "capacity_exceeded"
        else:
            self.data[self.frames * self.frame_bytes:end] = raw
            self.blocks[self.count] = row
            self.frames = self.seen
            self.probe_ns[self.count] = time.perf_counter_ns() - render_end_ns
            self.count += 1
            return
        self.rejected_block = row

    def record(self, pcm, frames, when, status, start_ns, render_end_ns, **fields):
        try:
            self._copy(pcm, frames, when, status, start_ns, render_end_ns, **fields)
        except Exception:
            # A probe error must neither replace a real abort nor change what the driver gets.
            self.problem = self.problem or "probe_error"

    def input_callback(self, pcm, frames, when, status):
        now = time.perf_counter_ns()
        self.record(pcm, frames, when, status, now, now)

    def output_callback(self, render):
        ring = render.__self__
        self._render_ring = ring

        def callback(pcm, frames, when, status):
            start_ns = time.perf_counter_ns()
            target_offset = ring.played
            outcome = "returned"
            try:
                render(pcm, frames, when, status)
            except ring.finished_error:
                outcome = "CallbackStop"
                raise
            except ring.abort_error:
                outcome = "CallbackAbort"
                raise
            except BaseException:
                outcome = "exception"
                raise
            finally:
                end_ns = time.perf_counter_ns()
                self.record(pcm, frames, when, status, start_ns, end_ns,
                            target_offset=target_offset, target_frames=ring.played - target_offset,
                            outcome=outcome, started=ring.started, eof=ring.eof,
                            cancelled=ring.cancelled, gap=ring.gap)

        return callback

    def pcm(self):
        return np.frombuffer(self.data[:self.frames * self.frame_bytes], dtype=self.dtype).reshape(
            self.frames, self.channels)

    @property
    def tail_confirmation_required(self):
        # EOF can change between render() returning and the probe reading it.
        return bool(getattr(self._render_ring, "tail_frames", 0))

    def confirmed_tail(self):
        ring = self._render_ring
        receipt = getattr(ring, "confirmed_tail", None)
        if receipt is None or ring.cancelled or ring.gap:
            return None
        return dict(zip(TAIL_FIELDS, receipt, strict=True))

    def target(self, expected_frames):
        """Return submitted target frames; Stop includes its short EOF batch."""
        problems = self.coverage_problems()
        pieces = []
        target_frames = 0
        rows = self.blocks[:self.count]
        if not rows or not normal_render_stop(
                rows[-1], self.rate, self.confirmed_tail(), self.pcm(),
                confirmation_required=self.tail_confirmation_required):
            problems.append("missing_normal_eof")
        for row in rows:
            if row is None:
                break
            if row.outcome not in {"returned", "CallbackStop"}:
                problems.append("aborted_or_exception")
                break
            if row.target_offset != target_frames or not 0 <= row.target_frames <= row.frames:
                problems.append("target_discontinuity")
                break
            if row.target_frames:
                pieces.append(self.pcm()[row.offset:row.offset + row.target_frames])
                target_frames += row.target_frames
            elif pieces and row.outcome != "CallbackStop":
                problems.append("zero_target_within_render")
        if target_frames != expected_frames:
            problems.append("target_coverage")
        return (np.concatenate(pieces) if pieces else self.pcm()[:0]), problems

    def coverage_problems(self):
        problems = [self.problem] if self.problem else []
        cursor = 0
        for row in self.blocks[:self.count]:
            if row is None or row.offset != cursor:
                problems.append("missing_or_reordered_block")
                break
            if row.flags & 15:
                problems.append("portaudio_status")
            cursor += row.frames
        if cursor != self.frames or self.frames != self.seen or not self.count:
            problems.append("frame_coverage")
        return sorted(set(problems))

    def target_coverage(self, expected_frames):
        _, problems = self.target(expected_frames)
        return sorted(set(problems))

    def export(self, path, *, stream_closed, clock_samples, expected_target_frames=None):
        if not stream_closed:
            raise RuntimeError("stream closure must be confirmed before export")
        self._export(path, clock_samples, expected_target_frames)

    def _export(self, path, clock_samples, expected_target_frames=None):
        # A continuous input recorder may export a detached, immutable segment while
        # the stream writes exclusively to its next segment.
        path = Path(path)
        with path.with_suffix(".pcm").open("xb") as out:
            out.write(self.data[:self.frames * self.frame_bytes])
        costs = sorted(self.probe_ns[:self.count])
        problems = self.coverage_problems()
        if expected_target_frames is not None:
            problems = self.target_coverage(expected_target_frames)
        with path.with_suffix(".json").open("x", encoding="utf-8") as out:
            json.dump({
                "session": self.session, "boundary": self.direction,
                "rate_hz": self.rate, "channels": self.channels, "dtype": self.dtype.str,
                "capacity_bytes": len(self.data), "block_capacity": len(self.blocks),
                "frames": self.frames, "frames_seen": self.seen,
                "coverage": "INCOMPLETE" if problems else "CAPTURED",
                "coverage_problems": problems, "rejected_block": self.rejected_block,
                "copy_p95_ns": costs[math.ceil(.95 * len(costs)) - 1] if costs else None,
                "copy_max_ns": costs[-1] if costs else None,
                "pcm_sha256": hashlib.sha256(self.data[:self.frames * self.frame_bytes]).hexdigest(),
                "block_fields": Block._fields, "blocks": self.blocks[:self.count],
                "tail_confirmation_required": self.tail_confirmation_required,
                "confirmed_tail": self.confirmed_tail(),
                "qpc_stream_pairs": clock_samples, "clock": clock_summary(clock_samples),
            }, out, indent=2)


def sample_clock(stream):
    """Call from the control thread. Query duration bounds the sample bracket."""
    before = time.perf_counter_ns()
    seconds = stream.time
    return before, seconds, time.perf_counter_ns()


def clock_summary(pairs):
    good = [(a, sec, b) for a, sec, b in pairs if b - a <= 2_000_000 and math.isfinite(sec)]
    if len(good) < 3 or good[-1][1] - good[0][1] < 1:
        return {"status": "INCOMPLETE", "accepted_pairs": len(good)}
    lower = [a - sec * 1e9 for a, sec, _ in good]
    upper = [b - sec * 1e9 for _, sec, b in good]
    return {
        "status": "BRACKETED" if max(lower) <= min(upper) else "OFFSET_NOT_CONSTANT_IN_BRACKETS",
        "accepted_pairs": len(good), "stream_range_s": [good[0][1], good[-1][1]],
        "observed_offset_envelope_ns": [min(lower), max(upper)],
        "max_query_bracket_ns": max(b - a for a, _, b in good),
    }


class RenderProbe:
    """Wrap the normal callback factory in a dedicated QA host process only."""

    def __init__(self, session):
        self.session = session
        self.trace = self.stream = None
        self.pairs = []
        self.clock_errors = 0
        self.multiple_streams = False
        self._after_ns = 0

    @contextmanager
    def intercept(self, sounddevice):
        from motedeck.audio_pcm_output_buffer import PcmOutputBuffer

        original = sounddevice.OutputStream

        def output_stream(*args, **kwargs):
            render = kwargs.get("callback")
            if isinstance(getattr(render, "__self__", None), PcmOutputBuffer):
                if self.trace is not None:
                    self.multiple_streams = True
                    return original(*args, **kwargs)
                if sounddevice.query_devices(kwargs["device"])["name"] != "CABLE Input (VB-Audio Virtual Cable)":
                    raise ValueError("the QA render probe requires the explicit VB-CABLE endpoint")
                self.trace = PcmTrace(self.session, "render", kwargs["samplerate"],
                                      kwargs["channels"], kwargs["dtype"])
                kwargs["callback"] = self.trace.output_callback(render)
                self.stream = original(*args, **kwargs)
                return self.stream
            return original(*args, **kwargs)

        sounddevice.OutputStream = output_stream
        try:
            yield
        finally:
            sounddevice.OutputStream = original

    def poll(self):
        stream = self.stream
        if stream is None or stream.closed or len(self.pairs) >= 40:
            return
        now = time.perf_counter_ns()
        if now >= self._after_ns:
            self._after_ns = now + 400_000_000
            try:
                self.pairs.append(sample_clock(stream))
            except Exception:
                self.clock_errors += 1


def capture_cable(session, directory):
    """Arm immediately before the single trial; stop via marker after its tail."""
    import sounddevice as sd

    directory = Path(directory)
    apis = sd.query_hostapis()
    matches = [
        (index, item) for index, item in enumerate(sd.query_devices())
        if item["name"] == "CABLE Output (VB-Audio Virtual Cable)"
        and apis[item["hostapi"]]["name"] == "Windows WASAPI"
        and item["max_input_channels"] >= 2
    ]
    if len(matches) != 1:
        raise RuntimeError("expected one stereo WASAPI VB-CABLE input")
    index, device = matches[0]
    rate = int(device["default_samplerate"])
    trace = PcmTrace(session, "cable", rate, 2, "int16")
    pairs = []
    stream = sd.RawInputStream(device=index, samplerate=rate, channels=2, dtype="int16",
                               callback=trace.input_callback)
    try:
        stream.start()
        until = time.monotonic() + 20
        while not trace.count and time.monotonic() < until - 18:
            time.sleep(.01)
        if not trace.count:
            trace.problem = trace.problem or "callback_never_started"
            raise RuntimeError("no VB-CABLE input callback during preflight")
        (directory / "cable-ready").touch(exist_ok=False)
        stop = directory / "stop-cable"
        while not stop.exists() and time.monotonic() < until:
            pairs.append(sample_clock(stream))
            for _ in range(40):
                if stop.exists() or time.monotonic() >= until:
                    break
                time.sleep(.01)
        if not stop.exists():
            trace.problem = trace.problem or "capture_deadline"
    finally:
        # Closing the stream precedes every export, including failure paths.
        stream.close()
        trace.export(directory / "cable", stream_closed=stream.closed, clock_samples=pairs)


def compare_single_insertion(render, cable, start, *, tolerance=1, max_insert=1440):
    """Compare both channels and preserve a possible insertion; never trim in-place.

    Input onset must already be uniquely aligned. Report ambiguity if a silent region
    admits several splice positions or the input cannot cover the remaining target.
    """
    if render.ndim != 2 or cable.ndim != 2 or render.shape[1] != cable.shape[1]:
        raise ValueError("channel layouts must agree")
    if not len(render) or start < 0 or len(cable) < start + len(render):
        return {"status": "INCOMPLETE", "reason": "target_coverage"}
    target = render.astype(np.int32)
    # Widen integer PCM for subtraction; keep fractional PCM units from native floats.
    recorded = cable[start:].astype(np.result_type(cable.dtype, np.int32), copy=False)
    equal = np.all(np.abs(target - recorded[:len(target)]) <= tolerance, axis=1)
    if equal.all():
        return {"status": "CONTINUOUS", "matched_frames": len(target)}
    first = int(np.flatnonzero(~equal)[0])
    latest_shift = min(max_insert, len(recorded) - len(target))
    anchor_length = min(192, len(target) - first)
    matches = []
    # Check a small anchor before comparing the full suffix for a candidate shift.
    for shift in range(1, latest_shift + 1):
        at = first + shift
        if np.any(np.abs(target[first:first + anchor_length] - recorded[at:at + anchor_length]) > tolerance):
            continue
        if np.any(np.abs(target[first:] - recorded[at:len(target) + shift]) > tolerance):
            continue
        earliest = first
        while earliest and np.all(np.abs(recorded[earliest - 1 + shift] - target[earliest - 1]) <= tolerance):
            earliest -= 1
        segment = recorded[first:at]
        matches.append({"frames": shift, "splice_frame_range": [earliest, first],
                        "insert_peak": np.abs(segment).max().item()})
    return {"status": "INSERTION" if len(matches) == 1 else "INCOMPLETE" if matches else "DIFFERENT",
            "first_mismatch_frame": first, "matches": matches}


def _read_capture(path, boundary):
    path = Path(path)
    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    pcm = path.with_suffix(".pcm").read_bytes()
    if meta["boundary"] != boundary or hashlib.sha256(pcm).hexdigest() != meta["pcm_sha256"]:
        raise ValueError("boundary or PCM identity mismatch")
    if meta["dtype"] != "<i2":
        raise ValueError("sample comparison requires matched native int16 captures")
    samples = np.frombuffer(pcm, dtype="<i2").reshape(-1, meta["channels"])
    if len(samples) != meta["frames"] or meta["coverage"] != "CAPTURED":
        raise ValueError("capture did not cover the declared frames")
    cursor = 0
    rows = []
    for values in meta["blocks"]:
        row = Block(*values)
        if row.offset != cursor or row.flags & 15:
            raise ValueError("missing callback frames or driver status flags")
        cursor += row.frames
        rows.append(row)
    if cursor != len(samples):
        raise ValueError("callback frames do not span PCM")
    return meta, rows, samples


def analyze(render_path, cable_path, expected_frames):
    """Check paired exports; keep unknown or ambiguous alignment explicit."""
    try:
        render, rows, output = _read_capture(render_path, "render")
        cable, input_rows, recording = _read_capture(cable_path, "cable")
        if render["session"] != cable["session"] or any(
                render[key] != cable[key] for key in ("rate_hz", "channels", "dtype")):
            raise ValueError("wrong session or incompatible PCM format")
        if not rows or not input_rows or not normal_render_stop(
                rows[-1], render["rate_hz"], render.get("confirmed_tail"), output,
                confirmation_required=render.get("tail_confirmation_required", False)):
            raise ValueError("normal render EOF or input blocks missing")
        if input_rows[0].start_ns >= rows[0].start_ns or input_rows[-1].start_ns <= rows[-1].start_ns:
            raise ValueError("VB-CABLE capture did not bracket render callbacks")
        parts = []
        count = 0
        for row in rows:
            if (row.outcome not in {"returned", "CallbackStop"} or row.target_offset != count
                    or not 0 <= row.target_frames <= row.frames):
                raise ValueError("invalid render target or abort")
            if row.target_frames:
                end = row.offset + row.target_frames
                parts.append(output[row.offset:end])
                count += row.target_frames
            elif parts and row.outcome != "CallbackStop":
                raise ValueError("zero target during active render")
        if count != expected_frames:
            raise ValueError("render target did not span the fixed source")
        target = np.concatenate(parts)
        rate = render["rate_hz"]
        # Match the initial informative block. Refuse to infer alignment from an ambiguous
        # leading waveform or to discard a gap within the block to make it fit.
        informative = np.flatnonzero(np.max(np.abs(target[:rate].astype(np.int32)), axis=1) > 64)
        if not len(informative):
            raise ValueError("no identifiable onset in first second")
        at = int(informative[0])
        anchor = target[at:at + 192].astype(np.int32)
        search = recording[at:min(len(recording), rate * 8)].astype(np.int32)
        candidates = np.flatnonzero(np.all(np.abs(search - anchor[0]) <= 1, axis=1))
        aligned = [int(i) for i in candidates if i + len(anchor) <= len(search)
                   and np.all(np.abs(search[i:i + len(anchor)] - anchor) <= 1)]
        if len(aligned) != 1:
            raise ValueError("onset did not uniquely align")
        start = aligned[0]
        if not start or len(recording) - start <= count:
            raise ValueError("recording has no lead or tail around target")
        result = compare_single_insertion(target, recording, start)
        result.update(render_target_frames=count, cable_frames=len(recording), target_start_in_capture=start,
                      render_target_sha256=hashlib.sha256(target.tobytes()).hexdigest(),
                      session=render["session"])
        return result
    except (OSError, TypeError, ValueError, KeyError, IndexError) as error:
        return {"status": "INCOMPLETE", "reason": str(error)}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    capture = subcommands.add_parser("capture-cable")
    capture.add_argument("session")
    capture.add_argument("directory")
    compare = subcommands.add_parser("analyze")
    compare.add_argument("render")
    compare.add_argument("cable")
    compare.add_argument("--target-frames", type=int, required=True)
    args = parser.parse_args()
    if args.command == "capture-cable":
        capture_cable(args.session, args.directory)
    else:
        result = analyze(args.render, args.cable, args.target_frames)
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result["status"] == "CONTINUOUS" else 1)
