"""Source boundaries catch a missing tail even when the received prefix is valid."""
import hashlib
import unittest

from motedeck.mobile_controller.windows.protocol import InvalidMessage
from motedeck.mobile_controller.windows.voice_ledger import VoiceLedger


def end_for(pcm, frames):
    return {"frame_count": frames, "total_samples": len(pcm) // 2,
            "source_cutoff_samples": len(pcm) // 2,
            "pcm_sha256": hashlib.sha256(pcm).hexdigest()}


class VoiceLedgerTest(unittest.TestCase):
    def test_partial_last_frame_matches_source_and_raw_digest(self):
        first, tail = b"\x01\x80" * 320, b"\xff\x7f" * 137
        ledger = VoiceLedger()
        ledger.accept(dict(frame_seq=0, sample_offset=0, sample_count=320), first)
        ledger.accept(dict(frame_seq=1, sample_offset=320, sample_count=137), tail)
        source = end_for(first + tail, 2)
        ledger.finish(source)
        summary = ledger.summary()
        self.assertEqual(summary["received_samples"], 457)
        self.assertEqual(summary["received_pcm_sha256"], source["pcm_sha256"])
        self.assertEqual(summary["source"], source)
        self.assertTrue(summary["source_verified"])

    def test_missing_tail_cannot_be_certified_by_received_prefix(self):
        first, tail = b"\x01\x00" * 320, b"\x02\x00" * 17
        ledger = VoiceLedger()
        ledger.accept(dict(frame_seq=0, sample_offset=0, sample_count=320), first)
        with self.assertRaisesRegex(InvalidMessage, "voice_sample_mismatch"):
            ledger.finish(end_for(first + tail, 2))
        self.assertFalse(ledger.summary()["source_verified"])

    def test_same_length_corruption_is_rejected_by_digest(self):
        ledger = VoiceLedger()
        ledger.accept(dict(frame_seq=0, sample_offset=0, sample_count=1), b"\x00\x01")
        with self.assertRaisesRegex(InvalidMessage, "voice_sample_mismatch"):
            ledger.finish(end_for(b"\x01\x00", 1))

    def test_duplicate_or_reordered_frame_never_updates_count(self):
        for fields in [dict(frame_seq=1, sample_offset=0, sample_count=1),
                       dict(frame_seq=0, sample_offset=1, sample_count=1),
                       dict(frame_seq=0, sample_offset=0, sample_count=2)]:
            with self.subTest(fields=fields):
                ledger = VoiceLedger()
                with self.assertRaisesRegex(InvalidMessage, "voice_sample_sequence"):
                    ledger.accept(fields, bytes(2))
                self.assertEqual(ledger.samples, 0)
        ledger = VoiceLedger()
        fields = dict(frame_seq=0, sample_offset=0, sample_count=1)
        ledger.accept(fields, bytes(2))
        with self.assertRaisesRegex(InvalidMessage, "voice_sample_sequence"):
            ledger.accept(fields, bytes(2))
        self.assertEqual(ledger.samples, 1)

    def test_end_must_include_source_cutoff_and_agree_with_source_total(self):
        for cutoff in [None, 0, 2, True, 1.0]:
            with self.subTest(cutoff=cutoff):
                ledger = VoiceLedger()
                ledger.accept(dict(frame_seq=0, sample_offset=0, sample_count=1), bytes(2))
                end = {**end_for(bytes(2), 1), "source_cutoff_samples": cutoff}
                with self.assertRaises(InvalidMessage):
                    ledger.finish(end)

    def test_no_implicit_coercion_or_oversized_sample_fields(self):
        for bad in [True, "0", .0, -1, 960_001, None]:
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(InvalidMessage, "voice_sample_metadata"):
                    VoiceLedger().accept(dict(frame_seq=bad, sample_offset=0, sample_count=1), bytes(2))

    def test_end_is_terminal_for_data_but_not_the_outer_cancel_lifecycle(self):
        ledger = VoiceLedger()
        ledger.finish(end_for(b"", 0))
        with self.assertRaisesRegex(InvalidMessage, "voice_duplicate_end"):
            ledger.finish(end_for(b"", 0))
        with self.assertRaisesRegex(InvalidMessage, "voice_data_after_end"):
            ledger.accept(dict(frame_seq=0, sample_offset=0, sample_count=1), bytes(2))

    def test_wrong_frame_count_with_same_samples_is_not_complete(self):
        ledger = VoiceLedger()
        ledger.accept(dict(frame_seq=0, sample_offset=0, sample_count=2), bytes(4))
        with self.assertRaisesRegex(InvalidMessage, "voice_sample_mismatch"):
            ledger.finish(end_for(bytes(4), 2))

    def test_summary_is_a_copy_and_never_contains_pcm(self):
        ledger = VoiceLedger()
        ledger.finish(end_for(b"", 0))
        ledger.summary()["source"]["total_samples"] = 123
        self.assertEqual(ledger.summary()["source"]["total_samples"], 0)
        self.assertNotIn("pcm", ledger.summary())


if __name__ == "__main__":
    unittest.main()
