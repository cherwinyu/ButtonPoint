"""macOS CoreBluetooth / IOHIDManager bridge abstraction for RC003 / RC001 remotes.

Provides bounded selection by hashed device identity, GATT 0x2A24 model
identification (Xiaomi RC001 vs RC003), and fail-closed disconnect handling
so all state transitions are testable in headless cloud CI without real
Bluetooth hardware.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable, List, Optional, Protocol, Sequence

from motedeck.platform_contracts import ContractError

GATT_MODEL_NUMBER_UUID = "00002a24-0000-1000-8000-00805f9b34fb"


@dataclass(frozen=True)
class DiscoveredRemote:
    device_id_hash: str
    advertised_name: str
    gatt_model: Optional[str] = None

    @property
    def profile_id(self) -> Optional[str]:
        name = self.advertised_name.casefold()
        model = (self.gatt_model or "").casefold()
        if "rc003" in model or "mi rc" in name or "xiaomi" in name and "pro" in name:
            return "xiaomi-rc003"
        if "rc001" in model or "xiaomi" in name:
            return "xiaomi-rc001"
        return None


def hash_device_identity(raw_identifier: str) -> str:
    """Never store or log raw Bluetooth MAC/UUID strings; hash deterministically."""
    if not raw_identifier:
        raise ContractError("invalid_device_id", "empty device identifier")
    return "ble-" + hashlib.sha256(raw_identifier.encode("utf-8")).hexdigest()[:16]


class BleScannerProvider(Protocol):
    def list_paired_remotes(self) -> Sequence[DiscoveredRemote]: ...


class MacOSRC003Bridge:
    """Bounded macOS BLE remote selector and fail-closed button/voice dispatcher."""

    def __init__(
        self,
        *,
        scanner: BleScannerProvider,
        on_button: Optional[Callable[[str, bool], None]] = None,
    ) -> None:
        self._scanner = scanner
        self._on_button = on_button
        self._selected_hash: Optional[str] = None
        self._connected: bool = False
        self._pressed_buttons: List[str] = []

    @property
    def selected_hash(self) -> Optional[str]:
        return self._selected_hash

    @property
    def connected(self) -> bool:
        return self._connected

    def select_remote(self, expected_hash: str) -> DiscoveredRemote:
        """Select only the explicitly chosen remote; never silently substitute."""
        for remote in self._scanner.list_paired_remotes():
            if remote.device_id_hash == expected_hash:
                if remote.profile_id is None:
                    raise ContractError("unsupported_remote", remote.advertised_name)
                self._selected_hash = remote.device_id_hash
                self._connected = True
                return remote
        raise ContractError("remote_not_found", "expected paired remote not present")

    def handle_hid_button(self, logical_button: str, pressed: bool) -> None:
        if not self._connected:
            raise ContractError("remote_disconnected", "no connected remote")
        if not logical_button:
            self.disconnect()
            raise ContractError("unknown_hid_code", "fail-closed on unknown code")
        if pressed and logical_button not in self._pressed_buttons:
            self._pressed_buttons.append(logical_button)
        elif not pressed and logical_button in self._pressed_buttons:
            self._pressed_buttons.remove(logical_button)
        if self._on_button is not None:
            self._on_button(logical_button, pressed)

    def disconnect(self) -> None:
        """Fail-closed disconnect: drop pressed state without fabricating clicks."""
        self._connected = False
        self._pressed_buttons.clear()
