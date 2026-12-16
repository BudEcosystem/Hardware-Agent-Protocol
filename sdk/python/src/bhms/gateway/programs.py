"""``programs/*`` orchestration inside a :class:`~bhms.gateway.gateway.Gateway`.

Adapts a gateway's aggregated catalog, narrowed policy, cross-upstream router, observations, leases and forward
journal to the same :class:`~bhms.runtime.programs.ProgramRunner` used by a device server, allowing programs (including
``programs:run:<digest>`` grants and v0.3 control flow) to coordinate steps across multiple upstream devices.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from bhms.gateway.catalog import CatalogEntry
from bhms.gateway.stop import interruption
from bhms.protocol.canonical import digest
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Principal
from bhms.runtime.operations import OperationRecord
from bhms.runtime.programs import Plan, ProgramRunner
from bhms.runtime.topology import ResourceTopology
from bhms.server.server import DEFAULT_PROGRAM_LIMITS
from bhms.transport.base import TransportClosed

if TYPE_CHECKING:
    from bhms.gateway.gateway import Gateway


@dataclass(frozen=True, slots=True)
class _GatewayActionSpec:
    name: str
    input: dict[str, Any]
    output: dict[str, Any] | None
    effect: str
    max_duration_ms: int
    requires_lease: bool
    resources: tuple[str, ...]
    completion_evidence: str
    requires_fresh: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _GatewayPropSpec:
    name: str
    schema: dict[str, Any] | bool
    read_effect: str
    resources: tuple[str, ...]
    requires_lease: bool
    getter: Any = None


class _GatewayProgramExecutor:
    """Adapter exposing ``Gateway.router`` through the ``Executor`` surface expected by ``ProgramRunner``."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway
        self._cancel_tasks: set[asyncio.Task[Any]] = set()

    def resolve(self, principal: Principal, device_id: str, action: str, *, field_prefix: str = ""
                ) -> tuple[CatalogEntry, _GatewayActionSpec]:
        gw = self.gateway
        entry = gw.router._visible(principal, device_id, field=f"{field_prefix}deviceId")
        raw_spec = entry.action(action)
        if raw_spec is None:
            names = ", ".join(sorted(entry.description.get("actions", ()))) or "none"
            raise BhmsError("UNKNOWN_ACTION", f"{entry.device_id} has no action {action!r}",
                            field=f"{field_prefix}action", hint=f"actions of {entry.device_id}: {names}")
        hazardous = raw_spec["effect"] == "hazardous"
        if not principal.can_invoke(entry.device_id, action, entry.capabilities, hazardous):
            literal = " (hazardous actions need the literal action name)" if hazardous else ""
            raise BhmsError("UNAUTHORIZED", f"you may not invoke {entry.device_id}/{action}",
                            field=f"{field_prefix}action",
                            hint=f"missing scope invoke:{entry.device_id}/{action}{literal}")
        served_desc, _ = gw.policy.served(entry, principal)
        if action not in served_desc.get("actions", {}):
            raise BhmsError("UNAUTHORIZED", f"policy bounds leave {entry.device_id}/{action} no allowed value",
                            field=f"{field_prefix}action",
                            hint="ask the gateway operator to widen the policy bounds")
        spec = _GatewayActionSpec(
            name=action,
            input=raw_spec.get("input") or {"type": "object", "properties": {}},
            output=raw_spec.get("output"),
            effect=raw_spec.get("effect", "none"),
            max_duration_ms=int(raw_spec.get("maxDurationMs", 30_000)),
            requires_lease=bool(raw_spec.get("requiresLease", False)),
            resources=tuple(raw_spec.get("resources") or ()),
            completion_evidence=raw_spec.get("completionEvidence", "none"),
            requires_fresh=tuple(raw_spec.get("requiresFresh") or ()),
        )
        return entry, spec

    async def admit(self, principal: Principal, params: Any, key: str, key_origin: str, request_digest: str, *,
                    parent_id: str | None = None, deadline_ns: int | None = None) -> OperationRecord:
        raw: dict[str, Any] = {
            "deviceId": params.device_id,
            "action": params.action,
            "arguments": params.arguments,
        }
        if params.description_digest is not None:
            raw["descriptionDigest"] = params.description_digest
        if params.require is not None:
            raw["require"] = params.require.model_dump(by_alias=True)
        if getattr(params, "lease_id", None) is not None:
            raw["leaseId"] = params.lease_id
        if deadline_ns is not None:
            from bhms.runtime.operations import now_ns

            rem_ms = max(1, (deadline_ns - now_ns()) // 1_000_000)
            raw["deadlineMs"] = rem_ms
        ctx = SimpleNamespace(params=raw)
        return await self.gateway.router._admit(
            principal, params, raw, key, key_origin, request_digest, ctx,
            parent_id=parent_id, deadline_ns=deadline_ns,
        )

    def cancel(self, child: OperationRecord, reason: str | None) -> None:
        if child.terminal:
            return
        task = asyncio.get_running_loop().create_task(self.gateway.router.cancel_internal(child, reason))
        self._cancel_tasks.add(task)
        task.add_done_callback(self._cancel_tasks.discard)

    async def close(self) -> None:
        for task in list(self._cancel_tasks):
            task.cancel()
        if self._cancel_tasks:
            await asyncio.gather(*self._cancel_tasks, return_exceptions=True)


class _GatewayProgramObservations:
    """Adapter exposing Gateway property specification lookup and reads to ``ProgramRunner``."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway

    def spec(self, entry: CatalogEntry, name: str, *, field: str = "property") -> _GatewayPropSpec:
        prop = entry.properties.get(name)
        if prop is None:
            names = ", ".join(sorted(entry.properties)) or "none"
            raise BhmsError("INVALID_ARGUMENT", f"{entry.device_id} has no property {name!r}", field=field,
                            hint=f"properties of {entry.device_id}: {names}")
        return _GatewayPropSpec(
            name=name,
            schema=entry.description["properties"][name]["schema"],
            read_effect=prop.read_effect,
            resources=prop.resources,
            requires_lease=prop.requires_lease,
            getter=True,
        )

    async def read(self, entry: CatalogEntry, name: str, *, max_age_ms: int | None = None,
                   fresh: bool | None = None, principal: Principal | None = None,
                   lease_id: str | None = None, challenge: str | None = None,
                   before_acquire: Callable[[], None] | None = None) -> dict[str, Any]:
        assert principal is not None
        return await self.gateway.router._read_property_internal(
            principal, entry, name, max_age_ms=max_age_ms, fresh=fresh,
            lease_id=lease_id, challenge=challenge, before_acquire=before_acquire,
        )


class _GatewayProgramHost:
    """Server-like host adapter bound to a single :class:`Gateway` instance."""

    def __init__(self, gateway: Gateway, limits: dict[str, int]) -> None:
        self.gateway = gateway
        self.store = gateway.store
        self.journal = gateway.journal
        self.leases = gateway.leases.manager
        self.program_limits = dict(limits)
        self.cancel_grace_ms = 2000
        self.executor = _GatewayProgramExecutor(gateway)
        self.observations = _GatewayProgramObservations(gateway)

    @property
    def rpc(self) -> Any:
        return self.gateway.rpc

    def require_journal(self) -> None:
        self.gateway.require_journal()

    def journal_failed(self, exc: Exception) -> None:
        self.gateway.journal_failed(exc)

    def topology(self) -> ResourceTopology:
        return self.gateway.topology()

    def program_description_digest(self, principal: Principal, device_id: str) -> str:
        entry = self.visible_device(principal, device_id)
        return self.gateway.policy.served(entry, principal)[1]

    def visible_device(self, principal: Principal, device_id: str, *, field: str = "deviceId") -> CatalogEntry:
        return self.gateway.router._visible(principal, device_id, field=field)


class GatewayPrograms(ProgramRunner):
    """``programs/*`` handler & runtime coordinator for :class:`~bhms.gateway.gateway.Gateway`."""

    def __init__(self, gateway: Gateway, *, limits: dict[str, int] | None = None) -> None:
        self.host = _GatewayProgramHost(gateway, limits or dict(DEFAULT_PROGRAM_LIMITS))
        super().__init__(self.host)  # type: ignore[arg-type]

        self._inspecting: dict[object, list[str]] = {}

    def validate(self, principal: Principal, program: dict[str, Any]) -> Plan:
        plan = super().validate(principal, program)
        if program.get("resumable"):
            gateway = self.host.gateway
            for name in plan.info["devices"]:
                up = gateway.upstreams.get(gateway.catalog[name].namespace)
                if not up or not up.principal_id or not up.epoch or not up.capabilities.get("events"):
                    raise BhmsError("UNSUPPORTED", "resumable programs need authenticated servers with retained events",
                                    field="program.resumable")
        return plan

    def block_dispatch(self, device_id: str) -> None:
        super().block_dispatch(device_id)
        for token, devices in list(self._inspecting.items()):
            if device_id in devices:
                del self._inspecting[token]

    def stop_device(self, device_id: str, reason: str) -> bool:
        self.block_dispatch(device_id)
        return super().stop_device(device_id, reason)

    async def _program_cursors(self, device_ids: list[str], previous: dict[str, str] | None = None) -> dict[str, str]:
        """A replacement can leave the description, transport and server journal unchanged."""
        gateway = self.host.gateway
        equipment = self._equipment(device_ids)
        targets: dict[str, set[str]] = {}
        for name in device_ids:
            entry = gateway.catalog[name]
            targets.setdefault(entry.namespace, set()).add(entry.upstream_id)
        namespaces = targets.keys()
        peers = {ns: gateway.upstreams[ns] for ns in namespaces}
        if previous is not None and (not isinstance(previous, dict) or previous.keys() != namespaces):
            raise BhmsError("STALE", "missing the program's upstream event cursors")

        async def cursor(ns: str) -> tuple[str, str]:
            up = peers[ns]
            after = previous[ns] if previous is not None else None
            if previous is not None and (not isinstance(after, str) or not after):
                raise BhmsError("STALE", "invalid upstream cursor")
            # Admission captures the current cursor. During recovery also check
            # intervening stops and losses one or more gateways away.
            types = ["device.replaced"]
            if previous is not None:
                types.extend(("stop", "device.offline", "device.epoch", "device.fault"))
            while True:
                limit = min(100, up.capabilities["events"].get("maxPageSize", 100))
                params: dict[str, Any] = {"types": types, "limit": limit}
                if after:
                    params["after"] = after
                page = await up.call("events/read", params, timeout=3)
                head = page.get("cursor")
                events = page.get("events")
                if (page.get("gap") is not False or not isinstance(head, str) or not head
                        or not isinstance(events, list) or (events and after == head)):
                    raise BhmsError("STALE", f"replacement or missing event history on {ns}")
                if not events:
                    return ns, head
                if previous is not None:
                    for event in events:
                        if not isinstance(event, dict) or event.get("type") not in types or event["type"] == "device.replaced":
                            raise BhmsError("STALE", f"replacement or invalid event history on {ns}")
                        device = event.get("deviceId")
                        reason = "device epoch changed" if event["type"] == "device.epoch" else interruption(event)
                        if reason and (not isinstance(device, str) or not device or device in targets[ns]):
                            raise BhmsError("STALE", f"{reason} on {ns}")
                after = head

        token = object()
        self._inspecting[token] = device_ids
        try:
            async with asyncio.timeout(5):
                cursors = dict(await asyncio.gather(*(cursor(ns) for ns in peers)))
            if (token not in self._inspecting or self._equipment(device_ids) != equipment
                    or any(gateway.upstreams.get(ns) is not up for ns, up in peers.items())):
                raise BhmsError("STALE", "equipment changed or stopped while checking program history")
            return cursors
        except (TimeoutError, TransportClosed):
            raise BhmsError("DEVICE_UNAVAILABLE", "could not verify program equipment history") from None
        finally:
            self._inspecting.pop(token, None)

    def _equipment(self, device_ids: list[str]) -> dict[str, Any]:
        gateway = self.host.gateway
        result = {}
        for name in device_ids:
            entry = gateway.catalog.get(name)
            up = gateway.upstreams.get(entry.namespace) if entry else None
            if not entry or not up or not up.available or gateway.router.status_of(entry) == "offline":
                raise BhmsError("DEVICE_UNAVAILABLE", f"program device {name} is offline", may_have_acted=False)
            peer = up.client.server.principal if up.client and up.client.server else None
            result[name] = [entry.digest, up.journal_identity, digest(sorted(peer.scopes or [])) if peer else None]
        return result

    async def close(self) -> None:
        self._inspecting.clear()
        await super().close()
        await self.host.executor.close()


__all__ = ["GatewayPrograms"]
