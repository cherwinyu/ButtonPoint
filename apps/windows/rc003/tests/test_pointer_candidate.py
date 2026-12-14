import unittest
from unittest.mock import Mock

from motedeck.pointer_candidate import OwnedAbsolutePointer, PointerCandidate, normalize_pixel


class PointerCandidateTests(unittest.TestCase):
    bounds = (-1920, -80, 2560, 1600)

    def test_delayed_readback_does_not_reset_w1_or_w2(self):
        for mode in ("W0", "W1", "W2", "W3"):
            with self.subTest(mode=mode):
                output = []
                candidate = PointerCandidate(
                    mode, lambda: (0, 0),
                    lambda x, y: (True, 0),
                    lambda x, y, flags: (output.append((x, y, flags)) or True, 0),
                )
                targets = [candidate.move(dx, 0, virtual=self.bounds, clip=None)[0]
                           for dx in (5, 7, -3)]
                expected = {"W0": [(5, 0), (7, 0), (-3, 0)],
                            "W1": [(5, 0), (12, 0), (9, 0)],
                            "W2": [(5, 0), (12, 0), (9, 0)],
                            "W3": [None, None, None]}
                self.assertEqual(targets, expected[mode])
                if mode == "W2":
                    self.assertEqual(output[-1], (normalize_pixel(9, -1920, 4480),
                                                  normalize_pixel(0, -80, 1680), 0xc001))
                if mode == "W3":
                    self.assertEqual(output[-1], (-3, 0, 1))

    def test_clip_external_rebase_and_new_gesture(self):
        candidate = PointerCandidate("W1", lambda: (0, 0), lambda *_: (True, 0), None)
        clip = (-10, -10, 10, 10)
        self.assertEqual(candidate.move(50, -50, virtual=self.bounds, clip=clip)[0], (9, -10))
        self.assertEqual(candidate.move(1, 1, virtual=self.bounds, clip=clip,
                                        external_base=(2, 3))[0], (3, 4))
        candidate.begin()
        self.assertEqual(candidate.move(1, 1, virtual=self.bounds, clip=clip)[0], (1, 1))

    def test_normalization_round_trips_virtual_desktop_pixels(self):
        for x in range(-1920, 2560):
            self.assertEqual(normalize_pixel(x, -1920, 4480) * 4480 // 65536, x + 1920)
        with self.assertRaises(ValueError):
            normalize_pixel(2560, -1920, 4480)

    def test_external_position_or_unconfirmed_submission_retires_owned_candidate(self):
        api = Mock()
        api.environment.return_value = {
            "dpi": "per_monitor", "virtual": self.bounds,
            "monitor": (-1920, -80, 0, 1600), "clip": None,
        }
        api.get_cursor_pos.return_value = (-90, 0)
        pointer = OwnedAbsolutePointer(api)
        pointer.begin()
        api.get_cursor_pos.return_value = (-70, 0)
        self.assertFalse(pointer.move(2, 0))
        api.inject_motion.assert_not_called()
        pointer.begin()
        api.inject_motion.return_value = (True, 0)
        self.assertFalse(pointer.move(2, 0))
        self.assertFalse(pointer.move(2, 0))
        pointer.begin()
        self.assertFalse(pointer.move(2, 0))
        self.assertEqual(api.inject_motion.call_count, 1)
