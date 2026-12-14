"""Resolve the selected entity/radio and its narrowly scoped voice commands."""
from __future__ import annotations
import asyncio
import hashlib
import queue
import re
import threading
import time
import uuid

from . import identity, raw_input_windows, remote_selection
from .chromecast_pipe_windows import PipeError
from .chromecast_voice import GET_CAPABILITIES

# Observed model/revision contract, NOT a default for arbitrary Chromecast
# firmware. Both PnP identity and the live nonce proof must succeed each run.
_VERIFIED_INPUT_HANDLES = {(0x18D1, 0x9450, 0x0110): 0x29}
# The same verified firmware exposes declaration handles through WinRT, while
# ATT notifications carry VALUE handles. These are not interchangeable. Never
# guess "+1" for an unknown layout; open() has already enforced the PnP revision.
_VERIFIED_VOICE_DECLARATIONS = (0x39, 0x3B, 0x3E)  # TX, audio, control
_VERIFIED_VOICE_VALUES = {0x3C: "audio", 0x3F: "control"}
_GOOGLE_VENDOR = 0x18D1
_GOOGLE_REMOTE_PRODUCTS = (0x9450, 0x9451)
_HID_SERVICE_PREFIX = "{00001812-0000-1000-8000-00805f9b34fb}_"


def _pnp_pattern(vendor, product):
    # The service form uses underscores between fields. The classic form
    # uses ampersands. Both Python and PowerShell use this field grammar.
    return (
        r"(?<![^\\#_])(?:(dev_vid&[0-9a-f]{2})|vid_)"
        rf"({vendor})(?(1)_pid&|&pid_)({product})"
        r"(?(1)_rev&|&rev_)([0-9a-f]{4})(?=$|[\\#&_])"
    )


_PNP = re.compile(_pnp_pattern("[0-9a-f]{4}", "[0-9a-f]{4}"), re.I)
GOOGLE_PNP_PATTERN = _pnp_pattern(
    f"{_GOOGLE_VENDOR:04x}", "|".join(f"{pid:04x}" for pid in _GOOGLE_REMOTE_PRODUCTS)
)


_GATT_UNREACHABLE = 1  # GattCommunicationStatus.UNREACHABLE


def google_pnp_identity(path: str) -> tuple[int, int, int] | None:
    """Read one complete VID/PID/revision tuple from a supported family."""
    matches = list(_PNP.finditer(path))
    if len(matches) != 1:
        return None
    _, vendor, product, revision = matches[0].groups()
    vid, pid = int(vendor, 16), int(product, 16)
    if vid != _GOOGLE_VENDOR or pid not in _GOOGLE_REMOTE_PRODUCTS:
        return None
    return vid, pid, int(revision, 16)


def supported_path(path: str) -> bool:
    return google_pnp_identity(path) is not None


def supported_hid_service(name: str) -> bool:
    if not name.casefold().startswith(_HID_SERVICE_PREFIX + "dev_vid&"):
        return False
    # A registry service name starts with its own hardware tuple, before
    # the instance suffix. Do not accept a later tuple embedded in a suffix.
    return _PNP.match(name, len(_HID_SERVICE_PREFIX)) is not None and supported_path(name)


def input_handle(entity, *, enumerate_paths=None, resolve=None):
    enumerate_paths = enumerate_paths or raw_input_windows.enumerate_matching_device_paths
    resolve = resolve or remote_selection.raw_path_key
    matches = set()
    paths = enumerate_paths(matches=supported_path)
    if not paths:
        raise PipeError("input_interface_unavailable")
    for path in paths:
        pnp = google_pnp_identity(path)
        if pnp is None:
            continue
        try:
            selected = resolve(path) == entity
        except (remote_selection.SelectionError, OSError):
            continue
        if selected:
            matches.add(pnp)
    if not matches:
        raise PipeError("input_identity_unconfirmed")
    if len(matches) != 1 or not matches <= _VERIFIED_INPUT_HANDLES.keys():
        raise PipeError("unsupported_layout")
    return _VERIFIED_INPUT_HANDLES[matches.pop()]


