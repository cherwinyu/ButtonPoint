"""Local per-provider speech continuation preferences (independent of key mappings)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from motedeck import private_profile
from motedeck.atomic_files import write_text_atomic


MAX_RECORDING_SECONDS = 120
ENABLED_MARKER = "WeTypeAutoContinuation.enabled"
DISABLED_MARKER = "WeTypeAutoContinuation.disabled"


def enabled_locally(root: Path) -> bool:
    if (root / DISABLED_MARKER).is_file():
        return False
    return (root / ENABLED_MARKER).is_file() or (
        sys.platform == "win32" and private_profile.is_active()
    )


def set_enabled_locally(root: Path, enabled: bool) -> None:
    root.mkdir(parents=True, exist_ok=True)
    if enabled:
        (root / ENABLED_MARKER).touch(exist_ok=True)
        (root / DISABLED_MARKER).unlink(missing_ok=True)
    else:
        (root / DISABLED_MARKER).touch(exist_ok=True)
        (root / ENABLED_MARKER).unlink(missing_ok=True)

# label, default, minimum, maximum. The UI and the runtime share these limits.
FIELDS = {
    "retention_minutes": ("失败录音保留（分钟）", 30, 1, 1440),
    "recording_seconds": ("每段缓存上限（秒）", MAX_RECORDING_SECONDS, 1, MAX_RECORDING_SECONDS),
    "continuation_ms": ("两段接续间隔（毫秒）", 1300, 200, 3000),
    "initial_hold_ms": ("首次按键到短切判定（毫秒）", 1000, 251, 5000),
    "mic_wait_ms": ("补键后等待开麦（毫秒）", 520, 250, 2000),
    "first_retry_ms": ("短切前松键间隔（毫秒）", 150, 150, 3000),
    "retry_interval_ms": ("再次失败到下次短切（毫秒）", 150, 150, 5000),
    "retry_budget_seconds": ("语音唤醒最多等待（秒）", 12, 3, 12),
    "max_switches": ("短切次数上限（0 关闭短切）", 2, 0, 2),
    "catchup_rate": ("积压语音回放倍速", 2, 1, 2),
}


def profile_path(root: Path, provider: str) -> Path:
    if not provider.isascii() or not provider.isidentifier():
        raise ValueError("invalid voice provider")
    return root / "VoiceContinuation" / (provider + ".json")


def _document(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("语音缓存配置须为 JSON 对象")
    if "retry_settings_version" not in data:
        # The old UI capped every enabled profile at one switch and hid the
        # interval, which it saved as 500 ms even when editing another field.
        count = data.get("max_switches")
        if type(count) is int and 1 <= count <= 32:
            data["max_switches"] = FIELDS["max_switches"][1]
        if type(data.get("retry_interval_ms")) is int and data["retry_interval_ms"] == 500:
            data["retry_interval_ms"] = FIELDS["retry_interval_ms"][1]
    return data


def validated(values):
    result = {}
    for key, (label, default, minimum, maximum) in FIELDS.items():
        value = values.get(key, default)
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f"{label}须为 {minimum} 至 {maximum} 的整数")
        result[key] = value
    result["initial_hold_ms"] = max(result["initial_hold_ms"], result["mic_wait_ms"] + 1)
    return result


def load(root, provider):
    return validated(_document(profile_path(root, provider)))


def for_service(root, provider, logger):
    """An invalid playback setting must not disable expiry of existing recordings."""
    longest = FIELDS["retention_minutes"][3]
    retention = longest
    try:
        document = _document(profile_path(root, provider))
        saved = document.get("retention_minutes", FIELDS["retention_minutes"][1])
        if type(saved) is int and 1 <= saved <= longest:
            retention = saved
        return validated(document), retention
    except (OSError, ValueError) as exc:
        logger.warning("voice_cache invalid_profile provider=%s cleanup_minutes=%d error=%s", provider, retention, exc)
        return None, retention


def save(root, provider, values):
    path = profile_path(root, provider)
    document = _document(path)
    document.update(validated({**document, **values}))
    document["retry_settings_version"] = 2
    write_text_atomic(path, json.dumps(document, indent=2, ensure_ascii=False) + "\n")
