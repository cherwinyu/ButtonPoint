"""Authorize and time native holds against the preceding WeType utterance."""
from __future__ import annotations

import math
import time

from .cycle_windows import READY_CYCLE_RESULTS


OPEN_WINDOW = .52
MIN_RELEASE_GAP = .15
POLL = .035


def modifiers_free():
    import ctypes
    state = ctypes.windll.user32.GetAsyncKeyState
    return all(not (state(key) & 0x8000) for key in (0x10, 0x11, 0x12, 0x5B, 0x5C))


def recover(*, witnessed, focused, valid, mic, down, up, playback, report, cycle=None,
            clock=time.monotonic, sleep=time.sleep, commit_timeout=12.0, confirmed_at=None,
            released_at=None, retry_after=6.5, keys_free=modifiers_free, focused_fast=None,
            hold_active=None, strategy=None, first_delay=0.0, retry_delay=.5,
            open_window=OPEN_WINDOW, max_switches=None, initial_open_window=None,
            standalone=False, idle_observed=None, notice_after=None, safe_to_switch=lambda: True,
            previous_activity=None, timing=lambda *args: None,
            pre_hold_probe=None, wake_activity=lambda: None, wake_cancel=lambda ordinal: None,
            wake_recheck=lambda ordinal, deadline: None, after_first_miss=lambda result: result):
    """Return 'delivered' only when the playback owner accepts this specific hold.

    released_at is the previous native key-up stamp, or a getter when its tail
    is still draining. The original key-only and fixed single-cycle strategies
    are retained for comparison. Relative strategies start the first switch
    after minimum key release time plus first_delay, then wait retry_delay
    after each following miss. Supplying previous_activity uses the current
    gesture's timeout and waits only for observed prior activity. A failed up
    leaves release debt to the host.
    """
    if strategy is None:
        strategy = "legacy_once" if cycle is not None else "key_only"
    if strategy not in ("key_only", "legacy_once", "cycle_once", "multi_cycle"):
        raise ValueError("unknown recovery strategy")
    if not all(math.isfinite(delay) and delay >= 0 for delay in (first_delay, retry_delay)):
        raise ValueError("cycle delays must be finite and nonnegative")
    if not math.isfinite(open_window) or open_window <= 0:
        raise ValueError("mic observation window must be positive")
    if initial_open_window is not None and (not math.isfinite(initial_open_window) or initial_open_window <= open_window):
        raise ValueError("initial mic observation window must exceed the retry window")
    if max_switches is not None and (type(max_switches) is not int or max_switches < 0):
        raise ValueError("max_switches must be a nonnegative integer")
    if strategy != "key_only" and cycle is None:
        return "cycle_unavailable"
    fast = focused_fast or focused
    release_stamp = released_at if callable(released_at) else lambda: released_at
    guarded = previous_activity is not None
    missing_up_deadline = (clock() if confirmed_at is None else confirmed_at) + commit_timeout
    origin = clock() if standalone else release_stamp()
    if origin is None:
        report("wait_previous_release")
        release_wait_started = clock()
        try:
            while origin is None:
                cancelled = wake_cancel(0)
                if cancelled or not valid():
                    return cancelled or "cancelled"
                remaining = missing_up_deadline - clock()
                if remaining <= 0:
                    return "previous_release_timeout"
                sleep(min(POLL, remaining))
                origin = release_stamp()
        finally:
            timing("wait", 0, "previous_release", clock() - release_wait_started)
    if not math.isfinite(origin) or origin > min(clock(), missing_up_deadline):
        return "previous_release_timeout"
    deadline = missing_up_deadline if guarded else (math.inf if standalone else origin + commit_timeout)

    def safe_target():
        return valid() and fast() and (guarded or witnessed())

    def sample_pre_hold(phase, ordinal):
        return mic() if pre_hold_probe is None else pre_hold_probe(phase, ordinal)

    def wait_for_sample(delay):
        notice_at = notice_after() if notice_after is not None else None
        if notice_at is not None:
            left = notice_at - clock()
            if 0 < left < delay:
                delay = left
        sleep(delay)

    def guarded_gap(target, ordinal):
        waiting = None
        waited_for_composition = False
        since = clock()
        try:
            while clock() + open_window <= deadline:
                cancelled = wake_cancel(ordinal)
                if cancelled or not safe_target():
                    return cancelled or "target_changed_or_cancelled"
                sampled = clock()
                state = sample_pre_hold("guarded_gap", ordinal)
                if state == "idle":
                    if idle_observed is not None:
                        idle_observed(sampled)
                    reason = wake_activity() or previous_activity()
                elif state == "cable" and ordinal == 0 and not standalone:
                    reason = "previous_capture"
                else:
                    return "late_capture_after_up" if state == "cable" else "capture_unavailable"
                if reason is None and clock() < target:
                    reason = "release_gap"
                if reason is None:
                    if waited_for_composition:
                        report("previous_composition_resumed")
                    return None
                if reason != waiting:
                    if waiting is not None:
                        timing("wait", ordinal, waiting, clock() - since)
                    waiting, since = reason, clock()
                    # Composition can end while the minimum key-up gap still
                    # holds. Remember that wait until every guard clears.
                    waited_for_composition |= reason.startswith("previous_composition_")
                    if reason != "release_gap":
                        report("wait_" + reason)
                remaining = deadline - open_window - clock()
                if remaining <= 0:
                    break
                delay = min(POLL, remaining)
                if reason == "release_gap":
                    delay = min(delay, max(0, target - clock()))
                if delay > 0:
                    wait_for_sample(delay)
            reason = wake_activity()
            return wake_cancel(ordinal) or (reason + "_timeout" if reason else "retry_deadline")
        finally:
            if waiting is not None:
                timing("wait", ordinal, waiting, clock() - since)

    def gap_until(target):
        # Continue checking while our key is up. A late session cannot be
        # attributed to the next hold, even if it closes again before the slot.
        while True:
            if not safe_target():
                return "target_changed_or_cancelled"
            state = mic()
            if state != "idle":
                return "late_capture_after_up" if state == "cable" else "capture_unavailable"
            left = target - clock()
            if left <= 0:
                return None
            sleep(min(POLL, left))

    def observe_hold(started, window):
        observed_until = min(deadline, started + window)
        while True:
            if not safe_target() or (hold_active is not None and not hold_active()):
                return "hold_ownership_or_focus_lost"
            sampled = clock()
            state = mic()
            if clock() >= deadline:
                return "retry_deadline"
            if state == "cable":
                if ((initial_open_window is None and (not focused() or mic() != "cable")) or not safe_target()
                        or (guarded and previous_activity())
                        or (hold_active is not None and not hold_active()) or clock() >= deadline):
                    return "capture_or_focus_changed"
                report("cable_verified")
                return "delivered" if playback() else "playback_rejected"
            if state != "idle":
                return "unexpected_capture"
            if idle_observed is not None:
                idle_observed(sampled)
            if sampled >= observed_until:
                return "idle"
            left = observed_until - clock()
            if left <= 0:
                continue  # Take a fresh sample when a query spanned the boundary.
            wait_for_sample(min(POLL, left))

    # The old CABLE capture may legitimately remain open while finishing the
    # previous utterance. It must have gone idle before this segment's first down.
    if not standalone and not guarded:
        while valid() and clock() + open_window <= deadline:
            if not fast() and idle_observed is not None:
                return "target_changed"
            cancelled = wake_cancel(0)
            if cancelled:
                return cancelled
            if witnessed() and not wake_activity():
                if not focused() or not valid():
                    return "target_changed"
                state = mic()
                if state == "idle":
                    break
                if state != "cable":
                    return "capture_unavailable"
            elif idle_observed is not None:
                sampled = clock()
                state = mic()
                if state == "idle":
                    idle_observed(sampled)
                elif state != "cable":
                    return "capture_unavailable"
            wait_for_sample(.055)
        else:
            reason = wake_activity()
            return (wake_cancel(0) or (reason + "_timeout" if reason else None)
                    or ("commit_or_idle_timeout" if valid() else "cancelled"))
        report("previous_commit_verified")

    def switch(ordinal):
        def can_cycle():
            return (safe_target() and safe_to_switch() and (not guarded or not previous_activity())
                    and not wake_cancel(ordinal) and not wake_activity()
                    and keys_free() and clock() + open_window <= deadline)
        if wake_cancel(ordinal) or not focused():
            return wake_cancel(ordinal) or "unsafe_before_cycle"
        blocked = wake_recheck(ordinal, deadline - open_window)
        if blocked or mic() != "idle" or not can_cycle():
            return blocked or wake_cancel(ordinal) or "unsafe_before_cycle"
        timing("release_to_switch", ordinal, "key_up", clock() - last_up)
        report(f"cycle_begin_{ordinal}")
        started = clock()
        status = cycle(can_cycle)
        timing("windows_switch", ordinal, str(status), clock() - started)
        if isinstance(status, str):
            report(f"cycle_native_{ordinal}_{status}")
        cancelled = wake_cancel(ordinal)
        if cancelled:
            return cancelled
        if status is not True and status not in READY_CYCLE_RESULTS:
            report(f"cycle_failed_{ordinal}")
            if status in ("english_mode_preserved", "english_reopen_unconfirmed"):
                return "english_reopen_unconfirmed"
            return "cycle_not_confirmed"
        report(f"cycle_verified_{ordinal}")
        report("cycle_verified")
        if not focused() or not safe_target():
            return wake_cancel(ordinal) or "target_changed_or_cancelled"
        if not keys_free():
            return "unsafe_before_hold"
        if clock() + open_window > deadline:
            return "retry_deadline"
        return None

    # None denotes the first, unswitched hold. Fixed slots use the original
    # release clock. Relative slots are evaluated only after the preceding up.
    relative = strategy in ("cycle_once", "multi_cycle")
    slots = range(3, math.ceil(commit_timeout)) if strategy == "key_only" else [retry_after]
    if relative:
        # Even instantaneous native calls cannot exceed this bound.
        possible = math.ceil(commit_timeout / (open_window + MIN_RELEASE_GAP)) if strategy == "multi_cycle" else 1
        slots = range(1, 1 + (possible if max_switches is None else min(possible, max_switches)))
    elif strategy == "legacy_once" and max_switches == 0:
        slots = []
    if standalone and strategy == "key_only":
        slots = []
    last_up = origin
    for slot in (None, *slots):
        if slot is not None and relative:
            gap = MIN_RELEASE_GAP + first_delay if slot == 1 else max(MIN_RELEASE_GAP, retry_delay)
            target = last_up + gap
            if target + open_window > deadline:
                break
            reason = (guarded_gap(target, slot) if guarded else gap_until(target)) or switch(slot)
            if reason:
                return reason
        elif slot is not None:
            target = origin + slot
            if target + open_window > deadline:
                break
            report(f"retry_slot_planned_{slot:g}")
            if target < last_up + MIN_RELEASE_GAP or clock() > target:
                report(f"retry_slot_skipped_{slot:g}_elapsed_or_release_gap")
                continue
            # Complete the browser challenge ahead of the target. The fast
            # focus check and endpoint are both rechecked at the actual down.
            reason = gap_until(target - (.55 if strategy == "legacy_once" else .45))
            if reason:
                return reason
            if strategy == "legacy_once":
                reason = switch(1)
                if reason:
                    return reason
            elif not focused() or not safe_target():
                return "target_changed_or_cancelled"
            reason = gap_until(target)
            if reason:
                return reason
            if clock() - target > MIN_RELEASE_GAP or not keys_free():
                report(f"retry_slot_skipped_{slot:g}_late_or_modifiers")
                continue
        elif guarded:
            target = last_up + MIN_RELEASE_GAP if not standalone else last_up
            reason = guarded_gap(target, 0)
            if reason:
                return reason
            if not focused():
                return "target_changed"
            if not standalone and witnessed():
                report("previous_commit_verified")
            elif not standalone:
                report("previous_release_and_idle_verified")
        elif not standalone:
            # Allow Ctrl+V from the preceding confirmed write to finish.
            reason = gap_until(last_up + MIN_RELEASE_GAP)
            if reason:
                return reason
            until = min(deadline - open_window, clock() + .75)
            while not keys_free():
                if clock() >= until or not safe_target():
                    return "unsafe_before_hold"
                sleep(.015)

        ordinal = slot or 0
        while True:
            cancelled = wake_cancel(ordinal)
            if cancelled or not safe_target():
                return cancelled or "unsafe_before_hold"
            activity = wake_activity() if slot is None else None
            if not activity:
                activity = wake_recheck(ordinal, deadline - open_window)
            if not activity:
                state = sample_pre_hold("final_idle_check", ordinal)
                if state != "idle":
                    return "late_capture_after_up" if state == "cable" else "capture_unavailable"
                activity = wake_activity()
            cancelled = wake_cancel(ordinal)
            if cancelled:
                return cancelled
            if activity and slot is None and guarded and activity in (
                    "previous_composition_active", "previous_composition_uncertain"):
                reason = guarded_gap(clock(), 0)
                if reason:
                    return reason
                continue
            if activity or not safe_target() or not keys_free() or (guarded and previous_activity()):
                return activity or "unsafe_before_hold"
            break
        if clock() + open_window > deadline:
            break
        if slot is not None and not relative and clock() - (origin + slot) > MIN_RELEASE_GAP:
            report(f"retry_slot_skipped_{slot:g}_preflight_late")
            continue
        pressed = down()
        if not pressed:
            return "key_down_failed"

        try:
            started = clock() if pressed is True else pressed
            report("first_down" if slot is None else "retry_down")
            window = initial_open_window if slot is None and initial_open_window is not None else open_window
            result = observe_hold(started, window)
            timing("observe", slot or 0, result, clock() - started)
            if slot is None and result in ("idle", "retry_deadline"):
                result = after_first_miss(result)
        except BaseException:
            report("hold_up" if up() else "hold_up_failed")
            raise
        if result == "delivered":
            return result  # Playback now owns the key through drain and tail.
        # Once up has been attempted, never blindly repeat it.
        released = up()
        last_up = clock()
        report("hold_up" if released else "hold_up_failed")
        if not released:
            return "key_up_failed"
        if result != "idle":
            return result
        report("first_hold_missed" if slot is None else "retry_hold_missed")
        if slot is None and slots and not guarded and not safe_to_switch():
            return "previous_end_unconfirmed"
    return "retry_missed"
