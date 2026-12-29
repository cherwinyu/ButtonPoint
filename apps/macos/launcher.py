#!/usr/bin/env python3
"""Standalone PyInstaller entrypoint for the packaged macOS ButtonPoint.app.

Lives outside ``buttonpoint_macos`` so PyInstaller freezes it as a top-level
script while all modules inside ``buttonpoint_macos`` and ``motedeck`` keep
normal package imports.
"""

from __future__ import annotations

from buttonpoint_macos.macos_app import main

if __name__ == "__main__":
    raise SystemExit(main())
