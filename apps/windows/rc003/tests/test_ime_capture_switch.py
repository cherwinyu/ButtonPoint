from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from motedeck import ime_capture_switch
from motedeck.app_voice_config import VoiceConfigMixin
from motedeck.ime_capture_switch import (
    CaptureSnapshot,
    ProcessCapture,
    format_capture_switch_reason,
    retry_ime_capture_to_cable,
    set_ime_capture_to_cable,
    switch_process_roles,
)


class FakeFactory:
    def __init__(self, outcomes, routes=None):
        # outcomes: pid -> (ok, reason) applied to every role
        self.outcomes = outcomes
        self.calls = []
        self.routes = dict(routes or {})

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def set_persisted_capture_result(self, pid, role, endpoint):
        self.calls.append((pid, role, endpoint))
        result = self.outcomes[pid]
        if result[0]:
            self.routes[pid, role] = endpoint
        return result

    def get_persisted_capture(self, pid, role, *, allow_missing_session=True):
        if not allow_missing_session and (pid, role) not in self.routes:
            raise ime_capture_switch.ImeCaptureSwitchError("unconfirmed test route")
        return self.routes.get((pid, role))


class ReasonTests(unittest.TestCase):
    def test_invalidarg_is_no_capturable_session(self):
        self.assertEqual(
            format_capture_switch_reason(0x80070057),
            "no capturable session (HRESULT 0x80070057)",
        )
        self.assertEqual(
            format_capture_switch_reason(-2147024809),
            "no capturable session (HRESULT 0x80070057)",
        )


class SwitchRoleTests(unittest.TestCase):
    def test_process_results_include_image_and_skip_reason(self):
        factory = FakeFactory(
            {
                22416: (True, "ok"),
                4744: (False, "no capturable session (HRESULT 0x80070057)"),
            }
        )
        updater = ProcessCapture(22416, "wetype_update.exe")
        renderer = ProcessCapture(4744, "wetype_renderer.exe")
        applied = switch_process_roles(factory, updater, "{cable}")
        skipped = switch_process_roles(factory, renderer, "{cable}")
        self.assertTrue(applied.applied)
        self.assertEqual(applied.result, "applied")
        self.assertEqual(applied.reason, "accepted")
        self.assertEqual(applied.image, "wetype_update.exe")
        self.assertFalse(skipped.applied)
        self.assertEqual(skipped.result, "skipped")
        self.assertEqual(skipped.reason, "no capturable session (HRESULT 0x80070057)")
        self.assertEqual(skipped.image, "wetype_renderer.exe")


