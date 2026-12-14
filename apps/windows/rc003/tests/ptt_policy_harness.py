"""Executes verbatim candidate method ASTs, with native/audio boundaries faked.

This is an isolated method-unit harness, NOT a complete RC003App import,
GUI test, Windows integration test or production-constructor acceptance.
No production application, timer thread, file write, device open or native input runs.
"""
from __future__ import annotations
import ast
import __future__
import logging
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS, MethodType

SOURCE = Path(__file__).resolve().parents[1]/'src'
sys.path.insert(0, str(SOURCE))
from motedeck import config, key_mapping, voice_gesture, voice_controller, chromecast_voice
from motedeck import voice_setup_verification
from motedeck.app_voice_config import _trace_ime_capture_route

APP_METHODS = {
    '_voice_current_tap_policy', '_voice_clock_now', '_voice_record_press_decision', '_voice_shortcut_press_delay_enabled',
    '_ime_voice_classify_seconds', '_arm_voice_shortcut_press_delay_locked',
    '_cancel_voice_shortcut_press_delay_locked', '_drop_voice_delayed_press_locked',
    '_voice_shortcut_press_delay_elapsed', '_voice_shortcut_press_delay_elapsed_locked', '_begin_voice_mic_gesture',
    '_release_voice_shortcut_edge_locked', '_handle_mic_button_pressed',
    '_on_button_event_serialized', '_trace_voice_pipeline_edge', '_primary_button_action', '_is_voice_primary_button',
    '_finish_voice_mic_gesture', '_rollover_completed_voice_mic_gesture_locked',
    '_chromecast_voice_press_delay', '_chromecast_voice_short_tap', '_advance_voice_cycle_slot_locked',
    '_active_voice_slot', '_active_rc003_voice_slot', '_rc003_voice_cycle_follows_mic',
    '_voice_cycle_enabled', '_handle_voice_short_tap_locked', '_run_voice_short_tap_cycle_locked', '_handle_rc003_voice_short_tap_locked', '_voice_cycle_follows_mic',
    '_ime_voice_session_needs_handoff_locked', '_ime_voice_press_is_debounced_locked',
    '_ime_voice_should_classify_during_release_locked',
    '_defer_ime_voice_press_if_releasing_locked', '_retry_deferred_ime_voice_press', '_schedule_deferred_ime_voice_retry_locked', '_notify_rejected_voice_press',
    '_arm_ime_voice_release_tail_locked', '_ime_voice_release_tail_elapsed',
    '_cancel_ime_voice_release_tail_locked', '_ime_voice_flush_then_key_up',
    '_release_voice_mic_gesture_latch_locked',
    '_merge_same_mic_gesture_repeat_locked',
    '_log_ime_voice_capture_decision_locked',
    '_discard_ime_voice_new_utterance_capture_locked',
    '_apply_or_run_voice_short_tap_action_locked',
    '_flush_pending_short_tap_cycle_locked',
    '_should_defer_ime_key_up_locked',
    '_on_button_event',
}

