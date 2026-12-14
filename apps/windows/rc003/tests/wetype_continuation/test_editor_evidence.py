"""Editor-agnostic evidence for retained WeType ranges and output receipts."""
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from motedeck import key_mapping
from motedeck.wetype_continuation import composition_guard as guard
from motedeck.wetype_continuation import editor_receipt
from motedeck.wetype_continuation.continuation import Continuation

EDITOR = (42, 1)
TARGET = (1, 2, 3)


def ms(seconds):
    return int(round(seconds * 1000))


def recorded_t3_code_session(*, events=True, submit=True):
    """Segment 33 of the 2026-11-30 11:49 T3 Code incident (monotonic seconds)."""
    session = guard.CompositionSession(33, TARGET)
    session.native_down_at = 513972.484
    session.released_at = 513985.968
    if events:
        session.events.enabled = True
        session.events.composition_listening = session.events.text_listening = True
        for at in (513972.9, 513980.0, 513985.640, 513986.031, 513986.375):
            session.events.composition(at)
        for at in (513986.171, 513986.187, 513986.234, 513986.390, 513986.421, 513986.656, 513988.500):
            session.events.text_changed("voice_editor_text_changed", notification_monotonic_ms=ms(at))
    if submit:
        session.submitted(513988.484)  # OK long press sent Shift+Enter
    session.publish(EDITOR, "active", 513989.109, 513989.110)
    return session


class RetainedRangeEvidenceTests(unittest.TestCase):
    def test_recorded_t3_code_timeline_proves_the_range_is_settled(self):
        now = 513989.15
        with patch.object(guard.time, "monotonic", return_value=now):
            session = recorded_t3_code_session()
            self.assertEqual(session.retained_evidence(513989.109, now), "events")
            self.assertIsNone(session.decision(allow_retained=True))
            self.assertEqual(session.decision(), "previous_composition_active")

            submit_only = recorded_t3_code_session(events=False)
            self.assertEqual(submit_only.retained_evidence(513989.109, now), "submit")
            self.assertIsNone(submit_only.decision(allow_retained=True))

            # 0.8.13 had neither proof in T3 Code, 3.1 s after key-up.
            neither = recorded_t3_code_session(events=False, submit=False)
            self.assertIsNone(neither.retained_evidence(513989.109, now))
            self.assertEqual(neither.decision(allow_retained=True), "previous_composition_active")

    def test_submit_requires_key_after_release_and_no_later_composition(self):
        session = guard.CompositionSession(1, TARGET)
        session.released_at = 10.
        session.submitted(9.5)
        self.assertIsNone(session.retained_evidence(11., 11.))
        session.submitted(10.4)
        self.assertIsNone(session.retained_evidence(10.5, 10.5))  # editor not yet settled
        self.assertEqual(session.retained_evidence(10.6, 10.6), "submit")
        session.events.composition(10.7)
        self.assertIsNone(session.retained_evidence(10.8, 10.8))

    def test_stable_length_needs_four_quiet_seconds_after_release(self):
        session = guard.CompositionSession(1, TARGET)
        session.released_at = 2.
        session.publish(EDITOR, "active", 1., 1.01, length=10)
        session.publish(EDITOR, "active", 3., 3.01, length=10)
        self.assertIsNone(session.retained_evidence(5.9, 5.9))
        self.assertEqual(session.retained_evidence(6.1, 6.1), "stable_length")
        session.publish(EDITOR, "active", 6.2, 6.21, length=14)
        self.assertEqual(session.length_changed_at, 6.21)
        self.assertIsNone(session.retained_evidence(6.3, 6.3))
        self.assertEqual(session.retained_evidence(10.3, 10.3), "stable_length")
        session.events.composition(10.4)
        self.assertIsNone(session.retained_evidence(10.5, 10.5))

    def test_length_from_another_editor_is_ignored(self):
        session = guard.CompositionSession(1, TARGET)
        session.publish(EDITOR, "active", 1., 1.01, length=10)
        session.publish((43, 1), "active", 2., 2.01, length=99)
        self.assertEqual(session.length, 10)
        self.assertEqual(session.length_changed_at, 0.)


