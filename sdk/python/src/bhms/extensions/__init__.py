"""Opt-in BHMS Layer 2 Extensions (``io.bhms/*``)."""

from bhms.extensions.discovery import (
    DISCOVERY_EXT_ID,
    DISCOVERY_EXT_KEY,
    DiscoveredCandidate,
    DiscoveryBus,
    DiscoveryExtension,
    advertise_mdns,
)
from bhms.extensions.frames import FRAMES_EXT_ID, FRAMES_EXT_KEY, FrameEdge, FramesExtension
from bhms.extensions.media import MEDIA_EXT_ID, MEDIA_EXT_KEY, MEDIA_TRANSPORTS, MediaExtension, MediaSession, MediaSinkProfile
from bhms.extensions.mediation import MEDIATION_EXT_ID, MEDIATION_EXT_KEY, MediatedControl, MediationExtension, PassiveTargetSpec
from bhms.extensions.provisioning import (
    FirmwareBuild,
    ManagedBoard,
    PROVISIONING_EXT_ID,
    PROVISIONING_EXT_KEY,
    ProvisioningExtension,
    mount_universal_virtual_devices,
    probe_universal_i2c,
)

__all__ = [
    "DISCOVERY_EXT_ID",
    "DISCOVERY_EXT_KEY",
    "DiscoveredCandidate",
    "DiscoveryBus",
    "DiscoveryExtension",
    "advertise_mdns",
    "FRAMES_EXT_ID",
    "FRAMES_EXT_KEY",
    "FirmwareBuild",
    "FrameEdge",
    "FramesExtension",
    "MEDIA_EXT_ID",
    "MEDIA_EXT_KEY",
    "MEDIA_TRANSPORTS",
    "MEDIATION_EXT_ID",
    "MEDIATION_EXT_KEY",
    "ManagedBoard",
    "MediaExtension",
    "MediaSession",
    "MediaSinkProfile",
    "MediatedControl",
    "MediationExtension",
    "PROVISIONING_EXT_ID",
    "PROVISIONING_EXT_KEY",
    "PassiveTargetSpec",
    "ProvisioningExtension",
    "mount_universal_virtual_devices",
    "probe_universal_i2c",
]