class SetAndRetryTests(unittest.TestCase):
    def setUp(self):
        # These cases inject a fake policy factory/process inventory. They
        # exercise routing/ownership, not the Windows COM initialization ABI.
        com = patch.object(ime_capture_switch, "_ensure_com")
        com.start()
        self.addCleanup(com.stop)

    def _snapshot(self):
        return CaptureSnapshot(
            processes=[
                ProcessCapture(22416, "wetype_update.exe"),
                ProcessCapture(4744, "wetype_renderer.exe"),
                ProcessCapture(26308, "wetype_server.exe"),
                ProcessCapture(4824, "wetype_service.exe"),
            ],
            cable_endpoint="{cable}",
            cable_name="CABLE Output",
            system_default_endpoint="{default}",
            system_default_name="Microphone",
        )

    def test_set_logs_each_process_and_returns_results(self):
        snapshot = self._snapshot()
        factory = FakeFactory(
            {
                22416: (True, "ok"),
                4744: (False, "no capturable session (HRESULT 0x80070057)"),
                26308: (False, "no capturable session (HRESULT 0x80070057)"),
                4824: (False, "no capturable session (HRESULT 0x80070057)"),
            }
        )
        current, applied, skipped, results = set_ime_capture_to_cable(
            snapshot, factory=factory
        )
        self.assertIs(current, snapshot)
        self.assertEqual(applied, [22416])
        self.assertEqual(skipped, [4744, 26308, 4824])
        by_image = {item.image: item for item in results}
        self.assertEqual(by_image["wetype_update.exe"].result, "applied")
        self.assertEqual(
            by_image["wetype_renderer.exe"].reason,
            "no capturable session (HRESULT 0x80070057)",
        )

    def test_retry_applies_previously_skipped_and_adopts_new_pid(self):
        snapshot = self._snapshot()
        factory = FakeFactory(
            {
                22416: (True, "ok"),
                4744: (True, "ok"),
                26308: (True, "ok"),
                4824: (False, "no capturable session (HRESULT 0x80070057)"),
                999: (True, "ok"),
            }
        )

        def list_processes():
            return [
                (22416, "wetype_update.exe"),
                (4744, "wetype_renderer.exe"),
                (26308, "wetype_server.exe"),
                (4824, "wetype_service.exe"),
                (999, "wetype_renderer.exe"),
            ]

        with patch.object(
            factory,
            "set_persisted_capture_result",
            wraps=factory.set_persisted_capture_result,
        ):
            # New pid 999 needs a snapshot of its current routes.
            factory._process_calls = []

        # _process_capture uses get_persisted_capture; add it to the fake.
        factory.get_persisted_capture = lambda pid, role, **kwargs: None
        _snapshot, applied, skipped, results = retry_ime_capture_to_cable(
            snapshot, factory=factory, list_processes=list_processes
        )
        self.assertIn(999, [item.pid for item in _snapshot.processes])
        self.assertIn(4744, applied)
        self.assertIn(26308, applied)
        self.assertEqual(skipped, [4824])
        self.assertTrue(any(item.pid == 999 and item.applied for item in results))


class ApplyLoggingTests(unittest.TestCase):
    def test_apply_logs_per_process_reason_not_just_pids(self):
        logs = []
        subject = SimpleNamespace(
            _ime_capture_snapshot=None,
            _logger=SimpleNamespace(info=lambda msg, *args, **kwargs: logs.append(msg % args if args else msg)),
            _ime_capture_switch_enabled=lambda: True,
        )
        subject._apply_ime_capture_switch_locked = VoiceConfigMixin._apply_ime_capture_switch_locked.__get__(
            subject, VoiceConfigMixin
        )
        subject._log_ime_capture_process_results_locked = (
            VoiceConfigMixin._log_ime_capture_process_results_locked.__get__(
                subject, VoiceConfigMixin
            )
        )
        snapshot = CaptureSnapshot()
        results = [
            ime_capture_switch.ProcessSwitchResult(
                22416, "wetype_update.exe", True, "accepted"
            ),
            ime_capture_switch.ProcessSwitchResult(
                4744,
                "wetype_renderer.exe",
                False,
                "no capturable session (HRESULT 0x80070057)",
            ),
        ]
        with patch(
            "motedeck.app_voice_config.ime_capture_switch.set_ime_capture_to_cable",
            return_value=(snapshot, [22416], [4744], results),
        ):
            self.assertTrue(subject._apply_ime_capture_switch_locked())
        self.assertTrue(any("applied=[22416] skipped_pids=[4744]" in msg or "skipped_pids=[4744]" in msg for msg in logs), logs)
        self.assertTrue(
            any(
                "pid=4744" in msg
                and "wetype_renderer.exe" in msg
                and "skipped" in msg
                and "no capturable session" in msg
                for msg in logs
            ),
            logs,
        )


