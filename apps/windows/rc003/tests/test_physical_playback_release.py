"""Physical playback permission versus delayed IME KEY_UP.

These tests seal the voice path: no Win32 hooks, no real keys, no microphone,
and no audio devices. They bind the real handoff and release methods onto a
plain object and use the synchronous playback guard with fake sessions.
"""
from __future__ import annotations

import logging
import sys
import threading
import types
import unittest
from dataclasses import replace
from types import MethodType, SimpleNamespace


def _seal_qt() -> None:
    """Keep this module from importing the real Qt libraries."""

    if "PySide6" in sys.modules and not isinstance(sys.modules["PySide6"], types.ModuleType):
        return
    try:
        import PySide6.QtCore  # noqa: F401
        return
    except Exception:
        pass
    qt = types.ModuleType("PySide6")
    core = types.ModuleType("PySide6.QtCore")

    class QObject:
        pass

    def Signal(*_args, **_kwargs):
        return lambda *_a, **_k: None

    def Slot(*_args, **_kwargs):
        def decorate(fn):
            return fn
        return decorate

    core.QObject = QObject
    core.Signal = Signal
    core.Slot = Slot
    qt.QtCore = core
    sys.modules["PySide6"] = qt
    sys.modules["PySide6.QtCore"] = core


_seal_qt()

from motedeck.app_voice_capture import VoiceCaptureMixin
from motedeck.app_voice_config import VoiceConfigMixin
from motedeck import playback_unmute_guard as unmute, voice_gesture
from tests.test_playback_unmute_guard import FakeCatalog, FakeSink, session


def _bind(subject, owner, name):
    setattr(subject, name, MethodType(getattr(owner, name), subject))


class _Timer:
    def __init__(self, delay, callback):
        self.delay = delay
        self.callback = callback
        self.started = False

    def start(self):
        self.started = True

    def cancel(self):
        return None


class ReleasedHandoffTests(unittest.TestCase):
    def _subject(self):
        catalog = FakeCatalog([session(key="endpoint|qq", image="qqmusic.exe")])
        sinks = []

        def sink_factory(count):
            sink = FakeSink(count)
            sinks.append(sink)
            return sink

        guard = unmute.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            switch_at_write=lambda: True,
            catalog_factory=lambda: catalog,
            sink_factory=sink_factory,
            backend_available=True,
            synchronous=True,
            logger=logging.getLogger("test.playback.release"),
        )
        subject = SimpleNamespace(
            _config={"voice_key_configs": []},
            _logger=logging.getLogger("test.playback.release"),
            _playback_unmute_guard=guard,
            _playback_unmute_generation=0,
            _playback_unmute_hotkey_generation=None,
            _ime_voice_pending_confirm_action="hold",
            _ime_voice_pending_confirm_slot=1,
            _ime_voice_pending_confirm_release=True,
            _ime_voice_handoff_pending=True,
            _ime_voice_key_up_after_preroll=False,
            _ime_voice_capture_pending=True,
            _ime_voice_capture_slot=1,
            _ime_voice_capture_frames=[],
            _ime_voice_capture_samples=0,
            _ime_voice_prefix_frames=[],
            _ime_voice_prefix_samples=0,
            _ime_voice_prefix_frozen=False,
            _ime_voice_live_backlog=[],
            _ime_voice_live_backlog_samples=0,
            _ime_voice_delivery_token=None,
            _ime_voice_output_generation=None,
            _ime_voice_settle_timer=None,
            _ime_voice_settle_token=None,
            _ime_voice_settle_slot=None,
            _ime_voice_preroll_playing=False,
            _ime_voice_preroll_slot=None,
            _ime_voice_preroll_submitted_frames=0,
            _ime_voice_preroll_submitted_samples=0,
            _voice_pcm_forwarding_enabled=False,
            _voice_audio=SimpleNamespace(writer=None),
            _voice_shortcut=SimpleNamespace(
                apply=lambda *args, **kwargs: True,
                lock=SimpleNamespace(),
            ),
            _catalog=catalog,
            _sinks=sinks,
            flush_reasons=[],
        )
        subject._playback_unmute_enabled = lambda: True
        subject._ensure_playback_unmute_guard = lambda: guard
        subject._apply_ime_capture_switch_locked = lambda: True
        subject._switch_voice_tsf_locked = lambda slot: None
        subject._voice_slot_inject_mode = lambda slot: "ime"
        subject._physical_voice_button_is_down_locked = lambda: False
        subject._cancel_ime_voice_capture_locked = lambda reason: None
        subject._finish_voice_mic_gesture = lambda: None
        subject._restore_ime_capture_switch_locked = lambda: True
        subject._ime_voice_settle_timer_factory = _Timer
        subject._schedule_ime_output_flush_then_key_up_locked = (
            lambda reason: subject.flush_reasons.append(reason)
        )
        subject._release_voice_mic_gesture_latch_locked = lambda **kwargs: None
        for name in (
            "_playback_authority",
            "_playback_owner_locked",
            "_revoke_physical_playback_locked",
            "_begin_playback_unmute_locked",
            "_cancel_uncommitted_playback_unmute_locked",
            "_stop_committed_playback_unmute_locked",
            "_deliver_playback_unmute_hotkey_locked",
            "_wetype_continuation_press_locked",
            "_begin_ime_voice_delivery_locked",
            "_arm_ime_voice_settle_locked",
            "_cancel_ime_voice_settle_locked",
            "_maybe_start_ime_voice_handoff_delivery_locked",
            "_ime_delivery_owns_token_locked",
            "_reset_ime_voice_capture_locked",
            "_reset_ime_voice_prefix_and_backlog_locked",
            "_finish_ime_voice_preroll_locked",
        ):
            _bind(subject, VoiceCaptureMixin, name)
        return subject, guard

    def test_already_released_handoff_keeps_flush_and_does_not_go_live(self):
        subject, _guard = self._subject()
        subject._maybe_start_ime_voice_handoff_delivery_locked()
        self.assertTrue(subject._ime_voice_key_up_after_preroll)
        token = subject._ime_voice_delivery_token
        self.assertIsNotNone(token)
        subject._finish_ime_voice_preroll_locked(token, live=True)
        self.assertEqual(subject.flush_reasons, ["ime preroll finished"])
        self.assertFalse(subject._voice_pcm_forwarding_enabled)
        self.assertIs(subject._ime_voice_delivery_token, token)

    def test_released_handoff_does_not_open_playback_permission(self):
        subject, guard = self._subject()
        subject._maybe_start_ime_voice_handoff_delivery_locked()
        self.assertFalse(guard._gate_open)
        self.assertEqual(guard.writes, [])
        self.assertNotIn("gate_open", guard.decisions)


