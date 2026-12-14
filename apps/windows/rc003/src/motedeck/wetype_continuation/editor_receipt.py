"""Text-free output receipts from the focused editor's own change metadata."""
from __future__ import annotations

# WeType commits the final text about 1-2 s after the native key-up.
RECEIPT_WINDOW = 3.


def capable(session):
    """Whether the editor can report a change at all."""
    if session is None:
        return False
    return bool(session.events.text_listening or session.events.composition_listening
                or session.length is not None)


def observed(session, since):
    """Evidence of an editor change at or after ``since``, or None."""
    if session is None or since is None:
        return None
    events = session.events
    with events.lock:
        changed, composing = events.changed_at, events.composing_at
    if (session.focus_changed_at or session.latest.unresolved
            or (composing >= since and changed <= composing)):
        return None
    if session.initial_length is not None and session.length <= session.initial_length:
        return None
    if changed >= since:
        return "editor_events"
    if session.length_changed_at >= since:
        return "editor_length"
    return None
