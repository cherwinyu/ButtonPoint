"""Queued released utterances must keep KEY_UP debt through handoff delivery.

These tests are hermetic: they bind the real VoiceCaptureMixin methods onto a
stub controller and never open Bluetooth, IME, audio devices, or native UI.
"""

from __future__ import annotations

import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


# This module is hermetic through the fake controller below; its real module
# dependencies are now import-safe on every platform. Empty sys.modules stubs
# hid missing API members when run after another suite and broke isolated runs.
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from motedeck.app_voice_capture import VoiceCaptureMixin  # noqa: E402


class _FakeController:
    def __init__(self) -> None:
        self.active = True
        self.cancelled = False

    def cancel_pending(self) -> None:
        self.cancelled = True


class _FakeShortcut:
    def __init__(self) -> None:
        self.lock = object()
        self.controller = _FakeController()
        self.applied = []

    def apply(self, action, voice_slot=None, inject_mode=None):
        self.applied.append((action, voice_slot, inject_mode))
        return True


class _HandoffReleaseHarness(VoiceCaptureMixin):
    """Minimal owner for handoff delivery and preroll finish methods."""

    def __init__(self, *, physical_down: bool = False) -> None:
        self._logger = logging.getLogger("handoff-release-debt")
        self._physical_down = physical_down
        self._voice_pcm_forwarding_enabled = True
        self._ime_voice_pending_confirm_action = "KEY_DOWN"
        self._ime_voice_pending_confirm_slot = 1
        self._ime_voice_pending_confirm_release = True
        self._ime_voice_handoff_pending = True
        self._ime_voice_key_up_after_preroll = False
        self._ime_voice_capture_pending = True
        self._ime_voice_capture_slot = 1
        self._ime_voice_delivery_token = None
        self._ime_voice_output_generation = None
        self._ime_voice_prefix_frozen = False
        self._ime_voice_preroll_playing = True
        self._ime_voice_preroll_slot = 1
        self._ime_voice_preroll_submitted_frames = 3
        self._ime_voice_preroll_submitted_samples = 720
        self._voice_audio = SimpleNamespace(writer=None)
        self._voice_shortcut = _FakeShortcut()
        self._flush_reasons = []
        self._reset_capture_calls = 0
        self._reset_prefix_calls = 0
        self._latch_releases = 0
        self._playback_unmute_started = 0
        self._playback_unmute_revoked = 0
        self._capture_switch_applied = 0
        self._tsf_slots = []

    def _physical_voice_button_is_down_locked(self) -> bool:
        return self._physical_down

    def _arm_ime_voice_settle_locked(self, slot, token) -> bool:
        return True

    def _ime_delivery_owns_token_locked(self, token: object) -> bool:
        return token is self._ime_voice_delivery_token

    def _reset_ime_voice_capture_locked(self) -> None:
        self._reset_capture_calls += 1
        self._ime_voice_capture_pending = False

    def _reset_ime_voice_prefix_and_backlog_locked(self) -> None:
        self._reset_prefix_calls += 1

    def _schedule_ime_output_flush_then_key_up_locked(self, reason: str) -> None:
        self._flush_reasons.append(reason)
        self._ime_voice_key_up_after_preroll = True

    def _release_voice_mic_gesture_latch_locked(self) -> None:
        self._latch_releases += 1

    def _playback_owner_locked(self):
        return "test-owner"

    def _revoke_physical_playback_locked(self, owner) -> None:
        self._playback_unmute_revoked += 1
        self._revoked_owners = getattr(self, "_revoked_owners", [])
        self._revoked_owners.append(owner)

    def _begin_playback_unmute_locked(self) -> None:
        self._playback_unmute_started += 1

    def _apply_ime_capture_switch_locked(self):
        self._capture_switch_applied += 1
        return True

    def _cancel_uncommitted_playback_unmute_locked(self) -> None:
        return None

    def _switch_voice_tsf_locked(self, slot) -> None:
        self._tsf_slots.append(slot)

    def _deliver_playback_unmute_hotkey_locked(self, deliver) -> bool:
        return bool(deliver())

    def _voice_slot_inject_mode(self, slot):
        return "test"

    def _cancel_ime_voice_capture_locked(self, reason: str) -> None:
        raise AssertionError(f"handoff must not cancel capture: {reason}")

    def _finish_voice_mic_gesture(self) -> None:
        raise AssertionError("released handoff must not finish the gesture before flush")


