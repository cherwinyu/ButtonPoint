"""Deterministic Windows key/mic/commit timelines for the recovery scheduler."""
import unittest

from motedeck.wetype_continuation.recovery import MIN_RELEASE_GAP, OPEN_WINDOW, recover


class Timeline:
    def __init__(self, start=.5):
        self.now = start
        self.downs = []
        self.ups = []
        self.played = 0
        self.key = False
        self.events = []

    def sleep(self, seconds):
        assert seconds > 0, "clock must move when sleeping"
        self.now += seconds

    def down(self):
        assert not self.key, "overlapping native holds"
        self.key = True
        self.downs.append(self.now)
        return True

    def up(self):
        assert self.key, "unowned key-up"
        self.key = False
        self.ups.append(self.now)
        return True

    def play(self):
        assert self.key
        self.played += 1
        assert self.played == 1
        return True

    def run(self, **overrides):
        options = dict(witnessed=lambda: True, focused=lambda: True, focused_fast=lambda: True,
                       valid=lambda: True, mic=lambda: "idle", keys_free=lambda: True,
                       released_at=0., down=self.down, up=self.up, playback=self.play,
                       report=self.events.append, clock=lambda: self.now, sleep=self.sleep,
                       hold_active=lambda: self.key)
        return recover(**dict(options, **overrides))


