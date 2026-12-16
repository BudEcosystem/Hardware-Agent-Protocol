"""Principals, scopes and policy (spec/bhms/07-leases-and-authority.md §7.4, 13-security.md).

A :class:`Principal` is what the transport established (BHMS-AUTH-001, BHMS-SEC-001) plus the scopes a
:class:`Policy` grants it. Nothing in a request — arguments, ``_meta``, ``clientInfo``, device text — can change either.

Scope checks follow §7.4: ``read``; ``invoke:<deviceGlob>/<actionGlob>`` (split at the last ``/``) or
``invoke:cap:<capabilityGlob>``, where a hazardous action is granted only by a literal action name or ``admin``
(BHMS-AUTH-003); ``lease``; ``stop`` / ``stop:<deviceGlob>``; ``programs:run``; ``programs:register``; ``admin``.
``*`` matches any sequence of characters (and nothing else is special).

:class:`Policy` maps transport peers to principals:

* stdio — the parent process is the only principal (``stdio``, scopes ``admin``; BHMS-SEC-003);
* Unix socket — a principal whose ``uids`` lists the peer uid; otherwise, with ``trust_same_uid`` (default), a peer
  with the server's own uid is ``uid:<n>`` with ``admin``;
* WebSocket — the bearer token, compared in constant time against stored ``sha256`` digests only (BHMS-SEC-002);
* TCP, and a loopback WebSocket whose upgrade carried no ``Authorization`` header — the request credential carrier
  ``_meta["bhms/authorization"] = "Bearer <token>"`` of each request (BHMS-SEC-005); without it the request has no
  principal (requests other than ``server/discover`` are refused, BHMS-SEC-001);
* stdio — a request that carries ``bhms/authorization`` is the token's principal instead of the parent's.

The carrier is refused where the transport already identifies the caller (a Unix peer credential, an HTTP or WebSocket
``Authorization`` header): two credentials on one request are ambiguous (BHMS-SEC-006). It is never logged or echoed
(BHMS-SEC-002).

A policy document is the ``GatewayPolicy`` of the schema (``{"principals": {name: {tokens?, uids?, scopes, bounds?}}}``);
``bounds`` narrow numeric/enumerated arguments per ``"<deviceId>/<action>"`` (BHMS-AUTH-010).

Example::

    policy = Policy.from_document({"principals": {
        "agent": {"tokens": [token_digest("s3cret")], "scopes": ["read", "invoke:stage-*/move_to"],
                  "bounds": {"stage-z/move_to": {"target": {"maximum": 100}}}},
        "operator": {"uids": [1000], "scopes": ["admin"]}}})

Thread-safety: immutable after construction.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from bhms.protocol import types
from bhms.protocol.errors import BhmsError
from bhms.runtime.budgets import Budget
from bhms.transport.base import Peer


@lru_cache(maxsize=1024)
def _glob(pattern: str) -> re.Pattern[str]:
    return re.compile("^" + ".*".join(re.escape(part) for part in pattern.split("*")) + "$")


def glob_match(pattern: str, text: str) -> bool:
    """``*`` matches any sequence of characters; everything else is literal (§7.4)."""
    return bool(_glob(pattern).match(text))


def agent_scopes(*device_globs: str) -> tuple[str, ...]:
    """The default scopes of an AI-agent principal over the devices that match ``device_globs`` (``"bench/*"``,
    ``"pump/pump-1"``): ``read``, ``lease``, and for each glob ``invoke:<glob>/*`` and ``stop:<glob>``.

    ``stop`` on its own devices is part of the default on purpose: when something goes wrong, stopping is the one safe
    thing an agent can do, and an agent that may start motion but not stop it is left with nothing (Task 11, S5). It can
    stop no other device, it is not ``admin``, and hazardous actions still need a scope that names the action literally
    (BHMS-AUTH-003): add ``invoke:<device>/<action>`` for each one the agent is meant to use. Use the result as the
    ``scopes`` of a ``Policy``/gateway principal.
    """
    if not device_globs:
        raise ValueError("agent_scopes needs at least one device glob, for example agent_scopes('bench/*')")
    scopes = ["read", "lease"]
    for glob in device_globs:
        scopes += [f"invoke:{glob}/*", f"stop:{glob}"]
    return tuple(scopes)


def token_digest(token: str) -> str:
    """The stored form of a bearer token (BHMS-SEC-002): ``"sha256:" + hex``."""
    return "sha256:" + hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Principal:
    """An authenticated caller and its effective scopes."""

    id: str
    scopes: tuple[str, ...]
    bounds: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    gateway: bool = False
    budgets: tuple[Budget, ...] = ()

    def wire(self) -> dict[str, Any]:
        return {"id": self.id, "scopes": list(self.scopes)}

    def can_run_program(self, program_digest: str) -> bool:
        """Whether a scope lets this principal run the program ``program_digest``: ``programs:run`` (each step then needs its
        own ``invoke`` scope, BHMS-PRG-006) or the program-scoped grant ``programs:run:<digest>`` (BHMS-PRG-023)."""
        return self.has("programs:run") or f"programs:run:{program_digest}" in self.scopes

    def program_grant(self, program_digest: str) -> bool:
        """Whether this principal holds the program-scoped grant for ``program_digest``: a run of exactly that program is
        authorized for its steps without ``invoke`` scopes on them (BHMS-PRG-023)."""
        return f"programs:run:{program_digest}" in self.scopes

    @property
    def admin(self) -> bool:
        return "admin" in self.scopes

    def has(self, scope: str) -> bool:
        return self.admin or scope in self.scopes

    @property
    def can_read(self) -> bool:
        return self.has("read")

    @property
    def can_blob_write(self) -> bool:
        """Whether this principal may write blobs (``blobs:write``, any ``invoke:*`` scope, or ``admin``; §16.2)."""
        return self.admin or "blobs:write" in self.scopes or any(s.startswith("invoke:") for s in self.scopes)

    def can_write_stream(self, device_id: str, source: str) -> bool:
        """Check the sink grant independently of blob storage, device visibility and leases (§16)."""
        return self.has("streams:write") or self.can_invoke(device_id, source, ())

    @property
    def can_resolve(self) -> bool:
        """Whether this principal may invoke ``operations/resolve`` (``operations:resolve`` or ``admin``)."""
        return self.admin or "operations:resolve" in self.scopes

    @property
    def operations_all(self) -> bool:
        """Whether the principal sees every principal's operations (``admin`` or ``operations:read``, §7.4)."""
        return self.admin or "operations:read" in self.scopes

    def can_invoke(self, device_id: str, name: str, capabilities: tuple[str, ...] | list[str],
                   hazardous: bool = False) -> bool:
        """Whether an ``invoke`` scope covers ``<device_id>/<name>`` (an action, or a property for fresh
        ``transaction`` reads, BHMS-AUTH-012)."""
        if self.admin:
            return True
        for scope in self.scopes:
            if not scope.startswith("invoke:"):
                continue
            pattern = scope[len("invoke:"):]
            if pattern.startswith("cap:"):
                if not hazardous and any(glob_match(pattern[4:], cap) for cap in capabilities):
                    return True
                continue
            device_glob, sep, action_glob = pattern.rpartition("/")
            if not sep:
                continue
            if hazardous and "*" in action_glob:
                continue  # BHMS-AUTH-003: hazardous actions need a literal action name
            if glob_match(device_glob, device_id) and glob_match(action_glob, name):
                return True
        return False

    @property
    def may_stop_any(self) -> bool:
        """Whether any stop scope is granted (``stop``, ``stop:<glob>`` or ``admin``)."""
        return self.admin or any(s == "stop" or s.startswith("stop:") for s in self.scopes)

    def can_stop(self, device_id: str) -> bool:
        if self.admin or "stop" in self.scopes:
            return True
        return any(s.startswith("stop:") and glob_match(s[5:], device_id) for s in self.scopes)

    def bounds_for(self, device_id: str, action: str) -> dict[str, dict[str, Any]] | None:
        return self.bounds.get(f"{device_id}/{action}")


STDIO_PRINCIPAL = Principal("stdio", ("admin",))


@dataclass(frozen=True)
class _Entry:
    name: str
    token_digests: tuple[str, ...]
    uids: tuple[int, ...]
    principal: Principal
    cert_fingerprints: tuple[str, ...] = ()


class Policy:
    """Maps a transport :class:`~bhms.transport.base.Peer` to a :class:`Principal`; see the module docstring.

    Args:
        principals: ``{name: {"tokens"?: [sha256 digests], "uids"?: [int], "certFingerprints"?: [sha256:...],
            "scopes": [...], "bounds"?: {...}, "gateway"?: bool}}``.
        trust_same_uid: grant ``admin`` to Unix peers running as the server's uid that no entry names.
        stdio_scopes: scopes of the stdio parent.
        oauth_verifier: optional callable ``(token: str) -> Principal | None`` for OAuth 2.1 / JWT bearer verification.
    """

    def __init__(self, principals: dict[str, dict[str, Any]] | None = None, *, trust_same_uid: bool = True,
                 stdio_scopes: tuple[str, ...] = ("admin",),
                 oauth_verifier: Callable[[str], Principal | None] | None = None) -> None:
        entries = []
        for name, spec in sorted((principals or {}).items()):
            gateway = bool(spec.get("gateway", False))
            cert_fps = tuple(str(fp).lower() for fp in (spec.get("certFingerprints") or spec.get("cert_fingerprints") or ()))
            body = {k: v for k, v in spec.items() if k not in ("gateway", "certFingerprints", "cert_fingerprints")}
            # Allow extension scopes such as blobs:write or discovery:* while keeping PolicyPrincipal checks
            raw_scopes = list(body.get("scopes") or ())
            extra_scopes = [s for s in raw_scopes if s == "blobs:write" or s.startswith(("io.bhms.", "provisioning:", "discovery:"))]
            if extra_scopes:
                body = {**body, "scopes": [s for s in raw_scopes if s not in extra_scopes] or ["read"]}
            parsed = types.PolicyPrincipal.model_validate(body)
            final_scopes = tuple(raw_scopes) if extra_scopes else tuple(parsed.scopes)
            bounds = {key: {member: types.to_wire(bound) for member, bound in members.items()}
                      for key, members in (parsed.bounds or {}).items()}
            budgets = tuple(Budget.from_wire(types.to_wire(b)) for b in parsed.budgets or ())
            entries.append(_Entry(name, tuple(parsed.tokens or ()), tuple(parsed.uids or ()),
                                  Principal(name, final_scopes, bounds, gateway, budgets), cert_fps))
        self._entries = tuple(entries)
        self.trust_same_uid = trust_same_uid
        self.stdio = Principal("stdio", stdio_scopes, gateway=True)  # a launching gateway may use g- keys (OPS-037)
        self.oauth_verifier = oauth_verifier

    @classmethod
    def from_document(cls, document: dict[str, Any], **kw: Any) -> Policy:
        """Build from a ``GatewayPolicy`` document (validated against the schema)."""
        types.GatewayPolicy.model_validate({"principals": {
            n: {k: v for k, v in p.items() if k != "gateway"} for n, p in document.get("principals", {}).items()}})
        return cls(document.get("principals", {}), **kw)

    @classmethod
    def with_token(cls, token: str, *, scopes: tuple[str, ...] = ("admin",), name: str = "token") -> Policy:
        """A policy with one bearer-token principal (plus stdio and same-uid defaults)."""
        return cls({name: {"tokens": [token_digest(token)], "scopes": list(scopes)}})

    @property
    def principals(self) -> tuple[Principal, ...]:
        return tuple(e.principal for e in self._entries)

    def authority_capability(self) -> dict[str, bool] | None:
        """``capabilities.authority`` (conformance profile ``authority``): present when the policy defines more than one
        principal, any principal that is not an administrator, or any budget; ``None`` for a single-principal server.
        ``budgets: true`` when any principal has a budget (7.4.1; shown to 2026-11-15 requests only). It names no
        principal: a caller learns nothing about how many principals exist."""
        entries = self.principals
        budgets = any(p.budgets for p in entries)
        if len(entries) > 1 or any("admin" not in p.scopes for p in entries) or budgets:
            return {"budgets": True} if budgets else {}
        return None

    def by_token(self, token: str | None) -> Principal | None:
        """The principal holding ``token`` (constant-time comparison of digests, BHMS-SEC-002; then optional OAuth 2.1)."""
        if not token:
            return None
        presented = token_digest(token)
        found = None
        for entry in self._entries:
            for stored in entry.token_digests:
                if hmac.compare_digest(stored, presented):
                    found = entry.principal
        if found is None and self.oauth_verifier is not None:
            found = self.oauth_verifier(token)
        return found

    def by_cert_fingerprint(self, fingerprint: str | None) -> Principal | None:
        """The principal bound to a verified mTLS client certificate SHA-256 fingerprint."""
        if not fingerprint:
            return None
        target = fingerprint.lower()
        found = None
        for entry in self._entries:
            for stored in entry.cert_fingerprints:
                if hmac.compare_digest(stored, target):
                    found = entry.principal
        return found

    def resolve(self, peer: Peer) -> Principal | None:
        """The principal of ``peer``, or None when the peer carries no valid credential."""
        if peer.kind == "stdio":
            return self.stdio
        if peer.kind == "unix" and peer.uid is not None:
            for entry in self._entries:
                if peer.uid in entry.uids:
                    return entry.principal
            if self.trust_same_uid and peer.uid == os.getuid():
                return Principal(f"uid:{peer.uid}", ("admin",))
            return None
        if peer.kind in ("ws", "http", "tcp"):
            if peer.token is not None:
                return self.by_token(peer.token)
            if peer.cert_fingerprint is not None:
                return self.by_cert_fingerprint(peer.cert_fingerprint)
        return None

    def check_bounds(self, describe: Any, *, allow_unknown: bool = False) -> None:
        """Reject bounds that would widen a device bound (BHMS-SEC-011); ``describe(device_id)`` returns a
        description or None. Bounds for unknown devices/actions are rejected too, unless ``allow_unknown`` (a gateway
        whose upstream has not been described yet; the effective envelope is an intersection, so it never widens)."""
        from bhms.server.validation import effective_bounds

        for principal in self.principals:
            for key, members in principal.bounds.items():
                device_id, _, action = key.rpartition("/")
                desc = describe(device_id)
                if desc is None and allow_unknown:
                    continue
                if desc is None or action not in desc["actions"]:
                    raise ValueError(f"policy bounds for {principal.id!r} name unknown action {key!r}")
                schema = desc["actions"][action]["input"].get("properties", {})
                for member, bound in members.items():
                    node = schema.get(member)
                    if node is None:
                        raise ValueError(f"policy bounds for {principal.id!r}: {key} has no argument {member!r}")
                    for keyword in ("minimum", "maximum"):
                        if keyword in bound and keyword in node:
                            wider = bound[keyword] < node[keyword] if keyword == "minimum" else \
                                bound[keyword] > node[keyword]
                            if wider:
                                raise ValueError(f"policy bound {key}.{member}.{keyword}={bound[keyword]} widens the "
                                                 f"device bound {node[keyword]} (BHMS-SEC-011)")
                    if "enum" in bound and "enum" in node and not set(map(repr, bound["enum"])) <= \
                            set(map(repr, node["enum"])):
                        raise ValueError(f"policy bound {key}.{member}.enum widens the device enum (BHMS-SEC-011)")
                    effective_bounds(node, bound)  # validates the shape


CARRIER = "bhms/authorization"
CARRIER_TRANSPORTS = ("tcp", "stdio", "ws")
"""Transports on which the request credential carrier is honoured (BHMS-SEC-005): ``ws`` only when its upgrade carried no
``Authorization`` header."""


def carried_token(ctx: Any) -> str | None:
    """The bearer token of the request credential carrier ``_meta["bhms/authorization"]`` (``"Bearer <token>"``), or None."""
    params = getattr(ctx, "params", None)
    meta = params.get("_meta") if isinstance(params, dict) else None
    value = meta.get(CARRIER) if isinstance(meta, dict) else None
    if not isinstance(value, str) or not value.startswith("Bearer "):
        return None
    return value[len("Bearer "):] or None


def carrier_refusal(peer: Peer) -> BhmsError | None:
    """The refusal of a carrier sent where the transport already identifies the caller (BHMS-SEC-006), else None."""
    if peer.cert_fingerprint is not None:
        return BhmsError("UNAUTHORIZED", "this connection is already identified by an mTLS client certificate; a request "
                         "must not carry a second credential in _meta[\"bhms/authorization\"]",
                         hint="drop _meta[\"bhms/authorization\"] on mTLS connections (BHMS-SEC-006)")
    if peer.kind in CARRIER_TRANSPORTS and not (peer.kind == "ws" and peer.token is not None):
        return None
    how = {"unix": "the Unix peer credential", "http": "the Authorization header",
           "ws": "the Authorization header of the WebSocket upgrade"}.get(peer.kind, "the transport")
    return BhmsError("UNAUTHORIZED", f"this connection is already identified by {how}; a request must not carry a second "
                     "credential in _meta[\"bhms/authorization\"]",
                     hint="drop _meta[\"bhms/authorization\"] on this transport (BHMS-SEC-006)")


def check_budgets(policy: Policy, describe: Callable[[str], dict[str, Any] | None], devices: Iterable[str], *,
                  allow_unknown: bool = False) -> None:
    """Reject a budget that names an action whose quantity it cannot measure (BHMS-AUTH-031): its JSON Pointer must name a
    numeric argument whose ``x-bhms-unit`` converts to the budget's unit, for every served action the budget's pattern
    matches. ``describe(device_id)`` returns a description or None; ``devices`` are the served device ids. With
    ``allow_unknown`` (a gateway whose upstreams are not all described yet) an undescribed device is skipped; admission
    refuses such an action later rather than leave it unlimited."""
    for principal in policy.principals:
        for budget in principal.budgets:
            for device_id in devices:
                desc = describe(device_id)
                if desc is None:
                    if allow_unknown:
                        continue
                    raise ValueError(f"policy budget {budget.id!r} of {principal.id!r}: {device_id} has no description")
                for action, spec in desc["actions"].items():
                    if budget.matches(device_id, action) and budget.declared_unit(spec["input"]) is None:
                        raise ValueError(f"policy budget {budget.id!r} of {principal.id!r} names {device_id}/{action}, "
                                         f"but {budget.quantity} is not a numeric argument of it in a unit convertible "
                                         f"to {budget.unit} (BHMS-AUTH-031)")


class Authenticator:
    """Resolves the principal of each request from the *current* policy (BHMS-SEC-001) and caches it per connection.

    A server and a gateway both own one: ``authenticate(ctx)`` is what every handler calls first; ``reset()`` drops the
    cache when the policy changes so that new requests follow it at once (BHMS-SEC-012). A request that carries the
    credential carrier (BHMS-SEC-005) is resolved from its token, never from the cache: requests are stateless.
    """

    def __init__(self, policy: Callable[[], Policy]) -> None:
        self._policy = policy
        self._principals: weakref.WeakKeyDictionary[Any, Principal | None] = weakref.WeakKeyDictionary()

    def principal_of(self, ctx: Any) -> Principal | None:
        """The principal of the request ``ctx`` (None when it carries no valid credential). Raises ``UNAUTHORIZED`` for a
        carrier on a transport that already identifies the caller (BHMS-SEC-006)."""
        token = carried_token(ctx)
        if token is not None:
            refused = carrier_refusal(ctx.peer)
            if refused is not None:
                raise refused
            return self._policy().by_token(token)
        session = ctx.session
        if session in self._principals:
            return self._principals[session]
        found = self._policy().resolve(ctx.peer)
        self._principals[session] = found
        return found

    def authenticate(self, ctx: Any) -> Principal:
        """The request's principal, or ``UNAUTHORIZED`` when the transport carries no valid credential."""
        found = self.principal_of(ctx)
        if found is None:
            carried = carried_token(ctx) is not None
            raise BhmsError("UNAUTHORIZED", "the request's bhms/authorization token is not valid" if carried else
                            "this connection carries no valid credential",
                            hint="connect over stdio or a permitted Unix socket, or present a bearer token: the "
                                 "Authorization header (WebSocket, HTTP) or _meta[\"bhms/authorization\"] = \"Bearer "
                                 "<token>\" (TCP, BHMS-SEC-005)")
        return found

    def reset(self) -> None:
        self._principals.clear()


__all__ = ["CARRIER", "STDIO_PRINCIPAL", "Authenticator", "Policy", "Principal", "carried_token", "check_budgets", "glob_match",
           "token_digest"]
