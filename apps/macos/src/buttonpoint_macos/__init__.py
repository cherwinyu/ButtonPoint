"""ButtonPoint macOS native backend modules (Phase 1)."""

from .audio_route import BlackHoleAudioRouteBackend
from .input_backend import MacOSInputBackend, QuartzBridge
from .lan_tls_receiver import (
    BonjourAdvertiser,
    InvitationState,
    LanTlsPeer,
    LanTlsReceiver,
    compute_cert_pin,
    compute_sas_code,
    generate_self_signed_cert,
)
from .menubar_controller import (
    MacOSHostCoordinator,
    MenubarState,
    PermissionCardSnapshot,
    build_permission_card,
)
from .rc003_ble_bridge import (
    DiscoveredRemote,
    MacOSRC003Bridge,
    hash_device_identity,
)

__all__ = [
    "BlackHoleAudioRouteBackend",
    "BonjourAdvertiser",
    "DiscoveredRemote",
    "InvitationState",
    "LanTlsPeer",
    "LanTlsReceiver",
    "MacOSHostCoordinator",
    "MacOSInputBackend",
    "MacOSRC003Bridge",
    "MenubarState",
    "PermissionCardSnapshot",
    "QuartzBridge",
    "build_permission_card",
    "compute_cert_pin",
    "compute_sas_code",
    "generate_self_signed_cert",
    "hash_device_identity",
]
