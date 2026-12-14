"""Exercise callback FIFO, wraparound, exact tail, and fail-closed underrun."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from motedeck.audio_pcm_output_buffer import PcmOutputBuffer, PlaybackGapError


class Done(Exception):
    pass


class Aborted(Exception):
    pass


class PcmOutputBufferTests(unittest.TestCase):
    def setUp(self):
        self.buffer = PcmOutputBuffer(100, 1, Done, Aborted)
        self.normal = SimpleNamespace(output_underflow=False)

    def publish(self, *values):
        self.assertTrue(self.buffer.put(np.array(values, dtype="int16").reshape(-1, 1)))

    def consume(self, count):
        output = np.empty((count, 1), dtype="int16")
        self.buffer.render(output, count, None, self.normal)
        return output[:, 0].tolist()

    def test_priming_and_exact_tail_after_wrap(self):
        self.publish(1, 2, 3, 4)
        self.assertEqual(self.consume(4), [0] * 4)
        self.publish(5, 6, 7, 8)
        self.assertEqual(self.consume(7), list(range(1, 8)))
        self.publish(9, 10, 11, 12, 13, 14, 15)
        self.assertEqual(self.consume(7), list(range(8, 15)))
        self.buffer.eof = True
        output = np.empty((3, 1), dtype="int16")
        with self.assertRaises(Done):
            self.buffer.render(output, 3, None, self.normal)
        self.assertEqual(output[:, 0].tolist(), [15, 0, 0])
        self.assertEqual(self.buffer.written, self.buffer.played)

    def test_cancellation_discards_all_unplayed_frames(self):
        self.publish(4, 5, 6, 7, 8, 9)
        self.buffer.cancelled = True
        with self.assertRaises(Aborted):
            self.consume(4)
        self.assertEqual(self.buffer.played, 0)
        self.assertFalse(self.buffer.put(np.array([[10]], dtype="int16")))

    def test_timed_start_and_gap_after_start(self):
        self.buffer = PcmOutputBuffer(100, 1, Done, Aborted, min_start_delay_ns=85_000_000)
        with patch("motedeck.audio_pcm_output_buffer.time.perf_counter_ns") as clock:
            clock.return_value = 1_000_000_000
            self.publish(1, 2, 3, 4, 5, 6, 7, 8)
            clock.return_value += 84_000_000
            self.assertEqual(self.consume(4), [0] * 4)
            self.assertEqual(self.buffer.played, 0)
            clock.return_value += 1_000_000
            self.assertEqual(self.consume(8), list(range(1, 9)))
        with self.assertRaises(Aborted):
            self.consume(1)
        self.assertTrue(self.buffer.gap)

    def test_short_eof_plays_exact_tail_before_timed_start(self):
        self.buffer = PcmOutputBuffer(100, 1, Done, Aborted, min_start_delay_ns=85_000_000)
        with patch("motedeck.audio_pcm_output_buffer.time.perf_counter_ns", return_value=1_000_000_000):
            self.publish(1, 2, 3)
            self.buffer.eof = True
            output = np.empty((4, 1), dtype="int16")
            with self.assertRaises(Done):
                self.buffer.render(output, 4, None, self.normal)
        self.assertEqual(output[:, 0].tolist(), [1, 2, 3, 0])
        self.assertEqual(self.buffer.played, 3)
        self.assertFalse(self.buffer.gap)

    def test_cancel_before_start_unblocks_full_ring_without_publishing(self):
        self.buffer = PcmOutputBuffer(100, 1, Done, Aborted, min_start_delay_ns=85_000_000)
        self.publish(*range(12))

        def cancel_while_waiting(_seconds):
            self.buffer.cancelled = True

        with patch("motedeck.audio_pcm_output_buffer.time.sleep", side_effect=cancel_while_waiting):
            self.assertFalse(self.buffer.put(np.array([[12]], dtype="int16")))
        with self.assertRaises(Aborted):
            self.consume(4)
        self.assertEqual((self.buffer.written, self.buffer.played), (12, 0))
        self.assertFalse(self.buffer.gap)

    def test_middle_gap_latches_and_prevents_more_audio(self):
        self.publish(4, 5, 6, 7, 8, 9)
        self.assertEqual(self.consume(5), [4, 5, 6, 7, 8])
        with self.assertRaises(Aborted):
            self.consume(2)
        self.assertTrue(self.buffer.gap)
        with self.assertRaises(PlaybackGapError) as error:
            self.buffer.put(np.array([[10]], dtype="int16"))
        self.assertEqual(error.exception.code, "voice_playback_gap")