class RecoveryTests(unittest.TestCase):
    def test_composition_can_clear_before_the_minimum_release_gap(self):
        for active_until in (0., .06, .20):
            with self.subTest(active_until=active_until):
                t = Timeline(start=0.)
                result = t.run(previous_activity=lambda: None,
                               wake_activity=lambda: "previous_composition_active" if t.now < active_until else None,
                               mic=lambda: "cable" if t.key else "idle")
                self.assertEqual(result, "delivered")
                self.assertEqual((len(t.downs), t.played), (1, 1))
                self.assertGreaterEqual(t.downs[0], max(MIN_RELEASE_GAP, active_until))
                resumed = "previous_composition_resumed"
                self.assertEqual(t.events.count(resumed), int(active_until > 0))
                if active_until:
                    self.assertLess(t.events.index("wait_previous_composition_active"), t.events.index(resumed))
                    self.assertLess(t.events.index(resumed), t.events.index("first_down"))

    def test_composition_gate_does_not_advance_clock_for_an_ordinary_first_hold(self):
        for standalone in (False, True):
            with self.subTest(standalone=standalone):
                first_down = []
                for callbacks in ({}, dict(wake_activity=lambda: None, wake_cancel=lambda _: None,
                                           wake_recheck=lambda *_: None)):
                    t = Timeline(start=2.)
                    result = t.run(standalone=standalone, strategy="multi_cycle",
                                   previous_activity=lambda: None, initial_open_window=1,
                                   mic=lambda: "cable" if t.key else "idle",
                                   cycle=lambda _: self.fail("first hold opened naturally"), **callbacks)
                    self.assertEqual(result, "delivered")
                    first_down.append(t.downs[0])
                self.assertEqual(first_down, [2., 2.])

    def test_cable_opened_during_editor_recheck_never_authorizes_wake_or_switch(self):
        for boundary in ("first", "before_switch", "after_restore"):
            with self.subTest(boundary=boundary):
                t = Timeline(start=2.)
                capture = "idle"
                cycles = []

                def recheck(ordinal, _):
                    nonlocal capture
                    if ((boundary == "first" and ordinal == 0) or
                            (ordinal and bool(cycles) == (boundary == "after_restore"))):
                        capture = "cable"

                def cycle(allowed):
                    self.assertTrue(allowed())
                    cycles.append(t.now)
                    return True

                result = t.run(strategy="multi_cycle", previous_activity=lambda: None,
                               initial_open_window=1, mic=lambda: capture, cycle=cycle,
                               wake_recheck=recheck)
                self.assertEqual(len(t.downs), int(boundary != "first"))
                self.assertEqual(len(t.ups), len(t.downs))
                self.assertEqual(len(cycles), int(boundary == "after_restore"))
                self.assertEqual(t.played, 0)
                self.assertIn(result, ("late_capture_after_up", "unsafe_before_cycle"))

    def test_initial_hold_waits_from_native_down_then_retries_once(self):
        t = Timeline(start=10.)
        cycles = []
        def mic():
            return "cable" if len(t.downs) == 2 and t.key else "idle"
        self.assertEqual(t.run(standalone=True, initial_open_window=1.0, strategy="cycle_once",
                               mic=mic, cycle=lambda allowed: cycles.append(t.now) or allowed()), "delivered")
        self.assertEqual(t.downs[0], 10.)
        self.assertAlmostEqual(t.ups[0] - t.downs[0], 1.0)
        self.assertGreaterEqual(round(cycles[0] - t.ups[0], 6), MIN_RELEASE_GAP)
        self.assertEqual((len(cycles), len(t.downs), t.played), (1, 2, 1))

    def test_fresh_sample_when_old_idle_query_straddles_deadline(self):
        for opens in (.95, .999, 1.0):
            with self.subTest(opens=opens):
                t = Timeline(start=10.)
                def mic():
                    if not t.key:
                        return "idle"
                    age = t.now - t.downs[0]
                    state = "cable" if age >= opens else "idle"
                    if .96 <= age < 1.0:
                        t.sleep(.06)
                    return state
                self.assertEqual(t.run(standalone=True, initial_open_window=1.0, strategy="cycle_once",
                                       mic=mic, cycle=lambda _: self.fail("late native capture was interrupted")),
                                 "delivered")
                self.assertEqual((len(t.downs), t.ups, t.played), (1, [], 1))

    def test_unknown_focus_loss_and_unconfirmed_prior_prevent_switch(self):
        for failure in ("unknown", "focus", "prior"):
            with self.subTest(failure=failure):
                t = Timeline(start=10.)
                def mic():
                    return "unknown" if failure == "unknown" and t.now >= 10.9 else "idle"
                self.assertIn(t.run(standalone=True, initial_open_window=1.0, strategy="cycle_once",
                                    mic=mic, focused_fast=lambda: failure != "focus" or t.now < 10.9,
                                    safe_to_switch=lambda: failure != "prior",
                                    cycle=lambda _: self.fail("switched without permission")),
                              ("unexpected_capture", "hold_ownership_or_focus_lost", "previous_end_unconfirmed"))
                self.assertEqual((len(t.downs), len(t.ups), t.played), (1, 1, 0))

    def test_user_retry_window_and_switch_limit(self):
        for limit in (0, 1, 2):
            t = Timeline()
            switches = []
            result = t.run(strategy="multi_cycle", cycle=lambda _: switches.append(t.now) or True,
                           open_window=.31, first_delay=.15, retry_delay=.72, max_switches=limit)
            self.assertEqual(result, "retry_missed")
            self.assertEqual(len(t.downs), 1 + limit)
            for down, up in zip(t.downs, t.ups):
                self.assertAlmostEqual(up - down, .31)
            for index, switched in enumerate(switches):
                self.assertAlmostEqual(switched - t.ups[index], .3 if index == 0 else .72)

    def test_guarded_preflight_defers_previous_cable_and_recovers_in_same_hold(self):
        t = Timeline(start=2.0)
        cycles = []
        timings = []

        def mic():
            if t.now < 2.45 or (t.key and cycles):
                return "cable"
            return "idle"

        result = t.run(strategy="multi_cycle", witnessed=lambda: False, previous_activity=lambda: None,
                       initial_open_window=1, max_switches=2, mic=mic,
                       cycle=lambda allowed: cycles.append(t.now) or allowed(),
                       timing=lambda *parts: timings.append(parts))
        self.assertEqual(result, "delivered")
        self.assertIn("wait_previous_capture", t.events)
        self.assertGreaterEqual(t.downs[0], 2.45)
        self.assertAlmostEqual(cycles[0] - t.ups[0], MIN_RELEASE_GAP)
        self.assertEqual(sum(phase == "windows_switch" for phase, *_ in timings), 1)

    def test_same_first_switch_for_once_and_multi_then_only_multi_can_switch_again(self):
        for strategy in ("cycle_once", "multi_cycle"):
            t = Timeline()
            switches = []

            def cycle(authorized):
                self.assertTrue(authorized())
                self.assertFalse(t.key)
                switches.append(t.now)
                t.sleep(.13)
                return "ready"

            result = t.run(strategy=strategy, cycle=cycle, first_delay=.25, retry_delay=1,
                           mic=lambda: "cable" if t.key and len(switches) == 2 else "idle")
            self.assertAlmostEqual(switches[0] - t.ups[0], MIN_RELEASE_GAP + .25)
            self.assertIn("cycle_native_1_ready", t.events)
            if strategy == "cycle_once":
                self.assertEqual((result, len(switches), t.played), ("retry_missed", 1, 0))
            else:
                self.assertAlmostEqual(switches[1] - t.ups[1], 1)
                self.assertEqual((result, len(switches), t.played), ("delivered", 2, 1))
                self.assertIn("cycle_verified_2", t.events)

    def test_multi_natural_open_and_late_capture_never_switch(self):
        for natural in (True, False):
            t = Timeline()
            mic = lambda: "cable" if (t.key if natural else t.ups) else "idle"
            result = t.run(strategy="multi_cycle", cycle=lambda _: self.fail("unexpected switch"), mic=mic)
            self.assertEqual(result, "delivered" if natural else "late_capture_after_up")

    def test_uncertain_windows_restore_stops_input(self):
        t = Timeline()
        self.assertEqual(t.run(strategy="multi_cycle", cycle=lambda _: "restore_unconfirmed"),
                         "cycle_not_confirmed")
        self.assertEqual((len(t.downs), len(t.ups), t.played), (1, 1, 0))
        self.assertIn("cycle_native_1_restore_unconfirmed", t.events)

    def test_confirmed_english_reopen_retries_and_plays_the_same_segment(self):
        t = Timeline()

        def cycle(authorized):
            self.assertTrue(authorized())
            self.assertFalse(t.key)
            return "ready_english_reopened"

        self.assertEqual(t.run(strategy="multi_cycle", cycle=cycle,
                               mic=lambda: "cable" if t.key and len(t.downs) == 2 else "idle"), "delivered")
        self.assertEqual((len(t.downs), len(t.ups), t.played), (2, 1, 1))
        self.assertIn("cycle_native_1_ready_english_reopened", t.events)

    def test_unconfirmed_english_reopen_sends_no_retry(self):
        for status in ("english_reopen_unconfirmed", "english_mode_preserved"):
            with self.subTest(status=status):
                t = Timeline()
                self.assertEqual(t.run(strategy="multi_cycle", cycle=lambda _: status),
                                 "english_reopen_unconfirmed")
                self.assertEqual((len(t.downs), len(t.ups), t.played), (1, 1, 0))
                self.assertNotIn("cycle_verified_1", t.events)

    def test_retry_rechecks_endpoint_and_focus_after_switch(self):
        for change in ("capture", "target", "deadline"):
            t = Timeline()
            switched = []
            def cycle(authorized):
                switched.append(True)
                if change == "deadline":
                    t.sleep(12)
                return True
            t.run(strategy="multi_cycle", cycle=cycle,
                  focused=lambda: not switched or change != "target",
                  mic=lambda: "cable" if switched and change == "capture" else "idle")
            self.assertEqual(len(t.downs), 1)
            self.assertEqual(len(t.ups), 1)
            self.assertEqual(t.played, 0)

    def test_multi_exhaustion_does_not_extend_original_deadline(self):
        t = Timeline()
        result = t.run(strategy="multi_cycle", cycle=lambda _: True, retry_delay=0)
        self.assertEqual(result, "retry_missed")
        self.assertGreater(len(t.downs), 2)
        self.assertEqual(len(t.downs), len(t.ups))
        self.assertLessEqual(t.ups[-1], 12)
        self.assertTrue(all(b-a >= MIN_RELEASE_GAP - 1e-9 for a,b in zip(t.ups, t.downs[1:])))

    def test_success_at_individual_slots_never_retries_after_open(self):
        for second in (3, 4, 5, 7, 11):
            with self.subTest(second=second):
                t = Timeline()
                state = lambda: "cable" if t.key and t.downs[-1] >= second else "idle"
                self.assertEqual(t.run(mic=state), "delivered")
                self.assertEqual(t.downs, [.5, *range(3, second+1)])
                self.assertEqual(len(t.ups), len(t.downs)-1)
                self.assertTrue(all(b - a >= MIN_RELEASE_GAP for a, b in zip(t.ups, t.downs[1:])))
                self.assertEqual(t.played, 1)
                self.assertTrue(t.key)

    def test_natural_first_open_after_prior_capture_closes(self):
        t = Timeline()
        self.assertEqual(t.run(witnessed=lambda: t.now >= 1.8,
                               mic=lambda: "cable" if t.now < 2 or t.key else "idle"), "delivered")
        self.assertEqual(len(t.downs), 1)
        self.assertGreaterEqual(t.downs[0], 2)
        self.assertEqual(t.ups, [])

    def test_commit_arrived_at_3_8_misses_elapsed_slots(self):
        t = Timeline()
        self.assertEqual(t.run(witnessed=lambda: t.now >= 3.8,
                               mic=lambda: "cable" if t.key and len(t.downs)==2 else "idle"), "delivered")
        self.assertGreaterEqual(t.downs[0], 3.8)
        self.assertLess(t.downs[0], 3.86)
        self.assertEqual(t.downs[1:], [5])
        self.assertIn("retry_slot_skipped_4_elapsed_or_release_gap", t.events)

    def test_previous_native_release_can_arrive_after_confirmation(self):
        t = Timeline()
        self.assertEqual(t.run(released_at=lambda: 1. if t.now >= 1 else None,
                               mic=lambda: "cable" if t.key and len(t.downs)==2 else "idle"), "delivered")
        self.assertGreaterEqual(t.downs[0], 1 + MIN_RELEASE_GAP)
        self.assertEqual(t.downs[1:], [4])

    def test_missing_or_late_native_release_cannot_authorize(self):
        t = Timeline(9)
        self.assertEqual(t.run(released_at=None, confirmed_at=.25), "previous_release_timeout")
        self.assertEqual(t.now, 12.25)
        self.assertEqual(t.downs, [])
        t = Timeline(15)
        self.assertEqual(t.run(released_at=14, confirmed_at=.25), "previous_release_timeout")
        self.assertEqual(t.downs, [])

    def test_no_commit_old_mic_or_too_little_time_remaining(self):
        for args in (dict(witnessed=lambda: False), dict(mic=lambda: "cable"),
                     dict(witnessed=lambda: t.now >= 11.50), dict(keys_free=lambda: False)):
            t = Timeline()
            t.run(**args)
            self.assertEqual(t.downs, [])
            self.assertEqual(t.played, 0)

    def test_unknown_wrong_capture_and_focus_block_all_input(self):
        for args in (dict(mic=lambda: "other"), dict(mic=lambda: "unknown"),
                     dict(focused=lambda: False), dict(valid=lambda: False)):
            t = Timeline()
            t.run(**args)
            self.assertEqual(t.downs, [])

    def test_missed_all_slots_pairs_keys_and_never_passes_deadline(self):
        t = Timeline()
        self.assertEqual(t.run(), "retry_missed")
        self.assertEqual(t.downs, [.5, *range(3, 12)])
        self.assertEqual(len(t.ups), len(t.downs))
        for start, end in zip(t.downs, t.ups):
            self.assertAlmostEqual(end-start, OPEN_WINDOW)
            self.assertLess(end, 12)

    def test_late_open_after_miss_never_reused(self):
        t = Timeline()
        result = t.run(mic=lambda: "cable" if 1.2 <= t.now < 1.7 else "idle")
        self.assertEqual(result, "late_capture_after_up")
        self.assertEqual(t.downs, [.5])
        self.assertEqual(len(t.ups), 1)
        self.assertEqual(t.played, 0)

    def test_lost_generation_or_key_during_hold(self):
        for key in ("valid", "focused_fast", "hold_active", "witnessed"):
            t = Timeline()
            result = t.run(**{key: lambda: t.now < .65})
            self.assertEqual(result, "hold_ownership_or_focus_lost")
            self.assertEqual(len(t.ups), 1)
            self.assertEqual(t.played, 0)

    def test_disconnection_during_gap_stops_before_retry(self):
        t = Timeline()
        self.assertEqual(t.run(valid=lambda: t.now < 2.5), "target_changed_or_cancelled")
        self.assertEqual(t.downs, [.5])
        self.assertFalse(t.key)

    def test_release_debt_blocks_all_more_holds(self):
        t = Timeline()
        calls = []
        self.assertEqual(t.run(up=lambda: calls.append(t.now) or False), "key_up_failed")
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(t.downs), 1)

    def test_wrong_or_lost_capture_or_failed_playback_balances_up(self):
        for event in ("other", "unknown", "lost", "reject"):
            with self.subTest(event=event):
                t = Timeline()
                reads = []
                def mic():
                    if not t.key:
                        return "idle"
                    reads.append(t.now)
                    if event in ("other", "unknown"):
                        return event
                    return "idle" if event=="lost" and len(reads)>1 else "cable"
                result = t.run(mic=mic, playback=lambda: False)
                self.assertIn(result, ("unexpected_capture", "capture_or_focus_changed", "playback_rejected"))
                self.assertEqual(len(t.ups), 1)
                self.assertEqual(t.played, 0)

    def test_probe_exception_balances_key_once(self):
        t = Timeline()
        def mic():
            if t.key:
                raise OSError("probe stopped")
            return "idle"
        with self.assertRaises(OSError):
            t.run(mic=mic)
        self.assertEqual(len(t.ups), 1)

    def test_delayed_preflight_cannot_burst_expired_retries(self):
        t = Timeline()
        delayed = False
        def focused():
            nonlocal delayed
            if t.downs and not delayed:
                delayed = True
                t.sleep(1.75)
            return True
        result = t.run(focused=focused, mic=lambda: "cable" if t.key and len(t.downs)==2 else "idle")
        self.assertEqual(result, "delivered")
        self.assertEqual(t.downs, [.5, 5])
        self.assertIn("retry_slot_skipped_3_late_or_modifiers", t.events)
        self.assertIn("retry_slot_skipped_4_elapsed_or_release_gap", t.events)

    def test_busy_modifier_skips_slot(self):
        t = Timeline()
        result = t.run(keys_free=lambda: not 2.8 <= t.now <= 3.2,
                       mic=lambda: "cable" if t.key and len(t.downs)==2 else "idle")
        self.assertEqual(result, "delivered")
        self.assertEqual(t.downs, [.5, 4])


if __name__ == "__main__":
    unittest.main()
