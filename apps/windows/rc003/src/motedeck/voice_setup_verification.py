"""Privacy-safe evidence for one physical mic press and its output generation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Callable, Optional

from . import audio_output


MIC_RECEIVED = "mic_received"
MIC_UNCONFIRMED = "mic_unconfirmed"
HOTKEY_SENT = "hotkey_sent"
HOTKEY_FAILED = "hotkey_failed"
NETWORK_BLOCKED = "network_blocked"
AUDIO_FAILED = "audio_failed"
AUDIO_DELIVERED = "audio_delivered"
RELEASE_FAILED = "release_failed"
ROUTE_UNAVAILABLE = "route_unavailable"
SHORT_PRESS = "short_press"
NO_MIC = "no_mic"
AUDIO_UNCONFIRMED = "audio_unconfirmed"
WRONG_SLOT = "wrong_slot"
BRIDGE_UNAVAILABLE = "bridge_unavailable"
SETUP_REQUIRED = "setup_required"
CONFIRMED = "confirmed"
WAITING = "waiting"
IDLE = "idle"

_STAGES = {
    MIC_RECEIVED, MIC_UNCONFIRMED, HOTKEY_SENT, HOTKEY_FAILED, NETWORK_BLOCKED, AUDIO_FAILED,
    AUDIO_DELIVERED, RELEASE_FAILED, ROUTE_UNAVAILABLE, SHORT_PRESS,
}


@dataclass(frozen=True)
class Observation:
    started_at: float
    slot: int
    stage: str
    pressed_at: Optional[float] = None

    def encode(self) -> dict:
        return asdict(self)

    @classmethod
    def decode(cls, payload: object) -> Optional[Observation]:
        if not isinstance(payload, dict):
            return None
        started = payload.get("started_at")
        slot = payload.get("slot")
        stage = payload.get("stage")
        pressed_at = payload.get("pressed_at")
        if type(started) not in (int, float) or not 0 <= started < 10**12:
            return None
        if type(slot) is not int or slot < 1:
            return None
        if not isinstance(stage, str) or stage not in _STAGES:
            return None
        if pressed_at is not None and (type(pressed_at) not in (int, float) or not 0 <= pressed_at < 10**12):
            return None
        return cls(float(started), slot, stage, pressed_at)


class _RuntimeEvidence:
    """Written under the voice lock, read by the bridge via an immutable snapshot."""

    def __init__(self, press, slot: int, source: str, connection: int) -> None:
        self.press = press
        self.connection = connection
        self.source = source
        self.generation = None
        self.device_released = False
        stage = MIC_UNCONFIRMED if source == "audio_started" else MIC_RECEIVED
        self.snapshot = Observation(
            press.down_at, slot, stage, press.down_at if source == "physical" else None
        )

    def set_stage(self, stage: str) -> None:
        self.snapshot = replace(self.snapshot, stage=stage)


def _publish_soon(bridge) -> None:
    loop = getattr(bridge, "_event_loop", None)
    if loop is not None and not loop.is_closed():
        try:
            loop.call_soon_threadsafe(bridge._publish_runtime_status)
        except RuntimeError:
            pass  # The bridge can shut down between the check and scheduling.


def observe_press(bridge, press, *, source: str = "physical") -> None:
    if press is None or getattr(bridge, "_remote_profile", "") != "xiaomi-rc003":
        return
    evidence = getattr(bridge, "_voice_setup_evidence", None)
    if (
        evidence is None or evidence.press is not press
        or evidence.connection != connection_generation(bridge)
    ):
        bridge._voice_setup_evidence = _RuntimeEvidence(
            press, bridge._active_rc003_voice_slot(), source, connection_generation(bridge)
        )
        _publish_soon(bridge)
    elif source == "physical" or (source == "atvv" and evidence.source == "audio_started"):
        evidence.source = source
        updated = evidence.snapshot
        if source == "physical":
            updated = replace(updated, pressed_at=press.down_at)
        if updated.stage == MIC_UNCONFIRMED:
            updated = replace(updated, stage=HOTKEY_SENT if evidence.generation is not None else MIC_RECEIVED)
        if updated != evidence.snapshot:
            evidence.snapshot = updated
            _publish_soon(bridge)


def skip_non_mic_shortcut(bridge) -> None:
    evidence = getattr(bridge, "_voice_setup_evidence", None)
    if evidence is not None:
        bridge._voice_setup_evidence = None
        _publish_soon(bridge)


def connection_generation(bridge) -> int:
    return getattr(bridge, "_ble_callback_generation", 0)


def snapshot(bridge) -> Optional[Observation]:
    evidence = getattr(bridge, "_voice_setup_evidence", None)
    if evidence is not None and evidence.connection == connection_generation(bridge):
        return evidence.snapshot
    return None


def mark_press(bridge, press, stage: str) -> None:
    evidence = getattr(bridge, "_voice_setup_evidence", None)
    if evidence is not None and evidence.press is press:
        evidence.set_stage(stage)
        _publish_soon(bridge)


def bind_output(bridge, press, slot: int, generation: object) -> None:
    evidence = getattr(bridge, "_voice_setup_evidence", None)
    if (
        evidence is not None and evidence.press is press
        and evidence.generation is None and evidence.snapshot.slot == slot
        and evidence.snapshot.stage in {MIC_RECEIVED, MIC_UNCONFIRMED}
    ):
        sink = getattr(bridge._voice_audio, "sink", None)
        if bridge._voice_slot_uses_local_microphone(slot) or not audio_output.is_cable_render_endpoint(
            getattr(sink, "endpoint_name", "")
        ):
            evidence.set_stage(ROUTE_UNAVAILABLE)
        else:
            evidence.generation = generation
            if evidence.source != "audio_started":
                evidence.set_stage(HOTKEY_SENT)
        _publish_soon(bridge)


def mark_device_release(bridge, press, *, short: bool) -> None:
    evidence = getattr(bridge, "_voice_setup_evidence", None)
    if evidence is None or evidence.press is not press or evidence.source != "atvv":
        return
    if short:
        mark_press(bridge, press, SHORT_PRESS)
    else:
        evidence.device_released = True


def output_written(writer, generation: object, flush_result) -> bool:
    return bool(
        flush_result is not None and getattr(flush_result, "ok", False)
        and writer is not None and hasattr(writer, "has_written")
        and writer.has_written(generation)
    )


def mark_output(
    bridge, generation: object, *, written: bool, released: bool
) -> None:
    evidence = getattr(bridge, "_voice_setup_evidence", None)
    if (
        generation is None or evidence is None or evidence.generation is not generation
        or evidence.snapshot.stage != HOTKEY_SENT
    ):
        return
    if not released:
        evidence.set_stage(RELEASE_FAILED)
    elif not written:
        evidence.set_stage(AUDIO_FAILED)
    elif evidence.press.up_at is not None or evidence.device_released:
        evidence.set_stage(AUDIO_DELIVERED)
    _publish_soon(bridge)


class Verification:
    """One settings-window test, scoped to a fresh press of the configured slot."""

    WAIT_SECONDS = 20.0

    def __init__(self) -> None:
        self.state = IDLE
        self._slot = 0
        self._pid = 0
        self._connection = 0
        self._started_at = 0.0
        self._seen_at = None

    @property
    def pending(self) -> bool:
        return self.state not in {IDLE, BRIDGE_UNAVAILABLE, SETUP_REQUIRED}

    @property
    def slot(self) -> int:
        return self._slot

    def begin(self, slot: int, pid: int, now: float, *, connection: int = 0) -> None:
        self._slot = slot
        self._pid = pid
        self._connection = connection
        self._started_at = now
        self._seen_at = None
        self.state = WAITING

    def cancel(self) -> None:
        self.state = IDLE

    def unavailable(self) -> None:
        self.state = BRIDGE_UNAVAILABLE

    def update(
        self, observation: Optional[Observation], pid: int, now: float, *, connection: int = 0
    ) -> None:
        if not self.pending:
            return
        if self.state == CONFIRMED:
            if (
                pid == self._pid and connection == self._connection
                and observation is not None and observation.started_at == self._seen_at
                and observation.pressed_at is not None and observation.pressed_at < self._started_at
            ):
                self.state = NO_MIC
            return
        if pid != self._pid or connection != self._connection or (
            observation is None and self._seen_at is not None
        ):
            self.unavailable()
            return
        deadline = self._started_at + self.WAIT_SECONDS
        if (
            observation is not None and self._started_at <= observation.started_at <= now
            and (self._seen_at is None or observation.started_at >= self._seen_at)
        ):
            self._seen_at = observation.started_at
            pressed_at = observation.started_at if observation.pressed_at is None else observation.pressed_at
            if pressed_at < self._started_at:
                self.state = WAITING
            elif pressed_at > deadline or observation.started_at > deadline:
                self.state = AUDIO_UNCONFIRMED
            else:
                self.state = observation.stage if observation.slot == self._slot else WRONG_SLOT
        if now >= deadline:
            if self.state == WAITING:
                self.state = NO_MIC
            elif self.state in {MIC_RECEIVED, HOTKEY_SENT}:
                self.state = AUDIO_UNCONFIRMED

    def confirm(self) -> None:
        if self.state == AUDIO_DELIVERED:
            self.state = CONFIRMED



_SUMMARY_REMOTES = {
    "xiaomi-rc003": "小米遥控器 2 Pro（RC003）",
    "xiaomi-rc001": "小米遥控器 2（RC001）",
    "chromecast-remote": "Chromecast",
}
_SUMMARY_MODES = {
    "微信输入法语音": "微信输入法",
    "豆包输入法语音": "豆包输入法",
    "Chatterfly语音输入": "Chatterfly",
    "Chatterfly指令模式": "Chatterfly",
    "Chatterfly翻译": "Chatterfly",
}
_SUMMARY_ENDPOINTS = {"CABLE In 16 Ch", "CABLE Input", "其他输出", "未配置"}
_SUMMARY_STAGES = {
    MIC_RECEIVED: "收到话筒键",
    MIC_UNCONFIRMED: "收到遥控器音频，话筒键未确认",
    HOTKEY_SENT: "热键已发出，尚未确认音频投递",
    HOTKEY_FAILED: "热键发送失败",
    NETWORK_BLOCKED: "网络预检未通过",
    AUDIO_FAILED: "未完成音频投递",
    AUDIO_DELIVERED: "音频已送达，尚未确认出字",
    RELEASE_FAILED: "热键释放未完成",
    ROUTE_UNAVAILABLE: "遥控器麦克风或虚拟声卡路径未就绪",
    SHORT_PRESS: "话筒键短按",
}
_SUMMARY_RUNTIME_STATES = {
    "active": "语音会话进行中",
    "receiving_audio": "收到音频，尚未确认投递完成",
    "mic_confirmed": "语音会话进行中",
    "finishing": "语音会话正在结束",
    "success": "音频传输已结束，尚未确认出字",
    "host_start_failed": "语音启动失败",
    "host_unconfirmed": "输入法开麦未确认",
    "output_open_failed": "无法打开音频输出",
    "output_write_failed": "音频写入失败",
    "audio_empty": "未收到音频",
    "host_stop_failed": "热键释放未完成",
}


def format_summary(
    *, version: str, remote_profile: str, mode_name: str, plugin: str,
    has_mode: bool, endpoint_type: str, stage: str, runtime_state: str,
    translate: Callable[[str], str] = str,
) -> str:
    """Select fixed labels only, even when configuration contains arbitrary names."""
    from re import fullmatch

    version_label = version if fullmatch(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}", version) else "未知"
    mode = _SUMMARY_MODES.get(mode_name, "自定义语音" if has_mode else "未知")
    if plugin == "vokie":
        mode = "Vokie 插件"
    fallback = _SUMMARY_RUNTIME_STATES.get(runtime_state, "暂无记录")
    endpoint = endpoint_type if endpoint_type in _SUMMARY_ENDPOINTS else "未知"
    fields = (
        ("ButtonPoint 版本 %1", version_label),
        ("遥控器 %1", _SUMMARY_REMOTES.get(remote_profile, "未知")),
        ("当前语音方案 %1", mode),
        ("输出类型 %1", endpoint),
        ("最近一次语音 %1", _SUMMARY_STAGES.get(stage, fallback)),
    )
    return "\n".join(translate(label).replace("%1", translate(value)) for label, value in fields)
