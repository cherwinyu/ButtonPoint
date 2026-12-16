"""Shared application policy values and pure helpers; re-exported by app.

Private ButtonPoint values are preserved from the pre-split implementation.
"""
from __future__ import annotations
from typing import Optional
from . import config, key_mapping, win32_input
from .chromecast_voice import TAP_MAX_SECONDS

class CleanupIncompleteError(RuntimeError):
    """Raised when an owned BLE/audio or process-input resource stays live."""


_BUTTON_ACTION_MOUSE_BUTTONS = {
    key_mapping.ActionKind.MOUSE_LEFT_CLICK: "left",
    key_mapping.ActionKind.MOUSE_RIGHT_CLICK: "right",
    key_mapping.ActionKind.MOUSE_MIDDLE_CLICK: "middle",
    key_mapping.ActionKind.MOUSE_X1_CLICK: "x1",
    key_mapping.ActionKind.MOUSE_X2_CLICK: "x2",
}

# Injected keys never trigger Windows' own keyboard auto-repeat, so a held
# remote button is re-sent by the app at the machine's real keyboard repeat
# rate (see ``win32_input.keyboard_repeat_interval``).

# Semantic tap mappings only. RC003 physical-edge correlation is separate.
_BUTTON_ACTION_NAVIGATION_VKS = {
    key_mapping.ActionKind.ARROW_UP: 0x26,
    key_mapping.ActionKind.ARROW_DOWN: 0x28,
    key_mapping.ActionKind.ARROW_LEFT: 0x25,
    key_mapping.ActionKind.ARROW_RIGHT: 0x27,
    key_mapping.ActionKind.RETURN: 0x0D,
    key_mapping.ActionKind.ESCAPE: 0x1B,
    key_mapping.ActionKind.CONTEXT_MENU: 0x5D,
    key_mapping.ActionKind.SYSTEM_VOLUME_UP: 0xAF,
    key_mapping.ActionKind.SYSTEM_VOLUME_DOWN: 0xAE,
}

# The remote has no dedicated parent/child actions. A user-mapped, unmodified
# PageUp/PageDown tap keeps those navigation steps available without claiming
# the computer keyboard or changing multi-key shortcut semantics.
_BUTTON_NAVIGATION_SINGLE_KEYS = {
    ("pageup",): 0x21,
    ("page_up",): 0x21,
    ("pagedown",): 0x22,
    ("page_down",): 0x22,
}

# Direction, backspace and volume keys keep the original "连击" behaviour under
# SendInput: a hold replays the whole click (down+up) at the machine's keyboard
# repeat rate, because SendInput cannot emulate the sustained key press a real
# Windows hold produces - an injected key-down that is never released would
# just look like one short press, so holding backspace could not keep deleting
# text.  The driver-level backends (WinUHid and Interception) do emulate that
# hold, so the same buttons stay sustained there (see
# ``_begin_button_key_hold``).
def _mouse_engine_is_active() -> bool:
    try:
        from . import mouse_control
    except Exception:
        return False
    return bool(mouse_control.is_engine_active())


def _mouse_engine_wants_arrow_hold(action: key_mapping.ButtonAction) -> bool:
    return _mouse_engine_is_active() and action.kind in (
        key_mapping.ActionKind.ARROW_UP,
        key_mapping.ActionKind.ARROW_DOWN,
        key_mapping.ActionKind.ARROW_LEFT,
        key_mapping.ActionKind.ARROW_RIGHT,
    )


_SENDINPUT_CLICK_REPEAT_KINDS = frozenset(
    {
        key_mapping.ActionKind.ARROW_UP,
        key_mapping.ActionKind.ARROW_DOWN,
        key_mapping.ActionKind.ARROW_LEFT,
        key_mapping.ActionKind.ARROW_RIGHT,
        key_mapping.ActionKind.DELETE_BACKWARD,
        key_mapping.ActionKind.SYSTEM_VOLUME_UP,
        key_mapping.ActionKind.SYSTEM_VOLUME_DOWN,
        key_mapping.ActionKind.SYSTEM_VOLUME_MUTE,
    }
)