def extracted_class(filename, methods):
    package = SOURCE / 'motedeck'
    # Follow the explicitly split implementation modules, without importing
    # production code or executing any Qt/native/device initialization.
    filenames = [filename]
    if filename == 'app.py':
        filenames += ['app_runtime_status.py', 'app_chromecast_voice.py',
                      'app_input_channels.py', 'app_voice_config.py',
                      'app_voice_capture.py', 'app_button_routing.py',
                      'app_settings_presets.py']
    elif filename == 'qt_settings_app.py':
        filenames += ['qt_settings_controller.py']
    nodes = []
    for source_file in filenames:
        path = package / source_file
        if not path.exists():
            continue  # Supports the still-unsplit Qt controller during migration.
        tree = ast.parse(path.read_text(encoding="utf-8"))
        nodes.extend(n for n in ast.walk(tree)
                     if isinstance(n, ast.FunctionDef) and n.name in methods)
    assert {n.name for n in nodes} == methods
    assert len(nodes) == len(methods), 'duplicate implementation methods'
    for n in nodes:n.decorator_list=[]
    cls=ast.ClassDef(name='CandidateMethods', bases=[], keywords=[], body=nodes, decorator_list=[])
    module=ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[]))
    status=NS(**{x:x for x in ('VOICE_RUNTIME_ACTIVE','VOICE_RUNTIME_HOST_START_FAILED',
        'VOICE_RUNTIME_HOST_STOP_FAILED','VOICE_RUNTIME_OUTPUT_OPEN_FAILED')})
    ns=dict(config=config,key_mapping=key_mapping,voice_gesture=voice_gesture,threading=threading,
        time=time,vokie_bridge=NS(active_bridge=lambda:None),bridge_runtime_status=status,
        _VOICE_HOTKEY_BACKEND_MARKED='fake-native',voice_controller=voice_controller,
        voice_setup_verification=voice_setup_verification,
        _CHROMECAST_VOICE_TAP_MAX_SECONDS=chromecast_voice.TAP_MAX_SECONDS,
        _trace_ime_capture_route=_trace_ime_capture_route,
        # Split Qt methods resolve their config dependency through the facade.
        _app=NS(config=config))
    exec(compile(module,str(SOURCE/'motedeck'/filename),'exec',flags=__future__.annotations.compiler_flag), ns)
    return ns['CandidateMethods']

Core=extracted_class('app.py',APP_METHODS)
UI=extracted_class('qt_settings_app.py',{'_save_voice_config_data','_save_button_interval_overrides'})

class Clock:
    def __init__(self, now=100.0):self.now=now
    def __call__(self):return self.now
    def advance(self, seconds):self.now+=seconds

class Timer:
    def __init__(self,delay,callback):self.delay=delay;self.callback=callback;self.cancelled=False
    def start(self):pass
    def cancel(self):self.cancelled=True
    def fire(self):self.callback()  # Deliberately can invoke a cancelled/old callback.

class Log:
    def __init__(self):self.entries=[]
    def __getattr__(self,level):
        return lambda message,*args:self.entries.append((level,message%args if args else message))

class Shortcut:
    def __init__(self,events):
        self.lock=threading.RLock();self.controller=voice_controller.VoiceController()
        self.pending_tokens=None;self.events=events;self.result=True
    def apply(self,action,**kw):
        if not self.result:return False
        self.events.append(action.name)
        self.pending_tokens=('fake-key',) if action.name=='KEY_DOWN' else None
        return True
    def release_pending(self):self.pending_tokens=None;return True


