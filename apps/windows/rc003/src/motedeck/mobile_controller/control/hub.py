"""The one control service in this process, shared by the phone window and RC003."""

from __future__ import annotations

_current = None


def publish(service) -> None:
    global _current
    _current = service


def clear(service) -> None:
    global _current
    if _current is service:
        _current = None


def current():
    return _current
