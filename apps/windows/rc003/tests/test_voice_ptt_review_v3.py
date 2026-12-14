"""Prepare-admission rollback regressions: real candidate method bodies.

Only clock/native/audio/config-preparation boundaries and arbitration scheduling
are injected. No app constructor, GUI, real input, real timer or device runs.
Known-owner late-up tests deliberately allow an audio-owned replacement while an
older physical up waits at arbitration; they do not simulate untagged HID packets
or claim a newer physical down can overtake the ticket FIFO.
"""
import unittest
from unittest.mock import patch
if __package__:
    from . import ptt_policy_harness as h
else:
    import ptt_policy_harness as h
if __package__:
    from . import test_voice_ptt_review_v2 as v2_support
else:
    import test_voice_ptt_review_v2 as v2_support


class ReviewV3Tests(unittest.TestCase):
    def setUp(self):
        ids = patch.object(h.config, '_known_interval_button_ids',
            lambda: set(h.key_mapping.default_button_actions()))
        ids.start()
        self.addCleanup(ids.stop)

    def emit(self, app, pressed, source='hid', after=.1):
        app.clock.advance(after)
        app._on_button_event('mic', pressed, event_source=source)

    def completed(self):
        app = h.fixture_public(enabled=False)
        self.emit(app, True)
        self.emit(app, False)
        self.assertEqual(app.events.count('KEY_DOWN'), 1)
        self.assertEqual(app.events.count('KEY_UP'), 1)
        self.assertFalse(app._voice_mic_gesture_active)
        return app

    def rejector(self, raises):
        def prepare(*args, **kwargs):
            if raises:
                raise RuntimeError('v3 simulated mapping preparation failure')
            return False
        return prepare

    def failed_down(self, app, raises, source='hid'):
        if raises:
            with self.assertRaisesRegex(RuntimeError, 'v3 simulated'):
                self.emit(app, True, source)
        else:
            self.emit(app, True, source)
        # Rejection is transactional, not deferred until a possibly filtered up.
        self.assertNotIn(source, app._voice_shortcut_physical_sources_down)
        self.assertEqual(app._voice_edge_next, app._voice_edge_ticket)

    def recovery(self, app, raises):
        previous = app._voice_press_snapshot
        old_events = list(app.events)
        old_timers = list(app.timers)
        app._prepare_voice_mapping_locked = self.rejector(raises)
        self.failed_down(app, raises)
        failed = app._voice_edge_current
        self.assertFalse(failed.attached)
        self.assertIs(app._voice_press_snapshot, previous)
        self.assertEqual(app.events, old_events)
        self.assertEqual(app.timers, old_timers)
        self.emit(app, False)
        self.assertEqual(app._voice_shortcut_physical_sources_down, set())
        self.assertEqual(app.events, old_events)
        self.assertEqual(app._voice_edge_next, app._voice_edge_ticket)
        app._prepare_voice_mapping_locked = lambda *a, **kw: True
        before = app.events.count('KEY_DOWN')
        self.emit(app, True)
        self.assertEqual(app.events.count('KEY_DOWN'), before + 1)
        self.assertIsNot(app._voice_press_snapshot.owner, failed.owner)
        self.assertTrue(app._voice_mic_gesture_active)
        self.emit(app, False)
        self.assertEqual(app.events.count('KEY_UP'), before + 1)
        self.assertFalse(app._voice_mic_gesture_active)
        self.assertEqual(app._voice_shortcut_physical_sources_down, set())
        self.assertEqual(app._voice_edge_next, app._voice_edge_ticket)

    def test_rejected_mapping_rolls_back_before_up_and_next_press(self):
        self.recovery(self.completed(), False)

    def test_raised_mapping_rolls_back_before_up_and_next_press(self):
        self.recovery(self.completed(), True)

    def test_failed_first_press_has_no_snapshot_or_bookings(self):
        for raises in (False, True):
            with self.subTest(raises=raises):
                self.recovery(h.fixture_public(enabled=False), raises)

    def two_sources(self, raises):
        for order in (('hid', 'hid_tap'), ('hid_tap', 'hid')):
            with self.subTest(raises=raises, up_order=order):
                app = self.completed()
                previous = app._voice_press_snapshot
                before = list(app.events)
                app._prepare_voice_mapping_locked = self.rejector(raises)
                self.failed_down(app, raises, 'hid')
                failed = app._voice_edge_current
                self.failed_down(app, raises, 'hid_tap')
                self.assertIs(app._voice_edge_current, failed)
                self.assertFalse(failed.attached)
                self.assertEqual(failed.sources_down, {'hid', 'hid_tap'})
                self.assertIs(app._voice_press_snapshot, previous)
                for source in order:
                    self.emit(app, False, source)
                self.assertEqual(app.events, before)
                self.assertEqual(app._voice_shortcut_physical_sources_down, set())
                app._prepare_voice_mapping_locked = lambda *a, **kw: True
                self.emit(app, True, 'hid')
                owner = app._voice_press_snapshot.owner
                self.emit(app, True, 'hid_tap')
                self.assertIs(app._voice_press_snapshot.owner, owner)
                self.assertIsNot(owner, failed.owner)
                self.assertEqual(app.events.count('KEY_DOWN'), 2)
                for source in order:
                    self.emit(app, False, source)
                self.assertEqual(app.events.count('KEY_UP'), 2)
                self.assertEqual(app._voice_shortcut_physical_sources_down, set())
                self.assertFalse(app._voice_mic_gesture_active)
                self.assertEqual(app._voice_edge_next, app._voice_edge_ticket)

    def test_false_two_source_press_and_both_release_orders_recover(self):
        self.two_sources(False)

    def test_exception_two_source_press_and_both_release_orders_recover(self):
        self.two_sources(True)

    def late_up_into_new_audio_owner(self, rejected=False, raises=False):
        if rejected:
            app = self.completed()
            app._prepare_voice_mapping_locked = self.rejector(raises)
            self.failed_down(app, raises)
        else:
            app = h.fixture_public(enabled=True)
            self.emit(app, True)
        old_edges = app._voice_edge_current
        self.assertEqual(old_edges.attached, not rejected)
        send, join = v2_support.ReviewV2Tests.observe_producers(self, app)
        dispatches = []
        original = app._on_button_event_serialized
        def observed(*args, **kwargs):
            dispatches.append((args, kwargs))
            return original(*args, **kwargs)
        app._on_button_event_serialized = observed
        with app._input_arbitration_lock:
            send('known-old-up', False, app.clock() + .1)
            self.assertIsNotNone(old_edges.up_at)
            if not rejected:
                # Arrange an independently completed old owner while its public
                # up is still queued. Use actual candidate release/finish logic;
                # only this old source reservation is removed, never global clear.
                app._voice_shortcut_physical_sources_down.discard('hid')
                app._voice_mic_gesture_sources_down.discard('hid')
                app._release_voice_shortcut_edge_locked('controlled old owner completion')
                app._finish_voice_mic_gesture()
                self.assertFalse(app._voice_mic_gesture_active)
            app._config['voice_cycle_short_press'] = False
            app._prepare_voice_mapping_locked = lambda *a, **kw: True
            app._begin_voice_mic_gesture('audio_started')
            app._handle_mic_button_pressed()
            current = app._voice_press_snapshot
            self.assertIsNot(current.owner, old_edges.owner)
            self.assertTrue(app._voice_mic_gesture_active)
            self.assertTrue(current.hold_sent)
            pending = app._voice_shortcut.pending_tokens
            self.assertIsNotNone(pending)
            events = list(app.events)
        join()
        self.assertEqual(dispatches, [], 'old owned up must not reach new owner release logic')
        self.assertIs(app._voice_press_snapshot, current)
        self.assertTrue(app._voice_mic_gesture_active)
        self.assertIs(app._voice_shortcut.pending_tokens, pending)
        self.assertEqual(app.events, events)
        self.assertEqual(app._voice_edge_next, app._voice_edge_ticket)

    def test_late_attached_owner_up_does_not_dispatch_into_new_audio_owner(self):
        self.late_up_into_new_audio_owner()

    def test_late_unattached_failed_owner_up_does_not_dispatch_into_new_audio_owner(self):
        for raises in (False, True):
            with self.subTest(raises=raises):
                self.late_up_into_new_audio_owner(rejected=True, raises=raises)

    def test_failed_prepare_with_queued_up_and_next_down_is_owner_scoped(self):
        for raises in (False, True):
            with self.subTest(raises=raises):
                app = self.completed()
                send, join = v2_support.ReviewV2Tests.observe_producers(self, app)
                calls = []
                records = []
                def prepare(*args, **kwargs):
                    calls.append(True)
                    if len(calls) == 1:
                        records.append(app._voice_event_edges)
                        send('rejected-up', False, 101.1)
                        send('new-down', True, 101.2)
                        records.append(app._voice_edge_current)
                        send('new-up', False, 101.3)
                        self.assertIsNot(records[0].owner, records[1].owner)
                        if raises:
                            raise RuntimeError('v3 simulated queued preparation failure')
                        return False
                    return True
                app._prepare_voice_mapping_locked = prepare
                # Pending later tickets are intentionally not retired yet;
                # inspect all final source/owner state only after joining them.
                if raises:
                    with self.assertRaisesRegex(RuntimeError, 'v3 simulated'):
                        self.emit(app, True)
                else:
                    self.emit(app, True)
                join()
                self.assertFalse(records[0].attached)
                self.assertTrue(records[1].attached)
                self.assertIs(app._voice_press_snapshot.owner, records[1].owner)
                self.assertEqual(app._voice_press_snapshot.down_at, 101.2)
                self.assertEqual(app._voice_press_snapshot.up_at, 101.3)
                self.assertEqual(app.events.count('KEY_DOWN'), 2)
                self.assertEqual(app.events.count('KEY_UP'), 2)
                self.assertEqual(app._voice_shortcut_physical_sources_down, set())
                self.assertFalse(app._voice_mic_gesture_active)
                self.assertEqual(app._voice_edge_next, app._voice_edge_ticket)


if __name__ == '__main__':
    unittest.main(verbosity=2)
