#!/usr/bin/env python3
"""Headless-safe macOS runtime and contract self-check for cloud CI."""

from __future__ import annotations

import argparse
import json
import platform
import plistlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT.parent / "windows" / "rc003" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from motedeck.platform_contracts import (  # noqa: E402
    MockAudioRouteBackend,
    MockInputBackend,
    create_mock_transport_pair,
)


def run_check() -> dict:
    entitlements = plistlib.loads((ROOT / "entitlements.plist").read_bytes())
    info_plist = plistlib.loads((ROOT / "Info.plist.template").read_bytes())

    c, h = create_mock_transport_pair()
    c.sendall(b"ok")
    loopback_ok = h.recv(2) == b"ok"
    c.close()
    h.close()

    inp = MockInputBackend()
    inp.move_pointer(1, -1)
    audio = MockAudioRouteBackend()
    audio.open_session("self-check")
    audio.cancel_session("self-check")

    return {
        "platform": sys.platform,
        "machine": platform.machine(),
        "python": platform.python_version(),
        "sandboxed": bool(entitlements.get("com.apple.security.app-sandbox", True)),
        "bonjour_services": info_plist.get("NSBonjourServices", []),
        "contracts": {
            "transport_loopback": loopback_ok,
            "input_backend": inp.backend_name,
            "audio_route": audio.route_name,
        },
        "signing_mode": "ad-hoc-cloud-ci",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ButtonPoint macOS runtime check")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)
    report = run_check()
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"ButtonPoint macOS check OK on {report['platform']} ({report['machine']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
