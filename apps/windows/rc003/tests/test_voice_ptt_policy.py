from __future__ import annotations
import copy
import unittest
from types import SimpleNamespace as NS
if __package__:
    from .ptt_policy_harness import fixture, release, config, key_mapping as km, voice_gesture as vg, UI
else:
    from ptt_policy_harness import fixture, release, config, key_mapping as km, voice_gesture as vg, UI

from unittest.mock import patch

class CandidateCase(unittest.TestCase):
    def setUp(self):
        # Isolate only the existing GUI-dependent RC003 key-ID enumeration.
        # Restore it after each test: never alter other device/config tests.
        ids = patch.object(config, '_known_interval_button_ids',
            lambda:set(km.default_button_actions()))
        ids.start();self.addCleanup(ids.stop)

class MigrationTests(CandidateCase):
    def old(self,slot=2):
        return {'bindings':{'mic':{'kind':f'voice_hold_{slot}','keys':[], 'inject_mode':'interception','future_parameter':{'keep':1}},'home':{'kind':'show_desktop','keys':[]}},'secondary_bindings':{'ok':{'long_press':{'kind':'shift_enter','keys':[]}}}}
    def test_slot2_exact_payload_and_unrelated_preserved(self):
        b=self.old();old=copy.deepcopy(b);self.assertTrue(config.migrate_default_mic_voice_card(b))
        self.assertEqual(b['secondary_bindings']['mic']['long_press'],old['bindings']['mic'])
        self.assertEqual(km.voice_slot_for_action(km.voice_action_for_button(b,'mic')),2)
        self.assertEqual(b['bindings']['mic']['kind'],'disabled')
        self.assertEqual(b['bindings']['home'],old['bindings']['home'])
        self.assertEqual(b['secondary_bindings']['ok'],old['secondary_bindings']['ok'])
    def test_idempotent(self):
        b=self.old();config.migrate_default_mic_voice_card(b);old=copy.deepcopy(b)
        self.assertFalse(config.migrate_default_mic_voice_card(b));self.assertEqual(b,old)
    def test_missing_secondary_map_migrates(self):
        b=self.old();del b['secondary_bindings'];self.assertTrue(config.migrate_default_mic_voice_card(b))
    def test_explicit_valid_hold_not_overwritten(self):
        b=self.old();b['secondary_bindings']['mic']={'long_press':{'kind':'voice_hold','keys':[]}}
        old=copy.deepcopy(b);self.assertFalse(config.migrate_default_mic_voice_card(b));self.assertEqual(b,old)
    def test_explicit_disabled_hold_not_overwritten(self):
        b=self.old();b['secondary_bindings']['mic']={'long_press':{'kind':'disabled','keys':[]}}
        old=copy.deepcopy(b);self.assertFalse(config.migrate_default_mic_voice_card(b));self.assertEqual(b,old)
    def test_double_action_is_preserved_during_migration(self):
        b=self.old();d={'kind':'show_desktop','keys':[]};b['secondary_bindings']['mic']={'double_click':d}
        self.assertTrue(config.migrate_default_mic_voice_card(b));self.assertEqual(b['secondary_bindings']['mic']['double_click'],d)
    def test_existing_tap_not_rewritten(self):
        b=fixture(enabled=True)._bindings;old=copy.deepcopy(b)
        self.assertFalse(config.migrate_default_mic_voice_card(b));self.assertEqual(b,old)
    def test_legacy_slot2_no_implicit_cycle_cursor(self):
        a=fixture(enabled=True);a._bindings=self.old();config.migrate_default_mic_voice_card(a._bindings)
        self.assertFalse(a._rc003_voice_cycle_follows_mic())

