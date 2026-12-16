"""Optional, read-only ranked search of the local program registry."""
from __future__ import annotations

import asyncio
import hmac
import re
import secrets
from typing import Any

from bhms.protocol import schema
from bhms.protocol.canonical import canonical
from bhms.protocol.errors import BhmsError

REGISTRY_EXTENSION = "io.bhms/registry.v1"
SEARCH_METHOD = REGISTRY_EXTENSION + "/search"
_BATCH = 32


def supports_search(peer: Any) -> bool:
    caps = getattr(peer, "capabilities", None)
    info = (getattr(caps, "extensions", None) or {}).get(REGISTRY_EXTENSION)
    return bool(isinstance(info, dict) and info.get("search") is True and
                ("ownerEpoch" not in info or info["ownerEpoch"] == peer.epoch) and
                getattr(getattr(caps, "programs", None), "registry", False))


def install_search(host: Any) -> None:
    """Only the registry owner can search it. The gateway never forwards this method upstream."""
    from bhms.server.handlers import word_score

    secret = secrets.token_bytes(32)

    async def search(params: dict[str, Any], ctx: Any) -> dict[str, Any]:
        caller = host.auth.authenticate(ctx)
        if not caller.can_read:
            raise BhmsError("UNAUTHORIZED", "registry search needs the read scope",
                            hint="Ask the operator for read access to the registry.")
        schema.validate("ProgramsSearchParams", params)
        text = params["text"]
        limit = min(params.get("limit", 100), host.rpc.max_page_size)

        def sign(boundary: int, position: str) -> str:
            body = canonical([caller.id, text, boundary, position])
            return f"q.{boundary}.{position}." + hmac.digest(secret, body, "sha256")[:16].hex()

        # Registration is append-only. Pin the upper rowid and the last rank so inserts
        # cannot move an existing result from one side of a page boundary to the other.
        boundary, after = host.store.program_boundary(), ""
        if "cursor" in params:
            cursor = params["cursor"]
            match = re.fullmatch(r"q\.([0-9]{1,19})\.([0-9]{3}[a-f0-9]{64})\.[a-f0-9]{32}", cursor)
            if not match or not hmac.compare_digest(cursor, sign(int(match[1]), match[2])):
                raise BhmsError("INVALID_ARGUMENT", "invalid or foreign registry search cursor", field="cursor",
                                hint="Restart the search without a cursor, then use nextCursor with the same text.")
            boundary, after = int(match[1]), match[2]

        best: list[tuple[str, dict[str, Any]]] = []
        row = 0
        while row < boundary:
            batch = host.store.program_info_batch(row, boundary, _BATCH)
            if not batch:
                break
            for row, info in batch:
                score = word_score(text, (info["name"], info["description"]))
                if score:
                    rank = f"{200 - score:03d}" + info["digest"][7:]
                    if rank > after:
                        best.append((rank, info))
            if len(best) > limit + 1:
                best.sort(key=lambda entry: entry[0])
                del best[limit + 1:]
            if row < boundary:
                await asyncio.sleep(0)
        best.sort(key=lambda entry: entry[0])
        result: dict[str, Any] = {"programs": [item for _, item in best[:limit]]}
        if len(best) > limit:
            result["nextCursor"] = sign(boundary, best[limit - 1][0])
        return result

    host.extension(REGISTRY_EXTENSION, {"search": True}, {SEARCH_METHOD: search})
