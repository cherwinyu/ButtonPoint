"""Linux BlueZ/bleak transport, sharing the existing ATVV decoder and queues.

Importing opens nothing. Pairing is owned by BlueZ's normal desktop UI, never
silently attempted here. Selection uses a stable digest, not 'first device'.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from . import atvv_protocol as proto, identity
from .ble_transport_winrt import RC003BleSession as _SessionCore


@dataclass(frozen=True)
class PairedDevice:
    name: str
    peer: str
    path: str
    props: dict  # transient BlueZ properties, never passed to config.save

    @property
    def key(self):
        return device_key(self.peer)


def device_key(address: str) -> str:
    return hashlib.sha256(("bluez:" + address.upper()).encode("ascii")).hexdigest()


async def paired_devices() -> list[PairedDevice]:
    return await asyncio.wait_for(_paired_devices(), timeout=5)


async def _paired_devices() -> list[PairedDevice]:
    from dbus_fast.aio import MessageBus
    from dbus_fast.constants import BusType
    from dbus_fast import Message

    bus = MessageBus(bus_type=BusType.SYSTEM)
    try:
        await bus.connect()
        reply = await asyncio.wait_for(
            bus.call(
                Message(
                    destination="org.bluez",
                    path="/",
                    interface="org.freedesktop.DBus.ObjectManager",
                    member="GetManagedObjects",
                )
            ),
            timeout=5,
        )
        if reply.error_name:
            raise RuntimeError("BlueZ enumeration failed: " + reply.error_name)
        rows = []
        for path, interfaces in reply.body[0].items():
            props = interfaces.get("org.bluez.Device1", {})
            props = {k: v.value for k, v in props.items()}
            if props.get("Paired") and props.get("Address"):
                address = props["Address"]
                rows.append(
                    PairedDevice(
                        props.get("Name", props.get("Alias", "")), address, path, props
                    )
                )
        return rows
    finally:
        bus.disconnect()


async def discover_candidates(*, with_device_keys=False):
    from bleak.backends.device import BLEDevice

    return [
        identity.RC003Candidate(
            name=row.name,
            hardware_match=False,
            handle=BLEDevice(
                row.peer, row.name, {"path": row.path, "props": row.props}
            ),
            device_key=row.key,
        )
        for row in await paired_devices()
        if identity.matches_rc003_name(row.name)
        or identity.matches_rc001_name(row.name)
    ]


async def scan_paired() -> list[dict]:
    from . import remote_selection as selection

    rows = []
    for row in await paired_devices():
        name = row.name
        pro, standard = (
            identity.matches_rc003_name(name),
            identity.matches_rc001_name(name),
        )
        profile = (
            selection.RC001_PROFILE
            if standard
            else selection.RC003_PROFILE
            if pro
            else ""
        )
        rows.append(
            {
                "key": row.key,
                "profile": profile,
                "model_confirmed": bool(profile) and not (pro and standard),
                "label": selection.label(row.key, profile) if profile else name,
            }
        )
    return sorted(rows, key=lambda r: (not bool(r["profile"]), r["key"]))


async def select_connectable_candidate(candidates, *, selected_key="", **_kwargs):
    matches = [c for c in candidates if c.device_key == selected_key]
    if len(matches) != 1:
        raise identity.NoCandidateFoundError("selected paired remote is not available")
    return matches[0]


class RC003BleSession(_SessionCore):
    """Only GATT ownership differs; notification ordering and latency are shared."""

    async def connect(self, candidate):
        from bleak import BleakClient

        if (
            getattr(self, "_client", None) is not None
            or self._worker_thread is not None
        ):
            raise RuntimeError("previous BlueZ owner must be closed before reconnect")
        self._closing = False
        self._generation += 1
        self._client = BleakClient(
            candidate.handle, disconnected_callback=self._disconnected, timeout=5
        )
        self._subscriptions = []
        # Retain client on any exception; supervisor owns cleanup before retry.
        await self._client.connect()
        services = self._client.services
        if services.get_service(proto.VOICE_SERVICE_UUID) is None:
            raise identity.RC003IdentityError("selected device has no ATVV service")
        self._start_worker(self._generation)
        for char, kind in (
            (proto.VOICE_CONTROL_UUID, "control"),
            (proto.VOICE_AUDIO_UUID, "audio"),
        ):
            generation = self._generation

            def notify(_sender, data, kind=kind, generation=generation):
                if not self._closing and generation == self._generation:
                    self._enqueue(kind, bytes(data))

            await self._client.start_notify(char, notify)
            self._subscriptions.append(char)
        await self._write_tx(self._get_capabilities_command)

    def _disconnected(self, _client):
        if not self._closing and self._on_disconnected:
            self._on_disconnected()

    async def _write_tx(self, data):
        if self._closing or self._client is None or not self._client.is_connected:
            raise ConnectionError("BlueZ GATT owner is not connected")
        await self._client.write_gatt_char(
            proto.VOICE_TX_UUID, bytes(data), response=True
        )

    async def read_model_number(self):
        if self._client is None:
            return None
        value = await asyncio.wait_for(
            self._client.read_gatt_char("00002a24-0000-1000-8000-00805f9b34fb"),
            timeout=3,
        )
        return bytes(value).decode("utf-8", errors="replace").strip("\0 ")

    def start_battery_monitor(self):
        if self._on_battery_level is None or self._client is None:
            return

        async def read():
            try:
                data = await asyncio.wait_for(
                    self._client.read_gatt_char("00002a19-0000-1000-8000-00805f9b34fb"),
                    timeout=3,
                )
                if data and not self._closing:
                    self._on_battery_level(int(data[0]))
            except Exception:
                pass  # Optional characteristic; never gates voice readiness.

        self._battery_task = self._loop.create_task(read())

    async def close(self):
        self._closing = True
        await self._cancel_pending_mic_command_writes()
        task = getattr(self, "_battery_task", None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._battery_task = None
        client = getattr(self, "_client", None)
        failures = []
        if client is not None:
            if self._session.mic_open and client.is_connected:
                try:
                    await asyncio.wait_for(
                        client.write_gatt_char(
                            proto.VOICE_TX_UUID,
                            self._session.mic_close_command(),
                            response=True,
                        ),
                        1,
                    )
                except Exception:
                    pass  # Continue disconnect even if MIC_CLOSE cannot be delivered.
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5)
            except Exception as exc:
                failures.append(exc)
            else:
                self._client = None
        self._worker_stop.set()
        self._event_queue_wakeup.set()
        thread = self._worker_thread
        if thread is not None:
            await asyncio.to_thread(thread.join, 2)
            if thread.is_alive():
                raise RuntimeError("ATVV decoder has not stopped; owner retained")
            self._worker_thread = None
        self._generation += 1
        import queue

        for events in (self._control_event_queue, self._audio_event_queue):
            while True:
                try:
                    events.get_nowait()
                except queue.Empty:
                    break
        self._deferred_audio_event = None
        if failures:
            raise RuntimeError(
                "BlueZ disconnect incomplete; client owner retained"
            ) from failures[0]
