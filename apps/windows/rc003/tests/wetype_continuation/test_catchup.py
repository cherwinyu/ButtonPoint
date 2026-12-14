"""Speech tempo, ordering, streaming boundaries and EOF without any audio device."""
from array import array
import math
import unittest

from motedeck.wetype_continuation.catchup import AdaptivePCM, FRAME, LIVE_MARGIN, PROTECTED_ONSET, SAMPLE_RATE


def tone(frequency, count):
    return array("h", (round(12000 * math.sin(2 * math.pi * frequency * i / SAMPLE_RATE))
                       for i in range(count)))


def crossing_frequency(samples):
    crossings = sum(a < 0 <= b for a, b in zip(samples, samples[1:]))
    return crossings * SAMPLE_RATE / len(samples)


class CatchUpTest(unittest.TestCase):
    def test_2x_preserves_frequency_and_order_of_eight_spoken_markers(self):
        # Separate marker pitches make transposition or repetition observable.
        frequencies = [138, 205, 262, 321, 386, 459, 524, 579]
        signal = array("h")
        for freq in frequencies:
            signal.extend(tone(freq, SAMPLE_RATE))
        raw = signal.tobytes()
        processed = array("h")
        player = AdaptivePCM()
        while not player.finished:
            prior = player.cursor
            frame = player.next_frame(raw, closed=True)
            self.assertGreater(player.cursor, prior)
            self.assertLessEqual(len(frame), FRAME)
            processed.extend(frame)
        self.assertEqual(player.cursor, len(signal))
        self.assertEqual(processed[:PROTECTED_ONSET], signal[:PROTECTED_ONSET])
        self.assertLessEqual(abs(len(processed) * 2 - PROTECTED_ONSET - len(signal)), 2 * FRAME)
        self.assertEqual(processed[0], signal[0])
        self.assertEqual(processed[-1], signal[-1])
        self.assertIsNone(player.normal_from)
        for i, freq in enumerate(frequencies):
            source_center = (2 * i + 1) * SAMPLE_RATE // 2
            center = min(source_center, PROTECTED_ONSET) + max(0, source_center - PROTECTED_ONSET) // 2
            part = processed[center - SAMPLE_RATE // 9:center + SAMPLE_RATE // 9]
            self.assertAlmostEqual(crossing_frequency(part), freq, delta=8)

    def test_six_second_backlog_then_exact_live_tail(self):
        source = tone(198, 15 * SAMPLE_RATE + 19).tobytes()
        initial_bytes = 6 * SAMPLE_RATE * 2
        feed = bytearray(source[:initial_bytes])
        next_byte = initial_bytes
        player = AdaptivePCM()
        normal = array("h")
        first_normal = None
        while not player.finished:
            closed = next_byte == len(source)
            frame = player.next_frame(feed, closed=closed)
            if player.normal_from is not None and frame:
                if first_normal is None:
                    first_normal = player.normal_from
                self.assertEqual(player.normal_from, first_normal)
                normal.extend(frame)
            piece = source[next_byte:next_byte + 2 * FRAME]
            feed.extend(piece)
            next_byte += len(piece)
        self.assertIsNotNone(first_normal)
        self.assertLessEqual(player.switch_residual, LIVE_MARGIN)
        self.assertGreater(first_normal, 11 * SAMPLE_RATE)
        self.assertEqual(normal.tobytes(), source[2 * first_normal:])
        self.assertEqual(player.cursor, len(source) // 2)
        self.assertIsNone(player.next_frame(feed, closed=True))

    def test_partial_packets_source_ownership_and_identity(self):
        feed = bytearray()
        player = AdaptivePCM()
        self.assertIsNone(player.next_frame(feed))
        one_packet = tone(311, FRAME).tobytes()
        feed.extend(one_packet[:-2])
        self.assertIsNone(player.next_frame(feed))
        feed.extend(one_packet[-2:])
        self.assertEqual(player.next_frame(feed).tobytes(), one_packet)
        feed.extend(one_packet * 12)     # once live, never accelerates again
        self.assertEqual(player.next_frame(feed).tobytes(), one_packet)
        with self.assertRaises(ValueError):
            player.next_frame(feed[:1])
        with self.assertRaises(ValueError):
            player.next_frame(bytearray())
        self.assertEqual(player.normal_from, 0)
        self.assertEqual(player.fast_output_samples, 0)

    def test_eof_lengths_and_one_x_control(self):
        samples = tone(247, FRAME * 13)
        for size in [0, 1, 2, 17, FRAME - 1, FRAME, FRAME + 1, FRAME * 9 + 1,
                     FRAME * 10, FRAME * 11 - 1]:
            for rate in (1, 2):
                with self.subTest(size=size, rate=rate):
                    pcm = samples[:size].tobytes()
                    player = AdaptivePCM(rate)
                    output = array("h")
                    while not player.finished:
                        frame = player.next_frame(pcm, closed=True)
                        if frame:
                            output.extend(frame)
                    self.assertEqual(player.cursor, size)
                    self.assertEqual(player.output_samples, len(output))
                    if rate == 1 or size <= LIVE_MARGIN:
                        self.assertEqual(output.tobytes(), pcm)
                    if size:
                        self.assertEqual(output[-1], samples[size - 1])
                        with self.assertRaises(ValueError):
                            player.next_frame(pcm + b"\0\0")


if __name__ == "__main__":
    unittest.main()
