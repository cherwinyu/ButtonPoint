"""Hardware-free RC003 picker, trusted gesture and production offer checks."""
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from motedeck import key_mapping, settings_ui
from motedeck.mobile_controller.control.rc003_adapter import Rc003ConfirmAdapter
from motedeck.mobile_controller.windows.control_service import ControlService
from motedeck.mobile_controller.windows.server_v2 import ServerV2
from tests.test_control_service import A, B, C, Backend, Grants, Peer, Voice, rid


class PhysicalPickerTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        grants = Grants()
        grants.approve(A)
        grants.approve(B)
        self.backend = Backend()
        self.service = ControlService(grants, self.backend, C, clock=lambda: self.now,
                                      drag_available=False, voice=Voice())
        server = ServerV2(self.service, clock=lambda: self.now)
        self.first, self.second = Peer(server, A), Peer(server, B)
        for phone in (self.first, self.second):
            phone.hello(capabilities=dict(multi_online=True, control_handoff=True, control_epoch=True,
                                          computer_initiated_control=True))
        self.adapter = Rc003ConfirmAdapter(self.service, lambda: .25, clock=lambda: self.now)

    def edge(self, button, pressed, **options):
        return self.adapter.edge(button, pressed, **{
            "device_id": "approved-path", "generation": 3, "consumed": True,
            "interception_armed": True, "desktop_available": True, **options,
        })

    def tap(self, button, **options):
        self.assertTrue(self.edge(button, True, **options))
        self.now += .02
        self.assertTrue(self.edge(button, False, **options))

    def open(self, button="power"):
        self.tap(button, open_picker=True)
        view = self.service.physical_picker_view()
        self.assertIsNotNone(view)
        return self.service.set_physical_picker_rows(view.token, (A, B))

    def shown(self, view):
        self.service.note_physical_picker_shown(view.token, view.revision, True)

    def test_only_source_proof_can_open_configured_action(self):
        for options in ({"consumed": False}, {"interception_armed": False}, {"device_id": ""},
                        {"generation": None}):
            for pressed in (True, False):
                self.assertFalse(self.edge("power", pressed, open_picker=True, **options))
        self.assertIsNone(self.service.physical_picker_view())
        self.tap("power", open_picker=True, desktop_available=False)
        self.assertIsNone(self.service.physical_picker_view())

    def test_no_action_until_exact_current_row_has_been_shown(self):
        view = self.open(button="ok")
        self.tap("ok")
        self.assertIsNone(self.service.take_physical_picker_phone(view.token, True))
        self.shown(view)
        self.tap("down")
        later = self.service.physical_picker_view()
        self.assertEqual(later.selected, B)
        self.shown(view)  # Old rendered row must not approve the new selection.
        self.tap("ok")
        self.assertIsNone(self.service.take_physical_picker_phone(view.token, True))
        self.shown(later)
        self.tap("ok")
        phone = self.service.take_physical_picker_phone(view.token, True)
        self.assertEqual(phone, B)
        self.assertIsNone(self.service.take_physical_picker_phone(view.token, True))

        request = rid()
        surface = self.service.request_phone(phone, request)
        self.assertEqual(surface.phase, "waiting_phone")
        self.assertTrue(any(frame["type"] == "control_request" and frame["requestId"] == request
                            for frame in self.second.drain()))
        self.assertFalse(any(frame["type"] == "control_request" for frame in self.first.drain()))
        self.assertEqual(self.backend.calls, [])

    def test_preheld_release_and_expired_gesture_are_consumed_without_replay(self):
        self.assertFalse(self.edge("ok", True))
        view = self.open()
        self.shown(view)
        self.assertTrue(self.edge("ok", False))
        self.assertIsNone(self.service.take_physical_picker_phone(view.token, True))
        self.assertTrue(self.edge("ok", True))
        self.now += .4
        self.assertTrue(self.edge("ok", False))
        self.assertIsNone(self.service.physical_picker_view())
        self.assertFalse(self.edge("ok", True))

    def test_locked_desktop_consumes_held_edge_without_request(self):
        view = self.open()
        self.shown(view)
        self.assertTrue(self.edge("ok", True))
        self.assertTrue(self.edge("ok", False, desktop_available=False))
        self.assertIsNone(self.service.physical_picker_view())
        self.assertIsNone(self.service.take_physical_picker_phone(view.token, True))
        self.assertFalse(self.edge("ok", True))

    def test_inbound_confirmation_never_steals_picker_ok(self):
        first = self.first.send("control_request", requestId=rid(), receiverState="idle",
                                controlEpoch=0, admissionVersion=1)
        commit = next(frame for frame in first if frame["type"] == "control_commit")
        self.first.send("control_ready", requestId=commit["requestId"], controlEpoch=commit["controlEpoch"])
        view = self.open()
        self.shown(view)
        inbound = rid()
        self.second.send("control_request", requestId=inbound, receiverState="busy",
                         controlEpoch=0, admissionVersion=1)
        surface = self.service.snapshot()
        self.assertEqual(surface.phase, "awaiting_confirm")
        self.service.note_shown(True, inbound, surface.display_generation)
        self.assertIsNone(self.service.physical_confirmation_view())
        self.tap("ok")
        self.assertIsNone(self.service.take_physical_picker_phone(view.token, True))
        self.assertEqual(self.service.book.requests[inbound].state.value, "awaiting_confirm")
        self.assertEqual(self.service.book.computers[C].active_peer, A)
        presentation = self.service.physical_confirmation_view()
        self.assertEqual((presentation[0].request_id, presentation[1]), (inbound, "double"))
        self.assertEqual(presentation[-1], 20)
        self.service.note_shown(True, inbound, surface.display_generation)
        self.tap("back")
        self.assertEqual(self.service.book.requests[inbound].state.value, "rejected")