class RetryPairingTests(unittest.TestCase):
    def test_retry_with_existing_snapshot_does_not_start_new_unmute(self):
        events = []
        snapshot = CaptureSnapshot(cable_endpoint="{cable}")
        subject = SimpleNamespace(
            _ime_capture_snapshot=snapshot,
            _logger=SimpleNamespace(info=lambda msg, *args, **kwargs: None),
            _ime_capture_switch_enabled=lambda: True,
            _begin_playback_unmute_locked=lambda: events.append("unmute"),
            _cancel_uncommitted_playback_unmute_locked=lambda: events.append("cancel"),
            _apply_ime_capture_switch_locked=lambda: events.append("apply"),
            _log_ime_capture_process_results_locked=lambda *a: None,
        )
        subject._retry_ime_capture_switch_after_hotkey_locked = (
            VoiceConfigMixin._retry_ime_capture_switch_after_hotkey_locked.__get__(
                subject, VoiceConfigMixin
            )
        )
        with patch(
            "motedeck.app_voice_config.ime_capture_switch.retry_ime_capture_to_cable",
            return_value=(snapshot, [4744], [], []),
        ):
            subject._retry_ime_capture_switch_after_hotkey_locked()
        self.assertEqual(events, [])

    def test_retry_without_snapshot_never_starts_a_post_hotkey_unmute_generation(self):
        events = []
        subject = SimpleNamespace(
            _ime_capture_snapshot=None,
            _logger=SimpleNamespace(info=lambda msg, *args, **kwargs: None),
            _ime_capture_switch_enabled=lambda: True,
            _begin_playback_unmute_locked=lambda: events.append("unmute"),
            _cancel_uncommitted_playback_unmute_locked=lambda: events.append("cancel"),
            _apply_ime_capture_switch_locked=lambda: events.append("apply") or False,
        )
        subject._retry_ime_capture_switch_after_hotkey_locked = (
            VoiceConfigMixin._retry_ime_capture_switch_after_hotkey_locked.__get__(
                subject, VoiceConfigMixin
            )
        )
        subject._retry_ime_capture_switch_after_hotkey_locked()
        self.assertEqual(events, ["apply"])


class PostHotkeyGuardLifetimeTests(unittest.TestCase):
    def test_capture_only_retry_cannot_orphan_or_reopen_the_real_guard(self):
        from types import MethodType
        from motedeck.app_voice_capture import VoiceCaptureMixin
        from . import test_playback_unmute_guard as guard_tests
        for retry_success in (False, True):
            for old_hotkey_generation in (None, 1):
                with self.subTest(success=retry_success, old=old_hotkey_generation):
                    guard, catalog, sinks = guard_tests.GuardOrderTests().make([guard_tests.session()])
                    self.addCleanup(guard.shutdown)
                    subject = SimpleNamespace(
                        _playback_unmute_guard=guard, _playback_unmute_generation=0,
                        _playback_unmute_hotkey_generation=None,
                        _playback_unmute_enabled=lambda: True,
                        _ensure_playback_unmute_guard=lambda: guard,
                        _ime_capture_snapshot=None, _ime_capture_switch_enabled=lambda: True,
                    )
                    for name in ('_playback_authority',
                                 '_playback_owner_locked',
                                 '_revoke_physical_playback_locked',
                                 '_begin_playback_unmute_locked',
                                 '_cancel_uncommitted_playback_unmute_locked',
                                 '_stop_committed_playback_unmute_locked'):
                        setattr(subject, name, MethodType(getattr(VoiceCaptureMixin, name), subject))
                    subject._begin_playback_unmute_locked()
                    subject._cancel_uncommitted_playback_unmute_locked()
                    before = list(catalog.events)
                    calls = []
                    subject._apply_ime_capture_switch_locked = lambda: calls.append('capture') or retry_success
                    subject._playback_unmute_hotkey_generation = old_hotkey_generation
                    VoiceConfigMixin._retry_ime_capture_switch_after_hotkey_locked(subject)
                    subject._stop_committed_playback_unmute_locked()
                    self.assertEqual(calls, ['capture'])
                    self.assertEqual(subject._playback_unmute_generation, 1)
                    self.assertEqual(catalog.events, before)
                    self.assertEqual(catalog.events.count('close'), 1)
                    self.assertEqual([sink.destroyed for sink in sinks], [1])
                    self.assertEqual(catalog.writes, 0)
                    self.assertFalse(guard.thread_alive())


