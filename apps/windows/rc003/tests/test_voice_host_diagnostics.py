"""Host evidence, repeated gestures, privacy and retention without real input."""
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
import zipfile

from motedeck import voice_host_diagnostics_windows as host
from motedeck import diagnostic_trace, logging_setup, log_export
from motedeck import voice_edit_diagnostics_worker as edit_worker


def event(name, attempt='a', **fields):
    return dict(event=name, attempt_id=attempt, gesture_id='g-' + attempt,
                provider='recorded_hotkey', wall_time=100.0, **fields)


def capture(active=True, complete=True, ref='session-1'):
    return dict(capture=dict(status='captured' if complete else 'partial', complete=complete,
        active_count=int(active), sessions=[dict(state=int(active), session_ref=ref)]))


class HostLedgerTests(unittest.TestCase):
    def setUp(self):
        self.now = [1.0]
        self.events = []
        self.ledger = host.HostObservation(lambda name, **fields: self.events.append((name, fields)),
            clock=lambda: self.now[0])

    def test_release_tail_and_next_attempt_retain_real_key_up(self):
        self.ledger.accept(event('attempt_started'))
        self.ledger.accept(event('voice_gesture_diag', phase='before_press', foreground_pid=42))
        self.ledger.observe(capture(False), dict(status='captured', character_count=5))
        self.ledger.accept(event('attempt_finished'))
        self.ledger.accept(event('voice_gesture_diag', phase='after_native_up', native_call_returned=True))
        self.ledger.observe(capture(True), dict(status='captured', character_count=8))
        self.assertTrue(self.events[-1][1]['capture_still_active_after_release'])
        self.assertTrue(self.events[-1][1]['capture_started_since_first_sample'])
        self.assertTrue(self.events[-1][1]['input_length_changed'])
        second = event('attempt_started', 'b'); second['wall_time'] = 102.0
        self.ledger.accept(second)
        self.ledger.observe(capture(True), dict(status='captured', character_count=8))
        fields = self.events[-1][1]
        self.assertEqual(fields['attempt_id'], 'b')
        self.assertEqual(fields['previous_attempt_id'], 'a')
        self.assertEqual(fields['gap_since_previous_key_up_ms'], 2000)
        self.assertFalse(fields['input_length_changed'])
        self.assertFalse(fields['previous_tail_interrupted'])
        self.assertEqual(fields['recognition_success'], 'unknown')
        # A late native release of a must never close or relabel b.
        self.ledger.accept(event('voice_gesture_diag', phase='after_native_up'))
        self.assertEqual(self.ledger.phase, 'before_hotkey')
        summaries = [v for n,v in self.events if n == 'voice_host_summary']
        self.assertEqual(summaries[0]['reason'], 'superseded_by_next_attempt')
        self.assertFalse(summaries[0]['observation_complete'])

    def test_unobserved_release_and_partial_capture_never_become_clean_baseline(self):
        self.ledger.accept(event('attempt_started'))
        self.ledger.observe(capture(False, False), dict(status='query_failed'))
        self.assertIsNone(self.events[-1][1]['capture_active_at_first_complete_sample'])
        self.ledger.accept(event('attempt_started', 'b'))
        self.ledger.observe(capture(True), dict(status='focused_edit_unavailable'))
        fields = self.events[-1][1]
        self.assertTrue(fields['previous_tail_interrupted'])
        self.assertFalse(fields['capture_started_since_first_sample'])
        self.assertEqual(fields['recognition_success'], 'unknown')
        self.assertFalse(fields['input_length_changed'])

    def test_capped_lengths_and_unknown_status_are_not_input_confirmation(self):
        self.ledger.accept(event('attempt_started'))
        for count in [1000000, 999999]:
            self.ledger.observe(capture(), dict(status='captured', character_count=count, length_capped=True))
        self.assertFalse(self.events[-1][1]['input_length_changed'])
        self.assertEqual(self.events[-1][1]['input_origin'], 'unknown')

    def test_failed_key_up_does_not_claim_a_clean_release_or_tail_completion(self):
        self.ledger.accept(event('attempt_started'))
        self.ledger.accept(event('voice_gesture_diag', phase='after_native_up', native_call_returned=False))
        self.assertIsNone(self.ledger.released_at)
        self.assertEqual(self.ledger.phase, 'key_up_failed')
        self.ledger.accept(event('attempt_started','b'))
        summary = next(v for n,v in self.events if n == 'voice_host_summary')
        self.assertFalse(summary['key_up_observed'])

    def test_transport_finished_after_real_release_preserves_release_phase(self):
        self.ledger.accept(event('attempt_started'))
        self.ledger.accept(event('voice_gesture_diag', phase='after_native_up', native_call_returned=True))
        self.ledger.accept(event('attempt_finished'))
        self.assertEqual(self.ledger.phase, 'after_release')

    def test_fast_sampling_is_tied_to_successful_native_key_up(self):
        self.ledger.accept(event('attempt_started'))
        self.ledger.accept(event('voice_gesture_diag', phase='after_native_up', native_call_returned=False))
        self.assertEqual(self.ledger.sample_interval(self.now[0]), host.SAMPLE_SECONDS)

        outcome = self.ledger.accept(event('voice_gesture_diag', phase='after_native_up',
                                           native_call_returned=True, monotonic_ms=1000))
        self.assertEqual(outcome, 'released')
        self.ledger.observe(capture(False), dict(status='pending'))
        fields = self.events[-1][1]
        self.assertEqual(fields['sampling_interval_ms'], 200)
        self.assertEqual(fields['native_key_up_monotonic_ms'], 1000)
        self.now[0] += host.FAST_RELEASE_SECONDS
        self.assertEqual(self.ledger.sample_interval(self.now[0]), host.SAMPLE_SECONDS)
        self.ledger.accept(event('attempt_started', 'b'))
        self.ledger.observe(capture(False), dict(status='pending'))
        self.assertIsNone(self.events[-1][1]['native_key_up_monotonic_ms'])

    def test_partial_and_missing_polls_cannot_claim_complete_observation(self):
        self.ledger.accept(event('attempt_started'))
        self.ledger.observe(capture(False, False), dict(status='pending'))
        self.ledger.finish('tail_elapsed')
        fields = self.events[-1][1]
        self.assertTrue(fields['observation_window_complete'])
        self.assertFalse(fields['observation_complete'])
        self.assertEqual(fields['partial_capture_sample_count'], 1)
        self.assertEqual(fields['sample_count'], 1)

    def test_partial_inactive_census_does_not_claim_capture_stopped_after_release(self):
        self.ledger.accept(event('attempt_started'))
        self.ledger.accept(event('voice_gesture_diag', phase='after_native_up', native_call_returned=True))
        self.ledger.observe(capture(False, False), dict(status='pending'))
        self.assertIsNone(self.events[-1][1]['capture_still_active_after_release'])

    def test_history_timestamp_is_a_name_bound_hint_even_when_active_poll_missed(self):
        self.ledger.accept(event('attempt_started'))
        sample = capture(False, False)
        sample['voice_microphone_history'] = dict(entries=[dict(last_start=116444736000000000 + 101 * 10000000)])
        self.ledger.observe(sample, dict(status='pending'), sample_finished_wall_time=102.0)
        fields = self.events[-1][1]
        self.assertTrue(fields['microphone_history_start_since_attempt'])
        self.assertFalse(fields['capture_active_observed'])
        self.assertEqual(fields['recognition_success'], 'unknown')
        self.assertEqual(fields['capture_evidence'], 'not_observed')

    def test_audio_with_no_cable_capture_is_preserved_even_if_another_device_is_active(self):
        edit = dict(status='pending')
        cable_active = capture(True)
        cable_active['capture']['sessions'][0]['endpoint_kind'] = 'virtual_cable'
        other_active = capture(True, False)
        other_active['capture']['sessions'][0]['endpoint_kind'] = 'other'
        other_active['capture'].update(cable_endpoints_covered=1, cable_endpoints_seen=1)

        self.ledger.accept(event('attempt_started'))
        self.ledger.observe(cable_active, edit)  # Before the hotkey, possibly a previous utterance.
        self.ledger.accept(event('voice_gesture_diag', phase='after_native_down', native_call_returned=True))
        self.ledger.accept(event('voice_ime_capture_route', phase='hotkey_delivered', route_expected=True,
                                 snapshot_present=True, snapshot_attempt_id='a'))
        for _ in range(2):
            self.ledger.observe(other_active, edit)
        self.ledger.accept(event('audio_summary', audio_ms=1400))
        self.ledger.accept(event('attempt_started', 'b'))

        summary = self.events[-1][1]
        self.assertEqual(summary['attempt_id'], 'a')
        self.assertEqual(summary['route_at_hotkey'], 'snapshot_for_attempt')
        self.assertEqual(summary['target_capture_poll_count'], 2)
        self.assertTrue(summary['other_capture_active_observed'])
        self.assertFalse(summary['target_capture_active_observed'])
        self.assertEqual(summary['failure_key'], 'voice_target_capture_not_observed')
        self.ledger.accept(event('voice_ime_capture_route', phase='hotkey_delivered', route_expected=True))
        self.ledger.finish('observation_limit')
        self.assertNotIn('failure_key', self.events[-1][1])
        self.assertNotIn('route_at_hotkey', self.events[-1][1])  # Receipt was for a, not b.

    def test_late_capture_and_incomplete_polls_stay_distinguishable(self):
        edit = dict(status='pending')
        unavailable = capture(False, False)
        covered = capture(False)
        covered['capture'].update(cable_endpoints_covered=1, cable_endpoints_seen=1)
        cable_active = capture(True)
        cable_active['capture']['sessions'][0]['endpoint_kind'] = 'virtual_cable'

        for mode in ('unavailable', 'held', 'after_release'):
            with self.subTest(mode=mode):
                self.ledger.accept(event('attempt_started', mode))
                self.ledger.accept(event('voice_ime_capture_route', mode, phase='hotkey_delivered',
                                         route_expected=True, snapshot_present=False))
                self.ledger.accept(event('voice_gesture_diag', mode, phase='after_native_down',
                                         native_call_returned=True))
                self.ledger.accept(event('audio_summary', mode, audio_ms=1100))
                self.ledger.accept(event('attempt_finished', mode))
                for _ in range(2):
                    self.ledger.observe(unavailable if mode == 'unavailable' else covered, edit)
                if mode == 'held':
                    self.ledger.observe(cable_active, edit)
                self.ledger.accept(event('voice_gesture_diag', mode, phase='after_native_up',
                                         native_call_returned=True))
                if mode == 'after_release':
                    self.ledger.observe(cable_active, edit)
                self.ledger.finish('tail_elapsed')
                summary = self.events[-1][1]
                self.assertEqual(summary['route_at_hotkey'], 'snapshot_missing')
                self.assertEqual(summary['target_capture_poll_count'], {'unavailable': 0, 'held': 3,
                                                                        'after_release': 2}[mode])
                self.assertEqual(summary['target_capture_active_observed'], mode == 'held')
                self.assertEqual(summary['target_capture_active_after_release_observed'], mode == 'after_release')
                self.assertNotIn('failure_key', summary)


