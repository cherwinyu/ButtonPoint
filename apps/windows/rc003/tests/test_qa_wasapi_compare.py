from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from qa_pcm_soak import check_pair
from qa_wasapi_compare import (HEADER, NotReady, classify, float_pcm_units, format_kind,
                               native_pair, native_slice)


class NativeWASAPITests(unittest.TestCase):
    def test_three_way_diagnoses_using_content(self):
        target = np.random.default_rng(76).integers(300, 24000, (2400, 2), dtype=np.int16)
        lead = np.zeros((40, 2), dtype=np.int16)
        tail = np.zeros((120, 2), dtype=np.int16)
        gap = np.zeros((39, 2), dtype=np.int16)
        make = lambda at: np.concatenate((lead, target[:at], gap, target[at:], tail))
        pa = check_pair(target, target, make(1100))
        uninterrupted = check_pair(target, target, np.concatenate((lead, target, tail)))
        self.assertEqual(classify(pa, uninterrupted, target), "PORTAUDIO_ONLY_INSERTION")
        self.assertEqual(classify(pa, native_pair(target, make(1100)), target), "SHARED_CONTENT_INSERTION")
        self.assertEqual(classify(pa, native_pair(target, make(1400)), target), "INSERTIONS_NOT_CORRELATED")
        self.assertEqual(classify(pa, {"status": "INVALID"}, target), "NATIVE_MEASUREMENT_INVALID")
        self.assertEqual(classify(uninterrupted, pa, target), "NATIVE_ONLY_INSERTION")
        self.assertEqual(classify(uninterrupted, uninterrupted, target), "CONTINUOUS")
        self.assertEqual(classify({"status": "SOURCE_RENDER_MISMATCH"}, uninterrupted, target),
                         "R_OR_P_UNCLASSIFIED")

    def test_extremes_stereo_and_unrounded_float_evidence(self):
        values = np.array([[-1, 1], [-.5, .25], [0, 0]], dtype=np.float32)
        np.testing.assert_array_equal(float_pcm_units(values), [[-32768, 32768], [-16384, 8192], [0, 0]])
        for value in (np.nan, np.inf, -np.inf, 1.01):
            with self.assertRaises(ValueError):
                float_pcm_units(np.array([value], dtype=np.float32))
        ref = np.random.default_rng(50).integers(-30000, 30000, (1023, 2), dtype=np.int16)
        native = np.concatenate((np.zeros((21, 2)), ref / 32768., np.zeros((11, 2)))).astype(np.float32)
        self.assertEqual(native_pair(ref, native)["status"], "CONTINUOUS")
        native[600, 1] += 1.25 / 32768
        self.assertEqual(native_pair(ref, native)["status"], "NATIVE_FLOAT_MISMATCH")

    def test_same_length_inside_silence_does_not_prove_a_shared_position(self):
        rng = np.random.default_rng(50)
        ref = rng.integers(200, 24000, (2400, 2), dtype=np.int16)
        ref[1000:1500] = 0
        pad = np.zeros((48, 2), dtype=np.int16)
        gap = np.zeros((33, 2), dtype=np.int16)
        pa = check_pair(ref, ref, np.concatenate((pad, ref[:1100], gap, ref[1100:], pad)))
        native = native_pair(ref, np.concatenate((pad, ref[:1400], gap, ref[1400:], pad)))
        self.assertEqual(pa["status"], "INSERTION")
        self.assertEqual(native["status"], "INSERTION")
        self.assertEqual(classify(pa, native, ref), "DUAL_INSERTION_POSITION_UNCERTAIN")

    def test_intersecting_ranges_do_not_establish_a_shared_position(self):
        ref = np.random.default_rng(509).integers(250, 3000, (1400, 2), dtype=np.int16)
        ref[688:700] = -1
        ref[700:712] = 1
        pad = np.zeros((10, 2), dtype=np.int16)

        def recording(at, value):
            frame = np.full((1, 2), value, dtype=np.int16)
            return np.concatenate((ref[:at], frame, ref[at:], pad))

        # Distinct insertions fit adjacent quiet regions. Both ranges admit 700.
        pa = check_pair(ref, ref, recording(694, -1))
        native = native_pair(ref, recording(706, 1))
        unique = check_pair(ref, ref, recording(700, 16))
        self.assertEqual(pa["matches"][0]["splice_frame_range"], [688, 700])
        self.assertEqual(native["matches"][0]["splice_frame_range"], [700, 712])
        self.assertEqual(unique["matches"][0]["splice_frame_range"], [700, 700])
        for p, n in ((pa, native), (unique, native), (pa, unique)):
            with self.subTest(p=p["matches"], n=n["matches"]):
                self.assertEqual(classify(p, n, ref), "DUAL_INSERTION_POSITION_UNCERTAIN")

    @staticmethod
    def float_insertion_fixture(gap):
        target = np.random.default_rng(541).integers(300, 24000, (1500, 2), dtype=np.int16)
        target[550:640] = 0
        padding = np.zeros((20, 2), dtype=np.float32)
        units = np.concatenate((padding, target[:570], gap, target[570:], padding))
        return target, (units / 32768).astype(np.float32)

    def test_unrounded_native_insertion_can_have_one_valid_splice(self):
        # Rounding puts every gap frame within one LSB of silence. The raw
        # values require all 13 frames to be removed, so only frame 570 fits.
        gap = np.tile([1.25, -1.25], (13, 1)).astype(np.float32)
        target, native = self.float_insertion_fixture(gap)
        result = native_pair(target, native)
        self.assertEqual(result["status"], "INSERTION")
        self.assertEqual(result["matches"][0]["frames"], 13)
        self.assertEqual(result["matches"][0]["splice_frame_range"], [570, 570])
        self.assertEqual(result["native_frames_over_equivalent_lsb"], 0)
        self.assertEqual(result["native_max_equivalent_lsb"], 0)

    def test_unrounded_native_insertion_preserves_multiple_valid_splices(self):
        # The five out-of-tolerance samples at raw indices 574..578 fit in
        # any 13-frame removal starting at 566..574, on either channel.
        gap = np.zeros((13, 2), dtype=np.float32)
        gap[4, 0] = 1.25
        gap[5:9, 1] = -1.25
        target, native = self.float_insertion_fixture(gap)
        result = native_pair(target, native)
        self.assertEqual(result["status"], "INSERTION")
        self.assertEqual(result["matches"][0]["splice_frame_range"], [566, 574])
        self.assertEqual(result["native_frames_over_equivalent_lsb"], 0)

    def test_unrounded_native_insertion_does_not_hide_other_sample_error(self):
        gap = np.full((13, 2), 1.25, dtype=np.float32)
        target, native = self.float_insertion_fixture(gap)
        # Outside the entire candidate interval, no splice removes this error.
        native[20 + 13 + 1000, 1] += 1.25 / 32768
        result = native_pair(target, native)
        self.assertEqual(result["status"], "NATIVE_FLOAT_MISMATCH")

    def test_native_onset_search_distinguishes_sub_lsb_fractions(self):
        target = np.random.default_rng(542).integers(300, 24000, (250, 2), dtype=np.int16)
        units = np.concatenate((target, target)).astype(np.float32)
        units[25, 1] += 1.25
        result = native_pair(target, units / 32768)
        self.assertEqual(result["status"], "CONTINUOUS")
        self.assertEqual(result["cable_local_offset"], len(target))

    def test_expected_format_only(self):
        self.assertEqual(format_kind(dict(rate="48000", channels="2", encoding="float32", frame_bytes="8")),
                         "float32")
        with self.assertRaises(ValueError):
            format_kind(dict(rate="44100", channels="2", encoding="int16", frame_bytes="4"))

    def test_onset_near_end_of_search_window_uses_complete_anchor(self):
        target = np.random.default_rng(84).integers(300, 24000, (230, 2), dtype=np.int16)
        cable = np.concatenate((np.zeros((95, 2), dtype=np.int16), target))
        result = check_pair(target, target, cable, rate=100)
        self.assertEqual(result["status"], "CONTINUOUS")
        self.assertEqual(result["cable_local_offset"], 95)
        self.assertNotEqual(check_pair(target, target, cable[:-1], rate=100)["status"], "CONTINUOUS")

    def packet_files(self, directory, *, flags=0, jump=0, short=False, cut=False):
        path = Path(directory)
        (path / "native-format.tsv").write_text(
            "rate\t48000\nchannels\t2\nframe_bytes\t4\nencoding\tint16\nqpc_frequency\t10000000\n")
        row = lambda i, n: (i, i * 480, n, 4200 + i * 480 + (jump if i >= 8 else 0),
                           10000000 + i * 100000, (flags if i == 8 else 2 if i == 3 else 0),
                           10030000 + i * 100000, 10030300 + i * 100000)
        entries = [row(i, 480 if i < 20 or not short else 47) for i in range(21)]
        ledger = b"\n".join([HEADER] + [b"\t".join(str(v).encode() for v in item) for item in entries])
        (path / "native-packets.tsv").write_bytes(ledger + (b"" if cut else b"\n"))
        (path / "native.pcm").write_bytes(bytes(sum(entry[2] for entry in entries) * 4))
        return path

    def test_sealed_native_packets_and_device_axis_with_silent_and_short_tail(self):
        with tempfile.TemporaryDirectory() as directory:
            p = self.packet_files(directory, short=True)
            pcm, meta = native_slice(p, 1_020_000_000, 1_182_500_000, finished=True)
            self.assertEqual(meta["silent_packets"], 1)
            self.assertEqual(meta["first_device_position"], 4200)
            self.assertEqual(len(pcm), 20 * 480 + 47)
            self.assertEqual(meta["last_packet"], 20)
            self.assertFalse(pcm.any())

    def test_timestamp_flags_positions_and_incomplete_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            for kwargs in ({"flags": 1}, {"flags": 4}, {"jump": 1}):
                with self.subTest(kwargs=kwargs):
                    p = self.packet_files(directory, **kwargs)
                    with self.assertRaises(ValueError):
                        native_slice(p, 1_020_000_000, 1_180_000_000, finished=True)
            p = self.packet_files(directory, cut=True)
            with self.assertRaises(NotReady):
                native_slice(p, 1_020_000_000, 1_199_000_000)
            with self.assertRaises(ValueError):
                native_slice(p, 1_020_000_000, 1_199_000_000, finished=True)