class RestoreReceiptTests(unittest.TestCase):
    def test_real_restore_requires_every_original_process_and_role_receipt(self):
        snapshot = CaptureSnapshot(processes=[ProcessCapture(17, 'wetype.exe')], restore_roles=None)
        good_roles = (('console', 'ok'), ('multimedia', 'ok'), ('communications', 'ok'))
        good = ime_capture_switch.ProcessSwitchResult(17, 'wetype.exe', True, 'accepted', good_roles)
        partial = ime_capture_switch.ProcessSwitchResult(
            17, 'wetype.exe', True, 'accepted', good_roles[:2] + (('communications', 'denied'),))
        cases = [
            ('exception', OSError('restore denied'), False),
            ('all_skipped', ([], [17], []), False),
            ('partial_role', ([17], [], [partial]), False),
            ('missing_receipt', ([17], [], []), False),
            ('complete', ([17], [], [good]), True),
        ]
        for label, outcome, expected in cases:
            with self.subTest(label=label):
                subject = SimpleNamespace(_ime_capture_snapshot=snapshot,
                    _logger=SimpleNamespace(info=lambda *a, **kw: None))
                kw = {'side_effect': outcome} if isinstance(outcome, Exception) else {'return_value': outcome}
                with patch('motedeck.app_voice_config.ime_capture_switch.restore_ime_capture', **kw):
                    result = VoiceConfigMixin._restore_ime_capture_switch_locked(subject)
                self.assertIs(result, expected)
                self.assertIs(subject._ime_capture_snapshot, None if expected else snapshot)
        subject._ime_capture_snapshot = None
        with patch('motedeck.app_voice_config.ime_capture_switch.restore_ime_capture') as restore:
            self.assertIs(VoiceConfigMixin._restore_ime_capture_switch_locked(subject), True)
            restore.assert_not_called()


