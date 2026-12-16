"""Route media to the instrument that produced it, even when two devices use the same local ID."""
from __future__ import annotations

import base64
import hashlib
import math
import re
import time
import uuid
from collections import OrderedDict
from datetime import datetime
from typing import TYPE_CHECKING, Any

from bhms.protocol.errors import BhmsError

if TYPE_CHECKING:
    from bhms.gateway.gateway import Gateway
    from bhms.gateway.upstreams import Upstream
    from bhms.runtime.authority import Principal
    from bhms.runtime.operations import OperationRecord


def _missing() -> BhmsError:
    return BhmsError("INVALID_ARGUMENT", "unknown or expired blob", field="blobId",
                     hint="upload or re-capture the blob before reading")


def _invalid() -> BhmsError:
    return BhmsError("INTERNAL", "upstream blob failed integrity checks", field="blobId",
                     hint="discard the data and inspect its source")


def _digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def identity(up: Upstream) -> list[Any]:
    # The last authenticated peer remains known while a transport is reconnecting.
    return up.journal_identity


class GatewayMedia:
    """Bounded routing cache. Only action result references also live in the operation journal."""

    def __init__(self, gateway: Gateway):
        self.gateway = gateway
        self.routes: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def _remember(self, key: str, route: dict[str, Any]) -> None:
        self.routes[key] = route
        self.routes.move_to_end(key)
        while len(self.routes) > 4096:
            self.routes.popitem(last=False)

    def project(self, value: Any, up: Upstream, recipient: str | None, *, uploaded: bool = False,
                operation: OperationRecord | None = None) -> Any:
        """Make a private copy. Never replace a retained sample's original reference."""
        refs: dict[str, Any] = {}

        def visit(node: Any) -> Any:
            if isinstance(node, list):
                return [visit(item) for item in node]
            if not isinstance(node, dict):
                return node
            out = {k: visit(v) for k, v in node.items()}
            blob_id, mime = node.get("blobId"), node.get("mediaType")
            if not isinstance(blob_id, str) or not isinstance(mime, str):
                return out
            key = "gblob-" + (operation.id + "." if operation else "") + uuid.uuid4().hex
            out["blobId"] = key
            if not 1 <= len(blob_id) <= 128 or len(refs) >= 4096:
                return out
            expiry = time.time() + (self.gateway.blobs.default_ttl_ms or 300_000) / 1000
            if "expiresAt" in node:
                try:
                    expiry = datetime.fromisoformat(node["expiresAt"]).timestamp()
                except (TypeError, ValueError, OSError, OverflowError):
                    return out
            if not math.isfinite(expiry) or expiry <= time.time():
                return out
            refs[key] = {"namespace": up.name, "identity": identity(up), "recipient": recipient, "source": blob_id,
                         "mediaType": mime, "bytes": node.get("byteLength"), "digest": node.get("digest"),
                         "expires": expiry, "uploaded": uploaded}
            self._remember(key, refs[key])
            return out

        result = visit(value)
        if operation and refs:
            self.gateway.journal.mark_private(operation, media=refs)
        return result

    def operation_result(self, rec: OperationRecord, value: Any) -> Any:
        up = self.gateway.upstreams.get(rec.private.get("upstream"))
        if up is None or rec.private.get("upstreamEpoch") != up.epoch:
            return value
        return self.project(value, up, rec.principal, operation=rec)

    def _route(self, key: str, owner: Principal | None) -> tuple[dict[str, Any], Upstream]:
        route = self.routes.get(key)
        if route is None and key.startswith("gblob-op-") and "." in key:
            rec = self.gateway.journal.get(key[6:].partition(".")[0])
            if rec and rec.state == "completed":
                route = rec.private.get("media", {}).get(key)
        if route is None or route["expires"] <= time.time():
            self.routes.pop(key, None)
            raise _missing()
        if owner is not None and not owner.admin and route["recipient"] != owner.id:
            raise _missing()
        up = self.gateway.upstreams.get(route["namespace"])
        if up is None or not up.available or route["identity"] != identity(up):
            raise BhmsError("DEVICE_UNAVAILABLE", "the server that issued the blob is unavailable")
        return route, up

    def arguments(self, value: Any, up: Upstream, owner: Principal) -> Any:
        if isinstance(value, list):
            return [self.arguments(item, up, owner) for item in value]
        if not isinstance(value, dict):
            return value
        out = {}
        for k, v in value.items():
            if k == "blobId" and isinstance(v, str) and ("blobs" in up.capabilities or v.startswith("gblob-")):
                route, peer = self._route(v, owner)
                if peer is not up:
                    raise _missing()
                out[k] = route["source"]
            else:
                out[k] = self.arguments(v, up, owner)
        return out

    def upload(self, desc: dict[str, Any], up: Upstream, owner: str | None, raw: bytes, mime: str) -> dict[str, Any]:
        if desc.get("digest") != _digest(raw) or desc.get("byteLength") != len(raw) or desc.get("mediaType") != mime:
            raise _invalid()
        projected = self.project(desc, up, owner, uploaded=True)
        if projected.get("blobId") not in self.routes:
            raise _invalid()
        return projected

    async def read(self, key: str, owner: Principal | None, offset: int | None, length: int | None,
                   trace: dict[str, Any] | None = None) -> tuple[dict[str, Any], bytes]:
        route, up = self._route(key, owner)
        params: dict[str, Any] = {"blobId": route["source"]}
        if offset is not None:
            params["offset"] = offset
        if length is not None:
            params["length"] = length
        response = await up.call("blobs/read", params, trace=trace)
        current, peer = self._route(key, owner)
        if peer is not up or current != route:
            raise _missing()
        desc, encoded = response.get("blob"), response.get("dataBase64")
        if not isinstance(desc, dict) or not isinstance(encoded, str):
            raise _invalid()
        size, digest = desc.get("byteLength"), desc.get("digest")
        if (desc.get("blobId") != route["source"] or desc.get("mediaType") != route["mediaType"]
                or type(size) is not int or size < 0 or not isinstance(digest, str) or not re.fullmatch("sha256:[a-f0-9]{64}", digest)
                or route["bytes"] not in (None, size) or route["digest"] not in (None, digest)):
            raise _invalid()
        expected = min(size - (offset or 0), size if length is None else length)
        if not 0 <= expected <= self.gateway.blobs.max_bytes or len(encoded) != 4 * ((expected + 2) // 3):
            raise _invalid()
        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError:
            raise _invalid() from None
        if (len(data) != expected or base64.b64encode(data).decode("ascii") != encoded
                or (len(data) == size and _digest(data) != digest)):
            raise _invalid()
        self._remember(key, route)
        return {**desc, "blobId": key}, data

    async def delete(self, key: str, owner: Principal | None, trace: dict[str, Any] | None = None) -> bool:
        route, up = self._route(key, owner)
        if owner is not None and not owner.admin and not route["uploaded"]:
            raise BhmsError("UNAUTHORIZED", "only the blob creator or an admin may delete it")
        result = await up.call("blobs/delete", {"blobId": route["source"]}, trace=trace)
        self.routes.pop(key, None)
        return result.get("deleted") is True
