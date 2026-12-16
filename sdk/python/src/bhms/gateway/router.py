"""Request routing of the gateway: one handler per BHMS method (spec/bhms/06-operations.md §6.5, 07-leases-and-authority.md).

Admission order for ``actions/invoke`` — the spec's §6.5 with the gateway's additions, and the reason for each:

1. the dispatcher validated ``_meta`` and the params shape, and the transport authenticated the principal;
2. **the gateway's own key lookup** ``(principal, operationKey)`` — before any policy or scope check (BHMS-OPS-033,
   BHMS-AUTH-014): a retry of an admitted request returns the original operation even after its scope was revoked, its
   lease expired or the description changed; a different intent under the same key is ``KEY_CONFLICT``;
3. resolve ``ns/device`` and the action; 4. authorize (``invoke:`` scope, hazardous rule, non-empty envelope);
5. pin check against the description *served to this principal* (narrowed bounds change its digest);
6. validate the arguments against the device's schema, then the principal's narrowed envelope (``OUT_OF_RANGE`` with the
   effective bound, rule ``bounds:<member>``);
7. lease check on the gateway lease; the upstream's own lease id is forwarded (BHMS-LSE-011);
8. reachability (``DEVICE_UNAVAILABLE`` while the upstream is down or stalled), unresolved ``unknown`` operations on
   the same resources (``STALE``, BHMS-OPS-042) and a writable journal (BHMS-AUTH-025);
9. forward with the deterministic upstream key (:func:`~bhms.gateway.journal.upstream_key`).

A refusal at any step, and a refusal by the upstream before it created anything (``mayHaveActed: false``), is a JSON-RPC
error and creates **no** operation (BHMS-OPS-040). The gateway's record is written once the upstream answered (or when it
did not answer and the outcome is therefore ``unknown``, BHMS-OPS-004); if the gateway dies between sending and
recording, the durable pending row becomes an unknown operation.

Everything after admission is mirrored: upstream operation notifications, ``operations/get``/``wait`` replies and
reconciliation answers are applied to the gateway record along the legal transitions of §6.3
(:meth:`~bhms.gateway.journal.ForwardJournal.mirror`). When an upstream link breaks or stalls, operations in flight become
``unknown`` at once; when it is back the gateway reads the journal by id or by the original caller's key.
A miss cannot distinguish a dropped request from a pruned operation. Recovery never dispatches work.

``stop`` goes to every upstream concurrently, on a path that bypasses queues and concurrency limits (BHMS-AUTH-020), with a
deadline of ``waitMs`` plus ``stop_deadline_ms``; devices whose upstream did not answer in time report ``initiated``.

Thread-safety: one event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from bhms.gateway.catalog import CatalogEntry, gateway_id
from bhms.gateway.journal import upstream_key
from bhms.gateway.media import GatewayMedia, identity as media_identity
from bhms.gateway.policy import refusal, unauthorized
from bhms.gateway.stop import stop_batches, stop_ids, stop_reports
from bhms.gateway.upstreams import Upstream
from bhms.jsonrpc.dispatcher import Server as RpcServer
from bhms.jsonrpc.session import METHOD_NOT_FOUND, JsonRpcError, RequestContext
from bhms.protocol.errors import BhmsError
from bhms.protocol.stop_scope import exact_targets
from bhms.protocol.lookup import LOOKUP_EXTENSION, LOOKUP_METHOD
from bhms.protocol.stream_support import supports_disconnect
from bhms.protocol.observations import advance_age, check_challenge
from bhms.protocol.types import Operation, to_wire
from bhms.runtime.authority import Principal
from bhms.runtime.operations import (InvalidTransition, OperationRecord, intent_digest, key_conflict_error, now_ns,
                                     server_key)
from bhms.runtime.resolution import INVALID_RESOLUTION_HINT
from bhms.runtime.store import StoreError
from bhms.server.handlers import read_batch, stream_endpoint, summary_matches, unknown_device
from bhms.server.server import decode_cursor, encode_cursor
from bhms.transport.base import TransportClosed

if TYPE_CHECKING:
    from bhms.gateway.gateway import Gateway

log = logging.getLogger("bhms.gateway.router")

_TRACE_KEYS = ("traceparent", "tracestate")

# Forwarded requests run as the gateway at the upstream. Never infer permission to
# call an extension from device visibility, its advertised metadata, or a verb suffix.
# Locally registered extension handlers authenticate the original principal directly.
_PROXY_READ_SCOPES = {
    "io.bhms.discovery.v1/candidates/list": ("read", "discovery:read"),
    "io.bhms.discovery.v1/candidates/scan": ("read", "discovery:read"),
    "io.bhms.discovery.v1/candidates/inspect": ("read", "discovery:read"),
    "io.bhms.frames.v1/frames/list": ("read",),
    "io.bhms.frames.v1/transform": ("read",),
    "io.bhms.media.v1/sinks/describe": ("read",),
    "io.bhms.mediation.v1/targets/list": ("read",),
    "io.bhms.mediation.v1/targets/describe": ("read",),
    "io.bhms.provisioning.v1/boards/list": ("read", "provisioning:read"),
}


def _advertises(up: Upstream, method: str) -> bool:
    extensions = up.capabilities.get("extensions")
    if not isinstance(extensions, dict):
        return False
    prefix = method.split("/", 1)[0]
    return any(key != "org.bhms/conformance" and (method.startswith(key + "/") or key.replace("/", ".") == prefix
                                                 or (prefix.startswith("x-") and key.endswith("/" + prefix[2:])))
               for key in extensions)


def trace_of(ctx: RequestContext, *, gateway_id: str | None = None) -> dict[str, Any] | None:
    """``traceparent``/``tracestate`` and ``io.bhms.delegation.v1`` hop metadata propagated upstream (BHMS-LIF-018)."""
    meta = ctx.params.get("_meta") if isinstance(getattr(ctx, "params", None), dict) else None
    if not isinstance(meta, dict):
        meta = {}
    found: dict[str, Any] = {k: meta[k] for k in _TRACE_KEYS if k in meta}
    deleg = meta.get("io.bhms.delegation.v1")
    if isinstance(deleg, dict):
        via = list(deleg.get("via") or [])
        if gateway_id and gateway_id not in via:
            via.append(gateway_id)
        found["io.bhms.delegation.v1"] = {**deleg, "via": via}
    return found or None


def _limit(requested: int | None, maximum: int, default: int = 100) -> int:
    return min(requested or min(default, maximum), maximum)


def _tag(exc: BhmsError, rule: str) -> BhmsError:
    """``exc`` with the policy rule that produced it named in message and hint."""
    return BhmsError(exc.bhms_code, f"{exc.message} (gateway policy rule {rule})", field=exc.field, bound=exc.bound,
                     operation_id=exc.operation_id, may_have_acted=exc.may_have_acted, retry=exc.retry,
                     hint=f"{exc.hint} [rule: {rule}]")


def _reason(reason: str | None) -> dict[str, str]:
    """The optional ``reason`` member of a forwarded ``operations/cancel``: omitted, never ``null`` (the upstream refuses null)."""
    return {"reason": reason} if reason else {}


@dataclass(frozen=True)
class _StreamRoute:
    upstream: Upstream
    identity: tuple[Any, ...]
    local_id: str
    device_id: str
    upstream_device_id: str
    source: str
    owner: str
    sink: str | None
    lease_id: str | None
    binary: bool
    bound_client: Any

    @property
    def binding(self) -> tuple[int, str]:
        return id(self.upstream), self.local_id

    def check_producer(self, data: dict[str, Any]) -> None:
        if (data.get("streamId") != self.local_id or data.get("deviceId") != self.upstream_device_id
                or data.get("source") != self.source):
            raise BhmsError("INTERNAL", "upstream returned a different stream producer")

    def matches(self, gateway: Gateway) -> bool:
        return (gateway.upstreams.get(self.upstream.name) is self.upstream
                and (self.bound_client is None or self.upstream.client is self.bound_client)
                and tuple(media_identity(self.upstream)) == self.identity)


class Router:
    """The handlers of a gateway; see the module docstring."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway
        self.media = GatewayMedia(gateway)
        gateway.journal.project_result = self.media.operation_result
        self._streams_map: dict[str, _StreamRoute] = {}
        self._stream_bindings: set[tuple[int, str]] = set()
        self._stream_sessions: dict[str, asyncio.Task[Any]] = {}
        self.by_upstream: dict[tuple[str, str], str] = {}  # (namespace, upstream operationId) -> gateway operationId
        # Recently settled operations stay resolvable (a stop reply names operations the upstream's own notification just
        # settled); the map is bounded.
        self._settled_ids: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._forwarding: set[tuple[str, str]] = set()  # (principal, key) of forwards awaiting the upstream's answer
        self._handing_over: Counter[str] = Counter()
        self._stop_gen: dict[str, int] = {}  # bumped by stop() per gateway device_id to abort pre-send forwards
        self._orphans: dict[tuple[str, str], list[str]] = {}  # pending rows a failed record left, by resources
        self._retry_at: dict[str, float] = {}
        self._early: OrderedDict[tuple[str, str], tuple[list[Any], dict[str, Any]]] = OrderedDict()
        self.unknown: dict[str, OperationRecord] = {}
        # Retained observations of transaction properties (BHMS-OBS-011): last relayed sample per (device, property), valid
        # for the authenticated peer and epoch it came from; bounded.
        self._retained: OrderedDict[tuple[str, str], tuple[dict[str, Any], list[Any], float]] = OrderedDict()
        self._perturbed_devices: set[str] = set()  # targets perturbed by an actuator; next read forces fresh=True
        self._reconciling: dict[str, asyncio.Future[None]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._reconcile_kick = asyncio.Event()
        self._reconciler: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        journal = self.gateway.journal
        journal.on_unknown.append(self._became_unknown)
        journal.listeners.append(self._changed)
        journal.on_discard.append(lambda rec: self.unknown.pop(rec.id, None))
        for rec in journal.unknown_operations():
            self.unknown[rec.id] = rec
        for row in journal.store.operations_in_states(["accepted", "dispatching", "running", "unknown"]):
            uid = row.private.get("upstreamOperationId")
            if uid:
                self.by_upstream[(row.private["upstream"], uid)] = row.id
        self._reconciler = asyncio.get_running_loop().create_task(self._reconcile_loop(), name="bhms-gateway-reconcile")

    async def close(self) -> None:
        await self._close_routes(*self._stream_routes())
        if self._reconciler is not None:
            self._reconciler.cancel()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*([self._reconciler] if self._reconciler else []), *self._tasks, return_exceptions=True)

    def spawn(self, coro: Any) -> asyncio.Task[Any]:
        """Run ``coro`` in the background; it is cancelled when the gateway closes."""
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # ------------------------------------------------------------------ registration

    def register(self, rpc: RpcServer) -> None:
        rpc.connection_streams = True
        table = {
            "devices/list": self.devices_list, "devices/describe": self.devices_describe,
            "properties/read": self.properties_read, "actions/invoke": self.actions_invoke,
            "operations/get": self.operations_get, "operations/wait": self.operations_wait,
            "operations/list": self.operations_list, "operations/cancel": self.operations_cancel,
            "operations/resolve": self.operations_resolve, "stop": self.stop,
            "subscriptions/listen": self.listen, "leases/acquire": self.leases_acquire,
            "leases/renew": self.leases_renew, "leases/release": self.leases_release,
            "leases/delegate": self.leases_delegate, "leases/list": self.leases_list,
            "events/read": self.events_read,
            "programs/run": self.programs_run, "programs/register": self.programs_register,
            "programs/get": self.programs_get, "programs/list": self.programs_list,
            "programs/validate": self.programs_validate,
            "manuals/toc": self.manuals_toc, "manuals/read": self.manuals_read,
            "blobs/write": self.blobs_write, "blobs/read": self.blobs_read, "blobs/delete": self.blobs_delete,
            "streams/open": self.streams_open, "streams/pull": self.streams_pull,
            "streams/push": self.streams_push, "streams/pipe": self.streams_pipe,
            "streams/stats": self.streams_stats, "streams/close": self.streams_close,
        }
        for method, handler in table.items():
            rpc.register(method, handler, cancellable=True if method == "leases/acquire" else None)

    async def forward_extension(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        """Forward an unregistered extension method (``io.bhms.*``) to the upstream owning ``deviceId``."""
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.admin and not any(principal.has(s) for s in _PROXY_READ_SCOPES.get(ctx.method, ())):
            raise BhmsError("UNAUTHORIZED", "the gateway has no delegated authority for this extension method",
                            may_have_acted=False, hint="use a locally registered handler or an administrator")
        raw_p = params if isinstance(params, dict) else {}
        did = raw_p.get("deviceId")
        if isinstance(did, str) and did:
            entry = self._visible(principal, did)
            up = gw.upstreams[entry.namespace]
            if not up.available:
                raise up.unavailable()
            if not _advertises(up, ctx.method):
                raise JsonRpcError(METHOD_NOT_FOUND, f"Method not found: {ctx.method}")
            forward = {k: v for k, v in raw_p.items() if k != "_meta"}
            forward["deviceId"] = entry.upstream_id
            reply = await up.call(ctx.method, forward, trace=trace_of(ctx))
            if isinstance(reply, dict):
                out = dict(reply)
                if out.get("deviceId") == entry.upstream_id:
                    out["deviceId"] = entry.device_id
                if isinstance(out.get("session"), dict) and out["session"].get("deviceId") == entry.upstream_id:
                    out["session"] = {**out["session"], "deviceId": entry.device_id}
                return out
            return reply
        # No deviceId: try forwarding to the unique upstream advertising this extension prefix
        matched = [
            up for up in gw.upstreams.values()
            if up.available and _advertises(up, ctx.method)
        ]
        if len(matched) == 1:
            forward = {k: v for k, v in raw_p.items() if k != "_meta"}
            return await matched[0].call(ctx.method, forward, trace=trace_of(ctx))
        raise JsonRpcError(METHOD_NOT_FOUND, f"Method not found: {ctx.method}")

    # ------------------------------------------------------------------ devices

    def status_of(self, entry: CatalogEntry) -> str:
        """Device status as served: the upstream's own while it is reachable, ``offline`` when it is not."""
        up = self.gateway.upstreams[entry.namespace]
        return entry.upstream_summary.get("status", "unknown") if up.status == "up" else "offline"

    def _visible(self, principal: Principal, device_id: str, *, field: str = "deviceId") -> CatalogEntry:
        entry = self.gateway.catalog.get(device_id)
        if entry is None or not principal.can_read:
            visible = list(self.gateway.catalog) if principal.can_read else ()
            raise _tag(unknown_device(device_id, visible, field=field),
                       "scope:read" if entry is not None else "routing:unknown-device")
        return entry

    async def devices_list(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.can_read:
            return {"devices": []}  # BHMS-DEV-010
        limit = _limit(params.limit, gw.config.max_page_size)
        after = decode_cursor("d", params.cursor) if params.cursor is not None else None
        flt = params.filter
        devices: list[dict[str, Any]] = []
        more = False
        for entry in gw.catalog.after(after):
            status = self.status_of(entry)
            if flt is not None and not summary_matches(flt, entry.upstream_summary, status, device_id=entry.device_id):
                continue
            if len(devices) == limit:
                more = True
                break
            devices.append(gw.policy.summary(entry, principal, status))
        result: dict[str, Any] = {"devices": devices}
        if more:
            result["nextCursor"] = encode_cursor("d", devices[-1]["deviceId"])
        return result

    async def devices_describe(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        did = params["deviceId"] if isinstance(params, dict) else params.device_id
        expected_digest = params.get("digest") if isinstance(params, dict) else params.digest
        entry = self._visible(principal, did)
        description, served_digest = gw.policy.served(entry, principal)
        if expected_digest is not None and expected_digest != served_digest:
            raise BhmsError("STALE", f"{entry.device_id}'s description changed", field="digest", bound=served_digest,
                            hint="describe again without digest and update your cached copy (BHMS-DEV-022)")
        sections = raw_p.get("sections")
        names = raw_p.get("names")
        if isinstance(sections, list) and sections:
            allowed_sec = set(sections)
            filtered = dict(description)
            if "actions" not in allowed_sec:
                filtered["actions"] = {}
            elif isinstance(names, list):
                filtered["actions"] = {k: v for k, v in description["actions"].items() if k in names}
            if "properties" not in allowed_sec:
                filtered["properties"] = {}
            elif isinstance(names, list):
                filtered["properties"] = {k: v for k, v in description["properties"].items() if k in names}
            if "events" not in allowed_sec:
                filtered.pop("events", None)
            if "topology" not in allowed_sec:
                filtered.pop("topology", None)
            if "mediation" not in allowed_sec:
                filtered.pop("mediation", None)
            return {"description": filtered}
        return {"description": description}

    async def properties_read(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if params.properties is not None:
            params = ctx.params
            entry = self._visible(principal, params.get("deviceId", ""))

            async def read_one(pname: str) -> dict[str, Any]:
                # A transaction's lease need not cover unrelated passive members of the same batch.
                prop = entry.properties[pname]
                leased = prop.read_effect == "transaction" or prop.requires_lease
                return await self._read_property_internal(
                    principal, entry, pname,
                    max_age_ms=params.get("maxAgeMs"),
                    fresh=params.get("fresh"),
                    lease_id=params.get("leaseId") if leased else None,
                    challenge=params.get("challenge"),
                    trace=trace_of(ctx),
                )

            return await read_batch(params["properties"], entry.properties, read_one, max_age_ms=params.get("maxAgeMs"))
        entry = self._visible(principal, params.device_id)
        obs = await self._read_property_internal(
            principal, entry, params.property,
            max_age_ms=params.max_age_ms, fresh=params.fresh,
            lease_id=params.lease_id, challenge=params.challenge,
            trace=trace_of(ctx), passthrough_params=ctx.params,
        )
        return {"observation": obs}

    def _observation_identity(self, up: Upstream, device_id: str) -> list[Any]:
        """Keep transaction caches and decisions tied to the individual producer's lifetime."""
        entry = self.gateway.catalog.get(device_id)
        return [*media_identity(up), entry.observation_generation if entry else None,
                getattr(up.cfg.connector, "observation_generation", None),
                getattr(up.cfg.connector, "local_observation_epoch", None)]

    async def _read_property_internal(self, principal: Principal, entry: CatalogEntry, prop_name: str, *,
                                      max_age_ms: int | None = None, fresh: bool | None = None,
                                      lease_id: str | None = None, challenge: str | None = None,
                                      trace: dict[str, Any] | None = None,
                                      passthrough_params: dict[str, Any] | None = None,
                                      before_acquire: Callable[[], None] | None = None) -> dict[str, Any]:
        gw = self.gateway
        spec = entry.properties.get(prop_name)
        up = gw.upstreams[entry.namespace]
        retained_key = (entry.device_id, prop_name)
        transaction = spec is not None and spec.read_effect == "transaction"
        upstream_lease: str | None = None
        local_lease = lease_id
        if spec is not None and transaction:
            if challenge is None:
                served = self._retained_observation(retained_key, up, max_age_ms, fresh)
                if served is not None:  # BHMS-OBS-011: the retained observation needs only read authority
                    return self.media.project(served, up, principal.id)
            up.require_writable()  # fresh transaction reads may consume a sample or clear a device latch
            if not principal.can_invoke(entry.device_id, prop_name, entry.capabilities):
                raise refusal("UNAUTHORIZED", "scope:invoke",
                              f"a read of {entry.device_id}.{prop_name} may start a device transaction",
                              field="property", hint=f"ask for scope invoke:{entry.device_id}/{prop_name}; no "
                              "retained observation satisfies this read, so a new acquisition (a device transaction) is "
                              "needed (BHMS-AUTH-012)")
            resources = spec.resources
            if lease_id is not None:
                lease = gw.leases.manager.admit(principal, lease_id, resources, required=bool(spec.requires_lease))
                upstream_lease = gw.leases.upstream_lease_id(lease.lease_id, entry.namespace) if lease else None
            elif spec.requires_lease:
                lease = gw.leases.manager.held_by(principal.id, resources)
                if lease is None:
                    raise BhmsError("LEASE_REQUIRED", f"reading {entry.device_id}.{prop_name} needs a lease on "
                                    f"{', '.join(resources)}", field="property",
                                    hint=f"acquire a lease on {', '.join(resources)} with leases/acquire first")
                local_lease = lease.lease_id
                upstream_lease = gw.leases.upstream_lease_id(lease.lease_id, entry.namespace)
            else:
                # BHMS-OBS-014 / BHMS-LSE-014 protection: foreign active exclusive lease blocks unleased transaction read
                held = [r for r in resources if gw.leases.manager.holder_of(r) is not None]
                if not held:
                    topo = gw.topology()
                    if any(topo.overlaps(resources, active.resources) for active in gw.leases.manager.active()):
                        held = list(resources)
                if held:
                    raise BhmsError("LEASE_CONFLICT", f"{', '.join(held)} is leased and this transaction read presents no lease",
                                    field="leaseId", bound=held, hint="wait until the active lease ends or acquire one")
        elif lease_id is not None:
            res = spec.resources if spec is not None else entry.resources
            lease = gw.leases.manager.admit(principal, lease_id, res, required=False)
            upstream_lease = gw.leases.upstream_lease_id(lease.lease_id, entry.namespace) if lease else None
        if passthrough_params is not None:
            forward = {k: v for k, v in passthrough_params.items() if k not in ("_meta", "leaseId")}
        else:
            forward = {"property": prop_name}
            if max_age_ms is not None:
                forward["maxAgeMs"] = max_age_ms
            if fresh is not None:
                forward["fresh"] = fresh
        forward["deviceId"] = entry.upstream_id
        if entry.device_id in self._perturbed_devices:
            forward["fresh"] = True
            self._perturbed_devices.discard(entry.device_id)
        if challenge is not None:
            forward["challenge"] = challenge
        if upstream_lease is not None:
            forward["leaseId"] = upstream_lease
        before = self._observation_identity(up, entry.device_id)
        generation = self._stop_gen.get(entry.device_id, 0)

        def check_read() -> None:
            if before_acquire:
                before_acquire()
            if transaction and spec is not None:
                if (generation != self._stop_gen.get(entry.device_id, 0)
                        or before != self._observation_identity(up, entry.device_id)
                        or gw.upstreams.get(entry.namespace) is not up):
                    raise BhmsError("DEVICE_UNAVAILABLE", "device changed or stopped before acquisition",
                                    may_have_acted=False)
                up.require_writable()
                gw.leases.manager.admit(principal, local_lease, spec.resources, required=bool(spec.requires_lease))

        started = time.monotonic()
        reply = await up.call("properties/read", forward, trace=trace, before_send=check_read)
        if before != self._observation_identity(up, entry.device_id) or gw.upstreams.get(entry.namespace) is not up:
            raise BhmsError("DEVICE_UNAVAILABLE", "source changed during observation",
                            may_have_acted=transaction, retry="never" if transaction else "backoff")
        check_challenge(challenge, reply, transaction=transaction)
        sample = reply["observation"]
        # In-process adapters can identify the exact acquisition on our own
        # monotonic clock. Never accept this timing shortcut from a wire peer.
        local_age = getattr(up.cfg.connector, "local_observation_age", None)
        if local_age is not None and sample.get("ageMs") is not None:
            at = time.monotonic()
            age = local_age(entry.upstream_id, prop_name, sample)
            if age is not None:
                started = at
                sample = {**sample, "ageMs": max(age, sample["ageMs"])}
        if transaction:
            retained = dict(sample)
            retained.pop("challenge", None)
            previous = self._retained.get(retained_key)
            if (previous is None or previous[1] != before or previous[0]["epoch"] != retained["epoch"]
                    or retained["sequence"] > previous[0]["sequence"]):
                # Keep the original sample even if it aged out in transit. A plain
                # read can still inspect it without starting another transaction.
                self._retained[retained_key] = (retained, before, started)
                self._retained.move_to_end(retained_key)
                while len(self._retained) > 4096:
                    self._retained.popitem(last=False)
        observed = advance_age(sample, started, max_age_ms=max_age_ms, transaction=transaction)
        return self.media.project(observed, up, principal.id)

    def _retained_observation(self, key: tuple[str, str], up: Upstream, max_age_ms: int | None,
                              fresh: bool | None) -> dict[str, Any] | None:
        """The retained sample of a transaction property with ``ageMs`` advanced by the time it was held, or None when
        nothing retained satisfies the request (``fresh`` always needs a new acquisition)."""
        held = self._retained.get(key)
        if held is None or fresh or held[1] != self._observation_identity(up, key[0]):
            return None
        observation, _, at = held
        aged = advance_age(observation, at)
        if max_age_ms is not None and (aged["ageMs"] is None or aged["ageMs"] > max_age_ms):
            return None
        return aged

    # ------------------------------------------------------------------ actions/invoke

    async def _check_freshness(self, principal: Principal, entry: CatalogEntry, spec: dict[str, Any],
                               ctx: RequestContext, *, preview: bool, parent_id: str | None = None) -> Callable[[], None]:
        """Acquire once, then recheck the same evidence after any wait before forwarding."""
        gw = self.gateway
        pins: dict[str, tuple[Upstream, list[Any], str, int]] = {}
        held: list[tuple[int, str, str, int, dict[str, Any] | None, float]] = []

        def pin(source: CatalogEntry) -> None:
            up = gw.upstreams[source.namespace]
            pins.setdefault(source.device_id, (up, self._observation_identity(up, source.device_id),
                                                source.upstream_description["digest"],
                                                self._stop_gen.get(source.device_id, 0)))

        def verify() -> None:
            if gw.programs.stopped(parent_id):
                raise BhmsError("DEVICE_UNAVAILABLE", "program stopped before acquisition", may_have_acted=False)
            for name, (peer, identity, digest, generation) in pins.items():
                current = gw.catalog.get(name)
                if (current is None or gw.upstreams.get(current.namespace) is not peer
                        or self._observation_identity(peer, name) != identity or current.upstream_description["digest"] != digest
                        or self.status_of(current) == "offline" or self._stop_gen.get(name, 0) != generation):
                    raise BhmsError("DEVICE_UNAVAILABLE", f"{name} changed, stopped or went offline before dispatch",
                                    may_have_acted=False, hint="check the devices and collect fresh observations")
            now = time.monotonic()
            for i, name, member, maximum, sample, at in held:
                age = advance_age(sample, at, now=now)["ageMs"] if sample else None
                quality = sample.get("quality") if sample else "unknown"
                if quality != "valid" or age is None or age > maximum:
                    raise BhmsError("STALE", f"{name}.{member} has no valid observation within {maximum} ms",
                                    field=f"requiresFresh[{i}]", bound={"property": member, "maxAgeMs": maximum},
                                    hint=f"{member} is {quality} (age {age} ms). Check the sensor and acquire a valid sample.")

        pin(entry)
        for index, req in enumerate(spec.get("requiresFresh") or ()):
            if not preview and not req.get("deviceId"):
                continue
            target = self._visible(principal, req["deviceId"]) if req.get("deviceId") else entry
            pin(target)
            verify()
            prop, limit = req["property"], req["maxAgeMs"]
            view = target.properties.get(prop)
            obs = None
            if view is not None:
                if preview and view.read_effect == "transaction":
                    # Never forward a preview as an action to a peer that might ignore dryRun.
                    obs = self._retained_observation((target.device_id, prop), gw.upstreams[target.namespace], limit, False)
                else:
                    try:
                        obs = await self._read_property_internal(principal, target, prop, max_age_ms=limit,
                                                                 trace=trace_of(ctx), before_acquire=verify)
                    except BhmsError as exc:
                        if exc.bhms_code != "STALE" or exc.may_have_acted:
                            raise
            held.append((index, target.device_id, prop, limit, obs, time.monotonic()))
        verify()
        return verify

    async def actions_invoke(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        raw = ctx.params if isinstance(ctx.params, dict) else {}
        # v0.4 Delegation / hop cycle detection (_meta["io.bhms.delegation.v1"])
        meta = raw.get("_meta") if isinstance(raw, dict) else None
        deleg = meta.get("io.bhms.delegation.v1") if isinstance(meta, dict) else None
        if isinstance(deleg, dict):
            via = list(deleg.get("via") or [])
            max_hops = int(deleg.get("maxHops", 8))
            if gw.config.id in via:
                raise BhmsError("PRECONDITION_FAILED", f"delegation cycle detected through gateway {gw.config.id!r}",
                                field="_meta.io.bhms.delegation.v1.via", may_have_acted=False,
                                hint="break the cyclic mediation/delegation loop before invoking")
            if len(via) >= max_hops:
                raise BhmsError("PRECONDITION_FAILED", f"delegation hop limit ({max_hops}) exceeded",
                                field="_meta.io.bhms.delegation.v1.maxHops", may_have_acted=False,
                                hint="increase maxHops or simplify server-to-server delegation chain")
        if raw.get("dryRun") is True:
            entry = self._visible(principal, raw.get("deviceId", ""))
            gw.upstreams[entry.namespace].require_writable()
            act = raw.get("action", "")
            spec = entry.action(act)
            if spec is None:
                raise refusal("UNKNOWN_ACTION", "routing:unknown-action", f"{entry.device_id} has no action {act!r}",
                              field="action", hint="check the available actions with devices/describe")
            hazardous = spec["effect"] == "hazardous"
            if not principal.can_invoke(entry.device_id, act, entry.capabilities, hazardous):
                raise unauthorized("scope:invoke", principal, f"invoke {entry.device_id}/{act}",
                                   f"invoke:{entry.device_id}/{act}")
            description, served_digest = gw.policy.served(entry, principal)
            if act not in description["actions"]:
                raise refusal("UNAUTHORIZED", "bounds:empty", f"policy bounds leave {entry.device_id}/{act} empty",
                              hint="ask the gateway operator to review the bounds")
            if raw.get("descriptionDigest") is not None and raw["descriptionDigest"] != served_digest:
                raise BhmsError("STALE", f"{entry.device_id}'s description changed", field="descriptionDigest",
                                bound=served_digest)
            validator = entry.validator(act)
            admitted = validator.admit(raw.get("arguments") or {})
            envelope = gw.policy.envelope(entry, principal, act)
            if envelope:
                validator.check_envelope(admitted, envelope)
            _check_verification(entry.device_id, act, spec, raw)
            resources = tuple(spec.get("resources") or ())
            gw.leases.manager.admit(principal, raw.get("leaseId"), resources, required=bool(spec.get("requiresLease")),
                                    action_ref=f"{entry.device_id}/{act}")
            up = gw.upstreams[entry.namespace]
            self._check_route(up, resources)
            if self.status_of(entry) == "offline":
                raise BhmsError("DEVICE_UNAVAILABLE", f"{entry.device_id} is offline", field="deviceId",
                                may_have_acted=False)
            gw.require_journal()
            if spec.get("requiresFresh"):
                await self._check_freshness(principal, entry, spec, ctx, preview=True)
                gw.leases.manager.admit(principal, raw.get("leaseId"), resources, required=bool(spec.get("requiresLease")),
                                        action_ref=f"{entry.device_id}/{act}")
                if not up.available or gw.upstreams.get(entry.namespace) is not up:
                    raise up.unavailable()
                self._check_inhibition(resources)
                gw.require_journal()
            self.media.arguments(raw.get("arguments") or {}, up, principal)
            charges = gw.budgets.charges(principal, "dry-run", entry.device_id, act, admitted,
                                         description["actions"][act]["input"])
            return {
                "admitted": True,
                "deviceId": entry.device_id,
                "action": act,
                "admittedArguments": admitted,
                "requiredResources": list(resources),
                "requiresLease": bool(spec.get("requiresLease")),
                "projectedCharges": charges.projected_charges() if charges else [],
            }
        key = params.operation_key
        if key is not None and key.startswith(("d-", "g-")) and (key.startswith("d-") or not principal.gateway):
            raise refusal("INVALID_ARGUMENT", "key:reserved-prefix", f"operationKey prefix {key[:2]} is reserved",
                          field="operationKey", hint="use a key that does not start with d- or g- (BHMS-OPS-037)")
        if params.wait_ms is not None and params.wait_ms > gw.config.max_wait_ms:
            raise _wait_error("waitMs", params.wait_ms, gw.config.max_wait_ms)
        digest = intent_digest("actions/invoke", raw)
        if key is None:
            rec, replayed = await self._admit(principal, params, raw, server_key(), "server", digest, ctx), False
        else:
            # An earlier admission may be interrupted and release the key without creating an
            # operation. A request already waiting on it must not become a new command after stop.
            generation = self._stop_gen.get(params.device_id, 0)
            async with gw.journal.admission(principal.id, key):
                existing = gw.journal.lookup_key(principal.id, key)  # BHMS-OPS-033: before any policy check
                if existing is None:  # a forward whose answer was never recorded is the operation (BHMS-OPS-003)
                    try:
                        existing = gw.journal.convert_pending(principal.id, key)
                    except StoreError as exc:
                        gw.journal_failed(exc)
                        raise BhmsError("BUSY", "the gateway's journal cannot be written; the earlier forward of this "
                                        "key cannot be recorded yet", retry="same-key",
                                        hint="retry with the same operationKey shortly (gateway rule: isolation:journal)"
                                        ) from None
                    if existing is not None:
                        self._orphans.pop((principal.id, key), None)
                if existing is not None:
                    if existing.op["requestDigest"] != digest:
                        raise key_conflict_error(existing, key)
                    rec, replayed = existing, True
                else:
                    if self._stop_gen.get(params.device_id, 0) != generation:
                        raise BhmsError("DEVICE_UNAVAILABLE", "stopped while waiting for command admission",
                                        may_have_acted=False, hint="nothing was sent, check the device before continuing")
                    rec, replayed = await self._admit(principal, params, raw, key, "client", digest, ctx), False
        if replayed:
            await self._refresh(rec)
        if params.wait_ms and not rec.settled:
            rec = await self._wait(rec, params.wait_ms)
        return {"operation": rec.wire(), "replayed": replayed}

    async def _admit(self, principal: Principal, params: Any, raw: dict[str, Any], key: str, origin: str, digest: str,
                     ctx: Any, *, parent_id: str | None = None, deadline_ns: int | None = None) -> OperationRecord:
        gw = self.gateway
        entry = self._visible(principal, params.device_id)
        gw.upstreams[entry.namespace].require_writable()
        spec = entry.action(params.action)
        if spec is None:
            raise refusal("UNKNOWN_ACTION", "routing:unknown-action", f"{entry.device_id} has no action "
                          f"{params.action!r}", field="action",
                          hint=f"actions of {entry.device_id}: {', '.join(sorted(entry.description['actions'])) or 'none'}")
        hazardous = spec["effect"] == "hazardous"
        if not principal.can_invoke(entry.device_id, params.action, entry.capabilities, hazardous):
            rule = "scope:hazardous" if hazardous and principal.can_invoke(
                entry.device_id, params.action, entry.capabilities, False) else "scope:invoke"
            raise unauthorized(rule, principal, f"invoke {entry.device_id}/{params.action}",
                               f"invoke:{entry.device_id}/{params.action}" + (
                                   " (hazardous actions need the literal action name)" if hazardous else ""))
        description, served_digest = gw.policy.served(entry, principal)
        if params.action not in description["actions"]:
            raise refusal("UNAUTHORIZED", "bounds:empty", f"your policy bounds leave {entry.device_id}/"
                          f"{params.action} no allowed value", hint="ask the gateway operator to widen the bounds "
                          "(they can only narrow the device's own, BHMS-AUTH-011)")
        if params.description_digest is not None and params.description_digest != served_digest:
            raise BhmsError("STALE", f"{entry.device_id}'s description changed since you read it",
                            field="descriptionDigest", bound=served_digest,
                            hint="describe the device again and re-plan against the new bounds")
        validator = entry.validator(params.action)
        admitted = validator.admit(raw["arguments"])
        envelope = gw.policy.envelope(entry, principal, params.action)
        if envelope:
            try:
                validator.check_envelope(admitted, envelope)
            except BhmsError as exc:
                member = (exc.field or "").rsplit(".", 1)[-1]
                raise _tag(exc, f"bounds:{member}") from None
        _check_verification(entry.device_id, params.action, spec, raw)
        resources = tuple(spec.get("resources") or ())
        lease_id = fence = upstream_lease = None
        # any supplied lease is validated, and a held lease refuses a request without it (BHMS-LSE-005/007/010/014)
        lease = gw.leases.manager.admit(principal, params.lease_id, resources, required=bool(spec.get("requiresLease")),
                                        action_ref=f"{entry.device_id}/{params.action}")
        if lease is not None:
            lease_id, fence = lease.lease_id, lease.fence
            upstream_lease = gw.leases.upstream_lease_id(lease.lease_id, entry.namespace)
        up = gw.upstreams[entry.namespace]
        self._check_route(up, resources)
        check_fresh = None
        if any(req.get("deviceId") for req in spec.get("requiresFresh") or ()):
            check_fresh = await self._check_freshness(principal, entry, spec, ctx, preview=False, parent_id=parent_id)
            gw.leases.manager.admit(principal, params.lease_id, resources, required=bool(spec.get("requiresLease")),
                                    action_ref=f"{entry.device_id}/{params.action}")
            if not up.available or gw.upstreams.get(entry.namespace) is not up:
                raise up.unavailable()
            self._check_inhibition(resources)
        gw.require_journal()
        # Per-principal budgets across every upstream (BHMS-AUTH-031/032): the same ledger module as a device server, checked
        # with no await before the pending-forward row that carries the reservation is written.
        reservation = gw.budgets.charges(principal, key, entry.device_id, params.action, admitted,
                                         description["actions"][params.action]["input"])
        ukey = upstream_key(gw.config.id, principal.id, key)
        forward: dict[str, Any] = {"deviceId": entry.upstream_id, "action": params.action,
                                   "arguments": self.media.arguments(raw["arguments"], up, principal), "operationKey": ukey,
                                   "descriptionDigest": entry.upstream_description["digest"]}
        for member in ("deadlineMs", "require"):
            if raw.get(member) is not None:
                forward[member] = raw[member]
        if deadline_ns is not None:
            # Charge a program child for time spent acquiring prerequisites before journaling its request.
            remaining = (deadline_ns - now_ns()) // 1_000_000
            if remaining < 1:
                raise BhmsError("DEADLINE_EXCEEDED", "program child deadline expired before forwarding")
            forward["deadlineMs"] = remaining
        if upstream_lease is not None:
            forward["leaseId"] = upstream_lease
        private = {"upstream": up.name, "upstreamDeviceId": entry.upstream_id, "upstreamKey": ukey,
                   "upstreamIdentity": up.journal_identity,
                   "upstreamRequest": forward, "upstreamEpoch": up.epoch, "resources": list(resources),
                   "effectClass": spec["effect"]}
        if up.commissioned_identity is not None:
            private["commissionedIdentity"] = up.commissioned_identity
        if up.recovery_binding:
            private.update(recoveryBinding=up.recovery_binding, recoveryCursor=up.event_cursor)
        resolved_deadline = deadline_ns if deadline_ns is not None else (now_ns() + raw["deadlineMs"] * 1_000_000 if raw.get("deadlineMs") else None)
        common = dict(principal=principal.id, key=key, key_origin=origin, request_digest=digest,
                      arguments=raw["arguments"], device_id=entry.device_id, action=params.action, private=private,
                      require=raw.get("require"), lease_id=lease_id, fence=fence, deadline_ns=resolved_deadline,
                      admitted=admitted, parent_id=parent_id)
        return await self._forward(principal, key, up, forward, common, resources, ctx, reservation, check_fresh)

    async def _forward(self, principal: Principal, key: str, up: Upstream, forward: dict[str, Any],
                       common: dict[str, Any], resources: tuple[str, ...], ctx: RequestContext,
                       reservation: Any = None, check_fresh: Callable[[], None] | None = None) -> OperationRecord:
        """Write the pending row, send, and record the answer (or its absence); see the module docstring."""
        gw = self.gateway
        slot = (principal.id, key)
        device_id = common["device_id"]
        stop_gen = self._stop_gen.get(device_id, 0)
        self._forwarding.add(slot)
        try:
            try:  # the intent is durable before anything is sent (BHMS-OPS-003)
                await gw.journal.pending_put(principal.id, key, common, inline=True, reservation=reservation)
            except StoreError as exc:
                gw.journal_failed(exc)
                raise BhmsError("BUSY", "the gateway's journal cannot be written; nothing was sent", retry="same-key",
                                hint="retry with the same operationKey (gateway rule: isolation:journal)") from None

            def check_dispatch() -> None:
                # The durable write and the bounded upstream queue can both suspend admission.
                if (gw.upstreams.get(up.name) is not up or not up.available
                        or up.journal_identity != common["private"]["upstreamIdentity"]):
                    raise up.unavailable()
                if self._stop_gen.get(device_id, 0) != stop_gen or gw.programs.stopped(common.get("parent_id")):
                    raise BhmsError("DEVICE_UNAVAILABLE", f"stopped before dispatching to {device_id}",
                                    may_have_acted=False, retry="same-key",
                                    hint="nothing was sent because stop intervened before dispatch")
                if common.get("deadline_ns") is not None and now_ns() >= common["deadline_ns"]:
                    raise BhmsError("DEADLINE_EXCEEDED", "deadline passed before dispatch", may_have_acted=False)
                gw.leases.manager.admit(principal, common["lease_id"], resources, required=False,
                                        action_ref=f"{device_id}/{forward['action']}")
                self._check_inhibition(resources)
                gw.require_journal()
                if check_fresh is not None:
                    check_fresh()

            cause = None
            dispatched = False

            def before_send_mark() -> None:
                nonlocal dispatched
                check_dispatch()
                dispatched = True

            try:
                check_dispatch()
                reply = await up.call("actions/invoke", forward, trace=trace_of(ctx, gateway_id=gw.config.id),
                                      device_id=forward["deviceId"], before_send=before_send_mark)
                if (gw.upstreams.get(up.name) is not up or up.journal_identity != common["private"]["upstreamIdentity"]
                        or not _matching_action(common["private"], reply.get("operation"))):
                    cause = "unverified upstream acknowledgement"
            except BhmsError as exc:
                if not exc.may_have_acted:
                    with contextlib.suppress(StoreError):
                        gw.journal.pending_delete(principal.id, key)
                    gw.budgets.release(principal.id, key)  # refused upstream before anything was created: nothing spent
                    raise _upstream_refusal(up, exc) from None  # refused before anything was created: no operation (OPS-040)
                cause = f"upstream {up.name}: {exc.message}"
            except (TransportClosed, asyncio.TimeoutError, JsonRpcError) as exc:
                cause = f"the connection to upstream {up.name} failed while forwarding ({type(exc).__name__}): {exc}"
            except asyncio.CancelledError:
                if not dispatched:
                    with contextlib.suppress(StoreError):
                        gw.journal.pending_delete(principal.id, key)
                    gw.budgets.release(principal.id, key)
                    raise BhmsError("DEVICE_UNAVAILABLE", "stopped before forwarding to upstream",
                                    may_have_acted=False, hint="a stop canceled this operation before dispatch") from None
                # Request was already handed to the wire: keep pending row & budget reservation and record in-doubt!
                cause = f"forwarding to upstream {up.name} was interrupted after transmission; outcome unknown"
            try:
                if cause is not None:
                    return gw.journal.admit_in_doubt(cause=cause, **common)
                rec = gw.journal.admit_forwarded(upstream_op=reply["operation"], **common)
                self.index(rec)
                return rec
            except StoreError as exc:
                gw.journal_failed(exc)  # the pending row stays: the loop, a retry or a restart makes it an unknown operation
                self._orphans[slot] = list(resources)
                raise BhmsError("INTERNAL", "the gateway could not record an operation the upstream accepted",
                                may_have_acted=True, retry="same-key",
                                hint="retry with the same operationKey: the gateway then finds its pending record and "
                                     "reconciles with the upstream") from None
        finally:
            self._forwarding.discard(slot)

    def _check_route(self, up: Upstream, resources: tuple[str, ...]) -> None:
        # A lost link is normally a reachability problem. If authority was
        # revoked, a reconnect alone cannot resolve an unknown operation:
        # preserve its id and require reconciliation under the original account.
        if not up.available:
            if up.authorization_lost:
                self._check_inhibition(resources)
            raise up.unavailable()
        self._check_inhibition(resources)

    def _check_inhibition(self, resources: tuple[str, ...]) -> None:
        needed = set(resources)
        if not needed or not (self.unknown or self._orphans):
            return
        topology = self.gateway.topology()
        for slot, held in self._orphans.items():  # a forward the journal could not record yet is as unknown as any other
            if topology.overlaps(needed, held):
                raise refusal("STALE", "isolation:unknown-operation",
                              "an earlier forward on the same resources has no recorded answer yet",
                              field="operationKey",
                              hint="the gateway is turning it into an unknown operation as soon as its journal is "
                                   "writable; retry later (BHMS-OPS-042)")
        for rec in self.unknown.values():
            if rec.private.get("effectClass", "none") != "none" and not rec.private.get("inhibitionLifted") \
                    and topology.overlaps(needed, rec.resources):
                raise refusal("STALE", "isolation:unknown-operation",
                              f"operation {rec.id} on the same resources has an unknown outcome", field="operationId",
                              operation_id=rec.id,
                              hint=f"reconcile {rec.id} first via a confirmed stop on the device (or operator "
                                   "operations/resolve / bhms_resolve); new work on its resources is refused until then "
                                   "(BHMS-OPS-042)")

    # ------------------------------------------------------------------ operations

    def _operation_for(self, principal: Principal, op_id: str) -> OperationRecord:
        rec = self.gateway.journal.get(op_id)
        journal = self.gateway.journal
        if rec is None or not journal.observable(rec) or (rec.principal != principal.id and not principal.operations_all):
            raise refusal("INVALID_ARGUMENT", "scope:operations", f"no operation {op_id!r} is visible to you",
                          field="operationId",
                          hint="use an operationId returned to you (operations/list shows yours); seeing other "
                               "principals' operations needs scope operations:read")
        return rec

    @staticmethod
    def _wire_for(principal: Principal, rec: OperationRecord, operation: dict[str, Any]) -> dict[str, Any]:
        """``operation`` as ``principal`` may see it: an ``admin`` also gets ``upstream`` (the upstream server and the
        operation id there), which joins the gateway's record to the device server's own log; nobody else learns what is
        behind the gateway (§7.6)."""
        upstream_id = rec.private.get("upstreamOperationId")
        if not principal.admin or upstream_id is None:
            return operation
        return {**operation, "upstream": {"server": rec.private["upstream"], "operationId": upstream_id}}

    async def operations_get(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        rec = self._operation_for(principal, params.operation_id)
        await self._refresh(rec)
        view = self.gateway.journal.view(rec, history=True)
        return {"operation": self._wire_for(principal, rec, view)}

    async def operations_wait(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if params.timeout_ms > gw.config.max_wait_ms:
            raise _wait_error("timeoutMs", params.timeout_ms, gw.config.max_wait_ms)
        rec = self._operation_for(principal, params.operation_id)
        rec = await self._wait(rec, params.timeout_ms)
        view = self.gateway.journal.view(rec, history=True)
        return {"operation": self._wire_for(principal, rec, view)}

    async def operations_resolve(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        """``operations/resolve`` (§6.10) at a gateway: ask the upstream again; forward an operator's resolution to the
        upstream that holds the device's record; record it on the gateway's own record when that upstream cannot be
        asked. Needs ``admin`` or ``operations:resolve``."""
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.has("operations:resolve"):
            raise unauthorized("scope:resolve", principal, "resolve unknown operations", "operations:resolve")
        rec = self._operation_for(principal, params.operation_id)
        if rec.state == "unknown":
            gw.require_journal()
            await self.reconcile(rec)
        if rec.state == "unknown":
            if "upstream" not in rec.private:
                gw.journal._settle_parent_after_reconcile(rec.id)
                if rec.state == "unknown" and params.resolution is not None:
                    try:
                        gw.journal.resolve_locally(rec, params.resolution, principal.id, "gateway program", None)
                    except InvalidTransition as exc:
                        raise refusal("INVALID_ARGUMENT", "resolve:resolution", f"the resolution cannot be recorded: {exc}"[:1500],
                                      field="resolution", hint=INVALID_RESOLUTION_HINT) from None
                if rec.state != "unknown":
                    self._resolved(rec, "operator", principal)
            else:
                await self._resolve_unknown(rec, principal, params.resolution, ctx)
        view = self.gateway.journal.view(rec, history=True)
        return {"operation": self._wire_for(principal, rec, view)}

    async def _resolve_unknown(self, rec: OperationRecord, principal: Principal, resolution: Any,
                               ctx: RequestContext) -> None:
        gw = self.gateway
        namespace = rec.private["upstream"]
        up = self._original_upstream(rec)
        uid = rec.private.get("upstreamOperationId")
        why = (f"upstream {namespace} is not reachable" if up is None or not up.available else
               f"upstream {up.name} has no record of the request" if uid is None else None)
        if why is None and up is not None:
            forward: dict[str, Any] = {"operationId": uid}
            if resolution is not None:
                stated = to_wire(resolution)
                stated["basis"] = f"{resolution.basis} [via gateway {gw.config.id}, principal {principal.id}]"[:2000]
                forward["resolution"] = stated
            try:
                reply = await up.call("operations/resolve", forward, trace=trace_of(ctx))
            except BhmsError as exc:
                if exc.bhms_code != "UNSUPPORTED" and exc.field != "operationId":
                    raise _upstream_refusal(up, exc) from None  # the upstream refused the resolution itself: nothing changed
                why = (f"upstream {up.name} does not offer operations/resolve" if exc.bhms_code == "UNSUPPORTED" else
                       f"upstream {up.name} does not know the operation any more")
            except JsonRpcError as exc:
                why = f"upstream {up.name} does not offer operations/resolve ({exc.message})"
            except (TransportClosed, asyncio.TimeoutError) as exc:
                why = f"upstream {up.name} did not answer ({type(exc).__name__})"
            else:
                if self._original_upstream(rec) is not up or not _matching_action(rec.private, reply.get("operation")):
                    raise BhmsError("STALE", "cannot verify the upstream resolution", may_have_acted=True)
                entries = [h for h in reply["operation"].get("history", []) if h.get("kind") == "reconciliation"]
                by_operator = bool(entries) and "operator" in entries[-1] and resolution is not None
                try:
                    gw.journal.mirror(rec, reply["operation"], source="operations/resolve", operator={
                        "principal": principal.id, "basis": resolution.basis} if by_operator else None)
                except StoreError as exc:
                    gw.journal_failed(exc)
                    raise BhmsError("BUSY", "the gateway's journal cannot be written; the operation is still unknown here",
                                    retry="backoff", hint="retry when the gateway's journal is writable") from None
                self.index(rec)
                if rec.state != "unknown":
                    self._resolved(rec, "operator" if by_operator else "device", principal)
                return
        if resolution is None:
            return  # nobody to ask and nothing stated: the operation stays unknown
        entry = gw.catalog.get(rec.op.get("deviceId", ""))
        action = entry.action(rec.op.get("action", "")) if entry is not None else None
        try:
            gw.journal.resolve_locally(rec, resolution, principal.id, why or "upstream unavailable",
                                       (action or {}).get("output"))
        except InvalidTransition as exc:
            raise refusal("INVALID_ARGUMENT", "resolve:resolution", f"the resolution cannot be recorded: {exc}"[:1500],
                          field="resolution", hint=INVALID_RESOLUTION_HINT) from None
        except StoreError as exc:
            gw.journal_failed(exc)
            raise BhmsError("BUSY", "the gateway's journal cannot be written; the operation is still unknown",
                            retry="backoff", hint="retry when the gateway's journal is writable") from None
        self._resolved(rec, "operator", principal)

    def _resolved(self, rec: OperationRecord, source: str, principal: Principal) -> None:
        self.gateway.record("operation.resolved", severity="warning" if source == "operator" else "info",
                            device_id=rec.op.get("deviceId"), operation_id=rec.id,
                            data={"state": rec.state, "source": source, "principal": principal.id},
                            message=f"{rec.id} left unknown: {rec.state} (resolved by {source})")

    async def operations_list(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        page, cursor = gw.journal.list(principal=None if principal.operations_all else principal.id,
                                       limit=_limit(params.limit, gw.config.max_page_size), after=params.cursor,
                                       device_id=params.device_id, state=params.state,
                                       parent_id=params.parent_operation_id)
        if principal.admin:
            page = [self._wire_for(principal, rec, op) if (rec := gw.journal.get(op["operationId"])) is not None else op
                    for op in page]
        result: dict[str, Any] = {"operations": page}
        if cursor is not None:
            result["nextCursor"] = cursor
        return result

    async def operations_cancel(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        rec = gw.journal.get(params.operation_id)
        if rec is None or not gw.journal.observable(rec):  # as the device server's cancel (Ruling R47)
            raise refusal("INVALID_ARGUMENT", "scope:operations", f"no operation {params.operation_id!r}",
                          field="operationId", hint="use an operationId returned to you")
        if rec.principal != principal.id and not principal.admin:
            raise refusal("UNAUTHORIZED", "ownership:cancel", "only the principal that created an operation (or admin) "
                          "may cancel it", field="operationId", hint="ask its owner, or use stop if the device must "
                          "halt (BHMS-OPS-054)")
        if rec.terminal:
            return {"operation": rec.wire()}
        if rec.op.get("kind") == "program":
            await gw.programs.cancel(rec, params.reason)
            return {"operation": gw.journal.view(rec)}
        await self.cancel_internal(rec, params.reason, trace=trace_of(ctx))
        return {"operation": rec.wire()}

    async def cancel_internal(self, rec: OperationRecord, reason: str | None, *,
                              trace: dict[str, Any] | None = None) -> None:
        gw = self.gateway
        if rec.terminal or "upstream" not in rec.private:
            return
        up = self._original_upstream(rec)
        uid = rec.private.get("upstreamOperationId")
        try:
            if up is None:
                raise TransportClosed("upstream is not mounted")
            if uid is None or not up.available:
                raise up.unavailable() if uid is not None else TransportClosed("not forwarded yet")
            reply = await up.call("operations/cancel", {"operationId": uid, **_reason(reason)}, trace=trace)
            self._apply(rec, reply["operation"], "operations/cancel")
        except (BhmsError, TransportClosed, asyncio.TimeoutError) as exc:
            if isinstance(exc, BhmsError) and not exc.may_have_acted and exc.bhms_code != "DEVICE_UNAVAILABLE":
                raise
            # BHMS-OPS-053: record the request and forward it when the upstream can be reached
            with contextlib.suppress(StoreError):
                gw.journal.mark_private(rec, cancelRequested=True, cancelReason=reason)
                gw.journal.set_cancel(rec, "requested", reason=reason,
                                      detail="recorded by the gateway; forwarded when the upstream is reachable")

    # ------------------------------------------------------------------ mirroring and reconciliation

    def _readback_candidate(self, rec: OperationRecord) -> Upstream | None:
        """Only a retained, uninterrupted history can connect two separate approvals."""
        up = self.gateway.upstreams.get(rec.private.get("upstream", ""))
        if (rec.state == "unknown" and up and up.available and rec.private.get("recoveryCursor")
                and rec.private.get("upstreamIdentity") != up.journal_identity
                and up.recovery_binding and up.recovery_binding == rec.private.get("recoveryBinding")):
            return up
        return None

    def _original_upstream(self, rec: OperationRecord) -> Upstream | None:
        """Never resolve, cancel or retry a previous instrument's work against its replacement."""
        up = self.gateway.upstreams.get(rec.private.get("upstream", ""))
        if up is None:
            return None
        if rec.private.get("upstreamIdentity") != up.journal_identity:
            if up.available and rec.state == "unknown":
                self._note_unreconcilable(rec, "the upstream epoch changed or the original server or principal "
                                              "cannot be verified, so the request is not re-sent")
            return None
        return up

    def _apply(self, rec: OperationRecord, upstream_op: dict[str, Any], source: str) -> None:
        if self._original_upstream(rec) is None or not _matching_action(rec.private, upstream_op):
            return
        gw = self.gateway
        try:
            gw.journal.mirror(rec, upstream_op, source=source)
        except StoreError as exc:
            gw.journal_failed(exc)
            return
        self.index(rec)

    def index(self, rec: OperationRecord) -> None:
        """Remember which upstream operation ``rec`` is, and apply the newest notification that arrived before that."""
        uid = rec.private.get("upstreamOperationId")
        if not uid or rec.terminal:
            return
        key = (rec.private["upstream"], uid)
        self.by_upstream[key] = rec.id
        early = self._early.pop(key, None)
        if early is not None and early[0] == rec.private.get("upstreamIdentity"):
            self._apply(rec, early[1], "notification")

    def gateway_operation_id(self, namespace: str, upstream_operation_id: str) -> str | None:
        """The gateway's id for an upstream operation, also for one that has just settled."""
        key = (namespace, upstream_operation_id)
        return self.by_upstream.get(key) or self._settled_ids.get(key)

    def on_operation_notification(self, up: Upstream, operation: dict[str, Any]) -> None:
        uid = operation.get("operationId")
        if not isinstance(uid, str) or not uid:
            return
        key = (up.name, uid)
        gid = self.by_upstream.get(key)
        rec = self.gateway.journal.get(gid) if gid else None
        if rec is not None:
            if self._original_upstream(rec) is up:
                self._apply(rec, operation, "notification")
            return
        # Notifications can arrive before the forward is journaled. A newly mounted
        # instrument can reuse both this namespace and the upstream's local operation ID.
        self._early[key] = (up.journal_identity, operation)
        while len(self._early) > 1024:
            self._early.popitem(last=False)

    def _became_unknown(self, rec: OperationRecord) -> None:
        self.unknown[rec.id] = rec
        with contextlib.suppress(StoreError):
            self.gateway.events.append("operation.state", severity="warning", device_id=rec.op.get("deviceId"),
                                       operation_id=rec.id, message=rec.op.get("error", {}).get("message"),
                                       data={"state": "unknown", "previousState": "dispatching"})
        self._reconcile_kick.set()

    def _changed(self, rec: OperationRecord, wire: dict[str, Any]) -> None:
        # Admission can commit several transitions together. Replaying its earlier
        # accepted/dispatching snapshots must never erase the final unknown hold.
        if rec.state != "unknown":
            self.unknown.pop(rec.id, None)
        if rec.terminal and rec.private.get("upstreamOperationId"):  # settled: the active map no longer needs it
            key = (rec.private["upstream"], rec.private["upstreamOperationId"])
            if self.by_upstream.pop(key, None) is not None:
                self._settled_ids[key] = rec.id
                while len(self._settled_ids) > 4096:
                    self._settled_ids.popitem(last=False)
        # v0.4 "Ghost Hand" perturbation invalidation: when an effectful action on an actuator settles,
        # invalidate cached observations on every operated target device and emit device.state_perturbed.
        if wire["state"] in ("completed", "unknown") and rec.private.get("effectClass", "none") != "none":
            act_dev = rec.op.get("deviceId")
            if isinstance(act_dev, str):
                targets = self.gateway.topology().operated_targets_of(act_dev)
                for target_did in targets:
                    # Drop retained gateway observations and force next upstream read to be fresh
                    for rkey in [k for k in self._retained if k[0] == target_did]:
                        self._retained.pop(rkey, None)
                    self._perturbed_devices.add(target_did)
                    self.gateway.record(
                        "device.state_perturbed", severity="info", device_id=target_did,
                        operation_id=rec.id,
                        message=f"physical state of {target_did} may have been altered by actuator {act_dev} ({rec.id})",
                        data={"actuatorDeviceId": act_dev, "action": rec.op.get("action"), "operationId": rec.id},
                    )

    def upstream_lost(self, up: Upstream, cause: str) -> None:
        """Operations in flight on ``up`` become ``unknown`` (BHMS-OPS-004)."""
        # A heartbeat stall alone does not end the upstream RPC connection.
        if up.status == "down":
            for sid, route in list(self._streams_map.items()):
                if route.upstream is up and route.bound_client is not None:
                    del self._streams_map[sid]
                    self._release_binding(route)
                    self._unbind_session(sid)
                    up.unregister_ws_binary_forward(route.local_id)
        journal = self.gateway.journal
        for rec in journal.live():
            if rec.private.get("upstream") == up.name and rec.state in ("accepted", "dispatching", "running"):
                try:
                    journal.link_lost(rec, f"upstream {up.name} is {up.status} ({cause}); the device may have acted")
                except StoreError as exc:
                    self.gateway.journal_failed(exc)

    def upstream_back(self, up: Upstream) -> None:
        self._reconcile_kick.set()

    async def _reconcile_loop(self) -> None:
        while True:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._reconcile_kick.wait(), 0.5 if self.unknown else 2.0)
            self._reconcile_kick.clear()
            self._convert_orphans()
            now = time.monotonic()
            for rec in list(self.unknown.values()):
                up = self._readback_candidate(rec) or self._original_upstream(rec)
                if up is not None and up.available and now >= self._retry_at.get(rec.id, 0.0):
                    await self.reconcile(rec)

    def _convert_orphans(self) -> None:
        """Turn pending rows a failed record left behind into ``unknown`` operations once the journal is writable
        (the same idea as the device server's ``flush_unsettled``): their resources stay inhibited until then."""
        gw = self.gateway
        for slot in list(self._orphans):
            if slot in self._forwarding:
                continue
            try:
                gw.require_journal()  # probes the store when it was marked unwritable
            except BhmsError:
                return
            try:
                gw.journal.convert_pending(*slot)
            except StoreError as exc:
                gw.journal_failed(exc)
                return
            del self._orphans[slot]

    async def _refresh(self, rec: OperationRecord, timeout: float = 3.0) -> None:
        if not rec.terminal:
            await self.reconcile(rec, timeout=timeout)

    async def reconcile(self, rec: OperationRecord, *, timeout: float = 3.0) -> bool:
        """Ask the upstream for the truth about ``rec`` and record the answer; True when the record changed."""
        gw = self.gateway
        if rec.terminal or "upstream" not in rec.private:
            return False
        running = self._reconciling.get(rec.id)
        if running is not None:  # one attempt at a time; a caller that needs the answer waits for it
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(running), timeout)
            return False
        readback = self._readback_candidate(rec)
        up = readback or self._original_upstream(rec)
        if up is None or not up.available:
            return False
        done = self._reconciling[rec.id] = asyncio.get_running_loop().create_future()
        try:
            before = (rec.state, rec.op["effect"], rec.op["cancel"]["state"])
            session = up.client
            if readback is not None:
                page = await up.call("events/read", {"after": rec.private["recoveryCursor"],
                                     "types": ["device.replaced"], "limit": 1}, timeout=timeout)
                if (page.get("gap") is not False or page.get("events") != [] or not page.get("cursor")
                        or up.client is not session or self._readback_candidate(rec) is not up):
                    self._note_unreconcilable(rec, "replacement or missing continuity evidence after reapproval")
                    self._retry_at[rec.id] = time.monotonic() + 30
                    return False
            uid = rec.private.get("upstreamOperationId")
            if uid is not None:
                method = "operations/get"
                reply = await up.call(method, {"operationId": uid}, timeout=timeout)
            else:
                # Even within a single epoch the key can expire, the principal can be remapped,
                # or a delayed first dispatch could start after a stop or cancellation.
                method = LOOKUP_METHOD
                info = (up.capabilities.get("extensions") or {}).get(LOOKUP_EXTENSION)
                if not isinstance(info, dict) or info.get("lookup") is not True or not up.principal_id:
                    self._note_unreconcilable(rec, "no scoped lookup available, so the request is not re-sent")
                    return False
                reply = await up.call(method, {
                    "serverName": up.server_name, "epoch": up.epoch, "principalId": up.principal_id,
                    "operationKey": rec.private["upstreamKey"],
                    "requestDigest": intent_digest("actions/invoke", rec.private["upstreamRequest"]),
                }, timeout=timeout)
                if reply.get("resultType") != "complete" or reply.get("found") is not True:
                    self._note_unreconcilable(rec, "no visible matching record, so the request is not re-sent")
                    self._retry_at[rec.id] = time.monotonic() + 5.0
                    return False
            if readback is not None:
                # A later grant may supply a final receipt. Do not restore the old
                # authority for cancellation, command replay, leases or media.
                operation = reply.get("operation")
                if (up.client is not session or self._readback_candidate(rec) is not up
                        or not _matching_action(rec.private, operation)
                        or operation.get("state") not in ("completed", "failed", "canceled", "rejected")):
                    return False
                return gw.journal.mirror(rec, operation, source=method + " after reapproval")
            if self._original_upstream(rec) is not up or not _matching_action(rec.private, reply.get("operation")):
                self._note_unreconcilable(rec, "cannot verify the upstream operation")
                return False
            self._apply(rec, reply["operation"], method)
            if rec.private.get("cancelRequested") and not rec.terminal and rec.op["cancel"]["state"] in (
                    "none", "requested") and rec.private.get("upstreamOperationId"):
                reply = await up.call("operations/cancel", {
                    "operationId": rec.private["upstreamOperationId"], **_reason(rec.private.get("cancelReason"))},
                    timeout=timeout)
                if self._original_upstream(rec) is up and _matching_action(rec.private, reply.get("operation")):
                    gw.journal.mark_private(rec, cancelRequested=False)
                    self._apply(rec, reply["operation"], "operations/cancel")
            return before != (rec.state, rec.op["effect"], rec.op["cancel"]["state"])
        except (BhmsError, JsonRpcError) as exc:
            if rec.private.get("upstreamOperationId") is None and rec.state == "unknown":
                code = exc.bhms_code if isinstance(exc, BhmsError) else exc.code
                self._retry_at[rec.id] = time.monotonic() + 30.0
                self._note_unreconcilable(rec, f"lookup refused ({code}), so the request is not re-sent")
            elif isinstance(exc, BhmsError) and exc.field == "operationId":
                self._note_unreconcilable(rec, "the upstream no longer knows this operation")
            else:
                log.warning("reconciling %s: %s", rec.id, exc)
        except (TransportClosed, asyncio.TimeoutError) as exc:
            log.warning("reconciling %s: %r", rec.id, exc)
        except StoreError as exc:
            gw.journal_failed(exc)
        finally:
            del self._reconciling[rec.id]
            done.set_result(None)
        return False

    def _note_unreconcilable(self, rec: OperationRecord, why: str) -> None:
        if rec.private.get("unreconcilable") == why:
            return
        with contextlib.suppress(StoreError):
            self.gateway.journal.mark_private(rec, unreconcilable=why)
            self.gateway.journal.annotate(rec, "correction", f"cannot be reconciled with the upstream: {why}")

    async def _wait(self, rec: OperationRecord, wait_ms: int) -> OperationRecord:
        """Wait up to ``wait_ms`` for ``rec`` to settle, asking the upstream to wait server-side (BHMS-OPS-060)."""
        gw = self.gateway
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_ms / 1000
        if "upstream" not in rec.private:
            while not rec.settled:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                await gw.journal.wait(rec, min(remaining, 0.5))
            return rec
        while not rec.settled:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            uid = rec.private.get("upstreamOperationId")
            up = self._original_upstream(rec)
            if uid is None or up is None or not up.available:
                await gw.journal.wait(rec, min(remaining, 0.5))
                continue
            limit = (up.client.server.limits.max_wait_ms if up.client and up.client.server else 30_000) / 1000
            chunk = min(remaining, limit)
            try:
                reply = await up.call("operations/wait", {"operationId": uid, "timeoutMs": int(chunk * 1000)},
                                      timeout=chunk + up.cfg.timeout_ms / 1000)
                self._apply(rec, reply["operation"], "operations/wait")
            except (BhmsError, TransportClosed, asyncio.TimeoutError):
                await gw.journal.wait(rec, min(max(0.0, deadline - loop.time()), 0.5))
        return rec

    # ------------------------------------------------------------------ stop

    def interrupt_upstream(self, up: Upstream, device: str | None, reason: str, *, invalidate_samples: bool) -> None:
        """Interrupt affected work on a remote stop or loss of continuity. Never echo a stop."""
        gw = self.gateway
        if gw.upstreams.get(up.name) is not up:
            return
        if device:
            entry = gw.catalog.get(gateway_id(up.name, device))
            entries = [entry] if entry else []
        else:
            entries = gw.catalog.entries_of(up.name)
        if not entries:
            return
        # A gateway-initiated stop can echo through the event stream before
        # _handed_over returns. Its own bookkeeping must still report revoked leases.
        up.abort_queued([e.upstream_id for e in entries])
        for entry in entries:
            if invalidate_samples:
                entry.observation_generation = object()
            name = entry.device_id
            self._stop_gen[name] = self._stop_gen.get(name, 0) + 1
            gw.programs.block_dispatch(name)
        independent = [e for e in entries if not self._handing_over[e.device_id]]
        if independent:
            gw.leases.manager.revoke_covering({r for e in independent for r in e.resources})
            for entry in independent:
                gw.programs.stop_device(entry.device_id, reason)
                gw.streams.stop_device(entry.device_id, reason)
                gw.elicitation.cancel_all_for(device_id=entry.device_id)

    async def stop(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        """``stop`` fan-out; see the module docstring (BHMS-AUTH-020..026)."""
        principal = self.gateway.auth.authenticate(ctx)
        return await self._stop_as(principal, params, ctx)

    async def _stop_as(self, principal: Principal, params: Any, ctx: Any) -> dict[str, Any]:
        gw = self.gateway
        wait_ms = params.wait_ms or 0
        if wait_ms > gw.config.max_wait_ms:
            raise _wait_error("waitMs", wait_ms, gw.config.max_wait_ms)
        if not principal.may_stop_any:
            raise unauthorized("scope:stop", principal, "stop devices", "stop or stop:<deviceGlob>")
        exact = exact_targets(principal, params)
        if exact:
            targets = list(dict.fromkeys(params.device_ids))
        elif params.scope == "all":
            targets = [d for d in gw.catalog if principal.can_stop(d)]
        else:
            requested = list(dict.fromkeys(params.device_ids))
            # v0.4 cascading stopCoupledWith / operatedBy expansion
            topo = gw.topology()
            # Walk the graph once, including when many targets share one cascade.
            seeds = {did for did in requested if did in gw.catalog and principal.can_stop(did)}
            targets = requested + [did for did in topo.stop_coupled_devices(sorted(seeds))
                                   if did not in seeds and did in gw.catalog and principal.can_stop(did)]
        results: dict[str, dict[str, Any]] = {}
        groups: dict[str, list[CatalogEntry]] = {}
        for device_id in targets:
            entry = gw.catalog.get(device_id)
            if entry is None or not principal.can_stop(device_id):
                code, text = ("UNAUTHORIZED", f"you may not stop {device_id}") if entry is not None and \
                    principal.can_read else ("UNKNOWN_DEVICE", f"no device {device_id!r}")
                rule = "scope:stop" if code == "UNAUTHORIZED" else "routing:unknown-device"
                error = refusal(code, rule, text, hint="nothing was stopped on this device; check the id and your "
                                                       "stop scope")
                results[device_id] = {"deviceId": device_id, "outcome": "failed", "evidence": "none",
                                      "canceledOperations": [], "revokedLeases": [], "error": error.to_operation_error()}
            else:
                groups.setdefault(entry.namespace, []).append(entry)
        deadline = wait_ms / 1000 + gw.config.stop_deadline_ms / 1000
        trace = trace_of(ctx)
        stopping = {e.device_id for es in groups.values() for e in es}
        # the operations this stop touches, noted before anything is sent: the upstream may settle some of them (and tell us)
        # before the bookkeeping below runs, and they still get their stop history entry (BHMS-AUTH-021)
        snapshot = [rec for rec in gw.journal.live() if rec.op.get("deviceId") in stopping
                    and rec.state in ("accepted", "dispatching", "running", "unknown")]
        batches: dict[tuple[str, int], list[CatalogEntry]] = {}
        calls: dict[tuple[str, int], asyncio.Task[dict[str, Any]]] = {}
        queued: dict[tuple[str, int], asyncio.Event] = {}
        for namespace, entries in groups.items():  # every upstream at once, bypassing queues (BHMS-AUTH-020)
            for e in entries:
                # A program can cross to another device while the stop request is being handed
                # to this upstream. Close admission for the whole run before yielding.
                gw.programs.block_dispatch(e.device_id)
                self._stop_gen[e.device_id] = self._stop_gen.get(e.device_id, 0) + 1
            up = gw.upstreams[namespace]
            up.abort_queued([e.upstream_id for e in entries])
            limited = exact or not (principal.admin or "stop" in principal.scopes)
            inventory = gw.catalog.entries_of(namespace) if limited else None
            for index, (batch, bounded) in enumerate(stop_batches(entries, inventory)):
                key = (namespace, index)
                batches[key] = batch
                queued[key] = asyncio.Event()
                calls[key] = asyncio.get_running_loop().create_task(up.call(
                    "stop", {"deviceIds": stop_ids(batch), "reason": params.reason, "waitMs": wait_ms},
                    priority=True, trace=trace, timeout=deadline, queued=queued[key], exact_stop=bounded))
        self._handing_over.update(stopping)
        try:
            await self._handed_over(calls, queued)  # every request is on the wire before bookkeeping (BHMS-AUTH-021)
        finally:
            for name in stopping:
                self._handing_over[name] -= 1
                if not self._handing_over[name]:
                    del self._handing_over[name]
        degraded = self._stop_bookkeeping([e for es in groups.values() for e in es], params.reason, results, snapshot)
        if calls:
            await asyncio.wait(list(calls.values()), timeout=deadline)
        for key, task in calls.items():
            self._stop_results(batches[key], task, results, params.reason)
        out = []
        for device_id in targets:
            result = results[device_id]
            if degraded or not gw.journal_ok:
                result["detail"] = "degraded-audit"
            out.append(result)
        return {"stops": out}

    async def _handed_over(self, calls: dict[tuple[str, int], asyncio.Task[dict[str, Any]]],
                           queued: dict[tuple[str, int], asyncio.Event]) -> None:
        """Wait until each upstream's stop request has been handed to its transport (or cannot be: the call failed)."""
        async def one(key: tuple[str, int]) -> None:
            waiter = asyncio.ensure_future(queued[key].wait())
            await asyncio.wait({waiter, calls[key]}, timeout=1.0, return_when=asyncio.FIRST_COMPLETED)
            waiter.cancel()
            client = self.gateway.upstreams[key[0]].client
            if queued[key].is_set() and client is not None:
                with contextlib.suppress(asyncio.TimeoutError, TransportClosed):
                    await asyncio.wait_for(client.session.flushed(), 1.0)

        await asyncio.gather(*(one(key) for key in calls))

    def _stop_bookkeeping(self, entries: list[CatalogEntry], reason: str, results: dict[str, dict[str, Any]],
                          snapshot: Iterable[OperationRecord] = ()) -> bool:
        """The gateway's own part of BHMS-AUTH-021: record the stop on its operations, revoke its leases."""
        gw = self.gateway
        degraded = False
        topo = gw.topology()
        covering = {e.device_id: [lease.lease_id for lease in gw.leases.manager.active()
                                  if topo.overlaps(e.resources, lease.resources)] for e in entries}
        gw.leases.manager.revoke_covering({r for e in entries for r in e.resources})
        wanted = {e.device_id for e in entries}
        live_by_device: dict[str, list[OperationRecord]] = {}
        for rec in gw.journal.live():  # one pass over the live operations, one query for the unknown ones
            if rec.op.get("deviceId") in wanted and rec.state in ("accepted", "dispatching", "running", "unknown"):
                live_by_device.setdefault(rec.op["deviceId"], []).append(rec)
        for rec in snapshot:
            if rec not in live_by_device.get(rec.op["deviceId"], ()):
                live_by_device.setdefault(rec.op["deviceId"], []).append(rec)
        for row in gw.journal.store.operations_in_states(["unknown"]):  # unknown operations are not "live": one query
            device = row.record.get("deviceId", "")
            unknown = gw.journal.get(row.id) if device in wanted else None
            if unknown is not None and unknown not in live_by_device.get(device, ()):
                live_by_device.setdefault(device, []).append(unknown)
        for entry in entries:
            if gw.programs.stop_device(entry.device_id, reason):
                degraded = True
            gw.streams.stop_device(entry.device_id, reason)
            gw.elicitation.cancel_all_for(device_id=entry.device_id)
            for hook in getattr(gw, "_stop_hooks", ()):
                with contextlib.suppress(Exception):
                    hook(entry.device_id, reason)
            revoked = covering[entry.device_id]  # a cross-device lease is reported on every device it covered
            canceled: list[str] = []
            requested: list[str] = []
            for rec in live_by_device.get(entry.device_id, ()):
                try:
                    gw.journal.annotate(rec, "stop", f"stop: {reason}")
                    if not rec.terminal and rec.op["cancel"]["state"] in ("none", "refused"):
                        gw.journal.set_cancel(rec, "requested", reason=f"stop: {reason}")
                except StoreError as exc:
                    degraded = True
                    gw.journal_failed(exc)
                if not rec.terminal:  # one that settled before this ran keeps its stop entry, but nothing was asked of it
                    requested.append(rec.id)
            results[entry.device_id] = {"deviceId": entry.device_id, "canceledOperations": canceled,
                                        "revokedLeases": revoked, **({"cancelRequestedOperations": requested}
                                                                     if requested else {})}
        return degraded

    def _stop_results(self, entries: list[CatalogEntry], task: asyncio.Task[dict[str, Any]],
                      results: dict[str, dict[str, Any]], reason: str) -> None:
        gw = self.gateway
        namespace = entries[0].namespace
        if task.done() and not task.cancelled() and task.exception() is None:
            reports = stop_reports(task.result())
            for entry in entries:
                mine = results[entry.device_id]
                stop = reports.get(entry.upstream_id)
                if stop is None:
                    error = BhmsError("DEVICE_UNAVAILABLE", "missing, duplicate or invalid upstream stop report",
                                      may_have_acted=True, retry="never", hint="check the device before proceeding")
                    mine.update(outcome="failed", evidence="none", error=error.to_operation_error())
                    with contextlib.suppress(StoreError):
                        gw.events.append("stop", severity="warning", device_id=entry.device_id, message=reason[:1000],
                                         data={"outcome": "failed", "reason": reason})
                    continue
                merged = {**stop, "deviceId": entry.device_id}
                for member in ("canceledOperations", "cancelRequestedOperations"):
                    ids = [gid for uid in stop.get(member, [])
                           if (gid := self.gateway_operation_id(namespace, uid)) is not None]
                    mine_ids = mine.get(member, [])
                    combined = list(dict.fromkeys([*ids, *mine_ids]))
                    if member == "cancelRequestedOperations":  # an operation moved to canceled is not merely requested
                        combined = [i for i in combined if i not in merged.get("canceledOperations", ())]
                    if combined or member == "canceledOperations":
                        merged[member] = combined
                    else:
                        merged.pop(member, None)
                mapped = [gw.leases.gateway_lease_of(lid) for lid in stop.get("revokedLeases", [])]
                merged["revokedLeases"] = list(dict.fromkeys([*[m for m in mapped if m], *mine["revokedLeases"]]))
                results[entry.device_id] = merged
                if merged["outcome"] == "confirmed":
                    self._lift_inhibition(entry)
            return
        for entry in entries:
            mine = results[entry.device_id]
            exc = task.exception() if task.done() and not task.cancelled() else None
            if not task.done() or (isinstance(exc, BhmsError) and exc.bhms_code == "DEADLINE_EXCEEDED"):
                mine.update(outcome="initiated", evidence="none", detail=(
                    f"upstream {namespace} did not answer within the deadline; the stop request was sent and a later "
                    "stop event carries the outcome"))
                if entry is entries[0]:
                    task.add_done_callback(partial(self._late_stop, entries, reason=reason))
                continue
            sent = not (isinstance(exc, BhmsError) and not exc.may_have_acted)
            error = (exc if isinstance(exc, BhmsError) else BhmsError(
                "DEVICE_UNAVAILABLE", f"upstream {namespace} failed while stopping: {exc}"[:500], may_have_acted=True,
                hint="the stop may or may not have been received; use the installation's independent emergency "
                     "stop if the device must halt now"))
            mine.update(outcome="failed", evidence="none", error=error.to_operation_error())
            if sent:
                mine["detail"] = "the stop request may have been received by the upstream"
        for entry in entries:
            with contextlib.suppress(StoreError):
                gw.events.append("stop", severity="warning", device_id=entry.device_id, message=reason[:1000],
                                 data={"outcome": results[entry.device_id]["outcome"], "reason": reason})

    def _late_stop(self, entries: list[CatalogEntry], task: asyncio.Future[dict[str, Any]], reason: str) -> None:
        if task.cancelled() or task.exception() is not None:
            return
        reports = stop_reports(task.result())
        for entry in entries:
            stop = reports.get(entry.upstream_id)
            outcome = stop["outcome"] if stop else "failed"
            if outcome == "confirmed":
                self._lift_inhibition(entry)
            with contextlib.suppress(StoreError):
                self.gateway.events.append("stop", severity="warning", device_id=entry.device_id,
                                           message=reason[:1000], data={"outcome": outcome, "reason": reason, "phase": "outcome"})

    def endpoint_purged(self, namespace: str, upstream_operation_ids: Iterable[str]) -> None:
        """The upstream proved (``device.epoch`` with ``purged``: an advanced persistent compact boot epoch or an accepted
        NEW_SESSION) that its endpoint discarded the work of exactly these operations. They stay as they are (``unknown`` keeps
        its outcome) but stop blocking their resources (BHMS-OPS-042). Only the listed operations are covered: work dispatched
        after the proof, or one this gateway cannot map (e.g. after a restart that lost the event), keeps its inhibition."""
        for upstream_id in upstream_operation_ids:
            gid = self.gateway_operation_id(namespace, upstream_id)
            rec = self.gateway.journal.get(gid) if gid else None
            if rec is not None and not rec.terminal:
                self._lift_purged(rec)

    def _lift_purged(self, rec: OperationRecord) -> None:
        with contextlib.suppress(StoreError):
            self.gateway.journal.mark_private(rec, inhibitionLifted=True)
            self.gateway.journal.annotate(rec, "evidence", "the endpoint's boot epoch advanced, which proves it purged the "
                                                           "old work: the resource inhibition is lifted; the outcome is still unknown")

    def _lift_inhibition(self, entry: CatalogEntry) -> None:
        """A confirmed stop lifts the unknown-operation inhibition of the device's operations (BHMS-OPS-042)."""
        for rec in list(self.unknown.values()):
            if rec.op.get("deviceId") == entry.device_id:
                with contextlib.suppress(StoreError):
                    self.gateway.journal.mark_private(rec, inhibitionLifted=True)
                    self.gateway.journal.annotate(rec, "stop", "a confirmed stop lifted the resource inhibition; the "
                                                               "outcome is still unknown")

    # ------------------------------------------------------------------ leases, events, subscriptions

    async def leases_acquire(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        if isinstance(params, dict):
            lease = await self.gateway.leases.acquire(
                principal, params["resources"], params["ttlMs"], params.get("waitMs"),
                trace_of(ctx), priority=int(params.get("priority", 0)),
            )
        else:
            lease = await self.gateway.leases.acquire(principal, params.resources, params.ttl_ms, params.wait_ms,
                                                      trace_of(ctx), priority=int(getattr(params, "priority", None) or 0))
        return {"lease": lease.wire()}

    async def leases_renew(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        return {"lease": (await self.gateway.leases.renew(principal, params.lease_id, params.ttl_ms,
                                                          trace_of(ctx))).wire()}

    async def leases_release(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        return {"lease": (await self.gateway.leases.release(principal, params.lease_id, trace_of(ctx))).wire()}

    async def leases_delegate(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        parent_id = raw_p.get("parentLeaseId")
        delegate_to = raw_p.get("delegateTo")
        if not isinstance(parent_id, str) or not isinstance(delegate_to, str) or not delegate_to:
            raise BhmsError("INVALID_ARGUMENT", "parentLeaseId and delegateTo are required")
        sub = self.gateway.leases.delegate(
            principal, parent_id, delegate_to=delegate_to,
            resources=raw_p.get("resources"), ttl_ms=raw_p.get("ttlMs"),
            allowed_actions=raw_p.get("allowedActions"),
        )
        return {"lease": sub.wire()}

    async def leases_list(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "list leases", "read")
        res = self.gateway.leases.list_leases(principal)
        if params.resource:
            res["leases"] = [lease for lease in res["leases"] if params.resource in lease["resources"]]
        return res

    async def events_read(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "read events", "read")
        events, cursor, gap = gw.events.read(after=params.after, limit=_limit(params.limit, gw.config.max_page_size),
                                             device_id=params.device_id, types=params.types)
        return {"events": events, "cursor": cursor, "gap": gap}

    async def listen(self, params: Any, ctx: RequestContext) -> Any:
        principal = self.gateway.auth.authenticate(ctx)
        return self.gateway.subscriptions.listen(principal, params, ctx)

    async def programs_run(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if params.wait_ms is not None and params.wait_ms > gw.config.max_wait_ms:
            raise _wait_error("waitMs", params.wait_ms, gw.config.max_wait_ms)
        rec, replayed = await gw.programs.run(principal, params, ctx.params)
        if params.wait_ms:
            rec = await gw.journal.wait(rec, params.wait_ms / 1000)
        return {"operation": gw.journal.view(rec), "replayed": replayed}

    async def programs_register(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        return {"info": await self.gateway.programs.register(principal, ctx.params["program"])}

    async def programs_get(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        program, info = self.gateway.programs.get(principal, params.digest)
        return {"program": program, "info": info}

    async def programs_list(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        principal = self.gateway.auth.authenticate(ctx)
        infos, cursor = self.gateway.programs.list(principal, params.cursor, _limit(params.limit, self.gateway.config.max_page_size))
        result: dict[str, Any] = {"programs": infos}
        if cursor is not None:
            result["nextCursor"] = cursor
        return result

    async def programs_validate(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        from bhms.protocol.canonical import digest as compute_digest

        principal = self.gateway.auth.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        prog = raw_p.get("program")
        if not isinstance(prog, dict):
            raise BhmsError("INVALID_ARGUMENT", "program object is required", field="program")
        try:
            self.gateway.programs.validate_only(principal, prog, arguments=raw_p.get("arguments"))
            return {"valid": True, "digest": compute_digest(prog), "issues": []}
        except BhmsError as exc:
            return {"valid": False, "issues": [{"bhmsCode": exc.bhms_code, "field": exc.field,
                                                "message": exc.message, "hint": exc.hint}]}

    # ------------------------------------------------------------------ manuals (v0.4)

    async def manuals_toc(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        from bhms.runtime.budgets import principal_wire

        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "read manuals", "read")
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        did = raw_p.get("deviceId")
        pw = principal_wire(principal, gw.budgets)
        topo_wire = gw.topology().wire()
        if did:
            entry = self._visible(principal, did)
            served_desc, _ = gw.policy.served(entry, principal)
            local = gw.manuals.toc_device(
                served_desc, principal_id=principal.id, scopes=principal.scopes,
                budgets=pw.get("budgets"), topology=topo_wire,
                all_action_names=set(entry.description.get("actions", ())),
            )
            # Merge any authored chapters from upstream if Gateway has no local override
            up = gw.upstreams.get(entry.namespace)
            if gw.manuals.get_device_manual(did) is None and up is not None and up.available and "manuals" in up.capabilities:
                with contextlib.suppress(Exception):
                    up_toc = await up.call("manuals/toc", {"deviceId": entry.upstream_id}, trace=trace_of(ctx))
                    existing_ids = {s["id"] for s in local["sections"]}
                    for sec in up_toc.get("sections", []):
                        if sec.get("id") not in existing_ids and sec.get("id") != "enforced_constraints":
                            local["sections"].append(sec)
                    if up_toc.get("title"):
                        local["title"] = up_toc["title"]
                    if up_toc.get("provenance"):
                        local["provenance"] = up_toc["provenance"]
                    if up_toc.get("stale"):
                        local["stale"] = True
                    if up_toc.get("format"):
                        local["format"] = up_toc["format"]
            return local
        summaries = [gw.policy.summary(e, principal, self.status_of(e)) for e in gw.catalog.after(None)]
        return gw.manuals.toc_server(
            summaries, principal_id=principal.id, scopes=principal.scopes,
            budgets=pw.get("budgets"), topology=topo_wire, instructions=gw.config.instructions,
        )

    async def manuals_read(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        from bhms.runtime.budgets import principal_wire

        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "read manuals", "read")
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        did = raw_p.get("deviceId")
        sections = raw_p.get("sections") or ["enforced_constraints", "overview"]
        if not isinstance(sections, list) or not all(isinstance(s, str) for s in sections):
            raise BhmsError("INVALID_ARGUMENT", "sections must be a list of section id strings", field="sections")
        pw = principal_wire(principal, gw.budgets)
        topo_wire = gw.topology().wire()
        if did:
            entry = self._visible(principal, did)
            served_desc, _ = gw.policy.served(entry, principal)
            all_acts = set(entry.description.get("actions", ()))
            # If gateway has no local override, fetch authored sections from upstream and keep gateway's live enforced_constraints!
            up = gw.upstreams.get(entry.namespace)
            if gw.manuals.get_device_manual(did) is None and up is not None and up.available and "manuals" in up.capabilities:
                non_ec = [s for s in sections if s != "enforced_constraints"]
                up_sections: dict[str, dict[str, Any]] = {}
                up_title = served_desc.get("name", did)
                up_prov = "operator-commissioned"
                up_stale = False
                up_format: str | None = None
                if non_ec:
                    with contextlib.suppress(Exception):
                        up_res = await up.call("manuals/read", {"deviceId": entry.upstream_id, "sections": non_ec},
                                               trace=trace_of(ctx))
                        for sec in up_res.get("sections", []):
                            up_sections[sec["id"]] = sec
                        up_title = up_res.get("title", up_title)
                        up_prov = up_res.get("provenance", up_prov)
                        up_stale = bool(up_res.get("stale", False))
                        up_format = up_res.get("format")
                if up_sections:
                    from bhms.runtime.manuals import ManualSection, _filter_section_for_scope, synthesize_device_constraints

                    allowed_acts = set((served_desc.get("actions") or {}).keys())
                    ec = synthesize_device_constraints(
                        served_desc, principal_id=principal.id, scopes=principal.scopes,
                        budgets=pw.get("budgets"), topology=topo_wire,
                    )
                    out_secs: list[dict[str, Any]] = []
                    for sid in sections:
                        if sid == "enforced_constraints":
                            out_secs.append(ec.wire())
                        elif sid in up_sections:
                            raw_s = up_sections[sid]
                            ms = ManualSection(
                                id=sid, title=raw_s.get("title") or sid, content=raw_s.get("content", ""),
                                source=raw_s.get("source", "authored"), references=raw_s.get("references") or {},
                            )
                            out_secs.append(_filter_section_for_scope(ms, allowed_acts, all_acts).wire())
                        else:
                            local_one = gw.manuals.read_device(
                                served_desc, [sid], principal_id=principal.id, scopes=principal.scopes,
                                budgets=pw.get("budgets"), topology=topo_wire, all_action_names=all_acts,
                            )
                            out_secs.extend(local_one["sections"])
                    out_doc: dict[str, Any] = {
                        "target": {"scope": "device", "deviceId": did},
                        "title": up_title,
                        "provenance": up_prov,
                        "pinnedTo": {
                            k: v for k, v in (
                                ("schemaDigest", served_desc.get("schemaDigest") or served_desc.get("digest")),
                                ("effectiveDigest", served_desc.get("effectiveDigest") or served_desc.get("digest")),
                            ) if v
                        },
                        "stale": up_stale,
                        "ttlMs": 60_000,
                        "cacheScope": "private",
                        "sections": out_secs,
                    }
                    if up_format:
                        out_doc["format"] = up_format
                    return out_doc
            return gw.manuals.read_device(
                served_desc, sections, principal_id=principal.id, scopes=principal.scopes,
                budgets=pw.get("budgets"), topology=topo_wire, all_action_names=all_acts,
            )
        summaries = [gw.policy.summary(e, principal, self.status_of(e)) for e in gw.catalog.after(None)]
        return gw.manuals.read_server(
            summaries, sections, principal_id=principal.id, scopes=principal.scopes,
            budgets=pw.get("budgets"), topology=topo_wire, instructions=gw.config.instructions,
        )

    async def blobs_write(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        import base64
        import binascii

        principal = self.gateway.auth.authenticate(ctx)
        if not principal.can_blob_write:
            raise unauthorized("scope:blobs:write", principal, "write blobs", "blobs:write or invoke")
        try:
            raw = base64.b64decode(params.data_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise BhmsError("INVALID_ARGUMENT", f"invalid base64 payload: {exc}", field="dataBase64",
                            hint="pass standard base64-encoded bytes") from None
        target_dev = ctx.params.get("targetDeviceId") if isinstance(ctx.params, dict) else None
        desc = await self.write_blob_for(raw, params.media_type, params.ttl_ms, principal, target_dev,
                                         trace=trace_of(ctx))
        return {"blob": desc}

    async def write_blob_for(self, raw: bytes, media_type: str, ttl_ms: int | None,
                             principal: Principal | None, target_device_id: str | None = None, *,
                             trace: dict[str, str] | None = None) -> dict[str, Any]:
        """Write a blob locally or forward directly to a target upstream server when ``target_device_id`` is given."""
        import base64

        gw = self.gateway
        if principal is not None and not principal.can_blob_write:
            raise unauthorized("scope:blobs:write", principal, "write blobs", "blobs:write or invoke")
        creator = principal.id if principal is not None else None
        if target_device_id:
            entry = self._visible(principal, target_device_id) if principal is not None else gw.catalog.get(target_device_id)
            if entry is not None:
                up = gw.upstreams.get(entry.namespace)
                if up is not None and up.available and "blobs" in up.capabilities:
                    payload: dict[str, Any] = {
                        "mediaType": media_type,
                        "dataBase64": base64.b64encode(raw).decode("ascii"),
                    }
                    if ttl_ms is not None:
                        payload["ttlMs"] = ttl_ms
                    before = media_identity(up)
                    reply = await up.call("blobs/write", payload, trace=trace)
                    if before != media_identity(up) or gw.upstreams.get(entry.namespace) is not up:
                        raise BhmsError("DEVICE_UNAVAILABLE", "destination changed during upload", may_have_acted=True)
                    return self.media.upload(reply["blob"], up, creator, raw, media_type)
                if up is None or not up.available:
                    raise BhmsError("DEVICE_UNAVAILABLE", "blob destination is unavailable")
                raise BhmsError("UNSUPPORTED", "the selected device server does not store blobs")
            raise BhmsError("UNKNOWN_DEVICE", "unknown blob destination")
        return gw.blobs.write(raw, media_type, ttl_ms=ttl_ms, creator=creator)

    async def resolve_blob(self, blob_id: str, offset: int | None = None, length: int | None = None, *,
                           principal: Principal | None = None, trace: dict[str, Any] | None = None) -> tuple[dict[str, Any], bytes]:
        """Unknown references are local misses. Never search other instruments for the same ID."""
        if blob_id.startswith("gblob-"):
            return await self.media.read(blob_id, principal, offset, length, trace)
        return self.gateway.blobs.read(blob_id, offset=offset, length=length)

    async def blobs_read(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        import base64

        principal = self.gateway.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "read blobs", "read")
        desc, raw = await self.resolve_blob(params.blob_id, params.offset, params.length,
                                            principal=principal, trace=trace_of(ctx))
        return {"blob": desc, "dataBase64": base64.b64encode(raw).decode("ascii")}

    async def delete_blob_for(self, blob_id: str, principal: Principal | None, *,
                              trace: dict[str, str] | None = None) -> bool:
        if blob_id.startswith("gblob-"):
            return await self.media.delete(blob_id, principal, trace)
        return self.gateway.blobs.delete(blob_id, principal_id=principal.id if principal else None,
                                         is_admin=principal is None or principal.admin)

    async def blobs_delete(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "delete blobs", "read")
        deleted = await self.delete_blob_for(params.blob_id, principal, trace=trace_of(ctx))
        return {"deleted": deleted}

    def _stream_routes(self) -> dict[str, _StreamRoute]:
        return self._streams_map

    async def _open_route(self, principal: Principal, entry: CatalogEntry, forward: dict[str, Any],
                          ctx: RequestContext, *, sink: str | None = None,
                          lease_id: str | None = None) -> dict[str, Any]:
        self.gateway.streams.reserve_remote()
        try:
            return await self._bind_route(principal, entry, forward, ctx, sink, lease_id)
        except BaseException:
            self.gateway.streams.release_remote()
            raise

    def _release_binding(self, route: _StreamRoute) -> None:
        self._stream_bindings.remove(route.binding)
        self.gateway.streams.release_remote()

    async def _bind_route(self, principal: Principal, entry: CatalogEntry, forward: dict[str, Any],
                          ctx: RequestContext, sink: str | None, lease_id: str | None) -> dict[str, Any]:
        up = self.gateway.upstreams[entry.namespace]
        identity = tuple(media_identity(up))
        # Negotiate each hop separately. The downstream lifetime is enforced
        # here even when an older device requires explicit streams/close.
        binary = ctx.method == "streams/open" and ctx.params.get("delivery") == "ws-binary"
        bound = forward.pop("closeOnDisconnect", False) or binary
        upstream_client = None
        if bound and supports_disconnect(up.capabilities.get("extensions"), up.epoch):
            forward["closeOnDisconnect"] = True
            upstream_client = up.client
        reply = await up.call("streams/open", forward, trace=trace_of(ctx))
        stream = dict(reply["stream"])
        local_id = stream.get("streamId")
        if not isinstance(local_id, str) or not 1 <= len(local_id) <= 128:
            raise BhmsError("INTERNAL", "upstream returned an invalid stream ID")
        route = _StreamRoute(up, identity, local_id, entry.device_id, entry.upstream_id, forward["source"],
                             principal.id, sink, lease_id, binary, upstream_client)
        # A mismatched descriptor may point to another viewer's stream. Do not close it.
        route.check_producer(stream)
        if not route.matches(self.gateway) or (upstream_client is not None and up.status == "down"):
            raise BhmsError("DEVICE_UNAVAILABLE", "upstream changed during stream setup")
        # Two independent cameras may return the same opaque local ID.
        if route.binding in self._stream_bindings:
            raise BhmsError("INTERNAL", "upstream stream ID is already in use")
        sid = "gstr-" + uuid.uuid4().hex
        self._stream_bindings.add(route.binding)
        self._streams_map[sid] = route
        return {**reply, "stream": {**stream, "streamId": sid, "deviceId": entry.device_id}}

    def _route_for(self, sid: str, principal: Principal) -> _StreamRoute | None:
        route = self._streams_map.get(sid)
        if route is None:
            self.gateway.streams.require_owner(sid, principal.id)
            return None
        if route.owner != principal.id:
            raise BhmsError("UNAUTHORIZED", "stream belongs to another principal")
        if not route.matches(self.gateway):
            self._streams_map.pop(sid)
            self._release_binding(route)
            self._unbind_session(sid)
            raise BhmsError("DEVICE_UNAVAILABLE", "the server that issued this stream changed")
        return route

    def _unbind_session(self, sid: str) -> None:
        task = self._stream_sessions.pop(sid, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def _close_upstream_stream(self, sid: str) -> bool:
        route = self._stream_routes().pop(sid, None)
        self._unbind_session(sid)
        if not route:
            return False
        try:
            if not route.matches(self.gateway):
                return False
            up = route.upstream
            up.unregister_ws_binary_forward(route.local_id)
            result = await up.call("streams/close", {"streamId": route.local_id}, timeout=2.0, priority=True)
            return bool(result["closed"])
        finally:
            self._release_binding(route)

    async def _close_routes(self, *ids: str | None) -> None:
        await asyncio.gather(*(self._close_upstream_stream(sid) for sid in ids if sid), return_exceptions=True)

    def detach_streams(self, up: Upstream) -> list[str]:
        """Remove handles synchronously. The caller closes them on the original connection."""
        for entry in self.gateway.catalog.entries_of(up.name):
            self.gateway.streams.stop_device(entry.device_id, "removed")
        routes = self._stream_routes()
        ids = []
        for sid, route in list(routes.items()):
            if route.upstream is not up:
                continue
            del routes[sid]
            self._release_binding(route)
            self._unbind_session(sid)
            up.unregister_ws_binary_forward(route.local_id)
            if route.matches(self.gateway):
                ids.append(route.local_id)
        for key in list(self._retained):
            if key[0].startswith(up.name + "/"):
                del self._retained[key]
        return ids

    def close_lease_streams(self, lease_id: str) -> None:
        ids = [sid for sid, route in self._streams_map.items() if route.lease_id == lease_id]
        if ids:
            self.spawn(self._close_routes(*ids))

    def _check_sink(self, principal: Principal, entry: CatalogEntry, source: str, lease_id: str | None) -> None:
        if not principal.can_write_stream(entry.device_id, source):
            raise unauthorized("scope:invoke", principal, f"write to {entry.device_id}/{source}",
                               f"invoke:{entry.device_id}/{source} or streams:write")
        self.gateway.upstreams[entry.namespace].require_writable()
        self.gateway.leases.manager.admit(principal, lease_id, entry.resources, required=False,
                                          action_ref=f"{entry.device_id}/{source}")

    async def _open_sink_route(self, principal: Principal, entry: CatalogEntry, source: str,
                               lease_id: str | None, forward: dict[str, Any], ctx: RequestContext) -> dict[str, Any]:
        self._check_sink(principal, entry, source, lease_id)
        gw = self.gateway
        forward.pop("leaseId", None)
        if lease_id:
            upstream_id = gw.leases.upstream_lease_id(lease_id, entry.namespace)
            if upstream_id:
                forward["leaseId"] = upstream_id
        reply = await self._open_route(principal, entry, forward, ctx, sink=source, lease_id=lease_id)
        sid = reply["stream"]["streamId"]
        try:
            # The lease may end during the upstream round trip.
            self._check_sink(principal, entry, source, lease_id)
        except BhmsError:
            await self._close_routes(sid)
            raise
        return reply

    async def resolve_stream_pull(self, stream_id: str, principal: Principal,
                                  timeout_ms: int = 1000) -> list[tuple[dict[str, Any], bytes]]:
        """Pull raw frames from a local OR upstream stream (used by Gateway http-octet ``GET /streams/{id}``)."""
        gw = self.gateway
        route = self._route_for(stream_id, principal)
        if route is not None and route.binary:
            raise BhmsError("UNSUPPORTED", "binary frames are already being sent on this connection")
        if route is None:
            return await gw.streams.pull_raw(stream_id, max_frames=1, timeout_ms=timeout_ms)
        up = route.upstream
        reply = await up.call("streams/pull", {"streamId": route.local_id, "maxFrames": 1, "timeoutMs": timeout_ms},
                              timeout=up.cfg.timeout_ms / 1000.0 + timeout_ms / 1000.0)
        if self._route_for(stream_id, principal) is not route:
            raise BhmsError("STALE", "stream closed while waiting for a frame", field="streamId")
        if reply.get("closed") and not reply.get("frames"):
            raise BhmsError("STALE", "upstream stream closed", field="streamId")
        out: list[tuple[dict[str, Any], bytes]] = []
        for f in reply.get("frames", []):
            hdr = self._project_frame(f, stream_id, route)
            if isinstance(hdr.get("dataBase64"), str):
                raw = self._inline_bytes(hdr)
                del hdr["dataBase64"]
            elif isinstance(hdr.get("blobId"), str):
                _, raw = await self.resolve_blob(hdr["blobId"], principal=principal)
            else:
                raise BhmsError("INTERNAL", "upstream omitted stream frame data")
            out.append((hdr, raw))
        return out

    @staticmethod
    def _inline_bytes(frame: dict[str, Any]) -> bytes:
        import base64
        import hashlib

        try:
            raw = base64.b64decode(frame["dataBase64"], validate=True)
        except (KeyError, TypeError, ValueError):
            raise BhmsError("INTERNAL", "upstream returned malformed frame data") from None
        if len(raw) != frame.get("byteLength") or "sha256:" + hashlib.sha256(raw).hexdigest() != frame.get("digest"):
            raise BhmsError("INTERNAL", "upstream frame failed integrity checks")
        return raw

    def _project_frame(self, frame: dict[str, Any], sid: str, route: _StreamRoute) -> dict[str, Any]:
        route.check_producer(frame)
        return self.media.project({**frame, "streamId": sid, "deviceId": route.device_id}, route.upstream, route.owner)

    async def push_stream_for(self, stream_id: str, raw: bytes, media_type: str | None,
                              pts_ns: int | None, principal: Principal | None, *,
                              eos: bool = False, metadata: dict[str, Any] | None = None,
                              trace: dict[str, str] | None = None) -> dict[str, Any]:
        """Push a frame into a local OR upstream sink stream (used by RPC ``streams/push`` and ``POST /streams/{id}``)."""
        import base64

        gw = self.gateway
        if principal is None:
            raise BhmsError("UNAUTHORIZED", "a principal is required to write to a sink")
        route = self._route_for(stream_id, principal)
        if route is not None:
            if route.sink is None:
                raise BhmsError("INVALID_ARGUMENT", "stream is not a sink", field="streamId")
            self._check_sink(principal, self._visible(principal, route.device_id), route.sink, route.lease_id)
            up = route.upstream
            payload: dict[str, Any] = {
                "streamId": route.local_id,
                "dataBase64": base64.b64encode(raw).decode("ascii"),
            }
            if media_type is not None:
                payload["mediaType"] = media_type
            if pts_ns is not None:
                payload["ptsNs"] = int(pts_ns)
            if metadata is not None:
                payload["metadata"] = metadata
            if eos:
                payload["eos"] = True
            result = await up.call("streams/push", payload, trace=trace)
            if "frame" in result:
                result["frame"] = self._project_frame(result["frame"], stream_id, route)
            return result
        st = gw.streams.get_stream(stream_id)
        if st is None:
            raise BhmsError("INVALID_ARGUMENT", f"no stream {stream_id!r}", field="streamId")
        self._check_sink(principal, self._visible(principal, st.device_id), st.source, st.lease_id)
        return await gw.streams.push_sink(stream_id, raw, media_type=media_type, pts_ns=pts_ns,
                                          metadata=metadata, eos=eos)

    async def _watch_stream_session(self, up: Upstream, sid: str, ctx: RequestContext,
                              principal: Principal, *, relay: bool) -> None:
        """End a bound stream with its connection, optionally relaying binary frames."""
        from bhms.transport.websocket import encode_ws_binary_frame

        gw = self.gateway
        marker = asyncio.current_task()
        try:
            if not relay:
                await ctx.session.wait_closed()
                return
            while not ctx.session.closed and self._stream_sessions.get(sid) is marker:
                active = gw.auth.authenticate(ctx)
                if not active.can_read or active.id != principal.id:
                    return
                route = self._route_for(sid, active)
                if route is None:
                    return
                result = await up.call("streams/pull", {"streamId": route.local_id, "maxFrames": 1, "timeoutMs": 250},
                                       timeout=2.0)
                if result.get("closed"):
                    break
                for frame in result["frames"]:
                    active = gw.auth.authenticate(ctx)
                    if (ctx.session.closed or self._stream_sessions.get(sid) is not marker
                            or not active.can_read or active.id != principal.id
                            or not route.matches(gw)):
                        return
                    route.check_producer(frame)
                    raw = self._inline_bytes(frame)
                    await ctx.session.transport.send_binary(encode_ws_binary_frame(
                        sid, frame["sequence"], frame["mediaType"], raw, pts_ns=frame.get("ptsNs")
                    ))
        except (BhmsError, TransportClosed, OSError, ValueError, KeyError, TypeError):
            return
        finally:
            if self._stream_sessions.get(sid) is marker:
                self._stream_sessions.pop(sid, None)
                await self._close_routes(sid)

    @staticmethod
    def _forwards_streams(up: Upstream) -> bool:
        # Never replace an unavailable remote feed with a local queue.
        if not up.available:
            raise up.unavailable()
        return "streams" in up.capabilities

    async def streams_open(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        direction = ctx.params.get("direction", "source") if isinstance(ctx.params, dict) else "source"
        if direction in ("sink", "duplex"):
            entry = self._visible(principal, params.device_id)
            self._check_sink(principal, entry, params.source, params.lease_id)
        else:
            if not principal.can_read:
                raise unauthorized("scope:read", principal, "open streams", "read")
            entry = self._visible(principal, params.device_id)
        up = gw.upstreams[entry.namespace]
        transport = getattr(ctx.session, "transport", None)
        if params.delivery == "unix-shm":
            raise BhmsError("UNSUPPORTED", "this gateway cannot relay a shared memory descriptor",
                            field="delivery", hint="use inline-base64 or blob-ref")
        binary = params.delivery == "ws-binary"
        if binary and (direction != "source" or not hasattr(transport, "send_binary")):
            raise BhmsError("UNSUPPORTED", "binary gateway delivery requires a WebSocket source",
                            field="delivery", hint="use inline-base64 with streams/push for sinks")
        if self._forwards_streams(up):
            forward = {k: v for k, v in ctx.params.items() if k != "_meta"}
            forward["deviceId"] = entry.upstream_id
            # For http-octet upstream pull fallback over JSON-RPC, ensure upstream emits inline bytes if requested via http-octet
            relay = binary and not hasattr(getattr(getattr(up.client, "session", None), "transport", None), "on_binary")
            if params.delivery == "http-octet" or relay:
                forward["delivery"] = "inline-base64"
            if direction in ("sink", "duplex"):
                reply = await self._open_sink_route(principal, entry, params.source, params.lease_id, forward, ctx)
            else:
                reply = await self._open_route(principal, entry, forward, ctx)
            stream = dict(reply["stream"])
            confirmed = stream.pop("closeOnDisconnect", None)
            stream.pop("leaseId", None)
            if params.lease_id:
                stream["leaseId"] = params.lease_id
            if params.delivery == "http-octet":
                stream["delivery"] = "http-octet"
            sid = stream["streamId"]
            if self._streams_map[sid].bound_client is not None and confirmed is not True:
                await self._close_routes(sid)
                raise BhmsError("INTERNAL", "upstream did not confirm stream cleanup")
            if params.close_on_disconnect:
                stream["closeOnDisconnect"] = True
            if (binary or params.close_on_disconnect) and (ctx.session.closed or ctx.cancelled.is_set()):
                await self._close_routes(sid)
                raise TransportClosed("connection ended during stream setup")
            if relay:
                if stream["delivery"] != "inline-base64":
                    await self._close_routes(sid)
                    raise BhmsError("DEVICE_UNAVAILABLE", "cannot start binary forwarding")
                stream["delivery"] = "ws-binary"
            elif binary:
                from bhms.transport.websocket import decode_ws_binary_frame_ex, encode_ws_binary_frame

                route = self._streams_map[sid]

                async def forward_binary(data: bytes) -> None:
                    active = gw.auth.authenticate(ctx)
                    if (active.can_read and active.id == principal.id and not ctx.session.closed
                            and self._streams_map.get(sid) is route and route.matches(gw)):
                        native, seq, mime, raw, pts, _ = decode_ws_binary_frame_ex(data)
                        if native == route.local_id:
                            await transport.send_binary(encode_ws_binary_frame(sid, seq, mime, raw, pts_ns=pts))

                up.register_ws_binary_forward(route.local_id, forward_binary)
            if binary or params.close_on_disconnect:
                self._stream_sessions[sid] = self.spawn(self._watch_stream_session(up, sid, ctx, principal, relay=relay))
            return {"stream": stream}
        on_frame = None
        if params.delivery == "ws-binary" and transport is not None and hasattr(transport, "send_binary"):
            from bhms.transport.websocket import encode_ws_binary_frame

            async def _ws_push(frame: dict[str, Any], raw: bytes) -> None:
                active = gw.auth.authenticate(ctx)
                if not active.can_read or active.id != principal.id or ctx.session.closed:
                    return
                await transport.send_binary(encode_ws_binary_frame(
                    frame["streamId"], frame["sequence"], frame["mediaType"], raw, pts_ns=frame.get("ptsNs")
                ))

            on_frame = _ws_push
        desc = gw.streams.open(
            entry.device_id, params.source,
            delivery=params.delivery, max_buffered=params.max_buffered,
            drop_policy=params.drop_policy, mime_type=params.mime_type,
            direction=direction, principal_id=principal.id,
            lease_id=ctx.params.get("leaseId") if isinstance(ctx.params, dict) else None,
            on_frame=on_frame,
        )
        if binary or params.close_on_disconnect:
            gw.streams.bind_session(desc["streamId"], ctx.session)
        if params.close_on_disconnect:
            desc["closeOnDisconnect"] = True
        return {"stream": desc}

    async def streams_push(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        import base64
        import binascii

        principal = self.gateway.auth.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        sid = raw_p.get("streamId")
        if not isinstance(sid, str) or not sid:
            raise BhmsError("INVALID_ARGUMENT", "streamId is required", field="streamId")
        media_type = params.media_type
        if params.blob_id is not None:
            if not principal.can_read:
                raise BhmsError("UNAUTHORIZED", "reading a blob requires read scope")
            desc, raw = await self.resolve_blob(params.blob_id, principal=principal)
            media_type = media_type or desc["mediaType"]
        else:
            try:
                raw = base64.b64decode(params.data_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise BhmsError("INVALID_ARGUMENT", f"invalid base64 payload: {exc}", field="dataBase64") from None
        return await self.push_stream_for(
            sid, raw, media_type, raw_p.get("ptsNs"), principal,
            eos=bool(raw_p.get("eos", False)), metadata=raw_p.get("metadata"), trace=trace_of(ctx),
        )

    async def streams_pipe(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        """Broker direct device-to-device stream piping across local or separate upstream servers."""
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        src_dev, src_name = stream_endpoint(raw_p, "source")
        snk_dev, snk_name = stream_endpoint(raw_p, "sink")
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "read source stream", "read")
        src_entry = self._visible(principal, src_dev)
        snk_entry = self._visible(principal, snk_dev)
        lease_id = raw_p.get("leaseId")
        self._check_sink(principal, snk_entry, snk_name, lease_id)

        src_up = gw.upstreams[src_entry.namespace]
        snk_up = gw.upstreams[snk_entry.namespace]
        up_src_sid: str | None = None
        up_snk_sid: str | None = None

        async def cleanup() -> None:
            await self._close_routes(up_src_sid, up_snk_sid)

        try:
            pull_fn = None
            if self._forwards_streams(src_up):
                src_reply = await self._open_route(principal, src_entry, {
                    "deviceId": src_entry.upstream_id, "source": src_name,
                    "delivery": "inline-base64", "dropPolicy": "drop-oldest",
                }, ctx)
                up_src_sid = src_reply["stream"]["streamId"]

                async def _pull(timeout_ms: int) -> list[tuple[dict[str, Any], bytes]]:
                    assert up_src_sid is not None
                    return await self.resolve_stream_pull(up_src_sid, principal, timeout_ms=timeout_ms)

                pull_fn = _pull

            push_fn = None
            if self._forwards_streams(snk_up):
                snk_reply = await self._open_sink_route(principal, snk_entry, snk_name, lease_id, {
                    "deviceId": snk_entry.upstream_id, "source": snk_name,
                    "direction": "sink", "delivery": "inline-base64", "dropPolicy": "drop-oldest",
                }, ctx)
                up_snk_sid = snk_reply["stream"]["streamId"]

                async def _push(hdr: dict[str, Any], raw: bytes) -> None:
                    assert up_snk_sid is not None
                    await self.push_stream_for(up_snk_sid, raw, hdr.get("mediaType"), hdr.get("ptsNs"),
                                               principal, metadata=hdr.get("metadata"))

                push_fn = _push

            info = await gw.streams.pipe(
                src_entry.device_id, src_name, snk_entry.device_id, snk_name,
                on_source_lost=raw_p.get("onSourceLost", "blank"),
                max_buffered=int(raw_p.get("maxBuffered", 8)),
                principal_id=principal.id, lease_id=lease_id,
                pull_source=pull_fn, push_target=push_fn, on_close=cleanup,
            )
        except BaseException:
            await cleanup()
            raise
        return {"pipe": info}

    async def streams_pull(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "pull streams", "read")
        route = self._route_for(params.stream_id, principal)
        if route is not None and route.binary:
            raise BhmsError("UNSUPPORTED", "binary frames are already being sent on this connection")
        if route is not None:
            up = route.upstream
            forward = {k: v for k, v in ctx.params.items() if k != "_meta"}
            forward["streamId"] = route.local_id
            wait_s = (params.timeout_ms or 0) / 1000.0
            reply = await up.call("streams/pull", forward, trace=trace_of(ctx),
                                  timeout=up.cfg.timeout_ms / 1000.0 + wait_s)
            if self._route_for(params.stream_id, principal) is not route:
                raise BhmsError("STALE", "stream closed while waiting for a frame", field="streamId")
            frames = []
            for frame in reply.get("frames", []):
                if frame.get("delivery") == "inline-base64" or "dataBase64" in frame:
                    self._inline_bytes(frame)
                frames.append(self._project_frame(frame, params.stream_id, route))
            return {**reply, "frames": frames}
        return await gw.streams.pull(
            params.stream_id,
            max_frames=params.max_frames or 16,
            timeout_ms=params.timeout_ms or 0,
        )

    async def streams_stats(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "read stream stats", "read")
        route = self._route_for(params.stream_id, principal)
        if route is not None:
            return await route.upstream.call("streams/stats", {"streamId": route.local_id}, trace=trace_of(ctx))
        return {"stats": gw.streams.stats(params.stream_id)}

    async def streams_close(self, params: Any, ctx: RequestContext) -> dict[str, Any]:
        gw = self.gateway
        principal = gw.auth.authenticate(ctx)
        if not principal.can_read:
            raise unauthorized("scope:read", principal, "close streams", "read")
        raw_p = ctx.params if isinstance(ctx.params, dict) else {}
        if isinstance(raw_p.get("pipeId"), str):
            return {"closed": await gw.streams.close_pipe(raw_p["pipeId"], principal_id=principal.id)}
        if self._route_for(params.stream_id, principal) is not None:
            return {"closed": await self._close_upstream_stream(params.stream_id)}
        return {"closed": await gw.streams.close(params.stream_id)}


def _check_verification(device_id: str, action: str, spec: dict[str, Any], raw: dict[str, Any]) -> None:
    """Reject unsatisfiable intents before acquiring resources or forwarding a command (BHMS-OPS-007)."""
    if raw.get("require") is not None and spec.get("completionEvidence") != "measured":
        raise BhmsError("UNSUPPORTED", f"{device_id}/{action} cannot verify its effect", field="require",
                        hint="choose an action with measured completion evidence")


def _matching_action(private: dict[str, Any], op: Any) -> bool:
    """Upstream ids are local. A key alone also cannot prove which intent the peer admitted."""
    req = private.get("upstreamRequest")
    if not isinstance(req, dict) or not isinstance(op, dict):
        return False
    try:
        received = Operation.model_validate(op)
    except ValueError:
        return False
    return (received.kind == "action" and received.key_origin == "client"
            and (not private.get("upstreamOperationId") or private["upstreamOperationId"] == received.operation_id)
            and received.operation_key == req["operationKey"] and received.device_id == req["deviceId"]
            and received.action == req["action"] and received.arguments == req["arguments"]
            and received.request_digest == intent_digest("actions/invoke", req))


def _upstream_refusal(up: Upstream, exc: BhmsError) -> BhmsError:
    """The upstream's refusal, except that a refused ``g-`` key (BHMS-OPS-037) is a configuration error to name."""
    if exc.bhms_code == "INVALID_ARGUMENT" and exc.field == "operationKey":
        return BhmsError("INTERNAL", f"upstream {up.name!r} refuses the gateway's forwarded keys (g- prefix): it does not "
                         "treat this gateway as a gateway", may_have_acted=False,
                         hint=f"configure the principal this gateway connects as to {up.name!r} with gateway = true in "
                              f"that upstream's policy, then retry (gateway rule: config:upstream-gateway-principal)")
    return exc


def _wait_error(field: str, value: int, limit: int) -> BhmsError:
    return refusal("OUT_OF_RANGE", "limits:max-wait", f"{field} {value} is above limits.maxWaitMs {limit}", field=field,
                   bound={"maximum": limit}, hint=f"send {field} of at most {limit} and wait again if needed")


__all__ = ["Router", "trace_of"]