class CaptureOwnershipTests(unittest.TestCase):
    def setUp(self):
        com = patch.object(ime_capture_switch, '_ensure_com')
        com.start()
        self.addCleanup(com.stop)
        self.no_session = format_capture_switch_reason(ime_capture_switch.HR_PROCESS_NO_AUDIO)

    def snapshot(self):
        return CaptureSnapshot(processes=[
            ProcessCapture(17, 'wetype.exe', 'old-c', 'old-m', 'old-a'),
            ProcessCapture(18, 'wetype_server.exe', 'server-c', 'server-m', 'server-a')],
            cable_endpoint='{cable}')

    def test_matching_route_neither_rewrites_nor_acquires_restore_debt(self):
        snapshot = self.snapshot()
        snapshot.processes = snapshot.processes[:1]
        factory = FakeFactory({17: (True, 'ok')}, {(17, 0): '{CABLE}'})
        set_ime_capture_to_cable(snapshot, factory=factory)
        self.assertEqual(factory.calls, [(17, 1, '{cable}'), (17, 2, '{cable}')])
        self.assertEqual(snapshot.restore_roles, {17: {'multimedia', 'communications'}})
        retry_ime_capture_to_cable(snapshot, factory=factory, list_processes=lambda: [(17, 'wetype.exe')])
        self.assertEqual(len(factory.calls), 2)

    def test_restore_only_writes_roles_that_differ_from_original(self):
        snapshot = CaptureSnapshot(
            processes=[ProcessCapture(17, 'wetype.exe', None, 'old-m', 'old-a')],
            cable_endpoint='{cable}',
            restore_roles={17: {'console', 'multimedia', 'communications'}},
        )
        factory = FakeFactory({17: (True, 'ok')}, {
            (17, 0): None, (17, 1): '{cable}', (17, 2): 'OLD-A',
        })
        applied, skipped, results = ime_capture_switch.restore_ime_capture(snapshot, factory=factory)
        self.assertEqual((applied, skipped), ([17], []))
        self.assertEqual(factory.calls, [(17, 1, 'old-m')])
        self.assertEqual(dict(results[0].roles), dict.fromkeys(
            ('console', 'multimedia', 'communications'), 'ok'))
        self.assertEqual(snapshot.restore_roles, {})

    def test_automatic_restore_preserves_a_newer_microphone_selection(self):
        snapshot = CaptureSnapshot(
            processes=[ProcessCapture(17, 'wetype.exe', None, 'old-m', 'old-a')],
            cable_endpoint='{cable}',
            restore_roles={17: {'console', 'multimedia', 'communications'}},
        )
        factory = FakeFactory({17: (True, 'ok')}, {
            (17, 0): 'new-mic', (17, 1): '(already changed)', (17, 2): '{cable}',
        })
        ime_capture_switch.restore_ime_capture(snapshot, factory=factory, preserve_newer_route=True)
        self.assertEqual(factory.calls, [(17, 2, 'old-a')])
        self.assertEqual(factory.routes[17, 0], 'new-mic')
        self.assertEqual(snapshot.restore_roles, {})

    def role_factory(self, outcomes):
        factory = FakeFactory({})
        def set_role(pid, role, endpoint):
            factory.calls.append((pid, role, endpoint))
            value = outcomes[(pid, role)]
            if isinstance(value, Exception):
                raise value
            return value
        factory.set_persisted_capture_result = set_role
        return factory

    def test_unmodified_no_session_process_never_blocks_owned_restore(self):
        snapshot = self.snapshot()
        switch = FakeFactory({17: (True, 'ok'), 18: (False, self.no_session)})
        set_ime_capture_to_cable(snapshot, factory=switch)
        self.assertEqual(snapshot.restore_roles, {17: {'console', 'multimedia', 'communications'}})
        restore = FakeFactory({17: (True, 'ok'), 18: (False, self.no_session)})
        subject = SimpleNamespace(_ime_capture_snapshot=snapshot,
            _logger=SimpleNamespace(info=lambda *a, **kw: None))
        real_restore = ime_capture_switch.restore_ime_capture
        with patch.object(ime_capture_switch, 'restore_ime_capture',
                          side_effect=lambda current, **kwargs: real_restore(current, factory=restore, **kwargs)):
            self.assertIs(VoiceConfigMixin._restore_ime_capture_switch_locked(subject), True)
        self.assertEqual({pid for pid, _role, _endpoint in restore.calls}, {17})
        self.assertIsNone(subject._ime_capture_snapshot)
        self.assertEqual(snapshot.restore_roles, {})

    def test_partial_roles_retire_success_and_never_rewrite_paid_role(self):
        snapshot = self.snapshot()
        snapshot.processes = snapshot.processes[:1]
        switch = self.role_factory({(17, 0): (True, 'ok'), (17, 1): (False, self.no_session),
                                    (17, 2): (True, 'ok')})
        set_ime_capture_to_cable(snapshot, factory=switch)
        self.assertEqual(snapshot.restore_roles, {17: {'console', 'communications'}})
        restore = self.role_factory({(17, 0): (True, 'ok'), (17, 2): (False, self.no_session)})
        ime_capture_switch.restore_ime_capture(snapshot, factory=restore)
        self.assertEqual(snapshot.restore_roles, {17: {'communications'}})
        retry = self.role_factory({(17, 2): (True, 'ok')})
        ime_capture_switch.restore_ime_capture(snapshot, factory=retry)
        self.assertEqual(retry.calls, [(17, 2, 'old-a')])
        self.assertEqual(snapshot.restore_roles, {})

    def test_retry_unions_new_pid_original_routes_and_preserves_prior_debt(self):
        snapshot = self.snapshot()
        set_ime_capture_to_cable(snapshot, factory=FakeFactory({17: (True, 'ok'), 18: (False, self.no_session)}))
        original = snapshot.processes[0]
        retry = FakeFactory({17: (False, self.no_session), 19: (True, 'ok')})
        retry.get_persisted_capture = lambda pid, role, **kwargs: f'new-original-{role}'
        retry_ime_capture_to_cable(snapshot, factory=retry,
            list_processes=lambda: [(17, 'wetype.exe'), (19, 'new.exe')])
        self.assertIs(snapshot.processes[0], original)
        self.assertEqual(set(snapshot.restore_roles), {17, 19})
        self.assertEqual(snapshot.processes[-1].communications, 'new-original-2')

    def test_switch_exception_and_unknown_rejection_keep_attempted_debt(self):
        snapshot = self.snapshot()
        snapshot.processes = snapshot.processes[:1]
        switch = self.role_factory({(17, 0): (True, 'ok'), (17, 1): OSError('uncertain result')})
        with self.assertRaises(ime_capture_switch.CaptureSwitchIncomplete) as caught:
            set_ime_capture_to_cable(snapshot, factory=switch)
        self.assertIs(caught.exception.snapshot, snapshot)
        self.assertEqual(snapshot.restore_roles, {17: {'console', 'multimedia'}})
        subject = SimpleNamespace(_ime_capture_snapshot=None, _ime_capture_switch_enabled=lambda: True,
            _logger=SimpleNamespace(info=lambda *a, **kw: None))
        with patch.object(ime_capture_switch, 'set_ime_capture_to_cable', side_effect=caught.exception):
            self.assertIs(VoiceConfigMixin._apply_ime_capture_switch_locked(subject), False)
        self.assertIs(subject._ime_capture_snapshot, snapshot)
        unknown = self.snapshot()
        with self.assertRaises(ime_capture_switch.CaptureSwitchIncomplete):
            set_ime_capture_to_cable(unknown, factory=FakeFactory({17: (False, 'uncertain'), 18: (False, self.no_session)}))
        self.assertEqual(unknown.restore_roles, {17: {'console', 'multimedia', 'communications'}})

    def test_restore_exception_keeps_only_unconfirmed_debt(self):
        snapshot = self.snapshot()
        snapshot.restore_roles = {17: {'console', 'multimedia', 'communications'}}
        factory = self.role_factory({(17, 0): (True, 'ok'), (17, 1): OSError('uncertain restore')})
        with self.assertRaises(OSError):
            ime_capture_switch.restore_ime_capture(snapshot, factory=factory)
        self.assertEqual(snapshot.restore_roles, {17: {'multimedia', 'communications'}})
        self.assertEqual(factory.calls, [(17, 0, 'old-c'), (17, 1, 'old-m')])

    def test_ledger_roundtrip_legacy_unknown_and_empty_are_distinct(self):
        snapshot = self.snapshot()
        snapshot.restore_roles = {17: {'console'}}
        restored = CaptureSnapshot.from_dict(snapshot.as_dict())
        self.assertEqual(restored, snapshot)
        legacy = snapshot.as_dict()
        del legacy['restore_roles']
        unknown = CaptureSnapshot.from_dict(legacy)
        self.assertIsNone(unknown.restore_roles)
        self.assertEqual(len(ime_capture_switch.required_restore_roles(unknown)), 2)
        factory = FakeFactory({17: (True, 'ok'), 18: (True, 'ok')})
        ime_capture_switch.restore_ime_capture(unknown, factory=factory)
        self.assertEqual(len(factory.calls), 6)
        self.assertEqual(unknown.restore_roles, {})
        empty = CaptureSnapshot.from_dict(CaptureSnapshot().as_dict())
        with patch.object(ime_capture_switch, '_ensure_com') as native:
            self.assertEqual(ime_capture_switch.restore_ime_capture(empty), ([], [], []))
            native.assert_not_called()
        with self.assertRaises(ime_capture_switch.ImeCaptureSwitchError):
            ime_capture_switch.restore_ime_capture(CaptureSnapshot(restore_roles=None))

    def test_retry_exception_retains_new_pid_snapshot_before_attempt(self):
        snapshot = self.snapshot()
        retry = self.role_factory({(19, 0): OSError('unknown')})
        retry.get_persisted_capture = lambda pid, role, **kwargs: f'old-{role}'
        with self.assertRaises(OSError):
            retry_ime_capture_to_cable(snapshot, factory=retry, list_processes=lambda: [(19, 'new.exe')])
        self.assertEqual(snapshot.restore_roles, {19: {'console'}})
        self.assertEqual(snapshot.processes[-1].console, 'old-0')


