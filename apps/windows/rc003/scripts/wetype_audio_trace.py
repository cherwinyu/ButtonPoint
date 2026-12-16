"""Collect WeType WASAPI open/start results during ordinary remote use.

Run from an elevated terminal. The trace is limited to the current WeType PIDs.
Only the JSON report survives. No audio stream, keystrokes or settings are changed.
"""

from __future__ import annotations

import argparse
import ctypes as ct
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET


# Microsoft.Windows.Audio.Client, also present in Windows' built-in Audio profile.
AUDIO_PROVIDER = "6e7b1892-5288-5fe5-8f34-e3b0dc671fd2"
STAGES = {"AudioClientInitialize": "initialize", "AudioClientStart": "start",
          "FirstPacket": "first_packet", "AudioClientStop": "stop"}
ENDPOINT_ID = re.compile(r"\{0\.0\.(?P<flow>[01])\.[0-9a-f]+\}\.\{[0-9a-f-]+\}", re.I)
TRACE_SIZE_MB = 8
_U32 = ct.c_uint32
_U64 = ct.c_uint64
_GUID = ct.c_ubyte * 16


class _WnodeHeader(ct.Structure):
    _fields_ = [("buffer_size", _U32), ("provider_id", _U32),
                ("historical_context", _U64), ("timestamp", _U64),
                ("guid", _GUID), ("client_context", _U32), ("flags", _U32)]


class _TraceProperties(ct.Structure):
    _fields_ = [("wnode", _WnodeHeader), ("buffer_size", _U32),
                ("minimum_buffers", _U32), ("maximum_buffers", _U32),
                ("maximum_file_size", _U32), ("log_mode", _U32),
                ("flush_timer", _U32), ("enable_flags", _U32),
                ("age_limit", _U32), ("number_of_buffers", _U32),
                ("free_buffers", _U32), ("events_lost", _U32),
                ("buffers_written", _U32), ("log_buffers_lost", _U32),
                ("real_time_buffers_lost", _U32), ("logger_thread", ct.c_void_p),
                ("file_name_offset", _U32), ("logger_name_offset", _U32)]


class _Filter(ct.Structure):
    _fields_ = [("ptr", _U64), ("size", _U32), ("type", _U32)]


class _EnableParameters(ct.Structure):
    _fields_ = [("version", _U32), ("properties", _U32),
                ("control_flags", _U32), ("source_id", _GUID),
                ("filters", ct.POINTER(_Filter)), ("filter_count", _U32)]


def _collect(path: Path, pids: list[int], seconds: int) -> dict:
    if not 1 <= len(pids) <= 8:
        raise ValueError("Windows requires 1–8 WeType process IDs for the trace filter")
    api = ct.WinDLL("advapi32")
    api.StartTraceW.argtypes = (ct.POINTER(_U64), ct.c_wchar_p, ct.c_void_p)
    api.StartTraceW.restype = _U32
    api.EnableTraceEx2.argtypes = (_U64, ct.POINTER(_GUID), _U32, ct.c_ubyte,
                                  _U64, _U64, _U32, ct.POINTER(_EnableParameters))
    api.EnableTraceEx2.restype = _U32
    api.ControlTraceW.argtypes = (_U64, ct.c_wchar_p, ct.c_void_p, _U32)
    api.ControlTraceW.restype = _U32

    name = f"ButtonPoint-WeTypeAudio-{uuid.uuid4().hex}"
    name_bytes = (name + "\0").encode("utf-16-le")
    file_bytes = (str(path) + "\0").encode("utf-16-le")
    buffer = ct.create_string_buffer(ct.sizeof(_TraceProperties) + len(name_bytes) + len(file_bytes))
    props = _TraceProperties.from_buffer(buffer)
    props.wnode.buffer_size = len(buffer)
    props.wnode.flags = 0x20000  # WNODE_FLAG_TRACED_GUID
    props.wnode.guid = _GUID.from_buffer_copy(uuid.uuid4().bytes_le)
    props.wnode.client_context = 1  # QPC clock
    props.buffer_size = 32
    props.maximum_file_size = TRACE_SIZE_MB
    props.log_mode = 2  # EVENT_TRACE_FILE_MODE_CIRCULAR
    props.flush_timer = 1
    props.logger_name_offset = ct.sizeof(_TraceProperties)
    props.file_name_offset = props.logger_name_offset + len(name_bytes)
    ct.memmove(ct.addressof(buffer) + props.logger_name_offset, name_bytes, len(name_bytes))
    ct.memmove(ct.addressof(buffer) + props.file_name_offset, file_bytes, len(file_bytes))

    trace = _U64()
    error = api.StartTraceW(ct.byref(trace), name, buffer)
    if error:
        raise ct.WinError(error)
    try:
        pid_filter = (_U32 * len(pids))(*pids)
        descriptor = _Filter(ct.addressof(pid_filter), ct.sizeof(pid_filter), 0x80000004)
        parameters = _EnableParameters(version=2, filters=ct.pointer(descriptor), filter_count=1)
        provider = _GUID.from_buffer_copy(uuid.UUID(AUDIO_PROVIDER).bytes_le)
        error = api.EnableTraceEx2(trace, ct.byref(provider), 1, 5, 0, 0, 5000, ct.byref(parameters))
        if error:
            raise ct.WinError(error)
        started_at = datetime.now().astimezone().isoformat(timespec="milliseconds")
        print(f"WeType audio trace active for {seconds}s ({started_at})", flush=True)
        try:
            time.sleep(seconds)
        except KeyboardInterrupt:
            pass  # Stop and save the captured interval on Ctrl+C.
    finally:
        props.file_name_offset = 0
        error = api.ControlTraceW(trace, None, buffer, 1)  # EVENT_TRACE_CONTROL_STOP
        if error:
            raise OSError(f"Could not stop {name}: Windows error {error}")
    return {"started_at": started_at,
            "ended_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "events_lost": int(props.events_lost), "buffers_lost": int(props.log_buffers_lost),
            "circular_limit_reached": props.buffers_written * props.buffer_size >= TRACE_SIZE_MB * 1024}


