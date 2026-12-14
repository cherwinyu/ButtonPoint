from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from motedeck.audio_pcm_output_buffer import PcmOutputBuffer, PlaybackGapError


class Finished(Exception):
    pass


class Aborted(Exception):
    pass


class PhoneTailConfirmationTests(TestCase):
    def setUp(self):
        self.now = 1_000_000_000
        self.end = None
        patcher = patch("motedeck.audio_pcm_output_buffer.time.perf_counter_ns",
                        side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.status = SimpleNamespace(output_underflow=False)
        self.output = np.empty((480, 2), dtype=np.int16)
        self.samples = np.arange(2907 * 2, dtype=np.int16).reshape(-1, 2)

    def playing(self, *, enabled=True, tail=27):
        ring = PcmOutputBuffer(48000, 2, Finished, Aborted,
                               verified_end_ns=(lambda: self.end) if enabled else None)
        self.assertTrue(ring.put(self.samples[:2880 + tail]))
        for _ in range(6):
            ring.render(self.output, 480, None, self.status)
        return ring

    def partial(self):
        ring = self.playing()
        with self.assertRaises(Finished):
            ring.render(self.output, 480, None, self.status)
        return ring

    def test_27_frames_once_with_verified_end_6531_us_later(self):
        ring = self.partial()
        np.testing.assert_array_equal(self.output[:27], self.samples[-27:])
        self.assertFalse(self.output[27:].any())
        self.assertEqual((ring.played, ring.written), (2907, 2907))
        self.assertEqual((ring.tail_frames, ring.tail_padding_frames), (27, 453))
        self.now += 6_531_000
        self.end = self.now
        self.now += 100_000_000  # A slower drain/check does not invalidate timely END.
        ring.check_continuity(final=True)
        self.assertFalse(ring.gap)

    def test_end_verified_before_callback_can_confirm_later_native_drain(self):
        self.end = self.now - 1
        ring = self.partial()
        ring.check_continuity(final=True)

    def test_missing_confirmation_fails_by_next_block_without_further_data(self):
        ring = self.partial()
        self.now += 9_999_999
        ring.check_continuity()
        self.now += 1
        with self.assertRaises(PlaybackGapError):
            ring.check_continuity()
        self.end = self.now
        with self.assertRaises(PlaybackGapError):
            ring.check_continuity(final=True)

    def test_late_or_missing_end_cannot_certify_drain(self):
        ring = self.partial()
        with self.assertRaises(PlaybackGapError):
            ring.check_continuity(final=True)
        ring = self.partial()
        self.now += 10_000_001
        self.end = self.now
        with self.assertRaises(PlaybackGapError):
            ring.check_continuity(final=True)

    def test_delayed_output_fill_cannot_extend_end_deadline(self):
        ring = self.playing()
        test = self

        class SlowOutput(np.ndarray):
            def fill(self, value):
                # END is validated 11 ms after entry in a 10 ms callback.
                test.now += 11_000_000
                test.end = test.now
                super().fill(value)

        with self.assertRaises(Finished):
            ring.render(self.output.view(SlowOutput), 480, None, self.status)
        with self.assertRaises(PlaybackGapError):
            ring.check_continuity(final=True)

    def test_followup_data_invalidates_the_short_callback(self):
        ring = self.partial()
        with self.assertRaises(PlaybackGapError):
            ring.put(self.samples[:1])
        self.end = self.now
        with self.assertRaises(PlaybackGapError):
            ring.check_continuity(final=True)
        self.assertEqual(ring.played, 2907)

    def test_callback_during_unpublished_copy_cannot_allow_followup_data(self):
        ring = self.playing()
        storage = ring.frames
        test = self

        class RenderBeforePublication:
            def __setitem__(self, key, value):
                storage[key] = value
                with test.assertRaises(Finished):
                    ring.render(test.output, 480, None, test.status)

            def __getitem__(self, key):
                return storage[key]

        ring.frames = RenderBeforePublication()
        with self.assertRaises(PlaybackGapError):
            ring.put(self.samples[:2])
        self.end = self.now
        with self.assertRaises(PlaybackGapError):
            ring.check_continuity(final=True)
        self.assertEqual(ring.played, 2907)

    def test_empty_native_underflow_and_other_sources_keep_fail_fast(self):
        for ring, native_underflow in ((self.playing(tail=0), False),
                                       (self.playing(), True),
                                       (self.playing(enabled=False), False)):
            with self.subTest(native=native_underflow, buffered=ring.buffered):
                with self.assertRaises(Aborted):
                    ring.render(self.output, 480, None,
                                SimpleNamespace(output_underflow=native_underflow))
                self.assertTrue(ring.gap)
                self.assertEqual(ring.played, 2880)

    def test_publication_after_callback_snapshot_fails_without_resuming(self):
        ring = self.playing()
        test = self

        class PublishAfterSnapshot:
            @property
            def output_underflow(self):
                # The callback has read the published position but has not yet
                # marked the partial block. A real writer can still publish.
                test.assertTrue(ring.put(test.samples[:2]))
                return False

        with self.assertRaises(Aborted):
            ring.render(self.output, 480, None, PublishAfterSnapshot())
        self.end = self.now
        with self.assertRaises(PlaybackGapError):
            ring.check_continuity(final=True)

    def test_cancel_is_still_immediate(self):
        ring = self.partial()
        ring.cancelled = True
        with self.assertRaises(Aborted):
            ring.render(self.output, 480, None, self.status)
        self.assertEqual(ring.played, 2907)