class PhysicalReleaseBarrierTests(unittest.TestCase):
    def test_deferred_key_up_still_revokes_playback_permission(self):
        catalog = FakeCatalog([session(key="endpoint|qq", image="qqmusic.exe")])
        guard = unmute.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            switch_at_write=lambda: True,
            catalog_factory=lambda: catalog,
            sink_factory=FakeSink,
            backend_available=True,
            synchronous=True,
            logger=logging.getLogger("test.playback.release"),
        )
        owner = object()
        press = SimpleNamespace(owner=owner, up_at=None, release=lambda at: None)
        press.release = lambda at, press=press: setattr(press, "up_at", at)
        subject = SimpleNamespace(
            _logger=logging.getLogger("test.playback.release"),
            _playback_unmute_guard=guard,
            _playback_unmute_generation=0,
            _playback_unmute_hotkey_generation=None,
            _voice_press_snapshot=press,
            _voice_mic_gesture_active=True,
            _voice_clock_now=lambda: 10.0,
            _voice_delayed_press_token=None,
            _ime_voice_pending_confirm_action=None,
            _plugin_voice_audio_active=False,
            _plugin_voice_capture_pending=False,
            _plugin_voice_press_token=None,
            _plugin_voice_injected_tokens=None,
            _physical_down=False,
            flush_reasons=[],
        )
        subject._playback_unmute_enabled = lambda: True
        subject._ensure_playback_unmute_guard = lambda: guard
        subject._physical_voice_button_is_down_locked = lambda: subject._physical_down
        subject._defer_ime_key_up_if_needed_locked = (
            lambda reason: subject.flush_reasons.append(reason) or True
        )
        for name in (
            "_playback_authority",
            "_playback_owner_locked",
            "_revoke_physical_playback_locked",
            "_begin_playback_unmute_locked",
            "_cancel_uncommitted_playback_unmute_locked",
            "_stop_committed_playback_unmute_locked",
            "_deliver_playback_unmute_hotkey_locked",
        ):
            _bind(subject, VoiceCaptureMixin, name)
        _bind(subject, VoiceConfigMixin, "_release_voice_shortcut_edge_locked")

        subject._physical_down = True
        subject._begin_playback_unmute_locked()
        self.assertTrue(subject._deliver_playback_unmute_hotkey_locked(lambda: True))
        self.assertTrue(guard._gate_open)
        subject._physical_down = False
        self.assertTrue(subject._release_voice_shortcut_edge_locked("physical mic release"))
        self.assertEqual(subject.flush_reasons, ["physical mic release"])
        self.assertFalse(guard._gate_open)
        self.assertIn(subject._playback_unmute_generation, guard._ended)
        self.assertEqual(guard.writes, [])