class CliRecoveryOwnershipTests(unittest.TestCase):
    def test_cycle_prewrite_is_conservative_and_interruption_saves_owned_debt(self):
        import tempfile
        from pathlib import Path
        snapshot = CaptureSnapshot(processes=[ProcessCapture(17, 'wetype.exe', 'old', 'old', 'old')],
                                   cable_endpoint='{cable}')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'recovery.json'
            def switch(current):
                # A hard stop during a native Set must leave a useful file.
                self.assertTrue(path.exists(), 'recovery file must precede native mutation')
                self.assertIsNone(ime_capture_switch.load_snapshot(path).restore_roles)
                current.restore_roles = {17: {'console'}}
                return current, [17], [], []
            with patch.object(ime_capture_switch, 'snapshot_ime_capture', return_value=snapshot), \
                    patch.object(ime_capture_switch, 'set_ime_capture_to_cable', side_effect=switch), \
                    patch.object(ime_capture_switch, 'read_process_captures', side_effect=OSError('interrupted')):
                with self.assertRaises(OSError):
                    ime_capture_switch.cmd_cycle(SimpleNamespace(snapshot=str(path)))
            loaded = ime_capture_switch.load_snapshot(path)
            self.assertEqual(loaded.restore_roles, {17: {'console'}})
            factory = FakeFactory({17: (True, 'ok')})
            with patch.object(ime_capture_switch, '_ensure_com'):
                ime_capture_switch.restore_ime_capture(loaded, factory=factory)
            self.assertEqual(factory.calls, [(17, 0, 'old')])

    def test_restore_cli_persists_partial_retirement_even_when_later_native_call_raises(self):
        import tempfile
        from pathlib import Path
        snapshot = CaptureSnapshot(processes=[ProcessCapture(17, 'wetype.exe')],
                                   restore_roles={17: {'console', 'multimedia'}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'recovery.json'
            ime_capture_switch.save_snapshot(snapshot, path)
            def restore(current):
                current.restore_roles[17].remove('console')
                raise OSError('second role failed')
            with patch.object(ime_capture_switch, 'restore_ime_capture', side_effect=restore):
                with self.assertRaises(OSError):
                    ime_capture_switch.cmd_restore(SimpleNamespace(snapshot=str(path)))
            self.assertEqual(ime_capture_switch.load_snapshot(path).restore_roles, {17: {'multimedia'}})

    def test_switch_cli_preserves_unknown_attempt_after_exception(self):
        import tempfile
        from pathlib import Path
        snapshot = CaptureSnapshot(processes=[ProcessCapture(17, 'wetype.exe')])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'recovery.json'
            def switch(current):
                self.assertTrue(path.exists(), 'recovery file must precede native mutation')
                self.assertIsNone(ime_capture_switch.load_snapshot(path).restore_roles)
                current.restore_roles = {17: {'console'}}
                raise ime_capture_switch.CaptureSwitchIncomplete(current)
            with patch.object(ime_capture_switch, 'snapshot_ime_capture', return_value=snapshot), \
                    patch.object(ime_capture_switch, 'set_ime_capture_to_cable', side_effect=switch):
                with self.assertRaises(ime_capture_switch.CaptureSwitchIncomplete):
                    ime_capture_switch.cmd_switch(SimpleNamespace(snapshot=str(path)))
            self.assertEqual(ime_capture_switch.load_snapshot(path).restore_roles, {17: {'console'}})

    def test_failed_atomic_receipt_replace_keeps_original_file_and_no_temp(self):
        import tempfile
        from pathlib import Path
        original = CaptureSnapshot(processes=[ProcessCapture(17, 'wetype.exe')], restore_roles=None)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'recovery.json'
            ime_capture_switch.save_snapshot(original, path)
            before = path.read_bytes()
            with patch.object(ime_capture_switch.os, 'replace', side_effect=OSError('replace denied')):
                with self.assertRaises(OSError):
                    ime_capture_switch.save_snapshot(CaptureSnapshot(), path)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(Path(tmp).iterdir()), [path])


class InactiveWeTypeGuidanceTests(unittest.TestCase):
    def setUp(self):
        com = patch.object(ime_capture_switch, "_ensure_com")
        com.start()
        self.addCleanup(com.stop)
        self.no_session = format_capture_switch_reason(ime_capture_switch.HR_PROCESS_NO_AUDIO)

    def test_missing_wetype_update_with_no_session_raises_inactive_error(self):
        snapshot = CaptureSnapshot(
            processes=[
                ProcessCapture(26308, "wetype_server.exe"),
                ProcessCapture(4824, "wetype_service.exe"),
            ],
            cable_endpoint="{cable}",
        )
        factory = FakeFactory({
            26308: (False, self.no_session),
            4824: (False, self.no_session),
        })
        with self.assertRaises(ime_capture_switch.ImeCaptureSessionInactiveError) as caught:
            set_ime_capture_to_cable(snapshot, factory=factory)
        self.assertIsInstance(caught.exception, ime_capture_switch.ImeCaptureSwitchError)
        self.assertEqual(
            caught.exception.reason_code,
            ime_capture_switch.IME_CAPTURE_SESSION_INACTIVE_REASON,
        )
        self.assertIn("wetype_update.exe", str(caught.exception))

    def test_present_wetype_update_raises_plain_switch_error_not_inactive(self):
        snapshot = CaptureSnapshot(
            processes=[
                ProcessCapture(22416, "wetype_update.exe"),
                ProcessCapture(26308, "wetype_server.exe"),
            ],
            cable_endpoint="{cable}",
        )
        factory = FakeFactory({
            22416: (False, self.no_session),
            26308: (False, self.no_session),
        })
        with self.assertRaises(ime_capture_switch.ImeCaptureSwitchError) as caught:
            set_ime_capture_to_cable(snapshot, factory=factory)
        self.assertNotIsInstance(caught.exception, ime_capture_switch.ImeCaptureSessionInactiveError)

    def test_apply_logs_and_traces_inactive_wetype_reason(self):
        logs = []
        traced = []
        subject = SimpleNamespace(
            _ime_capture_snapshot=None,
            _logger=SimpleNamespace(info=lambda msg, *args, **kwargs: logs.append(msg % args if args else msg)),
            _ime_capture_switch_enabled=lambda: True,
            _diagnostic_trace=SimpleNamespace(
                enabled=True,
                emit=lambda event, **fields: traced.append((event, fields)),
            ),
        )
        subject._apply_ime_capture_switch_locked = VoiceConfigMixin._apply_ime_capture_switch_locked.__get__(
            subject, VoiceConfigMixin
        )
        with patch(
            "motedeck.app_voice_config.ime_capture_switch.set_ime_capture_to_cable",
            side_effect=ime_capture_switch.ImeCaptureSessionInactiveError("inactive"),
        ):
            self.assertFalse(subject._apply_ime_capture_switch_locked())
        self.assertTrue(
            any("reason=wetype_ime_inactive" in msg and "WeChat IME" in msg for msg in logs),
            logs,
        )
        self.assertEqual(len(traced), 1)
        self.assertEqual(traced[0][0], "voice_ime_capture_route")
        self.assertEqual(traced[0][1].get("reason"), "wetype_ime_inactive")
