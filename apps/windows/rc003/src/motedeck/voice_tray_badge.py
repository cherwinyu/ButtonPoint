"""ButtonPoint does not use official MoteDeck voice-slot tray badges.

The tray, window, and taskbar keep the ButtonPoint brand icon. Voice slots
and the separate voice-mode toast stay intact; leftover slot badge fields
are left in place so names, hotkeys, audio, and toast colors are not reset.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Mapping, MutableMapping, Optional

DEPRECATED_CONFIG_KEY = "voice_tray_badge_enabled"
BADGE_PNG_GLOB = "voice-tray-badge-*.png"
BACKUP_FILENAME = "retired-voice-tray-badge.json"

# Upgrade-exclusion surface reviewed when ingesting official MoteDeck changes.
# These must not become active again, including by default-on inheritance.
EXCLUDED_UPSTREAM_FEATURES = (
    "voice_tray_badge_enabled",
    "voice-tray-badge PNG generation or tray replacement",
    "VoiceKeyBadgeDialog and voice tray badge settings switch",
)


def tray_badge_activation_allowed(
    config_data: Optional[Mapping[str, Any]] = None,
) -> bool:
    """Return whether a tray badge may replace the brand icon.

    Always false. An old ``voice_tray_badge_enabled=true`` value, a leftover
    PNG, or a missing key must not turn badges back on.
    """

    del config_data
    return False


def retire_voice_tray_badge_fields(config_data: MutableMapping[str, Any]) -> bool:
    """Drop the deprecated activation field in place. Return whether it existed."""

    if DEPRECATED_CONFIG_KEY in config_data:
        del config_data[DEPRECATED_CONFIG_KEY]
        return True
    return False


def backup_retired_voice_tray_badge(
    settings_path: Path,
    stored: Mapping[str, Any],
) -> Optional[Path]:
    """Write a one-shot sidecar if the on-disk document still has the key.

    Does not rewrite the settings file. If a sidecar already exists, leave it
    unchanged so repeated loads stay consistent.
    """

    if DEPRECATED_CONFIG_KEY not in stored:
        return None
    backup_path = Path(settings_path).expanduser().resolve().parent / BACKUP_FILENAME
    if backup_path.is_file():
        return backup_path
    payload = {
        "retired_key": DEPRECATED_CONFIG_KEY,
        "value": stored[DEPRECATED_CONFIG_KEY],
        "source": Path(settings_path).name,
    }
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=BACKUP_FILENAME + ".",
        suffix=".tmp",
        dir=str(backup_path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with open(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
        tmp_path.replace(backup_path)
    except OSError:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        return None
    return backup_path


def clear_badge_pngs(config_root: Path) -> int:
    """Delete leftover tray-badge PNGs. Never creates a replacement file."""

    removed = 0
    root = Path(config_root)
    for stale in root.glob(BADGE_PNG_GLOB):
        try:
            stale.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def select_tray_badge_png(
    config_root: Optional[Path] = None,
    *,
    config_data: Optional[Mapping[str, Any]] = None,
    voice_active_slot: Optional[int] = None,
) -> None:
    """Always ``None``: leftover PNGs and old enabled flags must not be used."""

    del config_root, config_data, voice_active_slot
    return None
