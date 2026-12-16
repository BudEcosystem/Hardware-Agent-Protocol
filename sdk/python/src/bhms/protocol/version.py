"""Protocol versions, the single source for every component (spec/bhms/03-lifecycle.md §3.3).

``PROTOCOL_VERSION`` is the revision this SDK implements (v0.4 ``2027-01-15``); ``SUPPORTED_VERSIONS`` lists every
version its servers serve and its clients speak, newest first. A request names its version in
``_meta["bhms/protocolVersion"]`` and is answered with that version's behaviour (:func:`discover_for`), while every
rule that protects a device (budgets, leases, scopes, topology) applies whatever the version.
"""

from __future__ import annotations

import copy
from typing import Any

V0_4 = "2027-01-15"
V0_3 = "2026-12-15"
V0_2 = "2026-11-15"
V0_1 = "2026-11-13"
PROTOCOL_VERSION = V0_4
SUPPORTED_VERSIONS: tuple[str, ...] = (V0_4, V0_3, V0_2, V0_1)


def is_v0_1(version: str | None) -> bool:
    """Whether a request speaks v0.1 (``2026-11-13``)."""
    return version == V0_1


def is_v0_2(version: str | None) -> bool:
    """Whether a request speaks v0.2 (``2026-11-15``)."""
    return version == V0_2


def is_v0_3(version: str | None) -> bool:
    """Whether a request speaks v0.3 (``2026-12-15``)."""
    return version == V0_3


def discover_for(result: dict[str, Any], version: str | None) -> dict[str, Any]:
    """``result`` of ``server/discover`` as a peer of ``version`` may see it (BHMS-LIF-026)."""
    if version == V0_4 or version is None:
        return result
    out = copy.copy(result)
    caps = dict(out.get("capabilities") or {})
    # Strip v0.4 capabilities for <= v0.3 peers.
    for v4_key in ("manuals", "elicitation"):
        caps.pop(v4_key, None)
    if "streams" in caps and isinstance(caps["streams"], dict):
        caps["streams"] = {k: v for k, v in caps["streams"].items() if k not in ("directions", "piping")}
    if "leases" in caps and isinstance(caps["leases"], dict):
        caps["leases"] = {k: v for k, v in caps["leases"].items() if k not in ("delegation", "queuing")}
    if "blobs" in caps and isinstance(caps["blobs"], dict):
        caps["blobs"] = {k: v for k, v in caps["blobs"].items() if k != "diskBacked"}
    if version in (V0_2, V0_1):
        # Strip v0.3 capabilities for <= v0.2 peers.
        for v3_key in ("blobs", "streams", "topology"):
            caps.pop(v3_key, None)
        if "programs" in caps and isinstance(caps["programs"], dict):
            caps["programs"] = {k: v for k, v in caps["programs"].items() if k not in ("v3", "resumable")}
    if is_v0_1(version):
        if "authority" in caps:
            caps["authority"] = {}
        if "programs" in caps and isinstance(caps["programs"], dict):
            caps["programs"] = {k: v for k, v in caps["programs"].items() if k != "grants"}
        principal = out.get("principal")
        if principal is not None:
            out["principal"] = {"id": principal["id"],
                                "scopes": [s for s in principal["scopes"] if not s.startswith("programs:run:")]}
    out["capabilities"] = caps
    return out


__all__ = [
    "PROTOCOL_VERSION",
    "SUPPORTED_VERSIONS",
    "V0_1",
    "V0_2",
    "V0_3",
    "V0_4",
    "discover_for",
    "is_v0_1",
    "is_v0_2",
    "is_v0_3",
]
