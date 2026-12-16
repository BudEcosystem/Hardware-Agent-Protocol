"""Optional ranked device discovery, independent of the ID-ordered core list."""
from __future__ import annotations

import asyncio
import hmac
import re
import secrets
from typing import Any

from bhms.protocol import schema
from bhms.protocol.canonical import canonical
from bhms.protocol.errors import BhmsError
from bhms.protocol.registry import REGISTRY_EXTENSION
from bhms.protocol.stop_scope import STOP_SCOPE
from bhms.protocol.types import DevicesListFilter

CATALOG_EXTENSION = "io.bhms/catalog.v1"
CATALOG_METHOD = CATALOG_EXTENSION + "/search"


LOCAL_SEARCH_EXTENSIONS = (CATALOG_EXTENSION, REGISTRY_EXTENSION)


def local_extensions(extensions: dict[str, dict[str, Any]], epoch: str) -> dict[str, dict[str, Any]]:
    """Mark host-local extensions so clients can distinguish an older gateway's forwarded advertisements."""
    result = dict(extensions)
    for name in (*LOCAL_SEARCH_EXTENSIONS, STOP_SCOPE):
        if name in result:
            result[name] = {**result[name], "ownerEpoch": epoch}
    return result


def supports_catalog_search(peer: Any) -> bool:
    caps = getattr(peer, "capabilities", None)
    info = (getattr(caps, "extensions", None) or {}).get(CATALOG_EXTENSION)
    return isinstance(info, dict) and info.get("search") is True and info.get("ownerEpoch") == peer.epoch


def install_catalog_search(host: Any, *, gateway: bool = False) -> None:
    """Use the same status, visibility and principal-specific descriptions as devices/list."""
    from bhms.server.handlers import summary_matches, text_score

    secret = secrets.token_bytes(32)

    async def search(params: dict[str, Any], ctx: Any) -> dict[str, Any]:
        caller = host.auth.authenticate(ctx)
        schema.validate("DevicesListParams", params)
        filters = params.get("filter", {})
        if "text" not in filters:
            raise BhmsError("INVALID_ARGUMENT", "catalog search requires filter.text", field="filter.text",
                            hint="Supply filter.text or use devices/list for an unranked page.")
        text = filters["text"]
        rest = DevicesListFilter.model_validate({k: v for k, v in filters.items() if k != "text"})
        limit = min(params.get("limit", 100), host.rpc.max_page_size)
        # Bind the position to every matching ID, rank and description. A replacement,
        # insertion or removal must never silently skip a device during continuation.
        mac = hmac.new(secret, canonical([caller.id, filters]), "sha256")
        matches = []
        if caller.can_read:
            entries = list(host.catalog.after(None)) if gateway else sorted(host.devices.values(), key=lambda d: d.device_id)
            for i, entry in enumerate(entries):
                if i and i % 64 == 0:
                    await asyncio.sleep(0)
                status = host.router.status_of(entry) if gateway else entry.status
                summary = entry.upstream_summary if gateway else entry.summary(status)
                if not summary_matches(rest, summary, status):
                    continue
                score = text_score(text, summary, entry.device_id)
                if score:
                    if gateway:
                        summary = host.policy.summary(entry, caller, status)
                    mac.update(f"\n{score}:{summary['digest']}:{entry.device_id}".encode())
                    matches.append((-score, summary))
        # Input is in ID order. A stable sort gives code-point tie breaking.
        matches.sort(key=lambda item: item[0])

        def sign(index: int) -> str:
            tag = mac.copy()
            tag.update(f"\n{index}".encode())
            return f"c.{index}." + tag.digest()[:16].hex()

        start = 0
        if "cursor" in params:
            cursor = params["cursor"]
            match = re.fullmatch(r"c\.([1-9][0-9]{0,15})\.[a-f0-9]{32}", cursor)
            if not match or not hmac.compare_digest(cursor, sign(int(match[1]))):
                raise BhmsError("INVALID_ARGUMENT", "invalid or outdated catalog cursor", field="cursor",
                                hint="Restart without a cursor and keep the same filters on subsequent pages.")
            start = int(match[1])
        page: dict[str, Any] = {"devices": [s for _, s in matches[start:start + limit]]}
        if start + limit < len(matches):
            page["nextCursor"] = sign(start + limit)
        return page

    host.extension(CATALOG_EXTENSION, {"search": True}, {CATALOG_METHOD: search})