class PolicyTests(CandidateCase):
    def test_enabled_and_valid_are_both_required(self):
        for enabled,tap,expected in [(False,'voice_mode_cycle',False),(True,'disabled',False),
            (True,'voice_hold_2',False),(True,'nonsense',False),(True,'voice_mode_cycle',True)]:
            with self.subTest(enabled=enabled,tap=tap):
                a=fixture(enabled=enabled,tap=tap);self.assertEqual(a._voice_current_tap_policy().enabled,expected)
    def test_zero_conflict_is_fail_safe(self):
        a=fixture(enabled=True,threshold=0);p=a._voice_current_tap_policy()
        self.assertTrue(p.conflict);self.assertFalse(p.enabled);self.assertEqual(p.threshold_seconds,0)
        self.assertTrue(any('immediate PTT' in msg for _,msg in a._logger.entries))
    def test_zero_without_tap_is_not_conflict(self):
        for enabled,tap in [(False,'voice_mode_cycle'),(True,'disabled')]:
            a=fixture(enabled=enabled,tap=tap,threshold=0)
            self.assertEqual(config.voice_tap_validation_message(a._config,a._bindings),'')
    def test_no_override_uses_default_short_press_threshold_not_global(self):
        a=fixture(enabled=True);a._config['button_double_click_interval_ms']={};a._config['double_click_interval_ms']=400
        self.assertEqual(config.voice_tap_policy(a._config,a._bindings).threshold_seconds,.18)
        a._config['button_double_click_interval_ms']={'mic':120}
        self.assertEqual(config.voice_tap_policy(a._config,a._bindings).threshold_seconds,.12)
    def test_stored_no_tap_override_does_not_create_wait(self):
        a=fixture(enabled=False,threshold=700);self.assertEqual(a._ime_voice_classify_seconds(),0)
    def test_invalid_key_combo_not_valid_tap(self):
        a=fixture(enabled=True);a._bindings['bindings']['mic']={'kind':'key_combo','keys':['not_a_windows_key']}
        self.assertIsNone(km.voice_tap_action_for(a._bindings))
    def test_valid_key_combo_is_valid_tap(self):
        a=fixture(enabled=True);a._bindings['bindings']['mic']={'kind':'key_combo','keys':['ctrl','a']}
        self.assertIsNotNone(km.voice_tap_action_for(a._bindings))
    def test_existing_latch_contract_unchanged(self):
        now=[10.0];g=vg.VoiceGestureLatch(clock=lambda:now[0],tap_max_seconds=.55)
        self.assertEqual(g.on_press(),vg.VoiceGestureDecision.OPEN);now[0]+=.1
        self.assertEqual(g.on_release(),vg.VoiceGestureDecision.LATCH)