class EditorReceiptTests(unittest.TestCase):
    def test_live_or_retracted_composition_is_not_committed_text(self):
        session = guard.CompositionSession(1, TARGET)
        session.publish(EDITOR, "inactive", 3., 3.01, length=31)
        session.released_at = 4.
        session.publish(EDITOR, "active", 5., 5.01, length=40)
        session.events.composition(5.)
        self.assertIsNone(editor_receipt.observed(session, 4.))
        session.events.text_changed("voice_editor_text_changed", notification_monotonic_ms=6100)
        session.publish(EDITOR, "inactive", 6.2, 6.21, length=31)
        self.assertIsNone(editor_receipt.observed(session, 4.))
        session.publish(EDITOR, "inactive", 7., 7.01, length=38)
        self.assertIsNotNone(editor_receipt.observed(session, 4.))

    def test_capability_and_observed_change(self):
        self.assertFalse(editor_receipt.capable(None))
        session = guard.CompositionSession(1, TARGET)
        self.assertFalse(editor_receipt.capable(session))
        self.assertIsNone(editor_receipt.observed(session, 5.))
        session.events.text_listening = True
        self.assertTrue(editor_receipt.capable(session))
        session.events.text_changed("voice_editor_text_changed", notification_monotonic_ms=4000)
        self.assertIsNone(editor_receipt.observed(session, 5.))
        session.events.text_changed("voice_editor_text_changed", notification_monotonic_ms=5200)
        self.assertEqual(editor_receipt.observed(session, 5.), "editor_events")

        by_length = guard.CompositionSession(2, TARGET)
        by_length.publish(EDITOR, "inactive", 4., 4.01, length=3)
        self.assertTrue(editor_receipt.capable(by_length))
        by_length.publish(EDITOR, "inactive", 6., 6.01, length=9)
        self.assertEqual(editor_receipt.observed(by_length, 5.), "editor_length")

    def _continuation(self):
        p = Continuation.__new__(Continuation)
        p.composition_monitor = object()
        p.output_timeout = .2
        p.gesture_sequence = None
        return p

    def _draft(self, session, lease=None):
        now = time.monotonic()
        return SimpleNamespace(output_lease=lease, composition=session, first_write_at=now - 1,
                               output_flushed_at=now, superseded=False, sequence=5)

    def test_receipt_verdicts(self):
        p = self._continuation()
        with patch.object(editor_receipt, "RECEIPT_WINDOW", .2):
            self.assertEqual(p._receipt(self._draft(None)), ("unavailable", None))

            quiet = guard.CompositionSession(1, TARGET)
            quiet.events.text_listening = True
            self.assertEqual(p._receipt(self._draft(quiet)), ("unconfirmed", None))

            changed = guard.CompositionSession(2, TARGET)
            changed.events.text_listening = True
            changed.events.text_changed("voice_editor_text_changed",
                                        notification_monotonic_ms=ms(time.monotonic()))
            self.assertEqual(p._receipt(self._draft(changed)), ("confirmed", "editor_events"))

            lease = Mock(output_visible=Mock(return_value=True))
            self.assertEqual(p._receipt(self._draft(None, lease)), ("confirmed", "witness"))
            lease.output_visible.return_value = False
            self.assertEqual(p._receipt(self._draft(None, lease)), ("unconfirmed", None))

            p.gesture_sequence = 6
            self.assertEqual(p._receipt(self._draft(quiet)), ("interrupted", None))


