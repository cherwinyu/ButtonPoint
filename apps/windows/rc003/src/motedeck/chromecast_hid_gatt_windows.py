"""Bounded HID notifications from the selected device's verified report handle."""
from __future__ import annotations

import asyncio
import queue
import threading
import time
import uuid

from . import remote_layout
from .chromecast_device_windows import input_handle
from .chromecast_pipe_windows import PipeError

_HID_SERVICE = uuid.UUID("00001812-0000-1000-8000-00805f9b34fb")
_REPORT_CHARACTERISTIC = uuid.UUID("00002a4d-0000-1000-8000-00805f9b34fb")
_CODES = frozenset(remote_layout.CHROMECAST_REPORT_CODES.values())
_CONSUMER_CODES = {usage: remote_layout.CHROMECAST_REPORT_CODES[key]
                   for key, usage in remote_layout.CHROMECAST_CONSUMER_USAGES.items()}


def normalize_report(value: bytes) -> bytes | None:
    if len(value) == 3 and value[0] in (1, 2):
        value = value[1:]
    if len(value) == 2:
        usage = int.from_bytes(value, "little")
        code = 0 if usage == 0 else _CONSUMER_CODES.get(usage)
        if code is None and usage in _CODES:
            code = usage
        return None if code is None else bytes([code]) + bytes(7)
    if len(value) == 8 and not any(value[1:]) and (not value[0] or value[0] in _CODES):
        return value
    return None


class GattHidTap:
    def __init__(self, device):
        self.device = device
        self._active = threading.Event()
        self._invalid = threading.Event()
        self._events = queue.Queue(maxsize=256)
        self._service = self._characteristic = self._token = self._handle = None
        self._announce = False

    def _notification(self, _sender, args):
        if not self._active.is_set():
            return
        try:
            report = normalize_report(bytes(args.characteristic_value))
            if report is None:
                self._invalid.set()
            else:
                self._events.put_nowait(("report", report.hex(), time.monotonic()))
        except Exception:
            self._invalid.set()

    async def start(self):
        from winrt.windows.devices.bluetooth import BluetoothCacheMode
        from winrt.windows.devices.bluetooth.genericattributeprofile import (
            GattCharacteristicProperties as Properties,
            GattClientCharacteristicConfigurationDescriptorValue as Cccd,
        )

        # Reuse the verified per-container/revision report handle. A named device
        # or the presence of a HID service cannot establish report ownership.
        self._handle = input_handle(self.device.entity)
        if not self.source_alive():
            raise PipeError("hid_source_unconfirmed")
        result = await asyncio.wait_for(self.device.device.get_gatt_services_for_uuid_with_cache_mode_async(
            _HID_SERVICE, BluetoothCacheMode.UNCACHED), 5)
        services = list(result.services)
        if int(result.status) != 0 or len(services) != 1:
            for service in services:
                service.close()
            raise PipeError("hid_capture_failed")
        self._service = services[0]
        result = await asyncio.wait_for(self._service.get_characteristics_with_cache_mode_async(
            BluetoothCacheMode.UNCACHED), 5)
        reports = [characteristic for characteristic in result.characteristics
                   if characteristic.uuid == _REPORT_CHARACTERISTIC
                   and int(characteristic.attribute_handle) == self._handle]
        if int(result.status) != 0 or len(reports) != 1:
            raise PipeError("hid_capture_failed")
        characteristic = self._characteristic = reports[0]
        properties = characteristic.characteristic_properties
        if properties & Properties.NOTIFY:
            mode = Cccd.NOTIFY
        elif properties & Properties.INDICATE:
            mode = Cccd.INDICATE
        else:
            raise PipeError("hid_capture_failed")
        self._token = characteristic.add_value_changed(self._notification)
        status = await asyncio.wait_for(
            characteristic.write_client_characteristic_configuration_descriptor_async(mode), 3)
        if int(status) != 0:
            raise PipeError("hid_capture_failed")
        if not self.source_alive():
            raise PipeError("hid_source_unconfirmed")
        self._announce = True
        self._active.set()

    def source_alive(self):
        from winrt.windows.devices.bluetooth import BluetoothConnectionStatus

        try:
            return (not self.device.changed.is_set()
                    and self.device.device.connection_status == BluetoothConnectionStatus.CONNECTED
                    and input_handle(self.device.entity) == self._handle)
        except (AttributeError, OSError, PipeError):
            return False

    def poll(self):
        if self._invalid.is_set():
            return [("error", "hid_capture_failed", 0.0)]
        result = []
        if self._announce:
            self._announce = False
            result.append(("hook_ready", "", time.monotonic()))
        for _ in range(128):
            try:
                result.append(self._events.get_nowait())
            except queue.Empty:
                break
        return result

    def close(self):
        self._active.clear()
        try:
            if self._token is not None:
                self._characteristic.remove_value_changed(self._token)
                self._token = None
        finally:
            if self._service is not None:
                self._service.close()
                self._service = None
        # The Windows driver can own the same CCCD. Remove only our callback.
