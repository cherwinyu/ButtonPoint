import json
from pathlib import Path
import unittest
from unittest.mock import Mock, PropertyMock, patch
from motedeck import win32_keys
from motedeck.mobile_controller.windows import backend as b
from motedeck.mobile_controller.windows import voice as v


class WindowsBackendTests(unittest.TestCase):
    def setUp(self):
        self.native = Mock()
        self.native.minimize_foreground_window.return_value = "minimized"
        self.native._real_send_mouse_input_batch.side_effect = len
        self.ok = True
        self.backend = b.WindowsBackend(native=self.native, eligible=lambda: self.ok)

    def test_catalog_dispatch_is_closed_and_static(self):
        catalog = Path(b.__file__).resolve().parents[1] / "shared" / "action_catalog" / "actions.json"
        ids = {v["id"] for v in json.loads(catalog.read_text(encoding="utf-8"))["actions"]}
        self.assertEqual(b.ACTIONS, ids)
        with patch.object(b.task_view, "open_task_view") as open_view:
            open_view.return_value.visible.return_value = False
            for action in b.ACTIONS:
                self.backend.action(action)
        open_view.assert_called_once()
        for args in [("keyboard.raw",), ("shell.exec",), ("keyboard.ctrl_alt_del",), (None,)]:
            with self.assertRaisesRegex(b.BackendError, "unknown_action"):
                self.backend.action(*args)
        self.assertIn((("ctrl", "enter"),), [c.args for c in self.native.send_key_combo_tap.call_args_list])
        self.native.minimize_foreground_window.assert_called_once()

    def test_task_view_never_falls_back_to_input(self):
        with patch.object(b.task_view, "open_task_view", return_value=False) as open_view:
            with self.assertRaisesRegex(b.BackendError, "action_unavailable"):
                self.backend.action("window.switch_app")
            self.ok = False
            with self.assertRaisesRegex(b.BackendError, "desktop_ineligible"):
                self.backend.action("window.switch_app")
            open_view.assert_called_once()
        self.assertEqual(self.native.mock_calls, [])

    def test_open_task_view_ignores_other_foreground_windows(self):
        user, owner, guard = Mock(), Mock(), Mock()
        user.FindWindowW.return_value = 10
        user.GetShellWindow.return_value = 11
        owner.activate.return_value = 12
        def identity(_, hwnd):
            return hwnd, 100 if hwnd in (10, 11, 12) else 200, 1
        with (patch.object(b.task_view, "_user32", return_value=user),
              patch.object(b.task_view, "_identity", side_effect=identity),
              patch.object(b.task_view, "_class_name", return_value="XamlExplorerHostIslandWindow")):
            user.GetForegroundWindow.side_effect = [41, 12]
            result = b.task_view.open_task_view(guard, owner)
            self.assertEqual(result, b.task_view.OpenView(12, 10, 100, (41, 200, 1)))
            owner.activate.assert_called_once_with(guard, (41, 200, 1))
            user.GetForegroundWindow.side_effect = [12]
            with self.assertRaises(b.task_view.ControlUnavailable):
                b.task_view.open_task_view(guard, owner)
            user.GetForegroundWindow.side_effect = [41, 42]
            with self.assertRaises(b.task_view.ControlUnavailable):
                b.task_view.open_task_view(guard, owner)

    def test_unconfirmed_key_cleanup_blocks_new_input_until_owner_recovers(self):
        with (patch.object(b.task_view_owner, "Owner") as make_owner,
              patch.object(b.task_view, "open_task_view", side_effect=b.task_view.ControlUnavailable)):
            make_owner.return_value.close.side_effect = [b.task_view_owner.CleanupUnconfirmed(), None]
            with self.assertRaisesRegex(b.BackendError, "cleanup_unconfirmed"):
                self.backend.action("window.switch_app", source="first")
            self.backend.cleanup_task_view("other")
            with self.assertRaisesRegex(b.BackendError, "cleanup_unconfirmed"):
                self.backend.action("keyboard.enter", source="other")
            self.backend.cleanup_task_view("first")
            self.backend.action("keyboard.enter", source="other")
        self.native.send_key_combo_tap.assert_called_once_with(("enter",))

    def test_owned_release_sends_no_up_after_physical_edge_or_tracker_replacement(self):
        native, raw = self.native, Mock()
        raw.physical_key_release_token.side_effect = lambda vk: (1, 8) if vk == 91 else (1, 4)
        native._real_async_key_state_observation.return_value = False
        submitted = []
        def send(keys, *, _key_down_query):
            submitted.extend(key for key in keys if not _key_down_query({"win": 91, "tab": 9}[key]))
        native.send_key_combo_up.side_effect = send
        with patch.object(b, "_eligible", return_value=True), patch.object(b.task_view_owner.time, "sleep"):
            b.task_view_owner._release_owned(native, raw, {"win": 91, "tab": 9},
                                            {"win": (1, 6), "tab": (1, 4)}, ("win", "tab"))
        self.assertEqual(submitted, ["tab"])

    def test_split_refuses_foreign_modifiers_changed_foreground_or_closed_permit(self):
        native, raw, user = self.native, Mock(), Mock()
        native.win32_keys = win32_keys
        origin = (41, 200, 1)
        owner = b.task_view_owner
        with patch.object(b, "_eligible", return_value=True), patch.object(b.task_view, "_identity") as ident:
            for modifier in ("ctrl", "alt", "shift", "rwin", None):
                with self.subTest(modifier=modifier):
                    foreign = win32_keys.resolve_vk_codes((modifier,))[0] if modifier else None
                    native._physical_key_is_down_before_injection.side_effect = lambda vk: vk == foreign
                    ident.return_value = origin if foreign else (42, 200, 1)
                    self.assertEqual(owner._stroke(native, raw, user, origin, 100,
                                                    owner.time.monotonic() + 1, lambda: True), 0)
            native._physical_key_is_down_before_injection.side_effect = lambda vk: False
            ident.return_value = origin
            self.assertEqual(owner._stroke(native, raw, user, origin, 100, owner.time.monotonic() + 1,
                                           lambda: False), 0)
        native.send_key_combo_down.assert_not_called()
        native.send_key_combo_up.assert_not_called()

    def test_partial_down_and_failed_initial_observation_retains_only_submitted_key(self):
        native, raw, user = self.native, Mock(), Mock()
        native.win32_keys = win32_keys
        native._physical_key_is_down_before_injection.return_value = False
        raw.physical_key_release_token.return_value = (1, 0)
        error = OSError("short submission")
        error.submitted_vks = tuple(win32_keys.resolve_vk_codes(("win",)))
        native.send_key_combo_down.side_effect = error
        native._real_async_key_state_observation.side_effect = [OSError("unobservable"), False]
        origin = (41, 200, 1)
        owner = b.task_view_owner
        with (patch.object(b, "_eligible", return_value=True),
              patch.object(b.task_view, "_identity", return_value=origin),
              patch.object(owner.time, "sleep")):
            self.assertEqual(owner._stroke(native, raw, user, origin, 100, owner.time.monotonic() + 1,
                                           lambda: True), 0)
        native.send_key_combo_up.assert_not_called()  # Native already rolled back its prefix.
        self.assertEqual(native._real_async_key_state_observation.call_count, 2)

    def test_unknown_postcondition_never_repeats_a_submitted_up(self):
        native, raw = self.native, Mock()
        raw.physical_key_release_token.return_value = (1, 0)
        with (patch.object(b, "_eligible", return_value=True),
              patch.object(b.task_view_owner.time, "sleep")):
            for samples, count in (([None, None, False], 1), ([None, True, False], 2)):
                with self.subTest(samples=samples):
                    native.send_key_combo_up.reset_mock()
                    native._real_async_key_state_observation.side_effect = samples
                    b.task_view_owner._release_owned(native, raw, {"win": 91}, {"win": (1, 0)}, ("win",))
                    self.assertEqual(native.send_key_combo_up.call_count, count)

    def test_cancellation_during_hold_releases_without_waiting_for_shell(self):
        native, raw, user = self.native, Mock(), Mock()
        native.win32_keys = win32_keys
        native._physical_key_is_down_before_injection.return_value = False
        native._real_async_key_state_observation.return_value = False
        origin = (41, 200, 1)
        owner = b.task_view_owner
        with (patch.object(b, "_eligible", return_value=True),
              patch.object(b.task_view, "_identity", return_value=origin),
              patch.object(owner.time, "sleep")):
            self.assertEqual(owner._stroke(native, raw, user, origin, 100, owner.time.monotonic() + 1,
                                           Mock(side_effect=[True, False])), 0)
        native.send_key_combo_down.assert_called_once_with(owner.KEYS)
        native.send_key_combo_up.assert_called_once()
        self.assertEqual(native.send_key_combo_up.call_args.args, (owner.KEYS,))

    def test_tracker_preflight_refusal_does_not_create_release_debt(self):
        from motedeck.win32_input import Win32InputUnavailableError
        native, raw, user = self.native, Mock(), Mock()
        native.win32_keys = win32_keys
        native.Win32InputUnavailableError = Win32InputUnavailableError
        native._physical_key_is_down_before_injection.return_value = False
        native.send_key_combo_down.side_effect = Win32InputUnavailableError("tracker lost")
        origin = (41, 200, 1)
        owner = b.task_view_owner
        with (patch.object(b, "_eligible", return_value=True),
              patch.object(b.task_view, "_identity", return_value=origin)):
            self.assertEqual(owner._stroke(native, raw, user, origin, 100, owner.time.monotonic() + 1,
                                           lambda: True), 0)
        native.send_key_combo_up.assert_not_called()

    def test_foreground_handoff_before_task_view_disowns_original_window(self):
        native, raw, user = self.native, Mock(), Mock()
        native.win32_keys = win32_keys
        native._physical_key_is_down_before_injection.return_value = False
        native._real_async_key_state_observation.return_value = False
        origin = (41, 200, 1)
        user.GetForegroundWindow.side_effect = [41, 42, 12]
        owner = b.task_view_owner
        with (patch.object(b, "_eligible", return_value=True),
              patch.object(b.task_view, "_identity", side_effect=[origin, (42, 200, 1)]),
              patch.object(owner.time, "sleep")):
            self.assertEqual(owner._stroke(native, raw, user, origin, 100, owner.time.monotonic() + 1,
                                           lambda: True), 0)
        self.assertEqual(user.GetForegroundWindow.call_count, 2)
        native.send_key_combo_up.assert_called_once()

    def test_revoked_parent_closes_permit_and_requires_release_ack(self):
        owner = b.task_view_owner.Owner()
        process, grant = Mock(), Mock(side_effect=[None, PermissionError("revoked")])
        process.stdin.closed = False
        process.stdin.write.side_effect = len
        def read(_fd, _limit, _timeout, *, still_focused=None):
            if still_focused:
                still_focused()
            return b"released 0\n" if process.stdin.close.called else b"ready\n"
        with (patch.object(b.task_view_owner.subprocess, "Popen", return_value=process),
              patch.object(b.task_view_owner.subprocess, "CREATE_NO_WINDOW", 0, create=True),
              patch.object(b.task_view_owner, "_read_command", side_effect=read)):
            with self.assertRaises(PermissionError):
                owner.activate(grant, (41, 200, 1))
            self.assertTrue(owner.requested)
            owner.close()
        process.stdin.close.assert_called_once_with()
        self.assertIsNone(owner.process)
        self.assertFalse(owner.requested)

    def test_esc_restores_only_for_the_session_that_opened_the_live_view(self):
        with (patch.object(b.task_view, "open_task_view") as opened,
              patch.object(b.task_view, "restore_after_escape") as restore):
            view = opened.return_value
            view.visible.return_value = True
            for _ in range(2):
                self.backend.action("window.switch_app", source="first")
            opened.assert_called_once()
            self.backend.action("keyboard.escape", source="first")
            self.assertIs(restore.call_args.args[0], view)
            self.native.send_key_combo_tap.assert_called_once_with(("escape",))
            restore.reset_mock()
            for source, visible, selection in (("second", True, None), ("first", False, None),
                                              ("first", True, "keyboard.enter"),
                                              ("first", True, "pointer.click.left")):
                with self.subTest(source=source, visible=visible, selection=selection):
                    self.backend.action("window.switch_app", source="first")
                    view.visible.return_value = visible
                    if selection:
                        self.backend.action(selection, source="first")
                    self.backend.action("keyboard.escape", source=source)
                    restore.assert_not_called()

    def test_esc_focus_rechecks_foreground_window_identity_and_authorization(self):
        origin = (101, 12, 22)
        view = b.task_view.OpenView(30, 40, 50, origin)
        user, client, guard = Mock(), Mock(), Mock()
        target = client.ElementFromHandle.return_value
        target.CurrentProcessId = origin[1]
        user.IsWindowVisible.return_value, user.IsIconic.return_value = True, False
        with (patch.object(b.task_view, "_user32", return_value=user),
              patch.object(b.task_view, "_identity") as identity,
              patch.object(b.task_view, "_with_automation", side_effect=lambda op: op(client, None))):
            for foreground, actual in (([40, 40], origin), ([40, 99], origin),
                                       ([40, 40], (101, 12, 99)), ([99], origin)):
                with self.subTest(foreground=foreground, actual=actual):
                    user.GetForegroundWindow.side_effect = foreground
                    identity.side_effect = lambda _, h: actual if h == 101 else (h, 50 if h == 40 else 70, 1)
                    b.task_view.restore_after_escape(view, guard)
                    self.assertEqual(target.SetFocus.called, foreground == [40, 40] and actual == origin)
                    target.SetFocus.reset_mock()
            user.GetForegroundWindow.side_effect = [40]
            def expire_during_uia_read():
                guard.side_effect = PermissionError()
                return origin[1]

            with (patch.object(type(target), "CurrentProcessId", new_callable=PropertyMock,
                               create=True, side_effect=expire_during_uia_read),
                  self.assertRaises(PermissionError)):
                b.task_view.restore_after_escape(view, guard)
            target.SetFocus.assert_not_called()

    def test_protocol_motion_bounds_match_the_wire_contract(self):
        self.backend.move(128, -128)
        self.backend.scroll(8, -8)
        with self.assertRaisesRegex(b.BackendError, "invalid_delta"):
            self.backend.move(129, 0)
        with self.assertRaisesRegex(b.BackendError, "invalid_delta"):
            self.backend.scroll(0, 9)

    def test_invalid_input_and_denied_desktop_submit_nothing(self):
        for op in [lambda: self.backend.move(True, 1),
                   lambda: self.backend.move(129, 0),
                   lambda: self.backend.scroll(0, 9),
                   lambda: self.backend.button("right", True)]:
            with self.assertRaises(b.BackendError):
                op()
        self.ok = False
        with self.assertRaisesRegex(b.BackendError, "desktop_ineligible"):
            self.backend.action("keyboard.enter")
        self.assertEqual(self.native.mock_calls, [])

    def test_scroll_direction_and_partial_failure(self):
        self.backend.scroll(2, -1)
        self.native._real_send_mouse_input_batch.assert_called_once_with([(0x800, 120), (0x1000, 240)])
        self.native._real_send_mouse_input_batch.side_effect = lambda frames: 1
        with self.assertRaisesRegex(b.BackendError, "delivery_failed"):
            self.backend.scroll(2, 1)

    def test_left_cleanup_debt_and_unowned_up(self):
        self.backend.button("left", False)
        self.native.send_mouse_button_up.assert_not_called()
        self.backend.button("left", True)
        self.assertTrue(self.backend.cleanup_pending)
        with self.assertRaisesRegex(b.BackendError, "input_already_held"):
            self.backend.action("pointer.click.left")
        self.ok = False
        with self.assertRaisesRegex(b.BackendError, "desktop_ineligible"):
            self.backend.button("left", False)
        self.assertTrue(self.backend.cleanup_pending)
        self.ok = True
        self.backend.button("left", False)
        self.assertFalse(self.backend.cleanup_pending)
        self.native.send_mouse_button_up.assert_called_once_with("left")

    def test_ambiguous_down_retains_owner_and_sanitizes_native_error(self):
        err = type("InputCleanupIncompleteError", (OSError,), {})
        self.native.send_mouse_button_down.side_effect = err("sensitive details")
        with self.assertRaisesRegex(b.BackendError, "^cleanup_unconfirmed$"):
            self.backend.button("left", True)
        self.assertTrue(self.backend.cleanup_pending)
        self.backend.button("left", False)
        self.assertFalse(self.backend.cleanup_pending)


class VoiceBackendTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.factory = Mock(return_value=self.session)
        self.now = 10
        self.voice = v.VoiceBackend(self.factory, clock=lambda: self.now)

    def test_default_is_unavailable(self):
        backend = v.VoiceBackend()
        self.assertFalse(backend.available)
        with self.assertRaisesRegex(v.VoiceError, "voice_unavailable"):
            backend.start("phone", "main")

    def test_owner_isolated_and_no_recording_in_adapter(self):
        pcm = b"\x00\x10"
        self.voice.start("phone", "main")
        with self.assertRaisesRegex(v.VoiceError, "voice_busy"):
            self.voice.start("other", "main")
        with self.assertRaisesRegex(v.VoiceError, "voice_not_owned"):
            self.voice.write("other", pcm)
        with self.assertRaisesRegex(v.VoiceError, "voice_not_owned"):
            self.voice.end("other", cancel=True)
        self.voice.write("phone", pcm)
        self.voice.end("phone", cancel=False)
        self.factory.assert_called_once_with("phone", "main")
        self.session.write.assert_called_once_with(pcm)
        self.session.finish.assert_called_once_with(cancel=False)

    def test_optional_profile_is_delegated_to_host(self):
        self.voice.start("phone", None)
        self.factory.assert_called_once_with("phone", None)
        self.voice.end("phone", cancel=True)

    def test_malformed_or_expired_cancels(self):
        self.voice.start("phone", "main")
        with self.assertRaisesRegex(v.VoiceError, "invalid_pcm16"):
            self.voice.write("phone", b"X")
        self.session.finish.assert_called_once_with(cancel=True)
        self.session.write.assert_not_called()
        self.voice.start("phone", "main")
        self.now += v.PCM_MAX_SECONDS
        with self.assertRaisesRegex(v.VoiceError, "voice_limit"):
            self.voice.end("phone", cancel=False)

    def test_failed_release_requires_owner_retry_before_handoff(self):
        self.voice.start("phone", "main")
        self.session.finish.side_effect = OSError("unavailable")
        with self.assertRaisesRegex(v.VoiceError, "voice_cleanup_unconfirmed"):
            self.voice.end("phone", cancel=True)
        self.assertTrue(self.voice.cleanup_pending)
        with self.assertRaisesRegex(v.VoiceError, "voice_cleanup_unconfirmed"):
            self.voice.start("other", "main")
        self.session.finish.side_effect = None
        self.voice.end("phone", cancel=False)
        self.session.finish.assert_called_with(cancel=True)
        self.assertFalse(self.voice.cleanup_pending)