class StartupTests(CandidateCase):
    def test_disabled_tap_uses_no_classification_factory(self):
        a=fixture(enabled=False);self.assertTrue(a._handle_mic_button_pressed())
        self.assertEqual(a.timers,[]);self.assertEqual(a.events,['CAPTURE','KEY_DOWN','DELIVERY','MIC_OPEN'])
    def test_empty_tap_uses_no_classification_factory(self):
        a=fixture(enabled=True,tap='disabled');self.assertTrue(a._handle_mic_button_pressed());self.assertEqual(a.timers,[])
    def test_manual_zero_conflict_starts_ptt_not_failure(self):
        a=fixture(enabled=True,threshold=0);self.assertTrue(a._handle_mic_button_pressed())
        self.assertEqual(a.timers,[]);self.assertEqual(a.events.count('KEY_DOWN'),1)
    def test_active_tap_waits_until_visible_T(self):
        a=fixture(enabled=True,threshold=400);self.assertTrue(a._handle_mic_button_pressed())
        self.assertEqual(len(a.timers),1);self.assertAlmostEqual(a.timers[0].delay,.4)
        self.assertNotIn('KEY_DOWN',a.events);a.clock.advance(.4);a.timers[0].fire()
        self.assertEqual(a.events.count('KEY_DOWN'),1)
    def test_early_timer_does_not_fake_elapsed_clock(self):
        a=fixture(enabled=True);a._handle_mic_button_pressed();old=a.timers[0]
        old.fire();self.assertNotIn('KEY_DOWN',a.events);self.assertTrue(old.cancelled)
        a.clock.advance(.25);a.timers[-1].fire();self.assertEqual(a.events.count('KEY_DOWN'),1)
    def test_slow_init_does_not_restart_classification_clock(self):
        a=fixture(enabled=True);a._voice_audio.open=lambda:a.clock.advance(.4) or True
        a._handle_mic_button_pressed();self.assertEqual(a.timers,[])
        self.assertEqual(a.events.count('KEY_DOWN'),1)
    def test_short_physical_up_during_init_cannot_turn_into_hold(self):
        a=fixture(enabled=True)
        def slow_open():
            a.clock.advance(.125);a._voice_press_snapshot.release(a.clock());a.clock.advance(.6);return True
        a._voice_audio.open=slow_open;a._handle_mic_button_pressed();release(a)
        a._handle_rc003_voice_short_tap_locked('test')
        self.assertNotIn('KEY_DOWN',a.events);self.assertEqual(a.events.count('CYCLE'),1)
    def test_up_before_late_timer_still_commits_long_hold(self):
        a=fixture(enabled=True);a._handle_mic_button_pressed();release(a,elapsed=.75)
        self.assertEqual(a.events.count('KEY_DOWN'),1);self.assertEqual(a.events.count('KEY_UP'),1)
        a.timers[0].fire();self.assertEqual(a.events.count('KEY_DOWN'),1)
    def test_exact_T_release_first_is_hold(self):
        a=fixture(enabled=True);a._handle_mic_button_pressed();release(a,elapsed=.25)
        a._handle_rc003_voice_short_tap_locked('test');self.assertEqual(a.events.count('KEY_DOWN'),1);self.assertNotIn('CYCLE',a.events)
    def test_exact_T_timer_first_is_hold(self):
        a=fixture(enabled=True);a._handle_mic_button_pressed();a.clock.advance(.25);a.timers[0].fire();release(a)
        a._handle_rc003_voice_short_tap_locked('test');self.assertEqual(a.events.count('KEY_DOWN'),1);self.assertNotIn('CYCLE',a.events)
    def test_just_below_T_is_tap_once(self):
        a=fixture(enabled=True);a._handle_mic_button_pressed();release(a,elapsed=.249)
        a._handle_rc003_voice_short_tap_locked('one');a._handle_rc003_voice_short_tap_locked('duplicate')
        self.assertNotIn('KEY_DOWN',a.events);self.assertEqual(a.events.count('CYCLE'),1)
    def test_non_cycle_tap_reuses_existing_dispatch(self):
        a=fixture(enabled=True,tap='show_desktop');a._handle_mic_button_pressed();release(a,elapsed=.1)
        a._handle_rc003_voice_short_tap_locked('test');self.assertIn(('TAP','show_desktop'),a.events);self.assertNotIn('CYCLE',a.events)
    def test_no_tap_short_release_cannot_cycle(self):
        a=fixture(enabled=False);a._handle_mic_button_pressed();release(a,elapsed=.01)
        a._handle_rc003_voice_short_tap_locked('test');self.assertNotIn('CYCLE',a.events)
    def test_real_timer_start_failure_remains_fail_closed(self):
        a=fixture(enabled=True)
        def fail(delay,cb):raise RuntimeError('fake timer unavailable')
        a._voice_delayed_press_timer_factory=fail
        self.assertFalse(a._handle_mic_button_pressed());self.assertNotIn('KEY_DOWN',a.events);self.assertNotIn('MIC_OPEN',a.events)
    def test_native_failure_never_sends_mic_open(self):
        a=fixture();a._voice_shortcut.result=False
        self.assertFalse(a._handle_mic_button_pressed());self.assertNotIn('MIC_OPEN',a.events)

