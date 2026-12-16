"""Read-only recovery by caller key. A miss is never evidence that nothing happened."""
from __future__ import annotations

import re
from typing import Any

from bhms.protocol.errors import BhmsError

LOOKUP_EXTENSION = "io.bhms/operations.v1"
LOOKUP_METHOD = LOOKUP_EXTENSION + "/lookup"
JOURNAL_METHODS = frozenset({"actions/invoke", "programs/run", "operations/get", "operations/wait",
                              "operations/cancel", "operations/resolve"})


def identity_for(server: Any, method: str) -> dict[str, str] | None:
    """The last discovered journal. This assertion cannot convey authority."""
    if method not in JOURNAL_METHODS or server is None or server.principal is None:
        return None
    info = (server.capabilities.extensions or {}).get(LOOKUP_EXTENSION)
    if not isinstance(info, dict) or info.get("bindIdentity") is not True:
        return None
    return {"serverName": server.server_info.name, "epoch": server.epoch, "principalId": server.principal.id}


def check_identity(pin: Any, name: str, epoch: str, principal: str | None) -> None:
    if not isinstance(pin, dict) or not principal or pin.get("principalId") != principal:
        raise BhmsError("UNAUTHORIZED", "the original journal principal is required", field="principalId",
                        hint="Check the original account before acting.")
    if pin.get("epoch") != epoch or pin.get("serverName") != name:
        raise BhmsError("STALE", "the journal identity changed", hint="Check the original server before acting.")


def install_lookup(host: Any, name: str) -> None:
    """Install locally on both servers and gateways. Never proxy the downstream principal."""
    async def lookup(params: dict[str, Any], ctx: Any) -> dict[str, Any]:
        caller = host.auth.authenticate(ctx)
        if set(params) - {"_meta", "serverName", "epoch", "principalId", "operationKey", "requestDigest"}:
            raise BhmsError("INVALID_ARGUMENT", "unexpected lookup parameter")
        key = params.get("operationKey")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._:~-]{1,128}", key):
            raise BhmsError("INVALID_ARGUMENT", "invalid operation key", field="operationKey")
        digest = params.get("requestDigest")
        if "requestDigest" in params and (not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
            raise BhmsError("INVALID_ARGUMENT", "invalid intent digest", field="requestDigest")
        check_identity(params, name, host.store.epoch, caller.id)
        # Even an administrator can have a key in common with another principal.
        rec = host.journal.lookup_key(caller.id, key)
        if rec is None or not host.journal.observable(rec):
            return {"found": False}
        op = host.journal.view(rec, history=True)
        if digest and op["requestDigest"] != digest:
            raise BhmsError("KEY_CONFLICT", "the key names another intent", field="operationKey",
                            operation_id=rec.id, hint="inspect the original operation before acting")
        return {"found": True, "operation": op}

    host.extension(LOOKUP_EXTENSION, {"lookup": True, "bindIdentity": True}, {LOOKUP_METHOD: lookup})
