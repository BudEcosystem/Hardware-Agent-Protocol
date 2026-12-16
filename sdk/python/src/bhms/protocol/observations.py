"""Request-specific observation checks shared by clients and gateways."""
from __future__ import annotations

import math
import time
from typing import Any

from bhms.protocol.errors import BhmsError


def check_challenge(challenge: str | None, result: dict[str, Any], *, batch: bool = False,
                    transaction: bool = True) -> None:
    """Check each returned observation before exposing it or retaining it (BHMS-OBS-031).

    Batch members with explicit errors carry no observation. A client without the device
    description cannot exclude a consumed transaction even if the reply is unusable.
    """
    if challenge is None or result.get("resultType") == "input_required":
        return
    members = result.get("observations") if batch else {"single": result.get("observation")}
    if (not isinstance(members, dict) or (not members and not result.get("errors"))
            or any(not isinstance(o, dict) or o.get("challenge") != challenge for o in members.values())):
        raise BhmsError("STALE", "observation does not echo the requested challenge",
                        field="challenge", may_have_acted=transaction, retry="never",
                        hint="Discard the response and reconcile any transaction before another acquisition.")


def advance_age(observation: dict[str, Any], since: float, *, now: float | None = None,
                max_age_ms: int | None = None, validity_ms: int | None = None,
                transaction: bool = False) -> dict[str, Any]:
    """Copy a reading for delivery without altering retained evidence (BHMS-OBS-003/010).

    At a gateway, start before forwarding. Without shared monotonic clocks
    the full round trip bounds the portion spent in transit. In a batch,
    add the time since this member was ready to return.
    """
    age = observation.get("ageMs")
    if age is not None:
        end = time.monotonic() if now is None else now
        age += math.ceil(max(0, end - since) * 1000)
    if max_age_ms is not None and (age is None or age > max_age_ms):
        raise BhmsError("STALE", "observation exceeds the requested age at response time",
                        field="maxAgeMs", bound=max_age_ms, may_have_acted=transaction,
                        retry="never" if transaction else None,
                        hint=("Check the instrument history. A sample may have been consumed. Do not repeat the read."
                              if transaction else "Check acquisition and transport delays."))
    result = {**observation, "ageMs": age}
    if validity_ms is not None and (age is None or age > validity_ms) and result.get("quality") == "valid":
        result["quality"] = "stale"
    return result