class SelectedDevice:
    def __init__(self, entity):
        self.entity = entity
        self.changed = threading.Event()
        self.enumerated = threading.Event()
        self.ids = set()
        self.watcher = self.device = None
        self.tokens = []
        self.voice_service = self.voice_tx = None
        self.voice_attributes = {}
        self.input_pending = False
        self.probe_status = -1
        self._voice_events = queue.Queue(maxsize=512)
        self._voice_overflow = threading.Event()
        self._voice_tokens = []
        self._voice_subscribed = []

    async def _resolve_input(self):
        # The worker owns the existing 20-second startup deadline and continues
        # consuming stop/heartbeat/selection changes while this task waits.
        try:
            while True:
                if self.changed.is_set():
                    raise PipeError("radio_ambiguous")
                try:
                    return input_handle(self.entity)
                except PipeError as error:
                    if str(error) != "input_interface_unavailable":
                        raise
                    self.input_pending = True
                    await asyncio.sleep(.25)
        finally:
            self.input_pending = False

    async def open(self, *, require_input=True):
        from winrt.windows.devices.bluetooth import BluetoothAdapter, BluetoothLEDevice
        from winrt.windows.devices.enumeration import DeviceInformation
        self.watcher = DeviceInformation.create_watcher_aqs_filter(BluetoothAdapter.get_device_selector())
        def added(sender, info):
            if self.enumerated.is_set():
                self.changed.set()
            self.ids.add(info.id)
        self.tokens = [
            ("added", self.watcher.add_added(added)),
            ("removed", self.watcher.add_removed(lambda *_: self.changed.set())),
            ("stopped", self.watcher.add_stopped(lambda *_: self.changed.set())),
            ("enumeration_completed", self.watcher.add_enumeration_completed(lambda *_: self.enumerated.set())),
        ]
        self.watcher.start()
        for _ in range(160):
            if self.enumerated.is_set():
                break
            await asyncio.sleep(.05)
        if not self.enumerated.is_set() or len(self.ids) != 1 or self.changed.is_set():
            raise PipeError("radio_ambiguous")
        self.radio = hashlib.sha256(b"RemoteMic radio v1\0" + next(iter(self.ids)).encode("utf-8")).hexdigest()
        selector = BluetoothLEDevice.get_device_selector_from_pairing_state(True)
        infos = await DeviceInformation.find_all_async_aqs_filter_and_additional_properties(selector, ["System.Devices.Aep.ContainerId"])
        selected = []
        for info in infos:
            try:
                if remote_selection.candidate_key(info) == self.entity:
                    selected.append(info)
            except remote_selection.SelectionError:
                continue
        if len(selected) != 1 or not identity.matches_chromecast_name(selected[0].name or ""):
            raise PipeError("source_unconfirmed")
        if require_input:
            self.attribute = await self._resolve_input()
        self.device = await BluetoothLEDevice.from_id_async(selected[0].id)
        if self.device is None or self.device.device_id != selected[0].id:
            raise PipeError("source_unconfirmed")
        if self.changed.is_set():
            raise PipeError("radio_ambiguous")

    async def probe(self, marker):
        from winrt.windows.devices.bluetooth import BluetoothCacheMode
        result = await self.device.get_gatt_services_for_uuid_with_cache_mode_async(marker, BluetoothCacheMode.UNCACHED)
        self.probe_status = int(result.status)
        services = list(result.services)
        for service in services:
            service.close()
        return int(result.status) == 0, len(services)

    async def open_voice(self, *, direct=False, discovery_timeout=5):
        self.voice_evidence = dict(step="service", status=-1, tx=-1, audio=-1, control=-1,
            tx_handle=-1, audio_handle=-1, control_handle=-1, service_count=-1, characteristic_count=-1, mtu=-1)
        from winrt.windows.devices.bluetooth import BluetoothCacheMode
        from winrt.windows.devices.bluetooth.genericattributeprofile import GattCharacteristicProperties, GattWriteOption
        service_id = uuid.UUID("ab5e0001-5a21-4f05-bc7d-af01f617b664")
        result = await asyncio.wait_for(self.device.get_gatt_services_for_uuid_with_cache_mode_async(
            service_id, BluetoothCacheMode.UNCACHED), discovery_timeout)
        services = list(result.services)
        self.voice_evidence["status"] = int(result.status)
        self.voice_evidence["service_count"] = len(services)
        if int(result.status) != 0 or len(services) != 1:
            for service in services:
                service.close()
            if int(result.status) == _GATT_UNREACHABLE:
                raise ConnectionError("voice_discovery_unreachable")
            raise PipeError("unsupported_layout")
        self.voice_service = services[0]
        try:
            self.voice_evidence["mtu"] = int(self.voice_service.session.max_pdu_size)
        except Exception:
            pass  # Read-only diagnostic; never create or configure a session.
        self.voice_evidence.update(step="characteristics", status=-1)
        result = await asyncio.wait_for(
            self.voice_service.get_characteristics_with_cache_mode_async(BluetoothCacheMode.UNCACHED), discovery_timeout)
        characteristics = {str(c.uuid).lower(): c for c in result.characteristics}
        self.voice_evidence["status"] = int(result.status)
        self.voice_evidence["characteristic_count"] = len(characteristics)
        keys = [f"ab5e000{part}-5a21-4f05-bc7d-af01f617b664" for part in (2, 3, 4)]
        if int(result.status) == _GATT_UNREACHABLE:
            raise ConnectionError("voice_discovery_unreachable")
        if int(result.status) != 0 or not all(key in characteristics for key in keys):
            raise PipeError("unsupported_layout")
        tx, audio, control = (characteristics[key] for key in keys)
        self.voice_evidence.update(tx=int(tx.characteristic_properties),
                                   audio=int(audio.characteristic_properties), control=int(control.characteristic_properties),
                                   tx_handle=int(tx.attribute_handle), audio_handle=int(audio.attribute_handle),
                                   control_handle=int(control.attribute_handle))
        handles = tuple(int(c.attribute_handle) for c in (tx, audio, control))
        if len(set(handles)) != 3 or not all(0 < handle <= 65535 for handle in handles):
            raise PipeError("unsupported_layout")
        if direct and not all(handle > int(self.voice_service.attribute_handle) for handle in handles):
            raise PipeError("unsupported_layout")
        if not direct and handles != _VERIFIED_VOICE_DECLARATIONS:
            raise PipeError("unsupported_layout")
        if direct and any(not (c.characteristic_properties & (GattCharacteristicProperties.NOTIFY
                                                              | GattCharacteristicProperties.INDICATE))
                          for c in (audio, control)):
            raise PipeError("unsupported_layout")
        self.voice_tx = tx
        properties = tx.characteristic_properties
        if properties & GattCharacteristicProperties.WRITE:
            self.voice_write_option = GattWriteOption.WRITE_WITH_RESPONSE
        elif properties & GattCharacteristicProperties.WRITE_WITHOUT_RESPONSE:
            self.voice_write_option = GattWriteOption.WRITE_WITHOUT_RESPONSE
        else:
            raise PipeError("unsupported_layout")
        self.voice_attributes = ({handles[1]: "audio", handles[2]: "control"} if direct
                                 else dict(_VERIFIED_VOICE_VALUES))
        if direct:
            from winrt.windows.devices.bluetooth.genericattributeprofile import (
                GattClientCharacteristicConfigurationDescriptorValue as CccdValue,
            )
            # Bind each subscription to its own inbox. Even a native callback in
            # flight while we unsubscribe can only write to the discarded inbox.
            events, overflow = self._voice_events, self._voice_overflow
            for characteristic, attribute, kind in ((audio, handles[1], "audio"),
                                                    (control, handles[2], "control")):
                self.voice_evidence["step"] = kind + "_subscription"
                self.voice_evidence["status"] = -1
                def notify(_sender, args, attribute=attribute):
                    if self._voice_events is not events:
                        return
                    try:
                        value = bytes(args.characteristic_value)
                        if len(value) > 512:
                            raise ValueError("oversized voice notification")
                        events.put_nowait((attribute, value, time.monotonic()))
                    except Exception:
                        overflow.set()

                token = characteristic.add_value_changed(notify)
                self._voice_tokens.append((characteristic, token))
                properties = characteristic.characteristic_properties
                if properties & GattCharacteristicProperties.NOTIFY:
                    mode = CccdValue.NOTIFY
                elif properties & GattCharacteristicProperties.INDICATE:
                    mode = CccdValue.INDICATE
                else:
                    raise PipeError("unsupported_layout")
                # A timed-out/cancelled write may already have enabled CCCD.
                self._voice_subscribed.append(characteristic)
                status = await asyncio.wait_for(
                    characteristic.write_client_characteristic_configuration_descriptor_async(mode), 5)
                self.voice_evidence["status"] = int(status)
                if int(status) == _GATT_UNREACHABLE:
                    raise ConnectionError("voice_subscribe_unreachable")
                if int(status) != 0:
                    raise PipeError("voice_subscribe_failed")
        self.voice_evidence["step"] = "ready"

    def poll_voice(self):
        if self._voice_overflow.is_set():
            raise PipeError("capture_lost")
        events = []
        for _ in range(128):
            try:
                events.append(self._voice_events.get_nowait())
            except queue.Empty:
                break
        return events

    async def close_voice(self):
        self._voice_events = queue.Queue(maxsize=512)
        self._voice_overflow = threading.Event()
        failed = False
        for characteristic, token in self._voice_tokens.copy():
            try:
                characteristic.remove_value_changed(token)
                self._voice_tokens.remove((characteristic, token))
            except Exception:
                failed = True
        if self._voice_subscribed:
            from winrt.windows.devices.bluetooth.genericattributeprofile import (
                GattClientCharacteristicConfigurationDescriptorValue as CccdValue,
            )
            for characteristic in self._voice_subscribed.copy():
                try:
                    status = await asyncio.wait_for(
                        characteristic.write_client_characteristic_configuration_descriptor_async(CccdValue.NONE), 3)
                    if int(status) == 0:
                        self._voice_subscribed.remove(characteristic)
                    else:
                        failed = True
                except Exception:
                    failed = True
        if failed:
            from winrt.windows.devices.bluetooth import BluetoothConnectionStatus
            if (not self._voice_tokens and self._voice_subscribed and not self.changed.is_set()
                    and self.device.connection_status == BluetoothConnectionStatus.DISCONNECTED):
                raise ConnectionError("voice_cleanup_disconnected")
            raise PipeError("cleanup_failed")

    async def reset_voice(self):
        """Release one voice probe while keeping the device and input watcher alive."""
        await self.close_voice()
        self.voice_attributes = {}
        self.voice_tx = None
        if self.voice_service is not None:
            self.voice_service.close()
            self.voice_service = None

    async def write_voice(self, command):
        from winrt.windows.devices.bluetooth import BluetoothConnectionStatus
        from winrt.windows.storage.streams import DataWriter
        if (self.changed.is_set() or self.voice_tx is None
                or not isinstance(command, bytes)
                or not (command == GET_CAPABILITIES or (len(command) == 2
                    and command[0] in (12, 13, 14)
                    and (command[0] != 12 or command[1] == 0)))):
            raise PipeError("invalid_voice_command")
        if self.device.connection_status != BluetoothConnectionStatus.CONNECTED:
            raise ConnectionError("voice_disconnected")
        writer = DataWriter()
        try:
            writer.write_bytes(command)
            result = await asyncio.wait_for(self.voice_tx.write_value_with_result_and_option_async(
                writer.detach_buffer(), self.voice_write_option), 3)
            if int(result.status) == _GATT_UNREACHABLE:
                raise ConnectionError("voice_write_unreachable")
            if int(result.status) != 0:
                raise PipeError("voice_write_failed")
        finally:
            writer.close()

    def close(self):
        if self.voice_service:
            self.voice_tx = None
            self.voice_service.close()
            self.voice_service = None
        if self.watcher:
            watcher, self.watcher = self.watcher, None
            for name, token in self.tokens:
                getattr(watcher, "remove_" + name)(token)
            self.tokens.clear()
            watcher.stop()
        if self.device:
            device, self.device = self.device, None
            device.close()