def fixture(*, enabled=False, tap='voice_mode_cycle', threshold=250, begin=True):
    app=Core();app.clock=Clock();app._voice_event_clock=app.clock
    app._config={'voice_cycle_short_press':enabled,
        'button_double_click_interval_ms':{'mic':threshold}}
    app._bindings={'bindings':{'mic':{'kind':tap,'keys':[]}},
        'secondary_bindings':{'mic':{'long_press':{'kind':'voice_hold_2','keys':[]}}}}
    app.events=[];app.timers=[];app.tail_timers=[];app._logger=Log()
    app._voice_shortcut=Shortcut(app.events)
    # Playback guard is outside this gesture-policy harness.
    app._begin_playback_unmute_locked=lambda:None
    app._cancel_uncommitted_playback_unmute_locked=lambda:None
    app._stop_committed_playback_unmute_locked=lambda:None
    app._deliver_playback_unmute_hotkey_locked=lambda deliver:deliver()
    app._revoke_physical_playback_locked=lambda owner=None: None
    app._diagnostic_trace=NS(emit=lambda *a,**kw:None,current_context=lambda:{})
    app._voice_delayed_press_timer_factory=lambda delay, cb: _timer(app.timers,delay,cb)
    app._ime_voice_release_tail_timer_factory=lambda delay, cb:_timer(app.tail_timers,delay,cb)
    app._voice_delayed_press_timer=None;app._voice_delayed_press_token=None
    app._voice_delayed_press_action=None;app._voice_delayed_press_slot=None
    app._voice_delayed_press_owner=None;app._voice_press_snapshot=None
    app._voice_edge_condition=threading.Condition(threading.Lock())
    app._voice_edge_current=None;app._voice_event_edges=None
    app._voice_edge_ticket=0;app._voice_edge_next=0
    app._voice_mic_gesture_active=False;app._voice_event_observed_at=app.clock()
    app._voice_shortcut_physical_sources_down=set()
    app._voice_mic_gesture_sources_down=set();app._input_arbitration_lock=threading.RLock()
    for name in ('_voice_pcm_forwarding_enabled','_ime_voice_capture_pending',
        '_ime_voice_key_up_after_preroll','_ime_voice_handoff_pending','_plugin_voice_audio_active',
        '_plugin_voice_capture_pending','_plugin_voice_started_this_press'):
        setattr(app,name,False)
    for name in ('_ime_voice_delivery_token','_ime_voice_flush_thread','_ime_voice_release_tail_timer',
        '_ime_voice_release_tail_token','_ime_capture_snapshot','_ime_voice_flush_owner',
        '_ime_voice_pending_confirm_action','_ime_voice_pending_confirm_slot',
        '_plugin_voice_press_token','_plugin_voice_injected_tokens'):
        setattr(app,name,None)
    app._ime_voice_pending_confirm_release=False
    app._ime_voice_deferred_repress=None
    app._ime_voice_pending_short_tap_cycle=False
    app._ime_voice_pending_short_tap_action=None
    app._voice_mic_last_hid_release_monotonic=None
    app._voice_mic_last_hid_release_source=None
    app._ime_voice_release_debounce_until=0;app._ime_voice_release_debounce_clock=app.clock
    app._accept_input_events=True;app._accept_ble_events=True
    app._ble_session=NS(send_mic_open_threadsafe=lambda:app.events.append('MIC_OPEN'),
        send_mic_close_threadsafe=lambda:app.events.append('MIC_CLOSE'))
    app._voice_audio=NS(open=lambda:True,flush=lambda reason:app.events.append('FLUSH'),writer=None)
    app._active_voice_slot=lambda:2;app._active_rc003_voice_slot=lambda:2;app._voice_slot_is_plugin=lambda slot:False
    app._voice_slot_inject_mode=lambda slot:'fake-native'
    app._uses_local_voice_microphone=lambda:False
    app._physical_voice_button_is_down_locked=lambda:bool(app._voice_shortcut_physical_sources_down)
    app._ime_prefix_delivery_incomplete_locked=lambda:False
    app._ime_delivery_still_running_locked=lambda:False
    app._ime_delivery_owns_token_locked=lambda token: token is app._ime_voice_delivery_token
    app._arm_voice_hold_watchdog_locked=lambda:True
    app._defer_ime_key_up_if_needed_locked=lambda reason:False
    app._ime_voice_should_flush_before_key_up_locked=lambda:False
    app._ime_voice_should_release_tail_locked=lambda:False
    app._ime_voice_newer_press_owns_controller_locked=lambda:bool(app._voice_shortcut_physical_sources_down)
    app._begin_ime_voice_delivery_locked=lambda slot:app.events.append('DELIVERY') or True
    def arm_capture(slot):
        app._ime_voice_capture_pending=True;app.events.append('CAPTURE')
    app._arm_ime_voice_capture_locked=arm_capture
    def cancel_capture(reason):
        app._ime_voice_capture_pending=False;app._ime_voice_delivery_token=None
    app._cancel_ime_voice_capture_locked=cancel_capture
    for name in ('_cancel_voice_hold_watchdog_locked','_restore_ime_capture_switch_locked',
        '_force_release_plugin_voice_tokens_locked','_ensure_voice_diagnostic_attempt',
        '_finish_voice_diagnostic_attempt','_set_runtime_voice_result','_set_runtime_voice_active',
        '_capture_voice_focus_before','_switch_voice_tsf_locked','_apply_ime_capture_switch_locked',
        '_apply_pending_voice_settings_if_idle_locked','_mark_ime_voice_release_debounce_locked',
        '_force_voice_hold_release_locked','_maybe_start_ime_voice_handoff_delivery_locked'):
        setattr(app,name,lambda *a,**kw:None)
    app._restore_ime_capture_switch_locked=lambda:True
    app._finish_voice_mic_gesture=lambda **kw:setattr(app,'_voice_mic_gesture_active',False)
    app._apply_ime_voice_key_up_locked=lambda reason:app.events.append('OLD_KEY_UP') or True
    app._start_ime_voice_flush_thread_locked=lambda token,reason:app.events.append('START_FLUSH')
    app._apply_button_action=lambda action:app.events.append(('TAP',action.kind.value))
    app._voice_cycle_slots=lambda:[1,2]
    app._end_latched_voice_session_for_cycle_locked=lambda:None
    app._advance_voice_cycle_slot_locked=lambda:app.events.append('CYCLE') or 2
    app._show_voice_mode_toast=lambda slot, **kwargs:None
    if begin:
        app._begin_voice_mic_gesture('hid',physical_down=True)
        app._voice_shortcut_physical_sources_down.add('hid')
        app._voice_edge_current=voice_gesture.VoicePhysicalEdges(
            app._voice_press_snapshot.down_at,owner=app._voice_press_snapshot.owner,
            sources_down={'hid'},attached=True)
    return app

