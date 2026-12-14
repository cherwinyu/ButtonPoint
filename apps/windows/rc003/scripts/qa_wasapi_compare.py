"""Compare PortAudio and native WASAPI recordings of the same QA generation."""

import ctypes as ct
from pathlib import Path

import numpy as np

from qa_paired_pcm import _read_capture
from qa_pcm_soak import RATE, check_pair

HEADER = b"seq\toffset\tframes\tposition\tqpc100\tflags\tread_before_ticks\trelease_after_ticks"


def portaudio_endpoint():
    import sounddevice as sd

    apis = sd.query_hostapis()
    index, = [i for i, device in enumerate(sd.query_devices())
              if device["name"] == "CABLE Output (VB-Audio Virtual Cable)"
              and apis[device["hostapi"]]["name"] == "Windows WASAPI"
              and device["max_input_channels"] >= 2 and device["default_samplerate"] == RATE]
    accessor = ct.CDLL(sd._libname).PaWasapi_GetIMMDevice
    accessor.argtypes = [ct.c_int, ct.POINTER(ct.c_void_p)]
    accessor.restype = ct.c_int
    device = ct.c_void_p()
    if accessor(index, ct.byref(device)) != 0 or not device:
        raise RuntimeError("PaWasapi_GetIMMDevice could not resolve the P endpoint")
    methods = ct.cast(device, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    get_id = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, ct.POINTER(ct.c_void_p))(methods[5])
    raw = ct.c_void_p()
    result = get_id(device, ct.byref(raw))
    if result != 0 or not raw:
        raise RuntimeError(f"IMMDevice::GetId HRESULT {result:#x}")
    try:
        return ct.wstring_at(raw)
    finally:
        free = ct.windll.ole32.CoTaskMemFree
        free.argtypes = [ct.c_void_p]
        free(raw)


def fields(path):
    return dict(line.split("\t", 1) for line in Path(path).read_text(encoding="utf-8").splitlines())


class NotReady(Exception):
    pass


def format_kind(metadata):
    if metadata["rate"] != "48000" or metadata["channels"] != "2":
        raise ValueError("unmatched native sample rate or channels")
    kind = metadata["encoding"]
    if (kind, metadata["frame_bytes"]) not in {("int16", "4"), ("float32", "8")}:
        raise ValueError("unqualified native format")
    return kind


def native_slice(directory, low, high, *, finished=False):
    """Use the original packet order and the same-host time bracket; never synthesize gaps."""
    path = Path(directory)
    meta = fields(path / "native-format.tsv")
    kind = format_kind(meta)
    frequency = int(meta["qpc_frequency"])
    raw_index = (path / "native-packets.tsv").read_bytes()
    complete = raw_index.rsplit(b"\n", 1)[0].splitlines()
    if not complete or complete[0] != HEADER:
        raise ValueError("missing native packet ledger")
    rows = [tuple(map(int, line.split())) for line in complete[1:]]
    if any(len(row) != 8 for row in rows):
        raise ValueError("malformed native packet row")
    if not rows or rows[-1][6] * 10**9 // frequency < high:
        if not finished:
            raise NotReady
        raise ValueError("native capture ends before required coverage")
    selected = []
    for row in rows:
        _, _, frames, _, qpc100, flags, before, _ = row
        host_ns = before * 10**9 // frequency
        at = host_ns if flags & 4 else qpc100 * 100
        if low - 30_000_000 <= at <= high + 20_000_000:
            if frames <= 0 or flags & ~2:
                raise ValueError(f"native packet flags or size invalid: {flags:#x}, {frames}")
            if not 0 <= host_ns - at <= 150_000_000:
                raise ValueError("native QPC cannot be related to local read clock")
            selected.append(row)
    if not selected or not (selected[0][4] * 100 <= low and selected[-1][4] * 100 >= high - 20_000_000):
        if not finished and selected and rows[-1][4] * 100 < high:
            raise NotReady
        raise ValueError("native target window is not bracketed")
    for a, b in zip(selected, selected[1:]):
        if (b[0] != a[0] + 1 or b[1] != a[1] + a[2] or b[3] != a[3] + a[2]
                or b[4] <= a[4]):
            raise ValueError("native sequence, device position or time discontinuity")
    start = selected[0][1]
    end = selected[-1][1] + selected[-1][2]
    stride = int(meta["frame_bytes"])
    with (path / "native.pcm").open("rb") as pcm:
        pcm.seek(start * stride)
        raw = pcm.read((end - start) * stride)
    if len(raw) != (end - start) * stride:
        raise ValueError("unpublished or truncated native PCM")
    result = np.frombuffer(raw, dtype="<i2" if kind == "int16" else "<f4").reshape(-1, 2)
    return result, {"first_packet": selected[0][0], "last_packet": selected[-1][0],
                    "capture_start_frame": start, "capture_end_frame": end,
                    "first_device_position": selected[0][3], "last_device_position": selected[-1][3],
                    "format": kind, "silent_packets": sum(bool(r[5] & 2) for r in selected)}