class ImeVoiceHandoffReleaseDebtTests(unittest.TestCase):
    def test_begin_does_not_drop_explicit_release_after_shared_flag_cleared(self):
        harness = _HandoffReleaseHarness()
        harness._ime_voice_pending_confirm_release = False
        harness._ime_voice_key_up_after_preroll = True

        started = harness._begin_ime_voice_delivery_locked(1, confirm_release=True)

        self.assertTrue(started)
        self.assertTrue(
            harness._ime_voice_key_up_after_preroll,
            "explicit confirm_release must survive delivery initialization",
        )
        self.assertFalse(harness._voice_pcm_forwarding_enabled)

    def test_begin_without_release_still_allows_live_delivery(self):
        harness = _HandoffReleaseHarness(physical_down=True)
        harness._ime_voice_pending_confirm_release = False
        harness._ime_voice_key_up_after_preroll = True

        harness._begin_ime_voice_delivery_locked(1)

        self.assertFalse(
            harness._ime_voice_key_up_after_preroll,
            "a still-held press must not inherit a previous KEY_UP debt",
        )

    def test_handoff_of_already_released_press_keeps_key_up_debt(self):
        harness = _HandoffReleaseHarness(physical_down=False)
        harness._maybe_start_ime_voice_handoff_delivery_locked()

        self.assertIsNone(harness._ime_voice_pending_confirm_action)
        self.assertFalse(harness._ime_voice_pending_confirm_release)
        self.assertFalse(harness._ime_voice_handoff_pending)
        self.assertTrue(
            harness._ime_voice_key_up_after_preroll,
            "handoff must not clear KEY_UP debt after reading the queued release",
        )
        self.assertEqual(harness._voice_shortcut.applied, [("KEY_DOWN", 1, "test")])
        self.assertEqual(
            harness._playback_unmute_started,
            0,
            "a physically released handoff must not arm a new playback generation",
        )
        self.assertEqual(harness._playback_unmute_revoked, 1)
        self.assertEqual(harness._tsf_slots, [1])

    def test_released_queued_utterance_self_finishes_after_preroll(self):
        harness = _HandoffReleaseHarness(physical_down=False)
        harness._maybe_start_ime_voice_handoff_delivery_locked()
        token = harness._ime_voice_delivery_token
        self.assertIsNotNone(token)

        harness._finish_ime_voice_preroll_locked(token, live=True)

        self.assertEqual(harness._flush_reasons, ["ime preroll finished"])
        self.assertFalse(
            harness._voice_pcm_forwarding_enabled,
            "a released utterance must not go live and wait for a later press",
        )
        self.assertTrue(harness._ime_voice_key_up_after_preroll)
        self.assertEqual(harness._latch_releases, 1)
        self.assertIsNotNone(
            harness._ime_voice_delivery_token,
            "delivery token must stay until flush then KEY_UP finishes",
        )

    def test_held_handoff_can_still_go_live_after_preroll(self):
        harness = _HandoffReleaseHarness(physical_down=True)
        harness._ime_voice_pending_confirm_release = False
        harness._maybe_start_ime_voice_handoff_delivery_locked()
        token = harness._ime_voice_delivery_token

        harness._finish_ime_voice_preroll_locked(token, live=True)

        self.assertEqual(harness._flush_reasons, [])
        self.assertTrue(harness._voice_pcm_forwarding_enabled)
        self.assertFalse(harness._ime_voice_key_up_after_preroll)
        self.assertIsNone(harness._ime_voice_delivery_token)
        self.assertEqual(harness._playback_unmute_started, 1)
        self.assertEqual(harness._playback_unmute_revoked, 0)


if __name__ == "__main__":
    unittest.main()