class AudioFirstPlaybackTests(unittest.TestCase):
    def test_physical_edges_take_over_the_audio_first_playback_generation(self):
        for released in (False, True):
            with self.subTest(released_before_attachment=released):
                meeting = session(key="speakers|meeting", image="WWMApp.exe")
                catalog = FakeCatalog([meeting])
                guard = unmute.PlaybackUnmuteGuard(
                    switch_enabled=lambda: True,
                    catalog_factory=lambda: catalog,
                    sink_factory=FakeSink,
                    backend_available=True,
                    synchronous=True,
                )
                edges = voice_gesture.VoicePhysicalEdges(10.0)
                if released:
                    edges.release(11.0)
                press = voice_gesture.VoicePressSnapshot(
                    voice_gesture.VoiceTapPolicy(False, 0.0), 10.01
                )
                subject = SimpleNamespace(
                    _logger=logging.getLogger("test.playback.release"),
                    _playback_unmute_guard=guard,
                    _playback_unmute_generation=0,
                    _playback_unmute_hotkey_generation=None,
                    _voice_press_snapshot=press,
                    _voice_delayed_press_token=None,
                    _voice_mic_gesture_active=True,
                    _voice_mic_gesture_sources_down=set(),
                    _voice_event_edges=edges,
                    _voice_edge_condition=threading.Condition(),
                    _playback_unmute_enabled=lambda: True,
                    _ensure_playback_unmute_guard=lambda: guard,
                )
                for name in (
                    "_playback_authority",
                    "_playback_owner_locked",
                    "_revoke_physical_playback_locked",
                    "_begin_playback_unmute_locked",
                    "_deliver_playback_unmute_hotkey_locked",
                ):
                    _bind(subject, VoiceCaptureMixin, name)
                provisional_owner = press.owner
                subject._begin_playback_unmute_locked()
                self.assertTrue(guard.subscribed(1))

                self.assertFalse(VoiceConfigMixin._begin_voice_mic_gesture(
                    subject, "hid_tap", physical_down=True
                ))
                self.assertIs(press.owner, edges.owner)
                self.assertIsNot(press.owner, provisional_owner)

                self.assertTrue(subject._deliver_playback_unmute_hotkey_locked(lambda: True))
                catalog.sessions[meeting.key] = replace(meeting, muted=True)
                guard.inject_mute(0)
                if released:
                    self.assertEqual(guard.writes, [])
                    self.assertFalse(guard.subscribed(1))
                else:
                    self.assertEqual(guard.writes, [meeting.key])
                    subject._revoke_physical_playback_locked(edges.owner)
                    self.assertFalse(guard.subscribed(1))
                guard.shutdown()


class OwnerIdentityTests(unittest.TestCase):
    def test_stale_release_cannot_revoke_the_new_owner(self):
        authority = unmute.PhysicalPlaybackAuthority()
        old = object()
        new = object()
        self.assertTrue(authority.arm(old, 1))
        self.assertEqual(authority.release(old), 1)
        self.assertTrue(authority.arm(new, 2))
        self.assertIsNone(authority.release(old))
        self.assertTrue(authority.permits(new, 2))
        self.assertFalse(authority.arm(old, 3))

    def test_repeated_release_does_not_arm_again(self):
        authority = unmute.PhysicalPlaybackAuthority()
        owner = object()
        self.assertTrue(authority.arm(owner, 4))
        self.assertEqual(authority.release(owner), 4)
        self.assertIsNone(authority.release(owner))
        self.assertFalse(authority.arm(owner, 5))

    def test_release_during_subscribe_never_opens_the_gate(self):
        catalog = FakeCatalog([session(key="endpoint|qq", image="qqmusic.exe")])
        guard = unmute.PlaybackUnmuteGuard(
            switch_enabled=lambda: True,
            switch_at_write=lambda: True,
            catalog_factory=lambda: catalog,
            sink_factory=FakeSink,
            backend_available=True,
            synchronous=True,
            logger=logging.getLogger("test.playback.release"),
        )
        owner = object()
        subject = SimpleNamespace(
            _logger=logging.getLogger("test.playback.release"),
            _playback_unmute_guard=guard,
            _playback_unmute_generation=0,
            _playback_unmute_hotkey_generation=None,
            _voice_press_snapshot=SimpleNamespace(owner=owner),
        )
        subject._playback_unmute_enabled = lambda: True
        subject._ensure_playback_unmute_guard = lambda: guard
        for name in (
            "_playback_authority",
            "_playback_owner_locked",
            "_revoke_physical_playback_locked",
            "_begin_playback_unmute_locked",
            "_deliver_playback_unmute_hotkey_locked",
        ):
            _bind(subject, VoiceCaptureMixin, name)
        original = catalog.open

        def opening():
            subject._revoke_physical_playback_locked(owner)
            original()

        catalog.open = opening
        subject._begin_playback_unmute_locked()
        self.assertFalse(guard._gate_open)
        self.assertIn(1, guard._ended)
        self.assertTrue(subject._deliver_playback_unmute_hotkey_locked(lambda: True))
        self.assertFalse(guard._gate_open)
        self.assertEqual(guard.writes, [])
        guard.shutdown()
        self.assertEqual(guard.writes, [])