def float_pcm_units(audio):
    if not np.all(np.isfinite(audio)) or np.max(np.abs(audio), initial=0) > 1:
        raise ValueError("native float PCM is out of range or non-finite")
    return audio.astype(np.float64) * 32768


def native_pair(target, native):
    if native.dtype.kind != "f":
        return check_pair(target, target, native)
    units = float_pcm_units(native)
    result = check_pair(target, target, units)
    raw_match = result["status"] in {"CONTINUOUS", "INSERTION"}
    if not raw_match:
        no_onset = result["status"] == "CABLE_ONSET_NOT_UNIQUE" and result["matches"] == 0
        if result["status"] != "DIFFERENT" and not no_onset:
            return result
        # A rounded-only match can explain a rejected recording and quantify
        # its raw sample errors. It cannot qualify an onset or a splice.
        rounded = np.clip(np.rint(units), -32768, 32767).astype(np.int16)
        approximate = check_pair(target, target, rounded)
        if approximate["status"] not in {"CONTINUOUS", "INSERTION"}:
            return result
        result = approximate
    offset = result["cable_local_offset"]
    if result["status"] == "INSERTION":
        insertion, = result["matches"]
        splice = insertion["splice_frame_range"][1]
        after = offset + splice + insertion["frames"]
        observed = np.concatenate((units[offset:offset + splice], units[after:after + len(target) - splice]))
    else:
        observed = units[offset:offset + len(target)]
    errors = np.abs(observed - target)
    result["native_max_equivalent_lsb"] = float(np.max(errors))
    result["native_frames_over_equivalent_lsb"] = int(np.any(errors > 1, axis=1).sum())
    if not raw_match or result["native_frames_over_equivalent_lsb"]:
        result["status"] = "NATIVE_FLOAT_MISMATCH"
    return result


def classify(portaudio, native, target):
    if portaudio["status"] not in {"CONTINUOUS", "INSERTION"}:
        return "R_OR_P_UNCLASSIFIED"
    if native["status"] not in {"CONTINUOUS", "INSERTION"}:
        return "NATIVE_MEASUREMENT_INVALID"
    if portaudio["status"] == "CONTINUOUS":
        return "CONTINUOUS" if native["status"] == "CONTINUOUS" else "NATIVE_ONLY_INSERTION"
    if native["status"] == "CONTINUOUS":
        return "PORTAUDIO_ONLY_INSERTION"
    p, = portaudio["matches"]
    n, = native["matches"]
    p_start, p_end = p["splice_frame_range"]
    n_start, n_end = n["splice_frame_range"]
    if p["frames"] != n["frames"] or p_end < n_start or n_end < p_start:
        return "INSERTIONS_NOT_CORRELATED"
    # Each recording must identify the position independently.
    if (p_start == p_end == n_start == n_end and p_start >= 192 and len(target) - p_start >= 192
            and np.ptp(target[p_start - 192:p_start].astype(np.int32), axis=0).max() > 64
            and np.ptp(target[p_start:p_start + 192].astype(np.int32), axis=0).max() > 64):
        return "SHARED_CONTENT_INSERTION"
    return "DUAL_INSERTION_POSITION_UNCERTAIN"


def compare_native(render_path, portaudio, directory, *, finished=False):
    if "cable_search_ns" not in portaudio:
        return {"status": "R_OR_P_UNCLASSIFIED", "portaudio": portaudio}
    _, rows, samples = _read_capture(render_path, "render")
    target = np.concatenate([samples[row.offset:row.offset + row.target_frames]
                             for row in rows if row.target_frames])
    try:
        native, scope = native_slice(directory, *portaudio["cable_search_ns"], finished=finished)
        native = native_pair(target, native)
    except (ValueError, OSError, KeyError, OverflowError) as exc:
        return {"status": "NATIVE_MEASUREMENT_INVALID", "portaudio": portaudio, "reason": str(exc)}
    return {"status": classify(portaudio, native, target), "portaudio": portaudio,
            "native": native, "native_scope": scope}
