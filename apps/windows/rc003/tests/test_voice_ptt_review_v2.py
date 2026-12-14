"""Regression fixes from independent review. No device/GUI/native effects.

Runs actual candidate public/serialized and classification method bodies;
peripheral fakes and limits are documented in ptt_policy_harness.py.
"""
import math
import threading
import unittest
from types import MethodType
from unittest.mock import patch
if __package__:
    from . import ptt_policy_harness as h
else:
    import ptt_policy_harness as h

class ReviewV2Tests(unittest.TestCase):
    def setUp(self):
        ids=patch.object(h.config,'_known_interval_button_ids',lambda:set(h.key_mapping.default_button_actions()))
        ids.start();self.addCleanup(ids.stop)

    def observe_producers(self,app,force_out_of_order=False):
        waiting={};workers=[];errors=[];allow_first=threading.Event()
        class ObservedLock:
            def __init__(self):self.lock=threading.RLock()
            def __enter__(self):
                signal=waiting.get(threading.current_thread().name)
                if signal is not None:signal.set()
                if force_out_of_order and threading.current_thread().name=='first-up':
                    if not allow_first.wait(1):raise AssertionError('second down must try arbitration first')
                self.lock.acquire();return self
            def __exit__(self,*args):
                self.lock.release()
                if force_out_of_order and threading.current_thread().name=='second-down':
                    allow_first.set()
        app._input_arbitration_lock=ObservedLock()
        def producer(name,pressed,at):
            app.clock.now=at;waiting[name]=threading.Event()
            def send():
                try:app._on_button_event('mic',pressed,event_source='hid')
                except BaseException as exc:errors.append(exc)
            thread=threading.Thread(target=send,name=name,daemon=True)
            workers.append(thread);thread.start()
            self.assertTrue(waiting[name].wait(1),'physical edge must enter arbitration')
        def join():
            for thread in workers:
                thread.join(1);self.assertFalse(thread.is_alive(),'observed edge must not deadlock')
            self.assertEqual(errors,[])
        return producer,join

    def test_early_up_retained_across_every_preparation_boundary(self):
        for phase in ('reload','mapping','capture','output','focus'):
            with self.subTest(phase=phase):
                a=h.fixture_public();send,join=self.observe_producers(a);seen=[]
                original={'reload':a._reload_settings_if_changed,'mapping':a._prepare_voice_mapping_locked,
                    'capture':a._arm_ime_voice_capture_locked,'output':a._voice_audio.open,
                    'focus':a._capture_voice_focus_before}[phase]
                def blocked(*args,**kwargs):
                    if not seen:
                        seen.append(True)
                        edge=a._voice_event_edges
                        self.assertIsNotNone(edge)
                        if phase in ('reload','mapping'):self.assertIsNone(a._voice_press_snapshot)
                        send('early-up',False,100.1)
                        self.assertEqual(edge.up_at,100.1)
                        a.clock.now=100.6
                    return original(*args,**kwargs)
                if phase=='reload':a._reload_settings_if_changed=blocked
                elif phase=='mapping':a._prepare_voice_mapping_locked=blocked
                elif phase=='capture':a._arm_ime_voice_capture_locked=blocked
                elif phase=='output':a._voice_audio.open=blocked
                else:a._capture_voice_focus_before=blocked
                a._on_button_event('mic',True,event_source='hid');join()
                self.assertNotIn('KEY_DOWN',a.events,repr(a.events))
                self.assertEqual(a.events.count('CYCLE'),1)
                self.assertEqual(a._voice_press_snapshot.up_at,100.1)
                self.assertEqual(a._voice_edge_next,a._voice_edge_ticket)

    def test_audio_first_physical_origin_reaches_timer_before_reload(self):
        a=h.fixture_public();send,join=self.observe_producers(a)
        a._begin_voice_mic_gesture('audio_started')
        a._handle_mic_button_pressed();old_timer=a.timers[0]
        owner=a._voice_press_snapshot.owner
        a.clock.now=100.1;once=[]
        def reload_blocked():
            if not once:
                once.append(1)
                self.assertEqual(a._voice_press_snapshot.down_at,100.1)
                a.clock.now=100.25;old_timer.fire() # old audio deadline, not physical deadline
                self.assertNotIn('KEY_DOWN',a.events)
                send('early-up',False,100.34) # physical 240ms, below T=250ms
                a.clock.now=100.7;a.timers[-1].fire()
                self.assertNotIn('KEY_DOWN',a.events)
        a._reload_settings_if_changed=reload_blocked
        a._on_button_event('mic',True,event_source='hid');join()
        self.assertIs(a._voice_press_snapshot.owner,owner)
        self.assertNotIn('KEY_DOWN',a.events)
        self.assertEqual(a.events.count('CYCLE'),1)

    def test_two_presses_observed_during_init_keep_separate_owners_and_fifo(self):
        a=h.fixture_public();send,join=self.observe_producers(a,force_out_of_order=True);records=[];calls=[]
        def mapping(*args,**kw):
            if not calls:
                calls.append(1);records.append(a._voice_event_edges)
                send('first-up',False,100.1)
                send('second-down',True,100.2);records.append(a._voice_edge_current)
                send('second-up',False,100.3)
                a.clock.now=100.8
            return True
        a._prepare_voice_mapping_locked=mapping
        a._on_button_event('mic',True,event_source='hid');join()
        self.assertIsNot(records[0].owner,records[1].owner)
        self.assertEqual(records[0].up_at,100.1);self.assertEqual(records[1].up_at,100.3)
        self.assertEqual(a.events.count('CYCLE'),2)
        self.assertNotIn('KEY_DOWN',a.events)
        self.assertIs(a._voice_press_snapshot.owner,records[1].owner)
        self.assertEqual(a._voice_edge_next,4)

    def test_duplicate_down_observed_before_snapshot_does_not_restart_press(self):
        a=h.fixture_public();send,join=self.observe_producers(a);records=[];calls=[]
        def mapping(*args,**kw):
            if not calls:
                calls.append(1);records.append(a._voice_event_edges)
                send('duplicate-down',True,100.05);records.append(a._voice_edge_current)
                send('physical-up',False,100.1);a.clock.now=100.6
            return True
        a._prepare_voice_mapping_locked=mapping
        a._on_button_event('mic',True,event_source='hid');join()
        self.assertIs(records[0],records[1]);self.assertEqual(a._voice_press_snapshot.down_at,100)
        self.assertEqual(a.events.count('CYCLE'),1);self.assertNotIn('KEY_DOWN',a.events)

    def test_finished_owner_without_up_cannot_reuse_old_mailbox_origin(self):
        a=h.fixture_public()
        a._on_button_event('mic',True,event_source='hid');old=a._voice_press_snapshot.owner
        a._voice_shortcut_physical_sources_down.clear()
        a._finish_voice_mic_gesture()
        a.clock.now=200
        a._on_button_event('mic',True,event_source='hid')
        self.assertIsNot(a._voice_press_snapshot.owner,old)
        self.assertEqual(a._voice_press_snapshot.down_at,200)
        self.assertAlmostEqual(a.timers[-1].delay,.25)
        self.assertNotIn('KEY_DOWN',a.events)

    def test_exception_during_prepare_retires_observed_ticket(self):
        a=h.fixture_public()
        def fail(*a,**kw):raise RuntimeError('simulated preparation failure')
        a._prepare_voice_mapping_locked=fail
        with self.assertRaisesRegex(RuntimeError,'simulated'):a._on_button_event('mic',True,event_source='hid')
        self.assertEqual(a._voice_edge_next,1)
        a.clock.now=100.1;a._on_button_event('mic',False,event_source='hid')
        self.assertEqual(a._voice_edge_next,2)
        self.assertEqual(a._voice_edge_ticket,2)

    def test_deadline_equal_before_and_after_no_wide_epsilon(self):
        for origin in (0.0,100.0,1_000_000.0,1_000_000_000.0):
            for milliseconds in (180,250,400,500,550):
                with self.subTest(origin=origin,T=milliseconds):
                    threshold=milliseconds/1000
                    deadline=origin+threshold
                    for at,expected in ((math.nextafter(deadline,-math.inf),True),
                            (deadline,False),(math.nextafter(deadline,math.inf),False)):
                        p=h.voice_gesture.VoicePressSnapshot(h.voice_gesture.VoiceTapPolicy(True,threshold),origin)
                        p.release(at)
                        self.assertEqual(p.is_tap(at),expected)
                        self.assertEqual(p.remaining(at)>0,expected)

    def exact_public_boundary(self,timer_first):
        for origin in (100.0,1_000_000.0):
            for milliseconds in (180,250,400,500,550):
                with self.subTest(origin=origin,T=milliseconds,timer_first=timer_first):
                    a=h.fixture_public(threshold=milliseconds);a.clock.now=origin
                    a._on_button_event('mic',True,event_source='hid')
                    a.clock.now=origin+milliseconds/1000
                    if timer_first:a.timers[-1].fire()
                    a._on_button_event('mic',False,event_source='hid')
                    if not timer_first:a.timers[0].fire()
                    self.assertEqual(a.events.count('KEY_DOWN'),1)
                    self.assertEqual(a.events.count('KEY_UP'),1)
                    self.assertNotIn('CYCLE',a.events)

    def test_exact_public_boundary_up_first(self):self.exact_public_boundary(False)
    def test_exact_public_boundary_timer_first(self):self.exact_public_boundary(True)

    def test_chromecast_delay_keeps_its_original_constant_without_snapshot(self):
        a=h.fixture(enabled=True,begin=False)
        self.assertEqual(a._chromecast_voice_press_delay(),h.chromecast_voice.TAP_MAX_SECONDS)
        a._config['voice_cycle_short_press']=False
        self.assertEqual(a._chromecast_voice_press_delay(),h.chromecast_voice.TAP_MAX_SECONDS)
        a._voice_slot_is_plugin=lambda slot:True
        self.assertEqual(a._chromecast_voice_press_delay(),0)

    def test_chromecast_short_tap_ignores_unrelated_rc003_snapshot(self):
        a=h.fixture(enabled=True,tap='disabled')
        self.assertFalse(a._voice_press_snapshot.policy.enabled)
        a._chromecast_voice_short_tap()
        self.assertEqual(a.events.count('CYCLE'),1)
        a._config['voice_cycle_short_press']=False
        a._chromecast_voice_short_tap()
        self.assertEqual(a.events.count('CYCLE'),1)

    def test_shared_cursor_and_rc003_optout_remain_independent(self):
        a=h.fixture(enabled=True,tap='disabled')
        for name in ('_active_voice_slot','_active_rc003_voice_slot','_advance_voice_cycle_slot_locked'):
            setattr(a,name,MethodType(getattr(h.Core,name),a))
        a._voice_cycle_slot=2
        self.assertTrue(a._voice_cycle_follows_mic())
        self.assertFalse(a._rc003_voice_cycle_follows_mic())
        a._chromecast_voice_short_tap()
        self.assertEqual(a._voice_cycle_slot,1)
        self.assertEqual(a._active_voice_slot(),1)
        self.assertEqual(a._active_rc003_voice_slot(),2)

if __name__=='__main__':unittest.main(verbosity=2)