class AsyncEditableTests(unittest.TestCase):
    def test_old_subscription_callback_cannot_log_against_a_new_attempt(self):
        registered = threading.Event()
        probe = mock.Mock()
        probe.observe_changes.side_effect = lambda callback: registered.set() if callback else None
        emitted = []
        worker = edit_worker.AsyncEditableProbe(lambda: probe,
            emit=lambda name, **fields: emitted.append((name, fields)))
        try:
            worker.reset({'attempt_id': 'a'})
            worker.sample(42)
            self.assertTrue(registered.wait(1))
            notify = probe.observe_changes.call_args.args[0]
            notify('voice_editor_text_changed', target_ref='same-edit')
            worker.reset({'attempt_id': 'b'})
            notify('voice_editor_text_changed', target_ref='same-edit')
            self.assertEqual(emitted, [
                ('voice_editor_text_changed', {'attempt_id': 'a', 'target_ref': 'same-edit'})])
        finally:
            worker.close()

    def test_old_generation_cannot_become_new_attempt_input_baseline(self):
        entered, release, next_entered, next_release = (threading.Event() for _ in range(4))
        def sample(pid):
            if pid == 1:
                entered.set(); release.wait(3)
                return dict(status='captured', character_count=123)
            next_entered.set(); next_release.wait(3)
            return dict(status='captured', character_count=456)
        worker = edit_worker.AsyncEditableProbe(lambda: mock.Mock(sample=sample))
        try:
            worker.sample(1)
            self.assertTrue(entered.wait(1))
            worker.reset(); worker.sample(2)
            release.set()
            self.assertTrue(next_entered.wait(1))
            self.assertEqual(worker.sample(2)['status'], 'pending')
            next_release.set()
            deadline = time.monotonic() + 1
            result = {}
            while time.monotonic() < deadline:
                result = worker.sample(2)
                if result.get('status') == 'captured':
                    break
                time.sleep(.01)
            self.assertEqual(result['character_count'], 456)
            self.assertIn('query_duration_ms', result)
        finally:
            release.set(); next_release.set(); worker.close()

    def test_stalled_old_result_is_rejected_and_replacement_is_bounded(self):
        entered, release, new_query = threading.Event(), threading.Event(), threading.Event()
        threads = []
        def sample(pid):
            threads.append(threading.current_thread().name)
            if pid == 1:
                entered.set(); release.wait(3)
                return dict(status='captured', character_count=123)
            new_query.set()
            return dict(status='captured', character_count=456)
        probe = mock.Mock(sample=sample)
        worker = edit_worker.AsyncEditableProbe(lambda: probe)
        worker.sample(1)
        try:
            self.assertTrue(entered.wait(1))
            worker.reset()
            self.assertEqual(worker.sample(2)['status'], 'pending')
            worker.close()
            replacement = edit_worker.AsyncEditableProbe(lambda: probe)
            self.assertEqual(replacement.sample(2)['status'], 'previous_edit_probe_still_running')
            replacement.close()
            release.set(); worker.thread.join(2)
            self.assertIsNone(worker.result)
            self.assertEqual(set(threads), {'voice-edit-diagnostics'})
            probe.close.assert_called_once()
        finally:
            release.set(); worker.close()

    def test_factory_failure_is_recorded_without_exception_content(self):
        worker = edit_worker.AsyncEditableProbe(mock.Mock(side_effect=OSError('private input')))
        try:
            worker.sample(42)
            worker.thread.join(1)
            result = worker.sample(42)
            self.assertEqual(result['status'], 'worker_failed')
            self.assertNotIn('private', json.dumps(result))
        finally:
            worker.close()


