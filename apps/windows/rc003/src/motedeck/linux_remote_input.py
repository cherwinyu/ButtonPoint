"""Exclusive event-driven capture of only the explicitly selected BLE remote."""

from __future__ import annotations
import os
import select
import threading
from .ble_transport_bluez import device_key


def button_map():
    from evdev import ecodes as e

    return {
        getattr(e, code): name
        for code, name in {
            "KEY_UP": "up",
            "KEY_DOWN": "down",
            "KEY_LEFT": "left",
            "KEY_RIGHT": "right",
            "KEY_ENTER": "ok",
            "KEY_OK": "ok",
            "KEY_SELECT": "ok",
            "KEY_BACK": "back",
            "KEY_ESC": "back",
            "KEY_HOME": "home",
            "KEY_HOMEPAGE": "home",
            "KEY_MENU": "menu",
            "KEY_POWER": "power",
            "KEY_VOLUMEUP": "volume_up",
            "KEY_VOLUMEDOWN": "volume_down",
            "KEY_MUTE": "volume_mute",
            "KEY_F5": "mic",
            "KEY_VOICECOMMAND": "mic",
            "KEY_SEARCH": "mic",
            "KEY_TV": "tv",
            "KEY_PROG1": "tv",
            "KEY_PLAYPAUSE": "play_pause",
        }.items()
        if hasattr(e, code)
    }


class RemoteInput:
    def __init__(self, selected_key, on_edge, on_failure):
        self.selected_key = selected_key
        self.on_edge = on_edge
        self.on_failure = on_failure
        self.devices = []
        self._thread = None
        self._stop = threading.Event()
        self._wake = None
        self._down = set()

    def start(self):
        from evdev import InputDevice, list_devices, ecodes as e

        if self._thread is not None:
            raise RuntimeError("remote input already owned")
        try:
            for path in list_devices():
                device = InputDevice(path)
                if (
                    device.info.bustype == e.BUS_BLUETOOTH
                    and device.uniq
                    and device_key(device.uniq) == self.selected_key
                    and e.EV_KEY in device.capabilities()
                ):
                    self.devices.append(device)
                else:
                    device.close()
            if not self.devices:
                raise FileNotFoundError(
                    "selected BlueZ remote has no accessible evdev interface"
                )
            for device in self.devices:
                # Never capture a held button halfway through its gesture.
                if device.active_keys():
                    raise RuntimeError("release remote buttons before capture")
                device.grab()
            self._wake = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, name="buttonpoint-evdev", daemon=True
            )
            self._thread.start()
        except BaseException:
            self.stop()
            raise

    def _run(self):
        from evdev import ecodes as e

        mapping = button_map()
        try:
            while not self._stop.is_set():
                ready, _, _ = select.select([*self.devices, self._wake[0]], [], [])
                if self._wake[0] in ready:
                    break
                for device in ready:
                    for event in device.read():
                        if event.type == e.EV_SYN and event.code == e.SYN_DROPPED:
                            raise OSError("evdev event loss; gestures cancelled")
                        if event.type != e.EV_KEY or event.value == 2:
                            continue
                        button = mapping.get(event.code)
                        if button is None:
                            raise OSError(
                                "unmapped remote key; capture must be taught before retry"
                            )
                        key = (device.fd, event.code)
                        if bool(event.value) == (key in self._down):
                            continue
                        was_held = any(
                            mapping.get(code) == button for _, code in self._down
                        )
                        if event.value:
                            self._down.add(key)
                        else:
                            self._down.discard(key)
                        is_held = any(
                            mapping.get(code) == button for _, code in self._down
                        )
                        if was_held != is_held:
                            self.on_edge(button, is_held)
        except BaseException as exc:
            if not self._stop.is_set():
                self.on_failure(exc)
        # Do not manufacture release clicks after input loss. Owner resets
        # gestures, releases injected debts, then calls stop() to ungrab.

    def stop(self):
        self._stop.set()
        if self._wake is not None:
            try:
                os.write(self._wake[1], b"x")
            except BlockingIOError:
                pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(2)
            if thread.is_alive():
                raise RuntimeError("evdev reader still owns input")
        self._thread = None
        failures = []
        for device in tuple(self.devices):
            try:
                device.close()  # kernel releases EVIOCGRAB at final close
            except OSError as exc:
                failures.append(exc)
            else:
                self.devices.remove(device)
        if failures:
            raise RuntimeError("evdev cleanup incomplete") from failures[0]
        if self._wake:
            for fd in self._wake:
                os.close(fd)
            self._wake = None
        self._down.clear()
