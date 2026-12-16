"""Hop-local restriction on a gateway's already expanded stop targets (§7.5)."""
from __future__ import annotations

from typing import Any

from bhms.protocol.errors import BhmsError

STOP_SCOPE = "io.bhms/stop-scope.v1"


def exact_targets(principal: Any, params: Any) -> bool:
    """Only an authenticated gateway can carry a narrower target set from the previous hop."""
    extra = getattr(getattr(params, "meta", None), "model_extra", None) or {}
    if STOP_SCOPE not in extra:
        return False
    if not principal.gateway:
        raise BhmsError("UNAUTHORIZED", "only a gateway can forward a bounded stop",
                        hint="use an ordinary stop request")
    restriction = extra[STOP_SCOPE]
    if (not params.device_ids or not isinstance(restriction, dict)
            or restriction.get("exactTargets") is not True or len(restriction) != 1):
        raise BhmsError("INVALID_ARGUMENT", "a bounded stop needs explicit deviceIds and exactTargets true",
                        hint="check the forwarding gateway")
    return True


def supports_exact_targets(server: Any) -> bool:
    if not server or not server.epoch:
        return False
    info = (server.capabilities.extensions or {}).get(STOP_SCOPE) or {}
    return isinstance(info, dict) and info.get("exactTargets") is True and info.get("ownerEpoch") == server.epoch