def _elements(root: ET.Element) -> dict[str, ET.Element]:
    return {node.tag.rsplit("}", 1)[-1]: node for node in root}


def _number(value: str | None) -> int | None:
    try:
        value = (value or "").strip()
        return int(value, 16 if value.lower().startswith("0x") else 10)
    except ValueError:
        return None


def read_events(path: Path, processes: dict[int, str], cable_endpoint: str) -> list[dict]:
    """Decode tracerpt XML. Keep only stage, time, endpoint class and result."""
    raw = []
    with path.open("rb") as stream:
        for _, event in ET.iterparse(stream, events=("end",)):
            if event.tag.rsplit("}", 1)[-1] != "Event":
                continue
            parts = _elements(event)
            event.clear()
            if not {"System", "RenderingInfo", "EventData"} <= parts.keys():
                continue
            system = _elements(parts["System"])
            if not {"Provider", "Execution", "TimeCreated"} <= system.keys():
                continue
            if system["Provider"].get("Guid", "").strip("{}").lower() != AUDIO_PROVIDER:
                continue
            pid = _number(system["Execution"].get("ProcessID"))
            task = _elements(parts["RenderingInfo"]).get("Task")
            if pid not in processes or task is None or task.text not in STAGES:
                continue
            # tracerpt renders local wall time, but its offset can be a minute off.
            stamp = system["TimeCreated"].get("SystemTime", "")
            try:
                when = datetime.fromisoformat(stamp[:26]).astimezone()
            except ValueError:
                continue
            fields = {item.get("Name"): item.text for item in parts["EventData"]
                      if item.get("Name") in {"AudioClientGuidId", "EndpointId", "HResult"}}
            raw.append((when, pid, STAGES[task.text], fields))

    streams, events = {}, []
    for when, pid, stage, fields in sorted(raw, key=lambda row: row[0]):
        client_id = fields.get("AudioClientGuidId")
        key = (pid, client_id)
        if stage == "initialize":
            endpoint = ENDPOINT_ID.search(fields.get("EndpointId") or "")
            if endpoint is not None and endpoint["flow"] == "0":
                if client_id:
                    streams[key] = None
                continue  # Playback, not microphone input.
            kind = "unknown"
            if endpoint is not None:
                kind = "virtual_cable" if endpoint[0].casefold() == cable_endpoint.casefold() else "other_capture"
            ref = len(events) + 1
            if client_id:
                streams[key] = (kind, ref)
        else:
            stream = streams.get(key, ("unknown", None))
            if stream is None:
                continue  # Known playback session.
            kind, ref = stream  # An earlier initialization can be outside the trace.
        hr = _number(fields.get("HResult"))
        events.append({"time": when.isoformat(timespec="microseconds"), "process": processes[pid],
                       "stage": stage, "stream_ref": ref, "endpoint": kind,
                       "hresult": f"0x{hr & 0xffffffff:08X}" if hr is not None else None})
    return events


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New local JSON report path")
    parser.add_argument("--seconds", type=int, default=300, metavar="1..1800")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Windows is required")
    if not 1 <= args.seconds <= 1800:
        parser.error("trace duration must be between 1 and 1800 seconds")
    if args.out.exists() or not args.out.parent.is_dir():
        parser.error("report must be a new file in an existing directory")

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from motedeck.ime_capture_switch import list_ime_processes, resolve_cable_output

    processes = dict(list_ime_processes())
    cable = resolve_cable_output()
    with tempfile.TemporaryDirectory(prefix="buttonpoint-wetype-audio-") as directory:
        etl, xml = (Path(directory) / name for name in ("audio.etl", "audio.xml"))
        coverage = _collect(etl, list(processes), args.seconds)
        coverage["processes_changed"] = processes != dict(list_ime_processes())
        subprocess.run(["tracerpt.exe", str(etl), "-o", str(xml), "-of", "XML", "-y"],
                       check=True, stdout=subprocess.DEVNULL, timeout=30)
        events = read_events(xml, processes, cable.endpoint)
    with args.out.open("x", encoding="utf-8") as report:
        json.dump({"schema": 1, "provider": "Microsoft.Windows.Audio.Client",
                   "coverage": coverage, "events": events}, report, indent=2)
        report.write("\n")
    print(f"Saved {len(events)} WeType audio events to {args.out}")


if __name__ == "__main__":
    main()
