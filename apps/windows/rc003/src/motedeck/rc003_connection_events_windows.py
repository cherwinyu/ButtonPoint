"""Windows BLE connection notifications independent of an open GATT session."""

from __future__ import annotations

import asyncio

from . import remote_selection

_CONNECTED = "System.Devices.Aep.IsConnected"
_CONTAINER = "System.Devices.Aep.ContainerId"


class RC003ConnectionEvents:
    def __init__(self, *, selected_key, loop, on_connected, on_disconnected, on_unavailable, logger):
        self._selected_key = selected_key
        self._loop = loop
        self._on_connected = on_connected
        self._on_disconnected = on_disconnected
        self._on_unavailable = on_unavailable
        self._logger = logger
        self._watcher = None
        self._subscriptions = []
        self._connected_by_id = {}

    def start(self):
        from winrt.system import unbox_boolean
        from winrt.windows.devices.bluetooth import BluetoothLEDevice
        from winrt.windows.devices.enumeration import DeviceInformation

        self._unbox_boolean = unbox_boolean
        selector = BluetoothLEDevice.get_device_selector_from_pairing_state(True)
        self._watcher = DeviceInformation.create_watcher_aqs_filter_and_additional_properties(
            selector, [_CONTAINER, _CONNECTED]
        )
        try:
            for name, callback in (
                ("added", self._changed),
                ("updated", self._changed),
                ("removed", self._removed),
                ("stopped", self._stopped),
            ):
                watcher = self._watcher
                remove = getattr(watcher, f"remove_{name}")
                # The callback's WinRT sender can be a different Python
                # wrapper for the same native watcher.
                token = getattr(watcher, f"add_{name}")(
                    lambda _sender, args, cb=callback, owner=watcher: cb(owner, args)
                )
                self._subscriptions.append((remove, token))
            self._watcher.start()
        except Exception:
            self.close()
            raise

    def close(self, *, stop=True):
        watcher, self._watcher = self._watcher, None
        self._connected_by_id.clear()
        if watcher is None:
            return
        for remove, token in self._subscriptions:
            try:
                remove(token)
            except Exception:
                self._logger.warning("RC003 connection notification unregistration failed")
        self._subscriptions.clear()
        if not stop:
            return
        try:
            watcher.stop()
        except Exception:
            self._logger.warning("RC003 connection notification stop failed")

    def _changed(self, sender, info):
        try:
            device_id = str(info.id)
            properties = info.properties
            same_remote = None
            if properties.get(_CONTAINER) is not None:
                same_remote = remote_selection.candidate_key(info) == self._selected_key
            connected = properties.get(_CONNECTED)
            if connected is not None and not isinstance(connected, bool):
                connected = self._unbox_boolean(connected)
            self._loop.call_soon_threadsafe(
                self._apply, sender, device_id, same_remote, connected
            )
        except (RuntimeError, OSError, TypeError, ValueError):
            # A partial update may omit identity and an endpoint can disappear
            # while Windows is reading its property bag.
            return

    def _removed(self, sender, info):
        try:
            self._loop.call_soon_threadsafe(self._apply, sender, str(info.id), False, None)
        except (RuntimeError, OSError):
            return

    def _stopped(self, sender, _args):
        try:
            self._loop.call_soon_threadsafe(self._on_stopped, sender)
        except RuntimeError:
            return

    def _on_stopped(self, watcher):
        if watcher is self._watcher:
            self.close(stop=False)
            self._logger.warning("RC003 Windows connection notifications stopped")
            self._on_unavailable()

    def _apply(self, watcher, device_id, same_remote, connected):
        if watcher is not self._watcher or not device_id:
            return
        was_connected = any(self._connected_by_id.values())
        if same_remote is False:
            self._connected_by_id.pop(device_id, None)
        else:
            if same_remote is True:
                self._connected_by_id.setdefault(device_id, False)
            if device_id in self._connected_by_id and connected is not None:
                self._connected_by_id[device_id] = connected
        is_connected = any(self._connected_by_id.values())
        if is_connected and not was_connected:
            self._logger.info("RC003 Windows connection notification: connected")
            self._on_connected()
        elif was_connected and not is_connected:
            self._logger.info("RC003 Windows connection notification: disconnected")
            self._on_disconnected()
