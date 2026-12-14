"""Linux adapters around the common application, never a reduced demo loop."""

from __future__ import annotations
from .app import RC003App
from . import linux_input
from .linux_remote_input import RemoteInput


class LinuxRC003App(RC003App):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from . import ble_transport_bluez, linux_audio

        self._ble_transport = ble_transport_bluez
        self._voice_audio.sink_factory = linux_audio.VirtualMicSink

    def _start_input_channels(self):
        from . import win32_input

        win32_input.select_linux_backend(self)
        # uinput must be available before grabbing the physical remote.
        linux_input._get_device()
        if not linux_input.tracking_available([0xA5]):
            raise PermissionError("Linux physical input ownership is unavailable")
        self._raw_input_stopping = False
        self._accept_input_events = True
        listener = RemoteInput(
            self._selected_remote_key,
            lambda button, down: self._on_button_event(
                button, down, event_source="hid"
            ),
            self._linux_input_failure,
        )
        self._hid_listener = listener
        listener.start()
        self._direct_hid_interception_ready = True
        self._direct_hid_interception_armed = True
        self._set_runtime_input_state(
            raw_input_state="native_ready",
            hid_tap_state="native_grabbed",
            voice_key_physicalizer_state="native_ready",
        )

    def _linux_input_failure(self, error):
        self._logger.error("Linux input lost: error_type=%s", type(error).__name__)
        self._accept_input_events = False
        # Existing stop releases debts/cancels timers; no auto-click fallback.
        self._event_loop.call_soon_threadsafe(
            lambda: self._event_loop.create_task(self.stop())
        )

    def _stop_input_channels(self):
        super()._stop_input_channels()
        linux_input.close()
        from . import win32_input

        if win32_input._linux_native_owner is self:
            win32_input.release_linux_backend(self)

    def _component_health_snapshot(self, trigger):
        from dataclasses import replace

        snapshot = super()._component_health_snapshot(trigger)
        return replace(snapshot, mouse_backend="uinput")
