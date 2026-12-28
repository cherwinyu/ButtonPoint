"""macOS menubar state machine, progressive permission card, and host coordinator.

Aligns with Design Bot's apple-clients-ux-spec.md and QA Bot's Fail-closed gates:
- Four menubar states: ``idle``, ``active``, ``attention``, ``stopped``.
- Never triggers system permission popups automatically on cold start; instead
  exposes a progressive Permission Status Card with direct System Settings
  anchors (``Privacy_Accessibility`` for macOS 27.3 System & App Protection
  Override, ``Privacy_ListenEvent`` for Input Monitoring, ``Privacy_Bluetooth``).
- Enforces dirty-shutdown recovery: if a previous run left an uncleared dirty
  marker, the mobile receiver stays disabled until the user explicitly
  acknowledges and re-enables it.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Dict, Optional

from motedeck.platform_contracts import (
    AudioRouteBackend,
    ContractError,
    InputBackend,
    PermissionStatus,
)

PRIVACY_ACCESSIBILITY_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)
PRIVACY_INPUT_MONITORING_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"
)
PRIVACY_BLUETOOTH_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Bluetooth"
)


class MenubarState(str, Enum):
    IDLE = "idle"
    ACTIVE = "active"
    ATTENTION = "attention"
    STOPPED = "stopped"


@dataclass(frozen=True)
class PermissionCardItem:
    key: str
    status: str  # "ok" | "needs_action" | "optional_missing"
    settings_url: Optional[str]


@dataclass(frozen=True)
class PermissionCardSnapshot:
    control: PermissionCardItem
    input_monitoring: PermissionCardItem
    bluetooth: PermissionCardItem
    audio_route: PermissionCardItem

    @property
    def ready_for_control(self) -> bool:
        return self.control.status == "ok"


def build_permission_card(
    perms: PermissionStatus, *, audio_available: bool
) -> PermissionCardSnapshot:
    return PermissionCardSnapshot(
        control=PermissionCardItem(
            key="accessibility_override",
            status="ok" if perms.accessibility_override else "needs_action",
            settings_url=PRIVACY_ACCESSIBILITY_URL,
        ),
        input_monitoring=PermissionCardItem(
            key="input_monitoring",
            status="ok" if perms.input_monitoring else "optional_missing",
            settings_url=PRIVACY_INPUT_MONITORING_URL,
        ),
        bluetooth=PermissionCardItem(
            key="bluetooth",
            status="ok" if perms.bluetooth else "optional_missing",
            settings_url=PRIVACY_BLUETOOTH_URL,
        ),
        audio_route=PermissionCardItem(
            key="blackhole_audio",
            status="ok" if audio_available else "optional_missing",
            settings_url=None,
        ),
    )


class MacOSHostCoordinator:
    """Coordinates permissions, dirty-shutdown recovery, emergency Stop, and menubar state."""

    def __init__(
        self,
        *,
        state_dir: Path,
        input_backend: InputBackend,
        audio_backend: AudioRouteBackend,
    ) -> None:
        self._state_dir = Path(state_dir)
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._dirty_marker = self._state_dir / "receiver.dirty"
        self._input = input_backend
        self._audio = audio_backend
        self._receiver_enabled = False
        self._emergency_stopped = False
        self._active_session_id: Optional[str] = None
        self._resume_tokens: Dict[str, str] = {}
        self._dirty_detected_on_boot = self._dirty_marker.exists()

    @property
    def dirty_detected_on_boot(self) -> bool:
        return self._dirty_detected_on_boot

    @property
    def receiver_enabled(self) -> bool:
        return self._receiver_enabled

    def permission_card(self) -> PermissionCardSnapshot:
        return build_permission_card(
            self._input.check_permissions(),
            audio_available=self._audio.is_available(),
        )

    def menubar_state(self) -> MenubarState:
        if self._emergency_stopped:
            return MenubarState.STOPPED
        if self._dirty_detected_on_boot or not self.permission_card().ready_for_control:
            return MenubarState.ATTENTION
        if self._active_session_id is not None:
            return MenubarState.ACTIVE
        return MenubarState.IDLE

    def acknowledge_dirty_shutdown(self) -> None:
        """Clear the dirty marker only after explicit user acknowledgement."""
        if self._dirty_marker.exists():
            self._dirty_marker.unlink()
        self._dirty_detected_on_boot = False

    def enable_receiver(self) -> None:
        if self._dirty_detected_on_boot:
            raise ContractError(
                "dirty_shutdown_ack_required",
                "acknowledge previous dirty shutdown before enabling receiver",
            )
        if not self.permission_card().ready_for_control:
            raise ContractError(
                "permission_denied",
                "grant macOS Accessibility / System & App Protection Override first",
            )
        self._dirty_marker.write_text("active\n", encoding="utf-8")
        self._emergency_stopped = False
        self._receiver_enabled = True

    def start_session(self, peer_identity: str) -> tuple[str, str]:
        if not self._receiver_enabled or self._emergency_stopped:
            raise ContractError("receiver_disabled", "receiver is not accepting sessions")
        session_id = secrets.token_hex(16)
        resume_token = secrets.token_hex(32)
        self._active_session_id = session_id
        self._resume_tokens[peer_identity] = resume_token
        return session_id, resume_token

    def can_resume(self, peer_identity: str, token: str) -> bool:
        if not self._receiver_enabled or self._emergency_stopped:
            return False
        saved = self._resume_tokens.get(peer_identity)
        return bool(saved) and secrets.compare_digest(saved, token)

    def emergency_stop(self) -> None:
        """Fail-closed stop: release all inputs, invalidate all tokens, stay stopped."""
        self._input.release_all()
        self._active_session_id = None
        self._resume_tokens.clear()
        self._receiver_enabled = False
        self._emergency_stopped = True

    def clean_shutdown(self) -> None:
        """Verified clean shutdown clears the dirty marker."""
        self._input.release_all()
        self._active_session_id = None
        self._resume_tokens.clear()
        self._receiver_enabled = False
        if self._dirty_marker.exists():
            self._dirty_marker.unlink()
