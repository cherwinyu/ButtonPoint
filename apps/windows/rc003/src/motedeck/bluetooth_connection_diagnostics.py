"""Observed local Bluetooth facts; another host cannot be identified locally."""
from __future__ import annotations

from dataclasses import dataclass


GATT_STATUSES = frozenset({"not_checked", "pending", "success", "unreachable",
                           "access_denied", "protocol_error", "error", "cancelled"})
STAGES = frozenset({"open_device", "voice_service", "characteristics",
                    "notifications", "capabilities", "ready", "disconnected"})


@dataclass(frozen=True)
class BluetoothConnectionObservation:
    paired: bool | None = None
    connected: bool | None = None
    gatt_status: str = "not_checked"
    stage: str = "open_device"

    @property
    def state(self) -> str:
        if self.connected is True:
            return "connected_to_this_computer"
        if self.paired is False:
            return "not_paired"
        if self.paired is True and self.connected is False:
            return "paired_not_connected"
        return "unknown"

    def encode(self) -> dict:
        return dict(paired=self.paired, connected=self.connected,
                    gatt_status=self.gatt_status, stage=self.stage, state=self.state,
                    other_host_connection="unverified")

    @classmethod
    def decode(cls, value: object) -> BluetoothConnectionObservation | None:
        if not isinstance(value, dict):
            return None
        paired, connected = value.get("paired"), value.get("connected")
        if any(item is not None and type(item) is not bool for item in (paired, connected)):
            return None
        status, stage = value.get("gatt_status"), value.get("stage")
        if not isinstance(status, str) or status not in GATT_STATUSES:
            return None
        if not isinstance(stage, str) or stage not in STAGES:
            return None
        # State and other-host claims are always derived, never trusted from disk.
        return cls(paired, connected, status, stage)


def describe(observation: BluetoothConnectionObservation | None, *, service_connected: bool) -> str:
    if observation is None:
        return ""
    if observation.gatt_status == "access_denied":
        return "蓝牙访问被 Windows 拒绝，遥控器服务未能接入。"
    if observation.connected is True:
        if service_connected and observation.gatt_status == "success":
            return "已连接本机，蓝牙通信正常。"
        if observation.gatt_status in {"unreachable", "protocol_error", "error", "cancelled"}:
            return "蓝牙已连接本机，但遥控器 GATT 服务通信失败，请重新连接。"
        return "蓝牙已连接本机，遥控器服务尚未就绪。"
    if observation.paired is False:
        return "本机未配对遥控器，请先在蓝牙设置中配对。"
    if observation.paired is True and observation.connected is False:
        return "已在本机配对，但当前未连接本机。请唤醒遥控器；若它正连接其他电脑或电视，请先断开另一台设备，再点“重新连接”。"
    return "尚未确认遥控器是否已连接本机，请唤醒遥控器后重试。"
