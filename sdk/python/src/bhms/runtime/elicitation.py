"""MCP 2.0-aligned Stateless Elicitation & Multi Round-Trip Requests (MRTR) for BHMS v0.4.

Preserves ``BHMS-TRN-001`` (servers never send reverse JSON-RPC requests). Instead, a server
returns ``resultType: "input_required"`` carrying a signed, expiring ``requestState`` token
and either:

* **Form Mode (``mode="form"``):** A bounded JSON Schema prompt rendered by the host UI for
  human confirmations, wiring verification, or hazardous sign-off. Explicitly forbids asking
  for long-lived secrets/passwords/tokens.
* **URL Mode (``mode="url"``):** An out-of-band operator URL (e.g. WebAuthn/Passkey or OAuth
  consent page) so credentials never enter LLM context.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import iso, now_ns
from bhms.server.validation import ArgumentValidator

ELICITATION_META_KEY = "io.bhms.elicitation.v1/response"
_FORBIDDEN_CREDENTIAL_TOKENS = frozenset({
    "password", "passwd", "passphrase", "secret", "apikey", "accesstoken", "refreshtoken",
    "authtoken", "bearertoken", "bearer", "token", "privatekey", "clientsecret", "creditcard", "cvv", "ssn",
})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _normalize_field_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _check_forbidden_schema(schema: Any, path: str = "schema") -> None:
    if not isinstance(schema, dict):
        return
    props = schema.get("properties")
    if isinstance(props, dict):
        for k, sub in props.items():
            norm = _normalize_field_name(str(k))
            if norm in _FORBIDDEN_CREDENTIAL_TOKENS or any(
                norm.endswith(suf) for suf in ("password", "passwd", "secret", "apikey", "privatekey", "token")
            ):
                raise BhmsError(
                    "INVALID_ARGUMENT",
                    f"form elicitation must not request sensitive credential field {k!r}; use mode='url' instead",
                    field=f"{path}.properties.{k}",
                )
            _check_forbidden_schema(sub, f"{path}.properties.{k}")
    items = schema.get("items")
    if isinstance(items, dict):
        _check_forbidden_schema(items, f"{path}.items")
    for comb in ("allOf", "anyOf", "oneOf"):
        seq = schema.get(comb)
        if isinstance(seq, list):
            for idx, sub in enumerate(seq):
                _check_forbidden_schema(sub, f"{path}.{comb}[{idx}]")


def _valid_elicitation_url(url: str | None) -> bool:
    if not isinstance(url, str) or not url:
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and host in _LOOPBACK_HOSTS


@dataclass
class PendingElicitation:
    elicitation_id: str
    mode: str  # "form" | "url"
    prompt: str
    principal_id: str
    schema: dict[str, Any] | None
    url: str | None
    expires_mono_ns: int
    expires_at: str
    context: dict[str, Any]
    canceled: bool = False
    completed: bool = False
    response: dict[str, Any] | None = None


class ElicitationManager:
    """Issues HMAC-signed stateless ``requestState`` challenges and validates MRTR user responses."""

    def __init__(self, *, secret_key: bytes | None = None, default_ttl_ms: int = 120_000) -> None:
        self._key = secret_key or secrets.token_bytes(32)
        self.default_ttl_ms = default_ttl_ms
        self._pending: dict[str, PendingElicitation] = {}

    @property
    def capability(self) -> dict[str, Any]:
        return {"modes": ["form", "url"], "defaultTtlMs": self.default_ttl_ms}

    def _sign(self, payload_b: bytes) -> str:
        sig = hmac.new(self._key, payload_b, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(payload_b).decode("ascii") + "." + base64.urlsafe_b64encode(sig).decode("ascii")

    def _verify(self, token: str) -> dict[str, Any]:
        if "." not in token:
            raise BhmsError("INVALID_ARGUMENT", "malformed elicitation requestState", field="requestState")
        body_s, sig_s = token.rsplit(".", 1)
        try:
            body_b = base64.urlsafe_b64decode(body_s.encode("ascii"))
            got_sig = base64.urlsafe_b64decode(sig_s.encode("ascii"))
        except Exception:
            raise BhmsError("INVALID_ARGUMENT", "invalid base64 in requestState", field="requestState") from None
        expected = hmac.new(self._key, body_b, hashlib.sha256).digest()
        if not hmac.compare_digest(got_sig, expected):
            raise BhmsError("UNAUTHORIZED", "elicitation requestState signature invalid", field="requestState")
        return json.loads(body_b.decode("utf-8"))

    def _prune(self) -> None:
        now = time.monotonic_ns()
        expired = [eid for eid, p in self._pending.items() if p.completed or p.canceled or now >= p.expires_mono_ns]
        # Keep recently completed/canceled IDs only if under cap; always drop expired ones after grace window.
        for eid in expired:
            p = self._pending[eid]
            if now >= p.expires_mono_ns or len(self._pending) > 1024:
                self._pending.pop(eid, None)

    def create(
        self,
        *,
        mode: str,
        prompt: str,
        principal_id: str,
        schema: dict[str, Any] | None = None,
        url: str | None = None,
        ttl_ms: int | None = None,
        context: dict[str, Any] | None = None,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        """Build a BHMS ``resultType: "input_required"`` payload for Form or URL elicitation."""
        self._prune()
        if mode not in ("form", "url"):
            raise BhmsError("INVALID_ARGUMENT", f"unsupported elicitation mode {mode!r}", field="mode")
        if mode == "form":
            if not isinstance(schema, dict):
                raise BhmsError("INVALID_ARGUMENT", "form elicitation requires a JSON Schema", field="schema")
            _check_forbidden_schema(schema)
        if mode == "url" and not _valid_elicitation_url(url):
            raise BhmsError("INVALID_ARGUMENT", "url elicitation requires an https:// or loopback http:// URL", field="url")

        ttl = max(1000, int(ttl_ms or self.default_ttl_ms))
        eid = f"elc-{secrets.token_hex(8)}"
        exp_mono = time.monotonic_ns() + ttl * 1_000_000
        exp_iso = iso(now_ns() + ttl * 1_000_000)
        pending = PendingElicitation(
            elicitation_id=eid,
            mode=mode,
            prompt=prompt,
            principal_id=principal_id,
            schema=schema,
            url=url,
            expires_mono_ns=exp_mono,
            expires_at=exp_iso,
            context=dict(context or {}),
        )
        self._pending[eid] = pending
        token = self._sign(json.dumps({"eid": eid, "principal": principal_id, "exp": exp_mono}, separators=(",", ":")).encode())
        elic: dict[str, Any] = {
            "elicitationId": eid,
            "mode": mode,
            "requestState": token,
            "prompt": prompt,
            "expiresAt": exp_iso,
        }
        if schema is not None:
            elic["schema"] = schema
        if url is not None:
            elic["url"] = url
        out: dict[str, Any] = {"resultType": "input_required", "elicitation": elic}
        if operation_id is not None:
            out["operation"] = {
                "operationId": operation_id,
                "state": "awaiting_input",
                "expiresAt": exp_iso,
            }
        return out

    def extract_response(self, ctx_params: dict[str, Any] | None, principal_id: str) -> tuple[PendingElicitation, dict[str, Any]] | None:
        """If the request carries a valid ``_meta["io.bhms.elicitation.v1/response"]``, validate and consume it."""
        if not isinstance(ctx_params, dict):
            return None
        meta = ctx_params.get("_meta")
        if not isinstance(meta, dict) or ELICITATION_META_KEY not in meta:
            return None
        resp = meta[ELICITATION_META_KEY]
        if not isinstance(resp, dict) or not isinstance(resp.get("requestState"), str):
            raise BhmsError("INVALID_ARGUMENT", "elicitation response must include requestState", field="requestState")
        claims = self._verify(resp["requestState"])
        eid = claims.get("eid")
        pending = self._pending.get(eid)
        if pending is None:
            raise BhmsError("STALE", "elicitation requestState is unknown or already consumed", field="requestState")
        if pending.canceled:
            raise BhmsError("STALE", "elicitation was canceled by stop", field="requestState")
        if pending.completed:
            raise BhmsError("STALE", "elicitation requestState was already used", field="requestState")
        if pending.principal_id != principal_id:
            raise BhmsError("UNAUTHORIZED", "elicitation response principal does not match requester")
        if time.monotonic_ns() >= pending.expires_mono_ns:
            pending.canceled = True
            raise BhmsError("DEADLINE_EXCEEDED", "elicitation expired without user response", may_have_acted=False)
        action = resp.get("action", "accept")
        if action not in ("accept", "decline", "cancel"):
            raise BhmsError("INVALID_ARGUMENT", f"unsupported elicitation action {action!r}", field="action",
                            bound=["accept", "decline", "cancel"])
        if action in ("decline", "cancel"):
            pending.canceled = True
            raise BhmsError("PRECONDITION_FAILED", f"user {action}d elicitation: {pending.prompt[:120]}",
                            may_have_acted=False, hint="do not retry without user consent")
        raw_data = resp.get("data") if "data" in resp else resp.get("content")
        data = raw_data if isinstance(raw_data, dict) else {}
        if pending.mode == "form" and pending.schema is not None:
            ArgumentValidator(pending.schema).admit(data)
        pending.completed = True
        pending.response = dict(data)
        return pending, dict(data)

    def cancel_all_for(self, *, device_id: str | None = None) -> int:
        """Immediately cancel pending elicitations when ``stop`` fires (BHMS-ELC-001)."""
        n = 0
        for p in self._pending.values():
            if p.completed or p.canceled:
                continue
            if device_id is None or p.context.get("deviceId") == device_id:
                p.canceled = True
                n += 1
        return n


__all__ = ["ELICITATION_META_KEY", "ElicitationManager", "PendingElicitation"]
