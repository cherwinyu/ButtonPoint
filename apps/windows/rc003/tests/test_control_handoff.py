"""Decision-table coverage for the pure control handoff book."""

from __future__ import annotations

import unittest

from motedeck.mobile_controller.control.handoff import (
    CONFIRM_TIMEOUT_S,
    HANDOFF_TIMEOUT_S,
    HandoffBook,
    RequestState,
)


def confirm_matching(book: HandoffBook, phone_id: str, now: float) -> list:
    hold = next(
        item for item in book.voice_holds.values()
        if item.phone_id == phone_id and not item.ime_settled
    )
    return book.confirm_ime(
        phone_id,
        now,
        recording_id=hold.recording_id,
        epoch=hold.epoch,
        connection_id=hold.connection_id,
    )


def complete(book: HandoffBook, now: float) -> None:
    for _ in range(6):
        moved = False
        for request in list(book.requests.values()):
            if request.state is RequestState.REVOKING:
                for phone_id, computer_id, epoch in list(request.old_links):
                    book.ack_revoke(
                        request.request_id, phone_id, computer_id, epoch,
                        invalidated=True, now=now,
                    )
                moved = True
            elif request.state is RequestState.COMMITTING:
                book.mark_ready(request.request_id, "phone", now)
                book.mark_ready(request.request_id, "computer", now)
                moved = True
        if not moved:
            return


class HandoffDecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ids = iter(f"req-{index}" for index in range(1, 100))
        self.book = HandoffBook(ids=lambda: next(self.ids))
        for name in ("A", "B"):
            self.assertIsNone(self.book.add_phone(name))
        for name in ("X", "Y"):
            self.assertIsNone(self.book.add_computer(name))
        for phone in ("A", "B"):
            for computer in ("X", "Y"):
                self.assertIsNone(self.book.connect(phone, computer))

    def test_idle_phone_switch_leaves_only_the_requested_pair(self) -> None:
        old = self.book.establish("A", "X")
        view = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(view["result"], "revoking")
        self.assertFalse(self.book.accepts_input("A", "X", old))
        complete(self.book, 0.1)
        self.assertTrue(self.book.accepts_input("A", "Y", 1))
        self.assertIsNone(self.book.computers["X"].active_peer)
        self.assertIsNone(self.book.phones["B"].active_peer)

    def test_idle_computer_switch_stands_down_the_previous_phone(self) -> None:
        self.book.establish("B", "Y")
        view = self.book.request_from_computer("Y", "A", 0)
        self.assertEqual(view["result"], "revoking")
        complete(self.book, 0.1)
        self.assertTrue(self.book.accepts_input("A", "Y", 2))
        self.assertIsNone(self.book.phones["B"].active_peer)
        self.assertIn("Y", self.book.phones["B"].online)

    def test_busy_target_waits_and_reject_keeps_both_relationships(self) -> None:
        ax = self.book.establish("A", "X")
        by = self.book.establish("B", "Y")
        view = self.book.request_from_phone("A", "Y", 10)
        self.assertEqual(view["result"], "awaiting_confirm")
        self.assertTrue(self.book.accepts_input("A", "X", ax))
        self.assertTrue(self.book.accepts_input("B", "Y", by))
        rejected = self.book.decide(view["requestId"], "reject", 11)
        self.assertEqual(rejected["result"], "rejected")
        self.assertTrue(self.book.accepts_input("A", "X", ax))
        self.assertTrue(self.book.accepts_input("B", "Y", by))

    def test_accept_on_double_busy_does_not_pair_the_other_two(self) -> None:
        self.book.establish("A", "X")
        self.book.establish("B", "Y")
        view = self.book.request_from_phone("A", "Y", 10)
        accepted = self.book.decide(view["requestId"], "accept", 12)
        self.assertEqual(accepted["result"], "revoking")
        complete(self.book, 12.1)
        self.assertTrue(self.book.accepts_input("A", "Y", self.book.phones["A"].control_epoch))
        self.assertIsNone(self.book.phones["B"].active_peer)
        self.assertIsNone(self.book.computers["X"].active_peer)
        self.assertFalse(self.book.accepts_input("B", "X", 1))

    def test_timeout_and_cancel_keep_the_old_relationship(self) -> None:
        epoch = self.book.establish("A", "X")
        self.book.establish("B", "Y")
        waiting = self.book.request_from_phone("A", "Y", 0)
        self.book.tick(CONFIRM_TIMEOUT_S)
        self.assertEqual(self.book.requests[waiting["requestId"]].state, RequestState.EXPIRED)
        self.assertTrue(self.book.accepts_input("A", "X", epoch))
        late = self.book.decide(waiting["requestId"], "accept", CONFIRM_TIMEOUT_S + 1)
        self.assertEqual(late["result"], "expired")
        self.assertTrue(self.book.accepts_input("A", "X", epoch))

        again = self.book.request_from_computer("Y", "A", 100)
        cancelled = self.book.decide(again["requestId"], "cancel", 101)
        self.assertEqual(cancelled["result"], "cancelled")
        self.assertTrue(self.book.accepts_input("A", "X", epoch))

    def test_voice_barrier_must_settle_before_old_input_stops(self) -> None:
        epoch = self.book.establish("A", "X")
        self.book.phones["A"].voice = True
        view = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(view["result"], "awaiting_barrier")
        self.assertTrue(self.book.accepts_input("A", "X", epoch))
        stalled = self.book.tick(HANDOFF_TIMEOUT_S)
        self.assertEqual(stalled[0]["code"], "voice_barrier_unconfirmed")
        self.assertTrue(self.book.accepts_input("A", "X", epoch))

        self.book.phones["A"].voice = True
        started = self.book.request_from_phone("A", "Y", 10)
        self.assertEqual(started["result"], "awaiting_barrier")
        self.book.settle_voice("A", 10.2)
        self.assertTrue(self.book.accepts_input("A", "X", epoch))
        self.assertFalse(self.book.resume_recording("A"))
        confirm_matching(self.book, "A", 11)
        self.assertFalse(self.book.accepts_input("A", "X", epoch))
        complete(self.book, 11.2)
        self.assertTrue(self.book.accepts_input("A", "Y", self.book.phones["A"].control_epoch))

    def test_revoke_timeout_leaves_standby_without_a_new_owner(self) -> None:
        self.book.establish("A", "X")
        view = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(view["result"], "revoking")
        failed = self.book.tick(HANDOFF_TIMEOUT_S)
        self.assertEqual(failed[0]["code"], "handoff_failed")
        self.assertIsNone(self.book.phones["A"].active_peer)
        self.assertIsNone(self.book.computers["Y"].active_peer)
        self.assertFalse(self.book.accepts_input("A", "Y", 1))

    def test_duplicate_request_is_idempotent_and_retarget_cancels_the_old_one(self) -> None:
        self.book.establish("B", "Y")
        self.book.establish("A", "X")
        first = self.book.request_from_phone("A", "Y", 0)
        second = self.book.request_from_phone("A", "Y", 1)
        self.assertEqual(first["requestId"], second["requestId"])
        self.assertEqual(len([item for item in self.book.requests.values() if item.state is RequestState.AWAITING]), 1)
        self.assertIsNone(self.book.add_computer("Z"))
        self.assertIsNone(self.book.connect("A", "Z"))
        moved = self.book.request_from_phone("A", "Z", 2)
        self.assertEqual(self.book.requests[first["requestId"]].state, RequestState.SUPERSEDED)
        self.assertEqual(moved["result"], "revoking")
        self.assertEqual(moved["computer"], "Z")

    def test_paused_admission_and_capacity_do_not_drop_the_active_peer(self) -> None:
        epoch = self.book.establish("A", "X")
        self.book.set_admission("Y", "paused")
        paused = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(paused["code"], "admission_paused")
        self.assertTrue(self.book.accepts_input("A", "X", epoch))
        # A and B are already online to X, so six more reach the cap of eight.
        for index in range(6):
            name = f"P{index}"
            self.assertIsNone(self.book.add_phone(name))
            self.assertIsNone(self.book.connect(name, "X"))
        self.assertIsNone(self.book.add_phone("P6"))
        self.assertEqual(self.book.connect("P6", "X"), "capacity_exceeded")
        self.assertTrue(self.book.accepts_input("A", "X", epoch))

    def test_forgotten_terminal_request_does_not_run_again(self) -> None:
        book = HandoffBook(ids=lambda: next(self.ids))
        book.add_phone("A")
        book.add_computer("Y")
        book.add_computer("Z")
        book.connect("A", "Y")
        book.connect("A", "Z")
        first = None
        for index in range(65):
            target = "Y" if index % 2 == 0 else "Z"
            view = book.request_from_phone("A", target, float(index))
            if first is None:
                first = view["requestId"]
            if view["result"] in {"revoking", "committing"}:
                complete(book, float(index) + 0.1)
            elif view["result"] == "awaiting_confirm":
                book.decide(view["requestId"], "reject", float(index) + 0.1)
        self.assertLessEqual(len(book.requests), 64)
        self.assertNotIn(first, book.requests)
        self.assertEqual(book.decide(first, "accept", 100)["result"], "unknown")

    def test_confirm_window_is_longer_than_the_handoff_window(self) -> None:
        self.book.establish("A", "X")
        self.book.establish("B", "Y")
        waiting = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(self.book.tick(HANDOFF_TIMEOUT_S), [])
        self.assertEqual(self.book.requests[waiting["requestId"]].state, RequestState.AWAITING)
        self.assertEqual(self.book.tick(CONFIRM_TIMEOUT_S)[0]["result"], "expired")

    def test_failure_after_revoke_does_not_restore_or_replay(self) -> None:
        epoch = self.book.establish("A", "X", connection_id="old")
        self.book.phones["A"].voice = True
        view = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(view["result"], "awaiting_barrier")
        self.assertEqual(self.book.tick(HANDOFF_TIMEOUT_S)[0]["code"], "voice_barrier_unconfirmed")
        self.assertTrue(self.book.accepts_input("A", "X", epoch))
        self.book.phones["A"].voice = True
        again = self.book.request_from_phone("A", "Y", 10)
        self.book.settle_voice("A", 10.1)
        confirm_matching(self.book, "A", 10.2)
        self.assertEqual(again["requestId"] and self.book.requests[again["requestId"]].state, RequestState.REVOKING)
        failed = self.book.tick(10.2 + HANDOFF_TIMEOUT_S)
        self.assertEqual(failed[0]["code"], "handoff_failed")
        self.assertIsNone(self.book.phones["A"].active_peer)
        self.assertFalse(self.book.resume_recording("A"))
        self.assertFalse(self.book.release_generation("A", "X", epoch, "old"))

    def test_late_cleanup_cannot_clear_the_new_link(self) -> None:
        self.book.establish("A", "X", connection_id="old-link")
        old_epoch = self.book.phones["A"].control_epoch
        view = self.book.request_from_phone("A", "Y", 0)
        complete(self.book, 0.2)
        self.assertTrue(self.book.accepts_input("A", "Y", self.book.phones["A"].control_epoch))
        self.assertFalse(self.book.release_generation("A", "X", old_epoch, "old-link"))
        self.assertFalse(self.book.release_generation(
            "A", "Y", self.book.phones["A"].control_epoch, "old-link"
        ))
        self.assertTrue(self.book.accepts_input("A", "Y", self.book.phones["A"].control_epoch))
        self.assertEqual(view["phone"], "A")

    def test_duplicate_ready_does_not_grant_control_or_repeat_commit(self) -> None:
        ready = self.book.handshake("A", "Y", "v2")
        self.assertTrue(ready["ready"])
        self.assertFalse(ready["active"])
        self.assertEqual(ready["controlEpoch"], 0)
        again = self.book.handshake("A", "Y", "v2")
        self.assertEqual(again["controlEpoch"], 0)
        self.assertFalse(self.book.accepts_input("A", "Y", 1))
        switched = self.book.request_from_phone("A", "Y", 0)
        complete(self.book, 0.1)
        epoch = self.book.phones["A"].control_epoch
        repeat = self.book.mark_ready(switched["requestId"], "phone", 0.2)
        self.assertEqual(repeat["result"], "committed")
        self.assertEqual(self.book.phones["A"].control_epoch, epoch)

    def test_v1_and_v2_share_one_slot(self) -> None:
        self.book.add_phone("V1")
        self.book.connect("V1", "X")
        self.book.connect("V1", "Y")
        claimed = self.book.claim_legacy("V1", "X")
        self.assertTrue(claimed["active"])
        self.assertTrue(self.book.accepts_input("V1", "X", claimed["controlEpoch"]))
        waiting = self.book.request_from_phone("A", "X", 0)
        self.assertEqual(waiting["result"], "awaiting_confirm")
        self.assertTrue(self.book.accepts_input("V1", "X", claimed["controlEpoch"]))
        self.book.decide(waiting["requestId"], "accept", 1)
        complete(self.book, 1.1)
        self.assertTrue(self.book.accepts_input("A", "X", self.book.phones["A"].control_epoch))
        self.assertFalse(self.book.accepts_input("V1", "X", claimed["controlEpoch"]))
        self.assertIn("X", self.book.phones["V1"].online)
        blocked = self.book.claim_legacy("V1", "X")
        self.assertEqual(blocked["code"], "upgrade_required")
        self.assertFalse(blocked["active"])
        arrived = self.book.handshake("V1", "Y", "v1")
        self.assertTrue(arrived["ready"])
        self.assertFalse(arrived["active"])

    def test_unconfirmed_voice_survives_a_failed_request(self) -> None:
        epoch = self.book.establish("A", "X", connection_id="link-x")
        recording = self.book.begin_recording("A")
        first = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(first["result"], "awaiting_barrier")
        self.book.settle_voice("A", 0.2, recording)
        self.assertEqual(self.book.tick(HANDOFF_TIMEOUT_S)[0]["code"], "voice_barrier_unconfirmed")
        self.assertTrue(self.book.accepts_input("A", "X", epoch))
        second = self.book.request_from_phone("A", "Y", 10)
        self.assertEqual(second["result"], "awaiting_barrier")
        complete(self.book, 10.2)
        self.assertTrue(self.book.accepts_input("A", "X", epoch))
        self.assertFalse(self.book.accepts_input("A", "Y", 1))
        hold = self.book.voice_holds[recording]
        self.book.confirm_ime(
            "A", 10.4, recording_id="other-recording", epoch=hold.epoch, connection_id=hold.connection_id,
        )
        self.assertEqual(self.book.requests[second["requestId"]].state, RequestState.BARRIER)
        confirm_matching(self.book, "A", 10.5)
        self.assertEqual(self.book.requests[second["requestId"]].state, RequestState.REVOKING)

    def test_ime_confirmation_before_local_end_keeps_the_same_recording(self) -> None:
        epoch = self.book.establish("A", "X", connection_id="link-x")
        recording = self.book.begin_recording("A")
        view = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(view["result"], "awaiting_barrier")
        hold = self.book.voice_holds[recording]
        self.book.confirm_ime(
            "A", 0.2,
            recording_id=recording,
            epoch=hold.epoch,
            connection_id=hold.connection_id,
        )
        self.assertEqual(self.book.requests[view["requestId"]].state, RequestState.BARRIER)
        self.assertEqual(list(self.book.voice_holds), [recording])
        self.book.settle_voice("A", 0.4, recording)
        self.assertEqual(list(self.book.voice_holds), [recording])
        self.assertTrue(self.book.voice_holds[recording].local_settled)
        self.assertTrue(self.book.voice_holds[recording].ime_settled)
        self.assertEqual(self.book.requests[view["requestId"]].state, RequestState.REVOKING)
        self.assertFalse(self.book.accepts_input("A", "X", epoch))
        complete(self.book, 0.5)
        self.assertTrue(self.book.accepts_input("A", "Y", self.book.phones["A"].control_epoch))

    def test_deadlines_apply_without_tick(self) -> None:
        self.book.establish("A", "X")
        self.book.establish("B", "Y")
        waiting = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(self.book.decide(waiting["requestId"], "accept", CONFIRM_TIMEOUT_S - 0.001)["result"], "revoking")
        self.book = HandoffBook(ids=lambda: next(self.ids))
        for name in ("A", "B"):
            self.book.add_phone(name)
        for name in ("X", "Y"):
            self.book.add_computer(name)
            self.book.connect("A", name)
            self.book.connect("B", name)
        self.book.establish("A", "X")
        self.book.establish("B", "Y")
        waiting = self.book.request_from_phone("A", "Y", 0)
        expired = self.book.decide(waiting["requestId"], "accept", CONFIRM_TIMEOUT_S)
        self.assertEqual(expired["result"], "expired")
        self.assertTrue(self.book.accepts_input("A", "X", self.book.phones["A"].control_epoch))

        self.book = HandoffBook(ids=lambda: next(self.ids))
        self.book.add_phone("A")
        self.book.add_computer("X")
        self.book.add_computer("Y")
        self.book.connect("A", "X")
        self.book.connect("A", "Y")
        self.book.establish("A", "X", connection_id="old")
        view = self.book.request_from_phone("A", "Y", 0)
        self.assertEqual(view["result"], "revoking")
        late_ack = self.book.ack_revoke(
            view["requestId"], "A", "X", 1, invalidated=True, now=HANDOFF_TIMEOUT_S,
        )
        self.assertEqual(late_ack["code"], "handoff_failed")
        self.assertIsNone(self.book.phones["A"].active_peer)
        self.book.establish("A", "X", connection_id="again")
        fresh = self.book.request_from_phone("A", "Y", 10)
        old_epoch = self.book.requests[fresh["requestId"]].old_links[0][2]
        self.book.ack_revoke(fresh["requestId"], "A", "X", old_epoch, invalidated=True, now=10.1)
        self.assertEqual(self.book.mark_ready(fresh["requestId"], "phone", 10.2)["result"], "committing")
        late_ready = self.book.mark_ready(fresh["requestId"], "computer", 10 + HANDOFF_TIMEOUT_S)
        self.assertEqual(late_ready["code"], "handoff_failed")
        self.assertIsNone(self.book.computers["Y"].active_peer)
        voice = HandoffBook(ids=lambda: next(self.ids))
        voice.add_phone("A")
        voice.add_computer("X")
        voice.add_computer("Y")
        voice.connect("A", "X")
        voice.connect("A", "Y")
        voice.establish("A", "X")
        voice.phones["A"].voice = True
        voiced = voice.request_from_phone("A", "Y", 0)
        late_voice = voice.settle_voice("A", HANDOFF_TIMEOUT_S)
        self.assertEqual(late_voice[0]["code"], "voice_barrier_unconfirmed")
        self.assertEqual(voice.requests[voiced["requestId"]].state, RequestState.FAILED)
        self.assertTrue(voice.accepts_input("A", "X", voice.phones["A"].control_epoch))

    def test_pause_before_the_second_ready_does_not_activate(self) -> None:
        self.book.establish("A", "X")
        kept = self.book.phones["A"].control_epoch
        view = self.book.request_from_phone("A", "Y", 0)
        self.book.ack_revoke(view["requestId"], "A", "X", kept, invalidated=True, now=0.1)
        self.assertEqual(self.book.mark_ready(view["requestId"], "phone", 0.2)["result"], "committing")
        self.book.set_admission("Y", "paused")
        ready = self.book.mark_ready(view["requestId"], "computer", 0.3)
        self.assertEqual(ready["code"], "admission_paused")
        self.assertFalse(self.book.accepts_input("A", "Y", 1))
        self.assertTrue(self.book.accepts_input("A", "X", kept) is False)
        self.book.set_admission("Y", "accepting")
        revived = self.book.decide(view["requestId"], "accept", 0.4)
        self.assertEqual(revived["code"], "admission_paused")
        self.assertIsNone(self.book.computers["Y"].active_peer)
        self.book.establish("B", "X")
        self.assertTrue(self.book.accepts_input("B", "X", self.book.phones["B"].control_epoch))

    def test_reselecting_the_current_target_cancels_the_old_request(self) -> None:
        ax = self.book.establish("A", "X")
        self.book.establish("B", "Y")
        waiting = self.book.request_from_phone("A", "Y", 0)
        again = self.book.request_from_phone("A", "X", 1)
        self.assertTrue(again["idempotent"])
        self.assertEqual(self.book.requests[waiting["requestId"]].state, RequestState.SUPERSEDED)
        late = self.book.decide(waiting["requestId"], "accept", 2)
        self.assertEqual(late["result"], "superseded")
        self.assertTrue(self.book.accepts_input("A", "X", ax))
        self.assertTrue(self.book.accepts_input("B", "Y", self.book.phones["B"].control_epoch))

    def test_an_active_request_does_not_keep_terminal_history(self) -> None:
        self.book.establish("A", "X")
        self.book.establish("B", "Y")
        waiting = self.book.request_from_phone("A", "Y", 0)
        self.book.add_phone("P")
        self.book.add_computer("Z")
        self.book.add_computer("W")
        self.book.connect("P", "Z")
        self.book.connect("P", "W")
        for index in range(70):
            target = "Z" if index % 2 == 0 else "W"
            view = self.book.request_from_phone("P", target, float(index))
            if view["result"] in {"revoking", "committing"}:
                complete(self.book, float(index) + 0.1)
        self.assertIn(waiting["requestId"], self.book.requests)
        terminal = [
            item for item in self.book.requests.values()
            if item.state.value in {"committed", "rejected", "cancelled", "expired", "failed", "superseded"}
        ]
        self.assertLessEqual(len(terminal), 64)
        self.assertEqual(self.book.decide(waiting["requestId"], "reject", 1)["result"], "rejected")


if __name__ == "__main__":
    unittest.main()
