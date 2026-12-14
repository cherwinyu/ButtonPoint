"""Manual Windows probe for one render mute callback.

Run from ``apps/windows/rc003`` after the Windows build has produced
``playback_unmute_sink.dll``:

    python probe/playback_unmute_event_probe.py
    python probe/playback_unmute_event_probe.py --restore-once

The process enumerates render sessions once, registers callbacks, and waits
until one mute notification arrives or the console is interrupted. It does not
poll. ``--restore-once`` performs one ``SetMute(false)`` after that event.
Default mode only prints the event.

Exit 2 on a non-Windows host is a skip, not a pass. Exit 0 means a callback was
observed on this machine. This file is not started by the application.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--restore-once",
        action="store_true",
        help="after one observed mute edge, call SetMute(false) once",
    )
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("SKIPPED: playback unmute probe requires Windows.")
        print("This exit is not a WASAPI pass and does not certify the Win64 ABI.")
        return 2
    from motedeck import playback_unmute_guard as guard
    from motedeck import voice_playback_session_windows as audio

    if guard.sink_library_path() is None:
        print("SKIPPED: playback_unmute_sink.dll is not beside the package or in build/.")
        print("Compile it with the Windows build before treating this probe as runnable.")
        return 3
    subscription = audio.RenderSubscription()
    sink = None
    try:
        subscription.open()
        eligible = []
        print("render sessions:")
        for reading in subscription.readings:
            image = audio.process_image_name(reading.pid)
            reason = guard.baseline_block(guard.ObservedSession(
                key=reading.key,
                pid=reading.pid,
                image=image,
                state=reading.state,
                muted=reading.muted,
                volume=reading.volume,
                system_sounds=reading.system_sounds,
            ))
            note = ""
            if image.casefold() in guard.UNVERIFIED_MEETING_IMAGES:
                note = " meeting-candidate-unverified"
            print(
                f"  image={image or '?'} pid={reading.pid} state={reading.state} "
                f"muted={reading.muted} volume={reading.volume:.3f} "
                f"baseline={reason or 'eligible'}{note}"
            )
            if reason is None:
                eligible.append((reading, image))
        if not eligible:
            print("no eligible baseline session; not waiting")
            return 4
        wake = guard._Win32Wake()
        sink = guard.NativeSink(len(eligible), wake.handle)
        for index, (reading, _image) in enumerate(eligible):
            subscription.register(reading.key, sink.slot_pointer(index))
            sink.set_generation(index, 1)
        print("waiting for one OnSimpleVolumeChanged mute; interrupt to stop")
        while True:
            wake.wait()
            handled = False
            for index, (reading, image) in enumerate(eligible):
                if sink.take_dead(index):
                    print(f"disconnected image={image} pid={reading.pid}")
                if not sink.take_pending(index):
                    continue
                current = subscription.read(reading.key)
                print(
                    f"event image={image} pid={reading.pid} "
                    f"muted={getattr(current, 'muted', None)} "
                    f"volume={getattr(current, 'volume', None)}"
                )
                if args.restore_once and current is not None and current.muted:
                    ok = subscription.unmute(reading.key, guard.PLAYBACK_UNMUTE_CONTEXT)
                    print(f"restore-once readback_clear={ok}")
                handled = True
            if handled:
                return 0
    except KeyboardInterrupt:
        print("interrupted")
        return 5
    finally:
        if sink is not None:
            leaked = sink.destroy()
            if leaked:
                print("callback sink leaked because a callback was still inside it")
        subscription.close()


if __name__ == "__main__":
    raise SystemExit(main())