class PhysicalPickerMappingTests(unittest.TestCase):
    def test_picker_is_opt_in_non_mic_primary_binding(self):
        button = "power"
        action = settings_ui._validated_button_action(button, "single_click", settings_ui.CONTROL_DEVICE_LIST_LABEL)
        self.assertEqual(action.kind, key_mapping.ActionKind.OPEN_CONTROL_DEVICE_LIST)
        binding = {"bindings": {button: action.to_dict()}}
        self.assertTrue(key_mapping.control_picker_primary(binding, button))
        binding["secondary_bindings"] = {button: {"double_click":
            key_mapping.ButtonAction(key_mapping.ActionKind.RETURN).to_dict()}}
        self.assertFalse(key_mapping.control_picker_primary(binding, button))
        for invalid_button, trigger in (("mic", "single_click"), ("power", "double_click")):
            with self.assertRaises(settings_ui.SettingsValidationError):
                settings_ui._validated_button_action(invalid_button, trigger, settings_ui.CONTROL_DEVICE_LIST_LABEL)


class PhysicalPickerWidgetTests(unittest.TestCase):
    def test_real_qt_widget_presents_once_and_uses_host_request(self):
        probe = (
            "from tests.test_rc003_control_picker import PhysicalPickerWidgetTests\n"
            "case = PhysicalPickerWidgetTests()\n"
            "try:\n"
            "    case._run_widget_probe()\n"
            "finally:\n"
            "    case.doCleanups()\n"
        )
        result = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", "-c", probe],
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertNotIn("ResourceWarning:", output)

    def _run_widget_probe(self):
        from PySide6.QtWidgets import QApplication
        from motedeck.mobile_controller.windows import host_qt

        app = QApplication.instance() or QApplication([])
        grants = Grants()
        grants.approve(A)
        backend = Backend()
        service = ControlService(grants, backend, C, clock=lambda: 1.0,
                                 drag_available=False, voice=Voice())
        peer = Peer(ServerV2(service, clock=lambda: 1.0), A)
        peer.hello(capabilities=dict(multi_online=True, control_handoff=True, control_epoch=True,
                                     computer_initiated_control=True))
        service.observe_physical("approved-path", 3, True)
        self.assertTrue(service.open_physical_picker("approved-path", 3, set()))
        host = Mock()
        host.physical_picker_service.return_value = service
        host.devices.return_value = [{"state": "approved", "device_id": A, "name": "Test phone"}]
        host.control_surface.side_effect = service.snapshot
        host.request_phone.side_effect = lambda phone: service.request_phone(phone, rid()).phase == "waiting_phone"
        picker = host_qt._PhysicalPhonePicker(host)
        self.addCleanup(picker.close)
        with patch.object(host_qt, "interactive_desktop_available", return_value=True):
            picker.refresh()
            app.processEvents()
            self.assertTrue(picker._exposed())
            picker.refresh()
            self.assertEqual(picker.devices.currentItem().text(), "Test phone")
            for pressed in (True, False):
                self.assertTrue(service.offer_consumed_hid(device_id="approved-path", generation=3,
                                button="ok", pressed=pressed, consumed=True, desktop_available=True))
            picker.refresh()
            picker.refresh()
        host.request_phone.assert_called_once_with(A)
        self.assertEqual(service.snapshot().phase, "waiting_phone")
        self.assertEqual(backend.calls, [])