class SubscriptionTests(unittest.TestCase):
    def _subscribe(self, image, env):
        session = guard.CompositionSession(1, TARGET)
        probe = guard._CompositionProbe(lambda: session.target, None)
        probe.owns_com = True
        probe.event_client = object()

        def subscription(_, __, ___, events):
            def start():
                events.enabled = True
            return Mock(start=start)

        with patch.dict(os.environ, env), patch.object(guard, "_EditorSubscription", side_effect=subscription), \
                patch("motedeck.voice_playback_session_windows.process_image_name", return_value=image):
            probe._subscribe(session, object(), EDITOR)
        return probe.subscription

    def test_every_editor_is_subscribed_unless_disabled(self):
        for image in ("T3 Code (Beta).exe", "Cursor.exe", "Antigravity.exe", "Weixin.exe", "WXWork.exe"):
            self.assertIsNotNone(self._subscribe(image, {"CLICKPILOT_WETYPE_EDITOR_EVENTS": "1"}), image)
            self.assertIsNone(self._subscribe(image, {"CLICKPILOT_WETYPE_EDITOR_EVENTS": "0"}), image)
        self.assertIsNotNone(self._subscribe("ChatGPT.exe", {"CLICKPILOT_WETYPE_EDITOR_EVENTS": "0"}))

    def _bare_subscription(self, client):
        subscription = guard._EditorSubscription.__new__(guard._EditorSubscription)
        subscription.client, subscription.element, subscription.scope = client, object(), 4
        subscription.event_id, subscription.composition_handler, subscription.text_handler = 1, object(), object()
        subscription.events = guard.EditorEvents()
        subscription.text_added = subscription.composition_added = False
        return subscription

    def test_either_notification_alone_is_kept(self):
        text_only = self._bare_subscription(Mock(AddTextEditTextChangedEventHandler=Mock(side_effect=OSError)))
        text_only.start()
        self.assertTrue(text_only.events.text_listening)
        self.assertFalse(text_only.events.composition_listening)

        both_fail = self._bare_subscription(Mock(AddTextEditTextChangedEventHandler=Mock(side_effect=OSError),
                                                 AddAutomationEventHandler=Mock(side_effect=OSError)))
        with self.assertRaises(OSError):
            both_fail.start()
        self.assertFalse(both_fail.events.enabled)


class SubmitKeyTests(unittest.TestCase):
    def test_enter_family_actions(self):
        from motedeck.app_button_routing import _action_sends_enter
        kind = key_mapping.ActionKind
        for action in (key_mapping.ButtonAction(kind.RETURN), key_mapping.ButtonAction(kind.SHIFT_ENTER),
                       key_mapping.ButtonAction(kind.GROK_ENTER_OR_CTRL_ENTER),
                       key_mapping.ButtonAction(kind.KEY_COMBO, keys=("ctrl", "enter"))):
            self.assertTrue(_action_sends_enter(action), action)
        for action in (key_mapping.ButtonAction(kind.MOUSE_LEFT_CLICK), key_mapping.ButtonAction(kind.ARROW_UP),
                       key_mapping.ButtonAction(kind.KEY_COMBO, keys=("ctrl", "v"))):
            self.assertFalse(_action_sends_enter(action), action)

    def test_routing_reports_to_continuation_and_survives_errors(self):
        from motedeck.app_button_routing import ButtonRoutingMixin
        host = SimpleNamespace(_wetype_auto=Mock(), _logger=Mock())
        ButtonRoutingMixin._note_wetype_submit_key(host)
        host._wetype_auto.submit_key_sent.assert_called_once_with()
        host._wetype_auto.submit_key_sent.side_effect = RuntimeError
        ButtonRoutingMixin._note_wetype_submit_key(host)
        host._logger.exception.assert_called_once()
        ButtonRoutingMixin._note_wetype_submit_key(SimpleNamespace(_logger=Mock()))

    def test_submit_stamps_only_the_released_session_in_the_same_editor(self):
        p = Continuation.__new__(Continuation)
        p.host = SimpleNamespace(_logger=Mock())
        session = guard.CompositionSession(7, TARGET)
        p.watch_composition, p.watch_sequence = session, 7
        p.focus_target = lambda: TARGET
        p.submit_key_sent()
        self.assertIsNone(session.submitted_at)  # still held
        session.released_at = time.monotonic() - .5
        p.focus_target = lambda: (9, 9, 9)
        p.submit_key_sent()
        self.assertIsNone(session.submitted_at)
        p.focus_target = lambda: TARGET
        p.submit_key_sent()
        self.assertGreater(session.submitted_at, session.released_at)


if __name__ == "__main__":
    unittest.main()