class OwnerTests(CandidateCase):
    def test_duplicate_down_does_not_change_owner_or_down_time(self):
        a=fixture(enabled=True);old=a._voice_press_snapshot;a.clock.advance(.2)
        self.assertFalse(a._begin_voice_mic_gesture('hid',physical_down=True));self.assertIs(a._voice_press_snapshot,old)
        self.assertEqual(old.down_at,100.0)
    def test_audio_first_adopts_physical_clock_without_duplicate_owner(self):
        a=fixture(enabled=True,begin=False)
        a._begin_voice_mic_gesture('audio_started')
        a._handle_mic_button_pressed();old=a.timers[0];owner=a._voice_press_snapshot.owner
        a.clock.advance(.05);a._voice_event_observed_at=a.clock()
        a._voice_shortcut_physical_sources_down.add('hid')
        self.assertFalse(a._begin_voice_mic_gesture('hid',physical_down=True))
        self.assertIs(a._voice_press_snapshot.owner,owner)
        self.assertEqual(a._voice_press_snapshot.down_at,100.05)
        self.assertTrue(old.cancelled)
        a.clock.advance(.2);old.fire();self.assertNotIn('KEY_DOWN',a.events)
        a.clock.advance(.05);a.timers[-1].fire();self.assertEqual(a.events.count('KEY_DOWN'),1)

    def test_old_classifier_callback_cannot_start_new_owner(self):
        a=fixture(enabled=True);a._handle_mic_button_pressed();old=a.timers[0]
        release(a,elapsed=.1);a._voice_mic_gesture_active=False;a._voice_event_observed_at=a.clock()
        a._begin_voice_mic_gesture('hid',physical_down=True);a._voice_shortcut_physical_sources_down.add('hid')
        a._handle_mic_button_pressed();owner=a._voice_press_snapshot.owner;token=a._voice_delayed_press_token
        old.fire();self.assertIs(a._voice_press_snapshot.owner,owner);self.assertIs(a._voice_delayed_press_token,token)
        self.assertNotIn('KEY_DOWN',a.events)
    def test_stale_tail_callback_does_not_clear_new_tail(self):
        a=fixture();a._arm_ime_voice_release_tail_locked(None,'old',.3);old=a.tail_timers[0]
        a._cancel_ime_voice_release_tail_locked();a._arm_ime_voice_release_tail_locked(None,'new',.3)
        current=a._ime_voice_release_tail_token;old.fire()
        self.assertIs(a._ime_voice_release_tail_token,current);self.assertNotIn('START_FLUSH',a.events)
        a.tail_timers[-1].fire();self.assertEqual(a.events.count('START_FLUSH'),1)
    def test_stale_flush_owner_cannot_touch_new_session(self):
        a=fixture();a._ime_voice_flush_owner=object();a._voice_pcm_forwarding_enabled=True
        a._ime_voice_flush_then_key_up(None,'old',object())
        self.assertEqual(a.events,[]);self.assertTrue(a._voice_pcm_forwarding_enabled)
    def test_old_delivery_token_cannot_flush_active_new_hold(self):
        a=fixture();owner=object();a._ime_voice_flush_owner=owner;a._ime_voice_delivery_token=object()
        a._voice_shortcut.controller.on_mic_button_pressed()
        a._ime_voice_flush_then_key_up(object(),'stale',owner)
        self.assertNotIn('FLUSH',a.events);self.assertTrue(a._voice_shortcut.controller.active)
    def test_fresh_physical_down_is_not_wallclock_debounced(self):
        a=fixture();a._ime_voice_release_tail_timer=object();self.assertFalse(a._ime_voice_press_is_debounced_locked())
        a._voice_shortcut_physical_sources_down.clear();self.assertTrue(a._ime_voice_press_is_debounced_locked())
    def test_no_tap_handoff_queues_without_classifier(self):
        a=fixture();a._ime_voice_handoff_pending=True;a._ime_voice_key_up_after_preroll=True
        a._voice_shortcut.pending_tokens=('old-key',);a._handle_mic_button_pressed()
        self.assertEqual(a.timers,[]);self.assertIsNotNone(a._ime_voice_pending_confirm_action)
        self.assertNotIn('KEY_DOWN',a.events);release(a,elapsed=.1)
        self.assertTrue(a._ime_voice_pending_confirm_release)
    def test_audio_fallback_release_cannot_end_physical_hold(self):
        a=fixture(enabled=True);a._handle_mic_button_pressed()
        a._release_voice_shortcut_edge_locked('audio stop')
        self.assertIsNotNone(a._voice_delayed_press_token);self.assertIsNone(a._voice_press_snapshot.up_at)

