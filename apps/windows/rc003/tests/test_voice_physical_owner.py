"""Regression for a new HID down while the old utterance still drains.
No Windows API, input injection, audio or device resources are used.
"""
import logging
import threading
import unittest
from types import SimpleNamespace
from unittest import mock
from motedeck import app_voice_config, config, voice_gesture

class VoiceOwnershipTests(unittest.TestCase):
    def make_state(self):
        a=SimpleNamespace()
        a._voice_edge_condition=threading.Condition()
        a._config=config.default_config()
        a._bindings=config.default_key_bindings()
        a._logger=logging.getLogger('test.nb4.voice')
        a._diagnostic_trace=mock.Mock()
        a._voice_clock_now=lambda:20.0
        a._voice_event_observed_at=20.0
        a._voice_gesture=voice_gesture.VoiceGestureLatch()
        a._cancel_voice_hold_watchdog_locked=mock.Mock()
        a._release_voice_mic_gesture_latch_locked=lambda **kw: app_voice_config.VoiceConfigMixin._release_voice_mic_gesture_latch_locked(a,**kw)
        a._voice_delayed_press_token=None
        a._voice_mic_gesture_active=True
        a._voice_mic_gesture_sources_down=set()
        a._voice_shortcut_physical_sources_down={'hid_tap'}
        a._voice_press_snapshot=voice_gesture.VoicePressSnapshot(config.voice_tap_policy(a._config,a._bindings),10.0,physical_seen=True)
        a._voice_press_snapshot.release(11.0)
        a._voice_event_edges=voice_gesture.VoicePhysicalEdges(20.0)
        a._ime_voice_delivery_token=object()
        a._ime_voice_key_up_after_preroll=True
        return a
    def begin(self,a):
        return app_voice_config.VoiceConfigMixin._begin_voice_mic_gesture(a,'hid_tap',physical_down=True)
    def test_new_press_gets_new_owner_while_previous_delivery_drains(self):
        a=self.make_state();old=a._voice_press_snapshot;delivery=a._ime_voice_delivery_token
        self.assertTrue(self.begin(a))
        self.assertIsNot(a._voice_press_snapshot,old)
        self.assertIs(a._voice_press_snapshot.owner,a._voice_event_edges.owner)
        self.assertEqual(a._voice_press_snapshot.down_at,20.0)
        self.assertIsNone(a._voice_press_snapshot.up_at)
        self.assertIs(a._ime_voice_delivery_token,delivery)
        self.assertTrue(a._ime_voice_key_up_after_preroll)
        self.assertEqual(a._voice_shortcut_physical_sources_down,{'hid_tap'})
        self.assertEqual(a._voice_mic_gesture_sources_down,{'hid_tap'})
        a._voice_event_edges.release(21.0)
        if a._voice_press_snapshot.owner is a._voice_event_edges.owner:
            a._voice_press_snapshot.release(a._voice_event_edges.up_at)
        self.assertEqual(a._voice_press_snapshot.up_at,21.0)
    def test_same_unreleased_press_keeps_owner(self):
        a=self.make_state();a._voice_press_snapshot.up_at=None
        a._voice_event_edges.owner=a._voice_press_snapshot.owner
        old=a._voice_press_snapshot
        self.assertFalse(self.begin(a));self.assertIs(a._voice_press_snapshot,old)
    def test_old_queued_down_cannot_replace_newer_snapshot(self):
        a=self.make_state();a._voice_event_edges.down_at=9.0
        old=a._voice_press_snapshot
        self.assertFalse(self.begin(a));self.assertIs(a._voice_press_snapshot,old)
    def test_audio_first_attaches_to_first_physical_owner(self):
        a=self.make_state();a._voice_press_snapshot.physical_seen=False;a._voice_press_snapshot.up_at=None
        old=a._voice_press_snapshot
        self.assertFalse(self.begin(a));self.assertIs(a._voice_press_snapshot,old)
        self.assertIs(old.owner,a._voice_event_edges.owner)
        self.assertEqual(old.down_at,20.0)


