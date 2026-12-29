"""ButtonPoint macOS native backend modules and desktop application shell."""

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
from .macos_app import (
    MacOSMenubarShell,
    build_install_control,
    main as run_macos_app,
    menubar_icon_path,
    resolve_menubar_icon_dir,
    status_label_for_state,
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
    "MacOSMenubarShell",
    "MacOSRC003Bridge",
    "MenubarState",
    "PermissionCardSnapshot",
    "QuartzBridge",
    "build_install_control",
    "build_permission_card",
    "compute_cert_pin",
    "compute_sas_code",
    "generate_self_signed_cert",
    "hash_device_identity",
    "menubar_icon_path",
    "resolve_menubar_icon_dir",
    "run_macos_app",
    "status_label_for_state",
]