class FrozenSettingsTests(CandidateCase):
    def test_current_press_policy_frozen_next_press_refreshes(self):
        a=fixture(enabled=True);old=a._voice_current_tap_policy();a._config['voice_cycle_short_press']=False
        self.assertIs(a._voice_current_tap_policy(),old);self.assertTrue(a._voice_current_tap_policy().enabled)
        a._voice_mic_gesture_active=False;a._voice_event_observed_at=a.clock()
        a._begin_voice_mic_gesture('hid',physical_down=True);self.assertFalse(a._voice_current_tap_policy().enabled)
    def test_action_snapshot_is_frozen(self):
        a=fixture(enabled=True);a._bindings['bindings']['mic']={'kind':'show_desktop','keys':[]}
        self.assertEqual(a._voice_current_tap_policy().action.kind,km.ActionKind.VOICE_MODE_CYCLE)
    def test_edge_observed_before_serialization_lock(self):
        a=fixture();seen=[]
        a._on_button_event_serialized=lambda *args,**kw:seen.append(a._voice_event_observed_at)
        a.clock.advance(.125);a._on_button_event('mic',False,event_source='hid')
        self.assertEqual(a._voice_press_snapshot.up_at,100.125);self.assertEqual(seen,[100.125])
    def test_decision_metadata_is_once_bounded_and_owner_correlated(self):
        a=fixture(enabled=True);seen=[];a._diagnostic_trace.emit=lambda event,**kw:seen.append((event,kw))
        a._voice_press_snapshot.release(100.1)
        a._voice_record_press_decision(a._voice_press_snapshot)
        a._voice_record_press_decision(a._voice_press_snapshot)
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0][1]['owner_id'],id(a._voice_press_snapshot.owner))
        self.assertEqual(seen[0][1]['classification'],'tap')
        self.assertEqual(set(seen[0][1]),{'owner_id','held_ms','threshold_ms','tap_enabled','classification','clock_source'})
    def test_decision_diagnostic_failure_does_not_block_state(self):
        a=fixture(enabled=True);a._voice_press_snapshot.release(100.1)
        def fail(*args,**kw):raise RuntimeError('fake diagnostic failure')
        a._diagnostic_trace.emit=fail
        a._voice_record_press_decision(a._voice_press_snapshot)
        self.assertTrue(a._voice_press_snapshot.decision_logged)
        self.assertTrue(a._voice_press_snapshot.is_tap(a.clock()))

    def test_new_policy_logging_exception_does_not_block_gesture(self):
        a=fixture(begin=False,enabled=True,threshold=0)
        def fail(*a):raise RuntimeError('fake log failure')
        a._logger.warning=fail;a._logger.info=fail
        self.assertTrue(a._begin_voice_mic_gesture('hid',physical_down=True))

class UIRejectionTests(CandidateCase):
    def ui(self,a):
        u=UI();u._config=a._config;u._bindings=a._bindings;u.configurationReadOnly=False
        u._VOICE_PAGE_INDEX=2;u._BUTTONS_PAGE_INDEX=1;u.errors=[];u.signals=[]
        u._set_error_message=lambda *args:u.errors.append(args)
        u.voiceCycleConfigChanged=NS(emit=lambda:u.signals.append('cycle'))
        u.doubleClickIntervalChanged=NS(emit=lambda:u.signals.append('interval'))
        return u
    def test_enabling_tap_at_zero_rejected_before_save(self):
        a=fixture(enabled=False,threshold=0);u=self.ui(a);old=u._config
        new=dict(old,voice_cycle_short_press=True)
        self.assertFalse(u._save_voice_config_data(new));self.assertIs(u._config,old)
        self.assertTrue(u.errors);self.assertIn('大于0',u.errors[0][0])
    def test_setting_zero_with_valid_tap_rejected_before_save(self):
        a=fixture(enabled=True);u=self.ui(a);old=copy.deepcopy(u._config)
        self.assertFalse(u._save_button_interval_overrides({'mic':0},'ignored'))
        self.assertEqual(u._config,old);self.assertIn('大于0',u.errors[0][0])

if __name__=='__main__':unittest.main(verbosity=2)