_RAW_FALLBACK_KEY_TOKENS = {
    "mic": "f5",
    "right": "right",
    "left": "left",
    "down": "down",
    "up": "up",
    "ok": "enter",
    "home": "home",
    "menu": "apps",
    "tv": "backtick",
    "power": "vk_5f",
    "volume_mute": "volume_mute",
    "volume_up": "volume_up",
    "volume_down": "volume_down",
    "back": "browser_back",
}

_KEY_DETECTION_MIC_RELEASE_GRACE_SECONDS = 1.0
_KEY_DETECTION_MIC_MAX_SECONDS = 10.0
_ORDINARY_MIC_RELEASE_GUARD_SECONDS = 0.12
_ORDINARY_MIC_SOURCE_STALE_SECONDS = 2.0
_ORDINARY_MIC_MAX_SECONDS = 10.0
_KEY_DETECTION_SUPPRESSION_MAX_SECONDS = 2.0
_RUNTIME_STATUS_HEARTBEAT_SECONDS = 5.0
_PRESET_SWITCH_POLL_SECONDS = 1.0
_VOICE_HOLD_SAFETY_SECONDS = 120.0
# 语音键的短按阈值：按下不到这么久就是短按（只切模式），越过才是长按（语音）。
# 这个值同时也是"延迟发送"的等待窗口，所以它直接决定按下后语音多久才开。
# 0.35 太肉；再往下压就会开始把正常的短按误判成长按。实测 0.15 虽然开口
# 更快，但正常的轻点容易被误判成长按，最终取 0.18。
_VOICE_TAP_MAX_SECONDS = 0.18
# 短按开关（界面上叫"延迟发送"）打开时：按下瞬间一个键都不发，先等满这个
# 短按阈值。窗口内松手只切模式，宿主输入法收不到任何按键，所以短按绝不会
# 变成一次语音输入。只有一直按住、越过这个阈值才是长按，这时才下发那一记
# KEY_DOWN，松手再 KEY_UP。窗口与短按判定共用同一个阈值，两边不会打架。
_VOICE_SHORTCUT_PRESS_DELAY_SECONDS = _VOICE_TAP_MAX_SECONDS
# 模式1（热键输入法）长按：按下立刻开遥控器话筒并把 PCM 缓进环形缓冲，
# 不发槽位热键、也不写入 CABLE。按满分类窗口才确认长按：这时才 KEY_DOWN
# 一次（不开 typematic），先给输入法一小段武装时间，再按实时节奏把缓存
# 前缀写入 CABLE In，然后切到实时转发，松手再 KEY_UP。不到阈值就松手
# 等于点按：丢掉缓冲、一个键都不发，只走可用槽循环。录音从按下就开始，
# 分类窗口和输入法 settle 都不表现为开口延迟。
# 0.4s 的环形窗只用于确认长按之前。确认并完成 settle 后把当时的缓存
# 冻结成前缀，按单调时钟期限以实时节奏写入 CABLE；确认之后的 PCM 进
# 非覆盖积压，前缀送完再追赶并切到直播。不在 KEY_DOWN 同一瞬间突发写入。
# 每一轮 settle/预卷有独立 delivery token，作废后旧线程不得再取帧或抬键。
_IME_VOICE_SAMPLE_RATE = 16000
_IME_VOICE_PREROLL_SECONDS = 0.4
# KEY_DOWN 之后、写入 CABLE 之前，给按住说话类输入法一点武装时间。
_IME_VOICE_ARM_SETTLE_SECONDS = 0.05
# 后几记长按常见「分类窗口内只攒到两三帧」：settle 之后若前缀仍过短，
# 再最多等到这个时长（期间继续缓存），然后冻结并按实时节奏播放。
_IME_VOICE_MIN_PREROLL_SECONDS = 0.08
# 冻结后直播积压的上限；满时丢掉新到达的帧并记日志，绝不覆盖未播放前缀。
_IME_VOICE_LIVE_BACKLOG_SECONDS = 2.0
# 谷歌遥控器的语音键要经 BLE 和接收端转发，主机看到的按下→松开比小米实体键
# 长一截：实测正常轻点就有 0.18~0.25 秒，沿用 0.18 的窗口会把一半短按判成
# 长按（于是短按变成一次没反应的语音触发）。这里单独放宽到 0.35 秒，长按
# 实测在 1.2 秒以上，仍然分得干净。
_CHROMECAST_VOICE_TAP_MAX_SECONDS = TAP_MAX_SECONDS
# 插件语音只按"按住多久"分岔，不看音量：按下就开遥控器话筒并把 PCM 缓进
# 一个约 0.8s 的环形缓冲，按满 ``_PLUGIN_VOICE_HOLD_SECONDS`` 才开插件会话
# 并把缓冲一起补发（插件在 session_accepted 之前会自己暂存），所以开口的
# 第一个字不会丢；不到阈值就松手等于短按，只切模式，Vokie 完全不被惊动。
# 用能量判断"有没有说话"会把开话筒的爆音和按键噪声当成人声，连按切模式
# 每次都误触发，所以这里只认时间。
_PLUGIN_VOICE_PREROLL_SECONDS = 0.8
_PLUGIN_VOICE_HOLD_SECONDS = 0.25
# Mode-1 IME/WeType release tail.
_IME_VOICE_RELEASE_TAIL_SECONDS = 0.3
# After KEY_UP, briefly debounce a brand-new press. This is not the tail
# itself, and it is not a shared ignore window with the double-click gap W.
# Presses that arrive during the tail are classified in place instead.
_IME_VOICE_RELEASE_DEBOUNCE_SECONDS = 0.3
# Late HID/hid_tap edges about this long after an accepted physical up are
# the same press bouncing, not a second utterance. Do not use the whole
# release tail as a repeat filter.
_VOICE_SAME_GESTURE_REPEAT_SECONDS = 0.030
# Flush-barrier margin added to T when a new utterance must wait for the
# previous KEY_UP. The IME preroll ring (400ms) already covers T plus this.
_IME_VOICE_INTER_UTTERANCE_FLUSH_MARGIN_SECONDS = 0.1
# 电平胶囊上的波形柱子数：一帧 PCM 切成这么多段，各算峰值。
_VOICE_METER_BARS = 9
_VOICE_KEY_PHYSICALIZER_RETRY_SECONDS = 1.0
_VOICE_KEY_PHYSICALIZER_DEGRADED_RETRY_WINDOW_SECONDS = 10.0
_VOICE_KEY_PHYSICALIZER_FAILED_RETRY_SECONDS = 30.0
_RAW_INPUT_RETRY_INITIAL_SECONDS = 1.0
_RAW_INPUT_RETRY_MAX_SECONDS = 30.0
# A raw event after this grace period proves the HID tap stopped clearing reports.
_DIRECT_HID_RAW_REVERT_GRACE_SECONDS = 2.0
_HID_TAP_REVERT_RESTART_DELAY_SECONDS = 1.0
_HID_TAP_REVERT_RESTART_COOLDOWN_SECONDS = 30.0
_HID_TAP_REVERT_RESTART_MAX_ATTEMPTS = 3
_HID_TAP_REVERT_RESTART_WINDOW_SECONDS = 600.0
_BUTTON_INPUT_RELEASE_RETRY_INITIAL_SECONDS = 0.1
_BUTTON_INPUT_RELEASE_RETRY_MAX_SECONDS = 2.0
_DIRECTION_BUTTON_IDS = frozenset({"up", "down", "left", "right"})


def _runtime_voice_hotkey_text(config_data: dict, bindings: Optional[dict] = None) -> str:
    """Configured hold-to-talk shortcut, or the mic button's recorded slot.

    The global ``voice_hotkey`` field is often empty because the recorded
    shortcut lives in ``voice_slot_hotkeys`` (slot 2 for voice_hold_2).
    Startup must resolve that slot, otherwise the first mic press races
    AUDIO_STARTED with an empty shortcut and fails closed.
    """

    direct = str(config_data.get("voice_hotkey", "")).strip()
    if direct:
        return direct
    slot = 1
    if bindings is not None:
        try:
            action = key_mapping.voice_action_for_button(bindings, "mic")
            slot = (key_mapping.voice_slot_for_action(action) if action else None) or 1
        except Exception:
            slot = 1
    return str(config.voice_slot_hotkey(config_data, slot) or "").strip()





def _query_foreground_app() -> tuple[str, str]:
    """Best-effort foreground executable and window title; empty on failure."""

    try:
        return win32_input.query_foreground_app()
    except Exception:  # noqa: BLE001 - callers treat empty as non-Grok
        return "", ""


