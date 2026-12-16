"""Optional connection lifetime for a single stream. Capability is local to the serving RPC host."""
from __future__ import annotations

from typing import Any

STREAM_EXTENSION = "io.bhms/streams.v1"


def supports_disconnect(extensions: dict[str, Any] | None, epoch: str | None) -> bool:
    info = (extensions or {}).get(STREAM_EXTENSION)
    return bool(epoch and isinstance(info, dict) and info.get("ownerEpoch") == epoch
                and info.get("closeOnDisconnect") is True)