def _timer(target,delay,callback):
    timer=Timer(delay,callback);target.append(timer);return timer

def release(app, *, elapsed=None):
    if elapsed is not None:app.clock.now=app._voice_press_snapshot.down_at+elapsed
    app._voice_event_observed_at=app.clock()
    app._voice_press_snapshot.release(app.clock())
    edges=app._voice_edge_current
    if edges is not None and edges.owner is app._voice_press_snapshot.owner:
        edges.release(app.clock());edges.sources_down.clear()
    app._voice_shortcut_physical_sources_down.clear()
    return app._release_voice_shortcut_edge_locked('isolated physical release')


def fixture_public(*, enabled=True, threshold=250):
    """Real public/serialized route; peripheral fakes, not a full constructor."""
    app=fixture(enabled=enabled,threshold=threshold,begin=False)
    for name in ('_on_button_event_serialized', '_trace_voice_pipeline_edge','_primary_button_action','_is_voice_primary_button',
            '_finish_voice_mic_gesture','_rollover_completed_voice_mic_gesture_locked'):
        setattr(app,name,MethodType(getattr(Core,name),app))
    app._voice_gesture=voice_gesture.VoiceGestureLatch(clock=app.clock,tap_max_seconds=.55)
    app._input_rearm_blocked_buttons=set();app._key_detection_suppressed_buttons=set()
    app._key_detection_suppression_deadlines={};app._removed_voice_bindings={}
    app._ordinary_mic_gesture_active=False;app._voice_audio_stream_active=False
    app._button_mapping_lock=threading.RLock()
    app._diagnostic_trace=NS(begin_gesture=lambda *a,**kw:'g',set_current_gesture=lambda *a:None,
        current_context=lambda:{},emit=lambda *a,**kw:None)
    app._record_runtime_button=lambda *a:None
    app._handle_key_detection_mic_event=lambda *a:(False,False)
    app._reload_settings_if_changed=lambda:None
    app._prepare_voice_mapping_locked=lambda *a,**kw:True
    app._ime_voice_can_start_new_press_locked=lambda:False
    app._stop_local_voice_capture_locked=lambda:None
    app._cancel_plugin_voice_hold_pending_locked=lambda:None
    app._cancel_plugin_voice_capture_locked=lambda reason:None
    app._should_defer_ime_key_up_locked=lambda:False
    app._direct_hid_interception_ready=True
    return app
