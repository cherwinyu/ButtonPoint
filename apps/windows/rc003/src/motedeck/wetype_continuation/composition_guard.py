"""Bounded, metadata-only UIA sampling for WeType wake decisions."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import logging
import os
import threading
import time

from ..voice_edit_diagnostics_worker import AsyncEditableProbe
from ..voice_host_diagnostics_windows import EditableLengthProbe, _make_text_change_handler
from .focus_recovery import clicked_edit

_SAMPLE_INTERVAL = .065
_MAX_AGE = .35
_LENGTH_INTERVAL = .5
_LENGTH_LIMIT = 100000
_GATE = threading.Lock()
# An Enter-family key commits or submits any IME composition in the editor.
SUBMIT_SETTLE_SECONDS = .15
# WeType finishes a voice composition within about two seconds of key-up.
STABLE_LENGTH_SECONDS = 4.
_log = logging.getLogger("motedeck.wetype_editor")


def editor_events_enabled():
    """CLICKPILOT_WETYPE_EDITOR_EVENTS=0 restores the ChatGPT-only subscription."""
    return os.environ.get("CLICKPILOT_WETYPE_EDITOR_EVENTS", "1") != "0"


class EditorEvents:
    """Metadata from the focused editor. Event payloads are never inspected."""
    def __init__(self):
        self.lock = threading.Lock()
        self.composing_at = self.changed_at = 0.
        self.enabled = False
        self.composition_listening = self.text_listening = False

    def composition(self, timestamp):
        with self.lock:
            self.composing_at = max(self.composing_at, timestamp)

    def text_changed(self, event, **fields):
        with self.lock:
            if event == "voice_editor_text_changed":
                self.changed_at = max(self.changed_at, fields["notification_monotonic_ms"] / 1000)
            else:
                self.enabled = False

    def settled(self, key_down, key_up, sampled_at):
        with self.lock:
            # Chromium reports ordinary text changes during composition as
            # well. Only a separate post-release edit after the last live
            # composition notification, followed by quiet, qualifies.
            return (self.enabled and key_down is not None and key_up is not None
                    and self.composing_at > key_down
                    and self.changed_at > max(key_up, self.composing_at + .1)
                    and sampled_at > self.changed_at + .25)

    def evidence(self):
        with self.lock:
            return f"live_composition_at={self.composing_at:.6f} text_changed_at={self.changed_at:.6f}"


class _EditorSubscription:
    def __init__(self, types, client, element, events):
        from comtypes import COMObject

        class Handler(COMObject):
            _com_interfaces_ = [types.IUIAutomationTextEditTextChangedEventHandler]

            def HandleTextEditTextChangedEvent(self, sender, change_type, event_strings):
                if change_type == 2:  # TextEditChangeType_Composition
                    events.composition(time.monotonic())

        self.client, self.element, self.events = client, element, events
        self.event_id = types.UIA_Text_TextChangedEventId
        self.text_handler = _make_text_change_handler(types.IUIAutomationEventHandler,
                                                     self.event_id, "", events.text_changed)
        self.composition_handler = Handler()
        self.text_added = self.composition_added = False
        self.scope = types.TreeScope_Element

    def start(self):
        # Editors may implement only one of the two notifications. Either one
        # still yields evidence; settled() requires both.
        try:
            self.client.AddTextEditTextChangedEventHandler(self.element, self.scope, 2, None,
                                                          self.composition_handler)
            self.composition_added = True
        except Exception:
            pass
        try:
            self.client.AddAutomationEventHandler(self.event_id, self.element, self.scope, None, self.text_handler)
            self.text_added = True
        except Exception:
            if not self.composition_added:
                raise
        with self.events.lock:
            self.events.enabled = True
            self.events.composition_listening = self.composition_added
            self.events.text_listening = self.text_added

    def close(self):
        with self.events.lock:
            self.events.enabled = False
        with self.text_handler.lock:
            self.text_handler.active = False
        try:
            if self.text_added:
                self.client.RemoveAutomationEventHandler(self.event_id, self.element, self.text_handler)
        finally:
            if self.composition_added:
                self.client.RemoveTextEditTextChangedEventHandler(self.element, self.composition_handler)


@dataclass(frozen=True, slots=True)
class Observation:
    state: str = "pending"
    started: float = 0.
    finished: float = 0.
    same_editor: bool = False
    seen_active: bool = False
    unresolved: bool = False


class CompositionSession:
    def __init__(self, sequence, target):
        self.sequence = sequence
        self.target = target
        self.click_point = None
        self.clicked_identity = None
        self.protected_input = False
        self.identity = None
        self.editor_changed = False
        self.native_down_at = self.released_at = None
        self.events = EditorEvents()
        self.seen_active = self.unresolved = False
        self.focus_changed_at = 0.
        self.submitted_at = None
        self.length = self.length_since = None
        self.initial_length = None
        self.length_changed_at = 0.
        self.capabilities_logged = False
        # A single immutable row publishes one coherent observation.
        self.latest = Observation()

    def publish(self, identity, state, started, finished, length=None):
        if self.identity is None and (state in ("active", "inactive", "unsupported", "query_failed")
                                      and identity is not None):
            self.identity = identity
        same = identity is not None and identity == self.identity
        self.protected_input |= state == "password_excluded"
        changed = self.protected_input or (identity is not None and self.identity is not None and not same)
        if self.clicked_identity is not None:
            # Password fields and failed queries can have no identity at all.
            # Never let a subsequent good sample revive a click authorization.
            changed |= (identity != self.clicked_identity or state not in ("active", "inactive", "unsupported")
                        or finished - started > _MAX_AGE)
        self.editor_changed |= changed  # A later return must not erase an observed editor switch.
        if same and finished - started <= _MAX_AGE:
            if state == "active":
                self.seen_active = self.unresolved = True
            elif state == "inactive" and self.released_at is not None and started > self.released_at:
                self.unresolved = False
        if same and length is not None and length != self.length:
            if self.length is None:
                self.initial_length = length
            else:
                self.length_changed_at = finished
            self.length, self.length_since = length, finished
        if changed or state in ("native_focus_changed", "focus_changed_during_query"):
            self.focus_changed_at = finished
        self.latest = Observation("editor_changed" if changed else state, started, finished,
                                  same, self.seen_active, self.unresolved)

    def submitted(self, timestamp):
        self.submitted_at = timestamp

    def click_current(self):
        sample = self.latest
        return (self.clicked_identity is not None and self.clicked_identity == self.identity
                and not self.editor_changed and sample.same_editor
                and time.monotonic() - sample.started <= _MAX_AGE)

    def retained_evidence(self, sampled_at, now=None):
        """Why an active range no longer belongs to live input, or None.

        Ordered by strength: separate editor notifications, an Enter-family key
        after key-up, then an unchanged length well past WeType's finalization.
        """
        if self.events.settled(self.native_down_at, self.released_at, sampled_at):
            return "events"
        released = self.released_at
        if released is None:
            return None
        with self.events.lock:
            composing = self.events.composing_at
        submit = self.submitted_at
        if (submit is not None and submit > released and sampled_at > submit + SUBMIT_SETTLE_SECONDS
                and composing <= submit):
            return "submit"
        now = time.monotonic() if now is None else now
        since = self.length_since
        if (since is not None and sampled_at > since and composing <= since
                and now - released >= STABLE_LENGTH_SECONDS and now - since >= STABLE_LENGTH_SECONDS):
            return "stable_length"
        return None

    def decision(self, *, sampled_after=None, allow_retained=False):
        sample = self.latest
        if sampled_after is None and not sample.unresolved:
            return None
        if sample.state in ("editor_changed", "native_focus_changed", "focus_changed_during_query"):
            return "previous_composition_focus_changed"
        fresh = time.monotonic() - sample.started <= _MAX_AGE
        # Windows Python 3.12 monotonic ticks can compare equal across a key
        # edge. Only a sample strictly after the boundary qualifies.
        after = max(self.released_at or 0., sampled_after or 0.)
        if sample.same_editor and fresh:
            if sample.state == "active":
                if allow_retained and self.retained_evidence(sample.started):
                    return None if sample.started > after else "previous_composition_uncertain"
                return "previous_composition_active"
            if sample.started > after and (sample.state == "inactive" or not sample.seen_active):
                return None
        return "previous_composition_uncertain"

    def retained_range_ready(self):
        return self.latest.state == "active" and self.decision(allow_retained=True) is None

    def matches(self, target, *, recent):
        sample = self.latest
        return self.target == target and (sample.unresolved or
            (recent and sample.state not in ("editor_changed", "native_focus_changed", "focus_changed_during_query")))

    def evidence(self):
        sample = self.latest
        target_ref = hashlib.sha256(repr(self.identity).encode()).hexdigest()[:16] if self.identity else "unknown"
        return (f"previous_segment={self.sequence} target_ref={target_ref} "
                f"composition_state={sample.state} sampled_at={sample.started:.6f} "
                f"sample_finished_at={sample.finished:.6f} previous_release_at={self.released_at or 0:.6f}")


class _CompositionProbe(EditableLengthProbe):
    def __init__(self, focus_target, query):
        super().__init__()
        self.focus_target = focus_target
        self.query = query
        self.subscription = None
        self.event_client = None
        self.subscription_checked = False
        self.event_cleanup_failed = False
        self.length_at = 0.
        self.length_value = None

    def reset(self):
        subscription, self.subscription = self.subscription, None
        self.subscription_checked = False
        self.length_at, self.length_value = 0., None
        if subscription is not None:
            try:
                subscription.close()
            except Exception:
                self.event_cleanup_failed = True
        super().reset()

    def _subscribe(self, session, element, identity):
        if self.subscription_checked or (session.identity is not None and session.identity != identity):
            return
        self.subscription_checked = True
        if self.event_cleanup_failed or not self.owns_com:
            return
        if not editor_events_enabled():
            from ..voice_playback_session_windows import process_image_name
            if process_image_name(session.target[1]).casefold() != "chatgpt.exe":
                return
        try:
            if self.event_client is None:
                from comtypes.client import CreateObject

                self.event_client = CreateObject("{E22AD333-B25F-460C-83D0-0581107395C9}",
                                                 interface=self.types.IUIAutomation3)
            # A paused worker may resume the same session. Bind callbacks
            # to a new ledger so changes missed while paused cannot revive old proof.
            events = EditorEvents()
            self.subscription = _EditorSubscription(self.types, self.event_client, element, events)
            self.subscription.start()
            session.events = events
        except Exception:
            # If modern UIA or either event is unavailable, retain the range
            # guard and retire any partial registration on the worker thread.
            self.reset()
            self.subscription_checked = True

    def close(self):
        self.reset()
        self.event_client = None
        super().close()

    def _observe(self, session, element, identity):
        if session.click_point is not None:
            if clicked_edit(self.client, element, self.types.IUIAutomationValuePattern, session.click_point):
                session.clicked_identity = identity
            session.click_point = None
        self._subscribe(session, element, identity)
        now = time.monotonic()
        if now - self.length_at >= _LENGTH_INTERVAL:
            self.length_at = now
            self.length_value = self._length(element)
            return self.length_value
        return None

    def _length(self, element):
        # Character count only; the text itself is never read.
        try:
            pattern = element.GetCurrentPattern(10014)  # UIA_TextPatternId
            if not pattern:
                return None
            text = pattern.QueryInterface(self.types.IUIAutomationTextPattern)
            span = text.DocumentRange.Clone()
            span.MoveEndpointByRange(1, span, 0)  # Collapse end to start.
            return int(span.MoveEndpointByUnit(1, 0, _LENGTH_LIMIT))  # End, Character.
        except Exception:
            return None

    def _log_capabilities(self, session, state, length):
        if session.capabilities_logged or state in ("native_focus_changed", "focus_changed_during_query",
                                                    "query_failed", "native_focus_unavailable"):
            return
        session.capabilities_logged = True
        try:
            from ..voice_playback_session_windows import process_image_name
            image = process_image_name(session.target[1]) or "unknown"
        except Exception:
            image = "unknown"
        events = session.events
        _log.info("wetype_editor_capabilities segment=%d image=%s composition=%s composition_events=%s "
                  "text_events=%s length=%s", session.sequence, image,
                  "supported" if state in ("active", "inactive") else state,
                  events.composition_listening, events.text_listening, length is not None)

    def sample(self, session):
        started = time.monotonic()
        identity, state, length = None, "native_focus_unavailable", None
        try:
            if self.focus_target() == session.target:
                if self.query is not None:
                    identity, state, *rest = self.query(session.target[1])
                    length = rest[0] if rest else None
                else:
                    lengths = []
                    identity, state = self.sample_composition(
                        session.target[1],
                        observe=lambda element, identity: lengths.append(self._observe(session, element, identity)))
                    length = lengths[-1] if lengths else None
                    self._log_capabilities(session, state, self.length_value)
                if self.focus_target() != session.target:
                    identity, state, length = None, "native_focus_changed", None
            else:
                state = "native_focus_changed"
        except Exception:
            identity, state, length = None, "query_failed", None
        session.publish(identity, state, started, time.monotonic(), length)
        return {}


class CompositionMonitor:
    def __init__(self, focus_target, *, query=None):
        self.session = None
        self.worker = AsyncEditableProbe(lambda: _CompositionProbe(focus_target, query),
                                         gate=_GATE, repeat_seconds=_SAMPLE_INTERVAL)

    def observe(self, session):
        if self.session is session:
            return
        self.session = session
        self.worker.reset()
        if session is not None and session.target is not None:
            self.worker.sample(session)

    def close(self):
        self.worker.close()
