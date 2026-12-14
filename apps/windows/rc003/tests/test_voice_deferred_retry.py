"""Post-utterance presses are immediate; leftover retries retain physical ownership."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from . import ptt_policy_harness as h


class Timer:
    def __init__(self, delay, callback):
        self.delay, self.callback, self.daemon = delay, callback, False
    def start(self):
        pass


class DeferredRetryTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(h.config, '_known_interval_button_ids',
                         lambda: set(h.key_mapping.default_button_actions()))
        p.start(); self.addCleanup(p.stop)
        self.timers = []
        def timer(delay, callback):
            t = Timer(delay, callback); self.timers.append(t); return t
        p = patch.object(h.threading, 'Timer', timer)
        p.start(); self.addCleanup(p.stop)
        self.app = h.fixture_public(enabled=False)
        self.app._ime_voice_release_debounce_until = self.app.clock() + .3

    def pending(self, *, duration=None):
        a = self.app
        edges = h.voice_gesture.VoicePhysicalEdges(a.clock(), sources_down={'hid'})
        if duration is not None:
            edges.release(a.clock() + duration)
            edges.sources_down.clear()
        a._voice_edge_current = edges
        a._ime_voice_deferred_repress = ('mic', 'hid', edges)
        return a._ime_voice_deferred_repress

    def test_press_after_completed_release_starts_immediately_without_retry_timer(self):
        a = self.app
        a._on_button_event('mic', True, event_source='hid')
        self.assertEqual(a.events.count('KEY_DOWN'), 1)
        self.assertEqual(self.timers, [])
        self.assertIsNone(a._ime_voice_deferred_repress)
        self.assertEqual(a._ime_voice_release_debounce_until, 0)
        a._on_button_event('mic', False, event_source='hid')
        self.assertEqual(a.events.count('KEY_UP'), 1)

    def test_current_released_short_press_uses_physical_time_and_runs_once(self):
        self.app = h.fixture_public(enabled=True)
        generation = self.pending(duration=.05)
        self.app.clock.advance(2)
        self.app._retry_deferred_ime_voice_press(generation)
        self.app._retry_deferred_ime_voice_press(generation)
        self.assertEqual(self.app.events.count('KEY_DOWN'), 0)
        self.assertEqual(self.app.events.count('CYCLE'), 1)
        self.assertFalse(self.app._voice_shortcut_physical_sources_down)

    def test_current_released_long_press_replays_one_down_and_one_up(self):
        generation = self.pending(duration=.4)
        self.app.clock.advance(2)
        self.app._retry_deferred_ime_voice_press(generation)
        self.app._retry_deferred_ime_voice_press(generation)
        self.assertEqual(self.app.events.count('KEY_DOWN'), 1)
        self.assertEqual(self.app.events.count('KEY_UP'), 1)
        self.assertLess(self.app.events.index('KEY_DOWN'), self.app.events.index('KEY_UP'))
        self.assertFalse(self.app._voice_shortcut_physical_sources_down)

    def test_current_held_press_keeps_only_its_original_down(self):
        generation = self.pending()
        self.app._retry_deferred_ime_voice_press(generation)
        self.assertEqual(self.app.events.count('KEY_DOWN'), 1)
        self.assertEqual(self.app.events.count('KEY_UP'), 0)
        self.app._on_button_event('mic', False, event_source='hid')
        self.assertEqual(self.app.events.count('KEY_UP'), 1)

    def test_released_old_owner_cannot_replay_after_a_new_owner_is_published(self):
        generation = self.pending(duration=.05)
        self.app._voice_edge_current = h.voice_gesture.VoicePhysicalEdges(
            self.app.clock() + .1, sources_down={'hid'})
        self.app._retry_deferred_ime_voice_press(generation)
        self.assertEqual(self.app.events, [])

    def test_attached_or_invalid_edge_never_replays(self):
        for invalid in ('attached', 'missing_down', 'missing_up_and_sources'):
            with self.subTest(invalid=invalid):
                generation = self.pending()
                edge = generation[2]
                if invalid == 'attached': edge.attached = True
                elif invalid == 'missing_down': edge.down_at = None
                else: edge.sources_down.clear()
                self.app._retry_deferred_ime_voice_press(generation)
                self.assertEqual(self.app.events, [])

    def test_stale_timer_cannot_consume_new_generation_even_with_same_edge(self):
        generation = self.pending()
        self.app._ime_voice_deferred_repress = tuple(list(generation))
        current = self.app._ime_voice_deferred_repress
        self.app._retry_deferred_ime_voice_press(generation)
        self.assertIs(self.app._ime_voice_deferred_repress, current)
        self.assertEqual(self.app.events, [])

    def test_cancel_and_reconnect_does_not_accept_old_callback(self):
        generation = self.pending()
        self.app._schedule_deferred_ime_voice_retry_locked(generation[2])
        self.app._ime_voice_deferred_repress = None
        self.app._accept_ble_events = False
        self.timers[0].callback()
        self.app._accept_ble_events = True
        self.app._ime_voice_deferred_repress = tuple(list(generation))
        current = self.app._ime_voice_deferred_repress
        self.timers[0].callback()
        self.assertIs(self.app._ime_voice_deferred_repress, current)
        self.assertEqual(self.app.events, [])

    def test_closed_admission_never_replays(self):
        for flag in ('_accept_input_events', '_accept_ble_events'):
            with self.subTest(flag=flag):
                generation = self.pending(duration=.05)
                setattr(self.app, flag, False)
                self.app._retry_deferred_ime_voice_press(generation)
                self.assertEqual(self.app.events, [])
                setattr(self.app, flag, True)

    def test_tail_or_live_flush_owner_cannot_be_bypassed(self):
        for attr, value in [('_ime_voice_release_tail_timer', object()),
                            ('_ime_voice_flush_thread', SimpleNamespace(is_alive=lambda: True))]:
            with self.subTest(attr=attr):
                generation = self.pending(duration=.05)
                setattr(self.app, attr, value)
                self.app._retry_deferred_ime_voice_press(generation)
                self.assertIs(self.app._ime_voice_deferred_repress, generation)
                self.assertEqual(self.app.events, [])
                setattr(self.app, attr, None)

    def test_timer_constructor_and_start_fail_closed(self):
        for fail_at_start in (False, True):
            with self.subTest(fail_at_start=fail_at_start):
                generation = self.pending()
                def fail(*args, **kwargs): raise RuntimeError('timer failure')
                factory = (lambda *args: SimpleNamespace(start=fail)) if fail_at_start else fail
                with patch.object(h.threading, 'Timer', factory):
                    self.app._schedule_deferred_ime_voice_retry_locked(generation[2])
                self.assertIsNone(self.app._ime_voice_deferred_repress)
                self.assertEqual(self.app.events, [])

    def test_timer_failure_cannot_clear_a_replacement_generation(self):
        generation = self.pending()
        replacement = tuple(list(generation))
        def fail(*args):
            self.app._ime_voice_deferred_repress = replacement
            raise RuntimeError('failed old timer after replacement')
        with patch.object(h.threading, 'Timer', fail):
            self.app._schedule_deferred_ime_voice_retry_locked(generation[2])
        self.assertIs(self.app._ime_voice_deferred_repress, replacement)
        self.assertEqual(self.app.events, [])

    def test_explicit_rejection_notice_is_best_effort(self):
        def fail(*args): raise RuntimeError('toast unavailable')
        self.app._voice_mode_toast = SimpleNamespace(show=fail)
        self.app._notify_rejected_voice_press()