class EditableProbeTests(unittest.TestCase):
    def setUp(self):
        # COM objects below are fakes; exercise policy without a native COM call.
        patcher = mock.patch.object(host, 'sys', types.SimpleNamespace(platform='win32'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, *, kind=50004, password=False, identity=(42,1), length=7):
        element = mock.Mock(CurrentProcessId=42, CurrentControlType=kind, CurrentIsPassword=password)
        element.GetRuntimeId.return_value = identity
        span = mock.Mock()
        span.MoveEndpointByUnit.return_value = length
        text_pattern = mock.Mock()
        text_pattern.QueryInterface.return_value.DocumentRange.Clone.return_value = span
        element.GetCurrentPattern.side_effect = {10014: text_pattern, 10032: None}.get
        probe = host.EditableLengthProbe()
        probe.client = mock.Mock()
        probe.client.GetFocusedElement.return_value = element
        probe.types = types.SimpleNamespace(IUIAutomationTextPattern=object(),
                                            IUIAutomationTextEditPattern=object())
        return probe, element, span

    def test_editable_character_count_uses_range_moves_and_never_reads_content(self):
        probe, element, span = self.make()
        result = probe.sample(42)
        self.assertEqual(result['character_count'], 7)
        self.assertFalse(result['content_observed'])
        span.MoveEndpointByRange.assert_called_once_with(1, span, 0)
        span.MoveEndpointByUnit.assert_called_once_with(1, 0, host.MAX_EDIT_CHARACTERS)
        span.GetText.assert_not_called()
        self.assertEqual(result['composition_state'], 'unsupported')
        self.assertEqual(element.GetCurrentPattern.call_args_list, [mock.call(10014), mock.call(10032)])

    def test_composition_observes_only_range_presence_and_preserves_length_on_failure(self):
        probe, element, _ = self.make()
        text_pattern = element.GetCurrentPattern(10014)
        text_edit_pattern = mock.Mock()
        composition_query = text_edit_pattern.QueryInterface.return_value.GetActiveComposition
        active_range = mock.Mock()
        composition_query.side_effect = [active_range, None, OSError('private text')]
        element.GetCurrentPattern.side_effect = {10014: text_pattern, 10032: text_edit_pattern}.get
        for state in ('active', 'inactive', 'query_failed'):
            with self.subTest(state=state):
                result = probe.sample(42)
                self.assertEqual(result['composition_state'], state)
                self.assertEqual(result['character_count'], 7)
                self.assertNotIn('private', json.dumps(result))
        active_range.GetText.assert_not_called()

    def test_recovery_composition_only_reads_metadata_from_the_same_edit(self):
        probe, element, span = self.make()
        text_edit = mock.Mock()
        active_range = text_edit.QueryInterface.return_value.GetActiveComposition.return_value
        element.GetCurrentPattern.side_effect = {10032: text_edit}.get
        self.assertEqual(probe.sample_composition(42), ((42, 1), "active"))
        self.assertEqual(element.GetCurrentPattern.call_args_list, [mock.call(10032)])
        span.GetText.assert_not_called()
        active_range.GetText.assert_not_called()
        probe.client.AddAutomationEventHandler.assert_not_called()
        element.GetRuntimeId.side_effect = [(42, 1), (42, 2)]
        self.assertEqual(probe.sample_composition(42), ((42, 2), "focus_changed_during_query"))
        element.CurrentIsPassword = True
        element.GetCurrentPattern.reset_mock()
        self.assertEqual(probe.sample_composition(42), (None, "password_excluded"))
        element.GetCurrentPattern.assert_not_called()

    def test_subscribes_to_the_focused_editor_and_revokes_on_focus_change(self):
        probe, element, _ = self.make()
        probe.owns_com = True
        probe.types.UIA_Text_TextChangedEventId = 20015
        probe.types.IUIAutomationEventHandler = object()
        probe.types.TreeScope_Element = 1
        notify = mock.Mock()
        handler = types.SimpleNamespace(lock=threading.Lock(), active=True)
        probe.observe_changes(notify)
        with mock.patch.object(host, '_make_text_change_handler', return_value=handler):
            result = probe.sample(42)
            self.assertEqual(result['text_event_status'], 'listening')
            probe.client.AddAutomationEventHandler.assert_called_once_with(20015, element, 1, None, handler)
            notify.assert_called_once_with('voice_editor_event_status', target_ref=result['target_ref'],
                                           status='listening')
            probe.sample(42)
            element.GetRuntimeId.return_value = (42, 2)
            self.assertEqual(probe.sample(42)['status'], 'target_focus_changed')
            self.assertFalse(handler.active)
            probe.client.RemoveAutomationEventHandler.assert_called_once_with(20015, element, handler)
            probe.reset()
            probe.client.RemoveAutomationEventHandler.assert_called_once()

    def test_failed_unsubscribe_keeps_callback_inactive_and_prevents_new_subscriptions(self):
        probe, _, _ = self.make()
        probe.owns_com = True
        probe.types.UIA_Text_TextChangedEventId = 20015
        probe.types.IUIAutomationEventHandler = object()
        probe.types.TreeScope_Element = 1
        handler = types.SimpleNamespace(lock=threading.Lock(), active=True)
        with mock.patch.object(host, '_make_text_change_handler', return_value=handler):
            probe.observe_changes(mock.Mock())
            probe.sample(42)
            probe.client.RemoveAutomationEventHandler.side_effect = OSError
            probe.reset()
            probe.observe_changes(mock.Mock())
            self.assertEqual(probe.sample(42)['text_event_status'], 'cleanup_failed')
        self.assertFalse(handler.active)
        probe.client.AddAutomationEventHandler.assert_called_once()

    @unittest.skipUnless(os.name == 'nt', 'Windows UI Automation COM callback')
    def test_real_com_handler_emits_timing_metadata_and_marks_rate_limits(self):
        import comtypes.client
        library = comtypes.client.GetModule('UIAutomationCore.dll')
        event_id = library.UIA_Text_TextChangedEventId
        emitted = []
        handler = host._make_text_change_handler(library.IUIAutomationEventHandler, event_id, 'edit',
            lambda name, **fields: emitted.append((name, fields)))
        callback = handler.QueryInterface(library.IUIAutomationEventHandler)
        with mock.patch.object(host, 'TEXT_CHANGE_EVENTS_PER_SECOND', 2), \
                mock.patch.object(host.time, 'monotonic_ns', return_value=12_300_000_000):
            for _ in range(5):
                callback.HandleAutomationEvent(None, event_id)
            handler.active = False
            callback.HandleAutomationEvent(None, event_id)
        expected = ('voice_editor_text_changed', dict(target_ref='edit',
                    notification_monotonic_ms=12300, content_observed=False))
        self.assertEqual(emitted, [expected, expected,
            ('voice_editor_event_status', dict(target_ref='edit', status='rate_limited'))])

    def test_password_wrong_process_document_and_focus_change_are_excluded(self):
        for kind, password, pid, status in [(50004, True,42,'password_excluded'),
                (50030,False,42,'focused_edit_unavailable'), (50004,False,99,'focused_edit_unavailable')]:
            probe, element, span = self.make(kind=kind,password=password)
            self.assertEqual(probe.sample(pid)['status'], status)
            element.GetCurrentPattern.assert_not_called()
        probe, element, span = self.make()
        probe.sample(42)
        element.GetCurrentPattern.reset_mock()
        element.GetRuntimeId.return_value = (42,2)
        self.assertEqual(probe.sample(42)['status'], 'target_focus_changed')
        element.GetCurrentPattern.assert_not_called()

    def test_query_failure_never_persists_exception_details(self):
        probe, element, span = self.make()
        span.MoveEndpointByUnit.side_effect = OSError('private content')
        result = probe.sample(42)
        self.assertEqual(result['error_type'], 'OSError')
        self.assertNotIn('private', json.dumps(result))

    @unittest.skipUnless(os.name == 'nt', 'existing Windows COM apartment')
    def test_existing_sta_apartment_is_usable_without_unbalanced_uninitialize(self):
        import comtypes
        import comtypes.client
        error=OSError('mode already set'); error.winerror=-2147417850
        probe=host.EditableLengthProbe()
        with mock.patch.object(comtypes,'CoInitializeEx',side_effect=error), \
                mock.patch.object(comtypes,'CoUninitialize') as uninit, \
                mock.patch.object(comtypes.client,'GetModule',return_value=mock.Mock()), \
                mock.patch.object(comtypes.client,'CreateObject',return_value=mock.Mock()):
            probe._open()
            self.assertIsNotNone(probe.client)
            probe.close()
            uninit.assert_not_called()


class HostWorkerTests(unittest.TestCase):
    def test_window_sample_tracks_which_wetype_window_was_visible_without_claiming_its_role(self):
        visible = dict(pid=42, hwnd=100, visible_style=True, minimized=False, cloaked=False,
                       class_name='wetype.flutter.setting', width=675, height=420, title='private')
        minimized = dict(visible, hwnd=101, minimized=True)
        with mock.patch('motedeck.voice_gesture_diag.list_known_ime_processes', return_value=[]), \
                mock.patch.object(host, 'capture_sessions', return_value={}), \
                mock.patch('motedeck.voice_response_diagnostics_windows.window_activity',
                           return_value=dict(status='captured', windows=[visible, minimized])), \
                mock.patch('motedeck.voice_response_diagnostics_windows.microphone_history', return_value={}):
            result = host.sample_host()
            self.assertEqual(result['wetype_visible_windows'], host.sample_host()['wetype_visible_windows'])
        self.assertTrue(result['wetype_window_visible'])
        self.assertEqual(result['voice_panel_confirmation'], 'unknown')
        row, = result['wetype_visible_windows']
        self.assertEqual(row['class_name'], 'wetype.flutter.setting')
        self.assertEqual((row['width'], row['height']), (675, 420))
        self.assertNotIn('private', json.dumps(result))

    def test_second_overflow_during_invalidation_summary_is_not_cleared(self):
        entered, release, invalidated, second_invalidated, recovered = (threading.Event() for _ in range(5))
        events, calls = [], []
        worker = None
        def sample():
            calls.append(1)
            if len(calls) == 1:
                entered.set(); release.wait(3)
            return capture()
        def emit(name, **fields):
            events.append((name, fields))
            if name == 'voice_host_summary' and fields['reason'] == 'event_queue_overflow':
                if fields['attempt_id'] == 'a':
                    # Deterministically place a second lost UP in the old race window.
                    worker.accept(event('attempt_started', 'b'))
                    worker.accept(event('voice_gesture_diag', 'b', phase='before_press', foreground_pid=42))
                    for _ in range(62):
                        worker.accept(event('voice_gesture_diag', 'b', phase='after_native_down', native_call_returned=True))
                    worker.accept(event('voice_gesture_diag', 'b', phase='after_native_up', native_call_returned=True))
                    invalidated.set()
                else:
                    second_invalidated.set()
            if name == 'voice_host_observation' and fields['attempt_id'] == 'c':
                recovered.set()
        worker = host.VoiceHostDiagnostics(emit, host=sample,
            edit_factory=lambda: mock.Mock(sample=lambda _: dict(status='focused_edit_unavailable')))
        worker.accept(event('attempt_started'))
        try:
            self.assertTrue(entered.wait(1))
            for _ in range(65):
                worker.accept(event('voice_gesture_diag', phase='after_native_down', native_call_returned=True))
            release.set()
            self.assertTrue(invalidated.wait(1))
            self.assertTrue(second_invalidated.wait(1))
            worker.accept(event('attempt_started', 'c'))
            self.assertTrue(recovered.wait(1))
            self.assertFalse(any(n == 'voice_host_observation' and f['attempt_id'] in {'a','b'} for n,f in events))
            self.assertEqual(sum(f.get('failure_key') == 'voice_host_queue_overflow' for _,f in events), 2)
        finally:
            release.set(); worker.close()

    def test_missing_foreground_does_not_disable_microphone_observation(self):
        observed = threading.Event()
        events = []
        def emit(name, **fields):
            events.append((name, fields))
            if name == 'voice_host_observation':
                observed.set()
        factory = mock.Mock()
        worker = host.VoiceHostDiagnostics(emit, host=lambda: capture(), edit_factory=factory)
        worker.accept(event('attempt_started'))
        try:
            self.assertTrue(observed.wait(1))
            fields = next(f for n,f in events if n == 'voice_host_observation')
            self.assertTrue(fields['capture_active_observed'])
            self.assertEqual(fields['target_input']['status'], 'target_unavailable')
            factory.assert_not_called()
        finally:
            worker.close()

    def test_queue_overflow_ends_incomplete_ledger_before_next_attempt(self):
        entered, release, invalidated, recovered = (threading.Event() for _ in range(4))
        calls, events = [], []
        def sample():
            calls.append(1)
            if len(calls) == 1:
                entered.set(); release.wait(3)
            return capture()
        def emit(name, **fields):
            events.append((name, fields))
            if name == 'voice_host_summary' and fields['reason'] == 'event_queue_overflow':
                invalidated.set()
            if name == 'voice_host_observation' and fields['attempt_id'] == 'b':
                recovered.set()
        worker = host.VoiceHostDiagnostics(emit, host=sample,
            edit_factory=lambda: mock.Mock(sample=lambda _: dict(status='focused_edit_unavailable')))
        worker.accept(event('attempt_started'))
        worker.accept(event('voice_gesture_diag', phase='before_press', foreground_pid=42))
        try:
            self.assertTrue(entered.wait(1))
            for _ in range(65):
                worker.accept(event('voice_gesture_diag', phase='after_native_down', native_call_returned=True))
            release.set()
            self.assertTrue(invalidated.wait(1))
            worker.accept(event('attempt_started', 'b'))
            worker.accept(event('voice_gesture_diag', 'b', phase='before_press', foreground_pid=42))
            self.assertTrue(recovered.wait(1))
            self.assertTrue(any(f.get('failure_key') == 'voice_host_queue_overflow' for _,f in events))
            self.assertFalse(any(n == 'voice_host_observation' and f['attempt_id'] == 'a' for n,f in events))
        finally:
            release.set(); worker.close()

    def test_full_batch_does_not_dequeue_and_drop_the_following_event(self):
        from collections import deque
        from queue import Empty
        pending = deque([0, 1])
        processed = []
        edit = mock.Mock()
        worker = host.VoiceHostDiagnostics(lambda *a, **kw: None, edit_factory=lambda: edit)
        def get_nowait():
            if not pending:
                raise Empty
            return pending.popleft()
        def get(**_):
            if not pending:
                worker.stop.set()
                raise Empty
            return pending.popleft()
        def accept(item):
            processed.append(item)
            if item == 0:
                pending.append(2)  # A new event arrives while a full batch drains.
        worker.queue = types.SimpleNamespace(maxsize=2, get=get, get_nowait=get_nowait)
        ledger = mock.Mock(context={})
        ledger.accept.side_effect = accept
        self.assertTrue(host._WORKER_GATE.acquire(blocking=False))
        with mock.patch.object(host, 'HostObservation', return_value=ledger):
            worker._run()
        self.assertEqual(processed, [0, 1, 2])
        edit.close.assert_not_called()  # No foreground query: the UIA worker stays lazy.

    def test_sample_that_straddles_second_press_is_retained_without_attribution(self):
        entered, release, second = threading.Event(), threading.Event(), threading.Event()
        calls = [0]
        events = []
        def sample():
            calls[0] += 1
            if calls[0] == 1:
                entered.set(); release.wait(3)
            return capture()
        def emit(name, **fields):
            events.append((name,fields))
            if name == 'voice_host_observation' and fields['attempt_id'] == 'b':second.set()
        edit = mock.Mock(sample=lambda _: dict(status='captured',character_count=5))
        worker = host.VoiceHostDiagnostics(emit,host=sample,edit_factory=lambda: edit)
        worker.accept(event('attempt_started'))
        worker.accept(event('voice_gesture_diag',phase='before_press',foreground_pid=42))
        try:
            self.assertTrue(entered.wait(1))
            worker.accept(event('attempt_finished'))
            worker.accept(event('voice_gesture_diag',phase='after_native_up',native_call_returned=True))
            worker.accept(event('attempt_started','b'))
            worker.accept(event('voice_gesture_diag','b',phase='before_press',foreground_pid=42))
            release.set()
            self.assertTrue(second.wait(2))
            self.assertFalse(any(n == 'voice_host_observation' and f['attempt_id'] == 'a' for n,f in events))
            self.assertTrue(any(f.get('reason') == 'edge_arrived_during_sample' for n,f in events))
            ambiguous = next(f for n,f in events if n == 'voice_host_sample_unattributed')
            self.assertEqual(ambiguous['source_attempt_id'], 'a')
            self.assertEqual(ambiguous['host']['capture']['active_count'], 1)
            self.assertTrue(any(e['attempt_id'] == 'b' for e in ambiguous['crossed_events']))
            self.assertIn('sample_duration_ms', ambiguous)
        finally:
            release.set();worker.close()

    def test_lazy_worker_and_slow_native_probe_never_block_event_acceptance(self):
        entered, release = threading.Event(), threading.Event()
        def slow_host():
            entered.set(); release.wait(3)
            return capture()
        events = []
        edit = mock.Mock(sample=lambda _: dict(status='focused_edit_unavailable'))
        worker = host.VoiceHostDiagnostics(lambda n, **f: events.append((n,f)),
            host=slow_host, edit_factory=lambda: edit)
        self.assertIsNone(worker.thread)
        worker.accept(event('unrelated'))
        self.assertIsNone(worker.thread)
        worker.accept(event('attempt_started'))
        worker.accept(event('voice_gesture_diag', phase='before_press', foreground_pid=42))
        self.assertTrue(entered.wait(1))
        original = worker.thread
        try:
            worker.accept(event('attempt_started', 'b'))
            worker.close()
            self.assertIs(worker.thread, original)
            self.assertTrue(original.is_alive())
            replacement = host.VoiceHostDiagnostics(lambda n, **f: events.append((n,f)))
            replacement.accept(event('attempt_started','c'))
            self.assertIsNone(replacement.thread)
            self.assertEqual(events[-1][1]['failure_key'], 'previous_voice_host_worker_still_running')
            replacement.close()
        finally:
            release.set(); original.join(2)
        self.assertFalse(original.is_alive())
        edit.close.assert_not_called()  # The host query stalled before requesting UIA.

    def test_slow_edit_probe_does_not_stop_capture_sampling(self):
        entered, release, polled_again = threading.Event(), threading.Event(), threading.Event()
        polls, events = [], []
        def slow_edit(_):
            entered.set(); release.wait(3)
            return dict(status='captured', character_count=99)
        def emit(name, **fields):
            events.append((name, fields))
            if name == 'voice_host_observation':
                polls.append(fields)
                if entered.is_set() and len(polls) >= 3:
                    polled_again.set()
        edit = mock.Mock(sample=slow_edit)
        worker = host.VoiceHostDiagnostics(emit, host=lambda: capture(), edit_factory=lambda: edit)
        worker.accept(event('attempt_started'))
        worker.accept(event('voice_gesture_diag', phase='before_press', foreground_pid=42))
        worker.accept(event('voice_gesture_diag', phase='after_native_down', native_call_returned=True))
        try:
            self.assertTrue(entered.wait(1))
            self.assertTrue(polled_again.wait(2))
            self.assertTrue(all(f['capture_active_observed'] for f in polls))
            self.assertGreater(polls[-1]['target_input']['probe_busy_ms'], 0)
            self.assertFalse(any(f['target_input'].get('character_count') == 99 for f in polls))
        finally:
            release.set(); worker.close()
        edit.close.assert_called_once()

    def test_same_attempt_down_crossing_retains_positive_sample_and_retries_immediately(self):
        entered, release, observed = threading.Event(), threading.Event(), threading.Event()
        calls, events = [], []
        def sample():
            calls.append(1)
            if len(calls) == 1:
                entered.set(); release.wait(3)
            return capture()
        def emit(name, **fields):
            events.append((name, fields))
            if name == 'voice_host_observation':
                observed.set()
        worker = host.VoiceHostDiagnostics(emit, host=sample,
            edit_factory=lambda: mock.Mock(sample=lambda _: dict(status='focused_edit_unavailable')))
        worker.accept(event('attempt_started'))
        worker.accept(event('voice_gesture_diag', phase='before_press', foreground_pid=42))
        try:
            self.assertTrue(entered.wait(1))
            worker.accept(event('voice_gesture_diag', phase='after_native_down', native_call_returned=True))
            release.set()
            self.assertTrue(observed.wait(.4))  # Do not wait the old 500 ms after an edge gap.
            self.assertTrue(any(n == 'voice_host_sample_unattributed' for n,_ in events))
            self.assertEqual(next(f for n,f in events if n == 'voice_host_observation')['phase'], 'held')
        finally:
            release.set(); worker.close()

    def test_writer_wires_real_attempts_to_worker_and_closes_it(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch('motedeck.voice_interaction_diagnostics_windows.ContextTimeline',
                           return_value=mock.Mock(deadline=0, poll=lambda: None)), \
                mock.patch.object(host, 'VoiceHostDiagnostics') as factory:
            writer = diagnostic_trace.DiagnosticTrace(Path(tmp), enabled=True)
            attempt = writer.begin_attempt('g', 'recorded_hotkey')
            writer.end_attempt(attempt, 'unknown')
            writer.close()
            names = [c.args[0]['event'] for c in factory.return_value.accept.call_args_list]
            self.assertIn('attempt_started', names)
            self.assertIn('attempt_finished', names)
            factory.return_value.close.assert_called_once()

    def test_after_release_composition_and_window_metadata_reach_trace_file(self):
        sampled = threading.Event()
        worker_type = host.VoiceHostDiagnostics
        visible_window = dict(window_ref='window-a', class_name='wetype.flutter.setting',
                              width=675, height=420)
        edit = dict(status='captured', character_count=20, composition_state='active',
                    target_ref='editor-a', content_observed=False)

        def make_worker(emit):
            def notify(name, **fields):
                emit(name, **fields)
                if (name == 'voice_host_observation' and fields['phase'] == 'after_release'
                        and fields['target_input'].get('composition_state') == 'active'):
                    sampled.set()
            return worker_type(notify, host=lambda: dict(wetype_visible_windows=[visible_window]),
                               edit_factory=lambda: mock.Mock(sample=lambda _: edit))

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch('motedeck.voice_interaction_diagnostics_windows.ContextTimeline',
                           return_value=mock.Mock(deadline=0, poll=lambda: None)), \
                mock.patch.object(host, 'VoiceHostDiagnostics', side_effect=make_worker):
            root = Path(tmp)
            writer = diagnostic_trace.DiagnosticTrace(root, enabled=True)
            try:
                attempt = writer.begin_attempt('g', 'recorded_hotkey')
                writer.emit('voice_gesture_diag', attempt_id=attempt, phase='before_press', foreground_pid=42)
                writer.emit('voice_gesture_diag', attempt_id=attempt, phase='after_native_up', native_call_returned=True)
                self.assertTrue(sampled.wait(2))
            finally:
                writer.close()
            rows = [json.loads(line) for line in (root/'logs'/diagnostic_trace.TRACE_FILENAME).read_text().splitlines()]
            key_up = next(row for row in rows if row.get('phase') == 'after_native_up')
            recorded = next(row for row in rows if row['event'] == 'voice_host_observation'
                            and row['target_input'].get('composition_state') == 'active')
            self.assertEqual(recorded['attempt_id'], attempt)
            self.assertEqual(recorded['native_key_up_monotonic_ms'], key_up['monotonic_ms'])
            self.assertEqual(recorded['wetype_visible_windows'], [visible_window])
            self.assertEqual(recorded['sampling_interval_ms'], 200)
            self.assertFalse(recorded['target_input']['content_observed'])

    def test_failed_host_and_input_probe_remain_unknown_and_worker_lives(self):
        observed = threading.Event()
        events = []
        def emit(name, **fields):
            events.append((name,fields))
            if name == 'voice_host_observation':
                observed.set()
        worker = host.VoiceHostDiagnostics(emit, host=mock.Mock(side_effect=OSError('secret')),
            edit_factory=lambda: mock.Mock(sample=mock.Mock(side_effect=OSError('private'))))
        worker.accept(event('attempt_started'))
        worker.accept(event('voice_gesture_diag', phase='before_press', foreground_pid=42))
        try:
            self.assertTrue(observed.wait(2))
            self.assertTrue(worker.thread.is_alive())
            self.assertNotIn('secret', json.dumps(events))
            self.assertEqual(next(f for n,f in events if n == 'voice_host_observation')['recognition_success'], 'unknown')
        finally:
            worker.close()

    @unittest.skipUnless(os.name == 'nt', 'Windows read-only capture-session census')
    def test_native_census_does_not_open_recording_stream(self):
        from motedeck.voice_gesture_diag import list_known_ime_processes
        result = host.capture_sessions(dict(list_known_ime_processes()))
        self.assertIn(result['status'], {'captured','partial','no_verified_processes'})
        for row in result['sessions']:
            self.assertIn(row['state'], (0,1,2))
            self.assertEqual(len(row['session_ref']), 16)


class ExpandedRetentionTests(unittest.TestCase):
    def test_oldest_retained_trace_rotates_and_exports_all_without_512k_cutoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); logs=root/'logs'; logs.mkdir()
            path=logs/diagnostic_trace.TRACE_FILENAME
            body=b'{"event":"retained"}\n' * 35000
            path.write_bytes(body)
            for index in range(1, diagnostic_trace.TRACE_BACKUP_COUNT+1):
                path.with_name(path.name+f'.{index}').write_text(f'old-{index}\n')
            diagnostic_trace._TraceFileState().rotate(path)
            path.write_bytes(b'{"event":"current"}\n')
            self.assertEqual(path.with_name(path.name+'.15').read_text(), 'old-14\n')
            bundle=log_export.export_logs(root/'logs.zip',root=root)
            self.assertFalse(bundle.incomplete)
            with zipfile.ZipFile(bundle.path) as archive:
                self.assertIn(path.name+'.15',archive.namelist())
                self.assertEqual(archive.read(path.name+'.1'),body)

    def test_application_oldest_backup_survives_next_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'app.log'; path.write_text('active\n')
            for index in range(1,8):path.with_name(path.name+f'.{index}').write_text(f'old-{index}\n')
            writer=logging_setup.EvidenceFileHandler(path,maxBytes=logging_setup.LOG_MAX_BYTES,
                backupCount=logging_setup.LOG_BACKUP_COUNT)
            try:writer.doRollover()
            finally:writer.close()
            self.assertEqual(path.with_name(path.name+'.7').read_text(),'old-6\n')


if __name__ == '__main__':
    unittest.main()