class PhysicalOwnerPipelineTests(unittest.TestCase):
    """Real RC003App admission + IME pipeline; fake native/audio endpoints.

    The first real preroll thread remains blocked while new HID edges run.
    No helper is allowed to finish that preroll before the next down.
    """
    def setUp(self):
        from tests import test_ime_voice_delivery as delivery
        self.fixture=delivery.ImeVoiceDeliverySimulationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.app=self.fixture.app
        self.app._auto_complete_ime=False
        self.fixture._auto_complete_ime=False
        self.now=[100.0]
        self.app._voice_event_clock=lambda:self.now[0]
        self.app._voice_gesture=voice_gesture.VoiceGestureLatch(clock=lambda:self.now[0])
        self.app._show_voice_mode_toast=mock.Mock()
        self.app._hide_voice_mode_toast=mock.Mock()
        self.app._voice_cycle_slots=lambda:[1]
        self.timers=self.fixture._use_manual_press_timers()
        self.calls=[]
        down,up=self.fixture._patch_voice_keys(self.calls)
        down.start();self.addCleanup(down.stop)
        up.start();self.addCleanup(up.stop)
        self.entered=threading.Event();self.resume=threading.Event()
        self.addCleanup(self.resume.set)
        # A slow enqueue must not consume the first frame's pacing interval.
        # Only drain() or test cleanup may release the blocked worker.
        self.app._ime_voice_preroll_clock = lambda: 0.0
        def block_preroll(_seconds):
            self.entered.set()
            self.resume.wait()
        self.app._ime_voice_preroll_sleep = block_preroll
        self.app._ime_voice_min_preroll_seconds=0.0
    def edge(self,down,source='hid_tap',advance=0.05):
        self.now[0]+=advance
        type(self.app)._on_button_event(self.app,'mic',down,event_source=source)
    def confirm(self):
        self.now[0]+=0.30
        self.assertTrue(self.timers)
        self.timers.pop(0).fire()
    def start_blocked_utterance(self):
        self.edge(True)
        self.app._on_pcm_frame([17]*240)
        self.confirm()
        self.fixture._ime_settle_timers.pop(0).fire()
        self.assertTrue(self.entered.wait(1))
        self.old_thread=self.app._ime_voice_preroll_thread
        self.addCleanup(lambda:self.old_thread.join(3))
        # LIFO: unblock before joining even if an assertion fails.
        self.addCleanup(self.resume.set)
        self.old_owner=self.app._voice_press_snapshot.owner
        self.old_delivery=self.app._ime_voice_delivery_token
        self.edge(False)
        self.assertTrue(self.old_thread.is_alive())
        self.assertTrue(self.app._voice_mic_gesture_active)
        self.assertIsNotNone(self.app._voice_press_snapshot.up_at)
    def drain(self):
        self.assertTrue(self.old_thread.is_alive())
        self.assertFalse(self.resume.is_set())
        self.resume.set();self.old_thread.join(3)
        self.assertFalse(self.old_thread.is_alive())
        self.fixture._complete_ime_settle_and_preroll()
        self.fixture._wait_flush_thread()
    def test_new_hid_owner_while_old_preroll_is_blocked(self):
        self.start_blocked_utterance()
        self.edge(True)
        press=self.app._voice_press_snapshot
        self.assertIsNot(press.owner,self.old_owner)
        self.assertIs(press.owner,self.app._voice_edge_current.owner)
        self.assertIsNone(press.up_at)
        self.assertIs(self.app._ime_voice_delivery_token,self.old_delivery)
        self.assertEqual([x[0] for x in self.calls],['down'])
        self.edge(False)
        self.assertIsNotNone(press.up_at)
        self.assertNotIn('hid_tap',self.app._voice_shortcut_physical_sources_down)
        self.drain()
        self.assertEqual([x[0] for x in self.calls],['down','up'])
    def test_many_short_represses_and_duplicate_then_new_long_hold(self):
        self.start_blocked_utterance()
        owners=[self.old_owner]
        for _ in range(5):
            self.edge(True)
            press=self.app._voice_press_snapshot
            self.assertTrue(all(press.owner is not old for old in owners))
            owners.append(press.owner)
            self.assertIs(press.owner,self.app._voice_edge_current.owner)
            self.edge(True,advance=0.001)  # duplicate same-source HID down
            self.assertIs(self.app._voice_press_snapshot,press)
            self.edge(False)
            self.assertIsNotNone(press.up_at)
            self.assertFalse(self.app._voice_pcm_forwarding_enabled)
            self.assertEqual([x[0] for x in self.calls],['down'])
            self.assertTrue(self.old_thread.is_alive())
        self.edge(True)
        final=self.app._voice_press_snapshot
        self.assertTrue(all(final.owner is not old for old in owners))
        self.app._on_pcm_frame([29]*240)
        self.confirm()
        self.assertEqual([x[0] for x in self.calls],['down'])
        self.drain()
        self.fixture._complete_ime_settle_and_preroll()
        self.edge(False,advance=0.5)
        self.fixture._complete_ime_settle_and_preroll()
        self.fixture._wait_flush_thread()
        self.assertEqual([x[0] for x in self.calls],['down','up','down','up'])
        self.assertFalse(self.app._voice_shortcut.controller.active)
        self.assertFalse(self.app._voice_shortcut_physical_sources_down)
        written=[tuple(x) for x in self.app._voice_audio.sink.write_calls]
        self.assertEqual(written.count(tuple([17]*240)),1)
        self.assertEqual(written.count(tuple([29]*240)),1)
    def test_queued_old_up_cannot_release_a_replacement_owner(self):
        self.edge(True)
        old=self.app._voice_edge_current
        events=[]
        with mock.patch.object(self.app,'_on_button_event_serialized',side_effect=lambda *a,**kw:events.append(a)):
            with self.app._input_arbitration_lock:
                worker=threading.Thread(target=lambda:self.edge(False))
                worker.start()
                with self.app._voice_edge_condition:
                    self.assertTrue(self.app._voice_edge_condition.wait_for(lambda:old.up_at is not None,timeout=1))
                # A newer session is published while the old observed up waits.
                replacement=voice_gesture.VoicePressSnapshot(self.app._voice_press_snapshot.policy,self.now[0]+1,physical_seen=True)
                self.app._voice_press_snapshot=replacement
                current=voice_gesture.VoicePhysicalEdges(replacement.down_at,owner=replacement.owner,sources_down={'hid_tap'},attached=True)
                self.app._voice_edge_current=current
            worker.join(2);self.assertFalse(worker.is_alive())
        self.assertEqual(events,[])
        self.assertIsNone(replacement.up_at)
        self.assertEqual(current.sources_down,{'hid_tap'})
