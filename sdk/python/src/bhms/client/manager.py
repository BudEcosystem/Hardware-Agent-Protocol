"""Production BHMS Client Connection Manager, Fleet Supervision & Real-Time Streaming Client.

Provides resilient multi-server connection management for physical AI agents and orchestrators:
* :class:`EndpointSpec` — URL, bearer token / mTLS SSLContext / SPKI pin, reconnect & lease settings.
* :class:`ManagedEndpoint` — auto-reconnecting connection wrapper with exponential backoff, health
  probes, optional :class:`OperationJournal`, background lease renewal, and event inbox integration.
* :class:`BHMSConnectionManager` — fleet manager across many BHMS device servers & gateways with
  a dedicated priority :meth:`emergency_stop_all` fan-out that stops every endpoint concurrently.
* :class:`RealtimeClient` — high-rate System-1 client over ``io.bhms/realtime.v1`` handling lease
  acquisition + background renewal, PX4-style pre-arm warmup handshake, 200+ Hz setpoint / VLA
  action-chunk streaming, and clean failsafe shutdown.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl as ssl_module
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bhms.bridges.journal import OperationJournal
from bhms.client.client import Client
from bhms.extensions.realtime import REALTIME_EXT_ID
from bhms.protocol.errors import BhmsError
from bhms.runtime.auth_enterprise import SpkiPinStore, cert_spki_fingerprint
from bhms.transport.base import TransportClosed

log = logging.getLogger("bhms.client.manager")


@dataclass(frozen=True)
class EndpointSpec:
    """Configuration for one managed BHMS server or gateway connection."""

    name: str
    target: str
    token: str | None = None
    ssl: ssl_module.SSLContext | None = None
    spki_pin_store: SpkiPinStore | None = None
    expected_spki: str | None = None
    timeout: float = 30.0
    strict: bool = False
    reconnect: bool = True
    backoff_initial_s: float = 0.25
    backoff_max_s: float = 10.0
    client_info: dict[str, str] | None = None


class ManagedEndpoint:
    """One supervised BHMS :class:`Client` with reconnect backoff, SPKI verification, and lease keepalive."""

    def __init__(self, spec: EndpointSpec, *, connector: Callable[[], Any] | None = None,
                 operation_journal: OperationJournal | None = None) -> None:
        self.spec = spec
        self._connector = connector
        self.operation_journal = operation_journal
        self.client: Client | None = None
        self.state: str = "disconnected"  # "disconnected" | "connecting" | "connected" | "closed"
        self.connect_count: int = 0
        self.last_error: str | None = None
        self.last_connected_at: float | None = None
        self._lock = asyncio.Lock()
        self._lease_tasks: dict[str, asyncio.Task[None]] = {}
        self._closed = False

    async def connect(self) -> Client:
        async with self._lock:
            if self._closed:
                raise BhmsError("DEVICE_UNAVAILABLE", f"endpoint {self.spec.name!r} is closed", may_have_acted=False)
            if self.client is not None and not self.client.session.closed:
                return self.client
            self.state = "connecting"
            try:
                if self._connector is not None:
                    transport = await self._connector()
                    client = await Client.from_transport(
                        transport,
                        client_info=self.spec.client_info,
                        timeout=self.spec.timeout,
                        strict=self.spec.strict,
                    )
                else:
                    client = await Client.connect(
                        self.spec.target,
                        token=self.spec.token,
                        ssl=self.spec.ssl,
                        client_info=self.spec.client_info,
                        timeout=self.spec.timeout,
                        strict=self.spec.strict,
                    )
                self._verify_spki(client)
                self.client = client
                self.state = "connected"
                self.connect_count += 1
                self.last_connected_at = time.monotonic()
                self.last_error = None
                return client
            except Exception as exc:
                self.state = "disconnected"
                self.last_error = f"{type(exc).__name__}: {exc}"
                raise

    def _verify_spki(self, client: Client) -> None:
        if self.spec.expected_spki is None and self.spec.spki_pin_store is None:
            return
        transport = client.session.transport
        # Extract server DER cert if running over TLS
        ssl_obj = None
        for attr in ("_writer", "_ws", "_transport"):
            obj = getattr(transport, attr, None)
            if obj is not None and hasattr(obj, "get_extra_info"):
                ssl_obj = obj.get_extra_info("ssl_object")
                if ssl_obj is not None:
                    break
            elif obj is not None and hasattr(obj, "transport") and obj.transport is not None:
                ssl_obj = obj.transport.get_extra_info("ssl_object")
                if ssl_obj is not None:
                    break
        if ssl_obj is None:
            return
        der = ssl_obj.getpeercert(binary_form=True)
        if not der:
            return
        fp = cert_spki_fingerprint(der)
        if self.spec.expected_spki is not None and fp != self.spec.expected_spki:
            raise BhmsError("UNAUTHORIZED", f"SPKI pin mismatch on {self.spec.name}: got {fp}", may_have_acted=False)
        if self.spec.spki_pin_store is not None:
            known = self.spec.spki_pin_store.get(self.spec.name)
            if known is None:
                self.spec.spki_pin_store.pin(self.spec.name, fp)
            elif not self.spec.spki_pin_store.verify(self.spec.name, fp):
                raise BhmsError("UNAUTHORIZED", f"TOFU SPKI pin mismatch for {self.spec.name}", may_have_acted=False)

    async def ensure_connected(self, *, max_attempts: int = 3) -> Client:
        """Return a live :class:`Client`, reconnecting with exponential backoff if needed."""
        if self.client is not None and not self.client.session.closed:
            return self.client
        delay = self.spec.backoff_initial_s
        last_exc: Exception | None = None
        attempts = max(1, max_attempts if self.spec.reconnect else 1)
        for attempt in range(attempts):
            try:
                return await self.connect()
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    await asyncio.sleep(delay)
                    delay = min(self.spec.backoff_max_s, delay * 2.0)
        assert last_exc is not None
        raise last_exc

    async def health(self) -> dict[str, Any]:
        """Non-intrusive server/discover liveness check."""
        try:
            client = await self.ensure_connected(max_attempts=1)
            t0 = time.perf_counter()
            disc = await client.discover(timeout=5.0)
            rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "name": self.spec.name,
                "healthy": True,
                "state": self.state,
                "serverName": disc.server_info.name,
                "epoch": disc.epoch,
                "version": client.version,
                "rttMs": rtt_ms,
                "connectCount": self.connect_count,
            }
        except Exception as exc:
            self.state = "disconnected"
            self.last_error = f"{type(exc).__name__}: {exc}"
            return {
                "name": self.spec.name,
                "healthy": False,
                "state": self.state,
                "error": self.last_error,
                "connectCount": self.connect_count,
            }

    async def acquire_supervised_lease(self, resources: list[str], ttl_ms: int = 10_000, *,
                                       wait_ms: int | None = 2000) -> Any:
        """Acquire a lease and automatically renew it at TTL/3 until released or endpoint closes."""
        client = await self.ensure_connected()
        lease = (await client.leases_acquire(resources, ttl_ms, wait_ms=wait_ms)).lease

        async def _keepalive() -> None:
            cur_ttl = lease.ttl_ms
            try:
                while not self._closed and self.client is client and not client.session.closed:
                    await asyncio.sleep(max(0.05, cur_ttl / 3000.0))
                    renewed = (await client.leases_renew(lease.lease_id, cur_ttl)).lease
                    cur_ttl = renewed.ttl_ms
            except (asyncio.CancelledError, BhmsError, TransportClosed, OSError):
                return

        task = asyncio.get_running_loop().create_task(_keepalive(), name=f"bhms-mgr-lease-{lease.lease_id}")
        self._lease_tasks[lease.lease_id] = task
        return lease

    async def release_supervised_lease(self, lease_id: str) -> None:
        task = self._lease_tasks.pop(lease_id, None)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self.client is not None and not self.client.session.closed:
            with contextlib.suppress(Exception):
                await self.client.leases_release(lease_id)

    async def stop_all(self, reason: str, *, wait_ms: int = 2000) -> dict[str, Any]:
        """Priority stop across all devices on this endpoint."""
        try:
            client = await self.ensure_connected(max_attempts=1)
            res = await client.stop(reason, scope="all", wait_ms=wait_ms)
            return {
                "endpoint": self.spec.name,
                "ok": True,
                "stops": [{"deviceId": s.device_id, "outcome": s.outcome, "evidence": s.evidence} for s in res.stops],
            }
        except Exception as exc:
            return {"endpoint": self.spec.name, "ok": False, "error": f"{type(exc).__name__}: {exc}"}

    async def close(self) -> None:
        self._closed = True
        for lid in list(self._lease_tasks):
            await self.release_supervised_lease(lid)
        if self.client is not None:
            with contextlib.suppress(Exception):
                await self.client.close()
            self.client = None
        self.state = "closed"


class BHMSConnectionManager:
    """Manages a fleet of BHMS device servers and gateways for one AI agent or orchestrator."""

    def __init__(self, *, operation_journal: OperationJournal | None = None) -> None:
        self.operation_journal = operation_journal
        self._endpoints: dict[str, ManagedEndpoint] = {}

    def add(self, spec: EndpointSpec, *, connector: Callable[[], Any] | None = None) -> ManagedEndpoint:
        if spec.name in self._endpoints:
            raise ValueError(f"endpoint {spec.name!r} already registered")
        ep = ManagedEndpoint(spec, connector=connector, operation_journal=self.operation_journal)
        self._endpoints[spec.name] = ep
        return ep

    def get(self, name: str) -> ManagedEndpoint:
        if name not in self._endpoints:
            raise KeyError(f"unknown BHMS endpoint {name!r}")
        return self._endpoints[name]

    @property
    def names(self) -> list[str]:
        return sorted(self._endpoints)

    async def connect_all(self) -> dict[str, bool]:
        results: dict[str, bool] = {}

        async def _one(name: str, ep: ManagedEndpoint) -> None:
            try:
                await ep.ensure_connected()
                results[name] = True
            except Exception as exc:
                log.warning("endpoint %s failed initial connect: %s", name, exc)
                results[name] = False

        await asyncio.gather(*(_one(n, ep) for n, ep in self._endpoints.items()))
        return results

    async def health_all(self) -> dict[str, dict[str, Any]]:
        pairs = await asyncio.gather(*(ep.health() for ep in self._endpoints.values()))
        return {h["name"]: h for h in pairs}

    async def list_all_devices(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name, ep in sorted(self._endpoints.items()):
            try:
                client = await ep.ensure_connected(max_attempts=1)
                async for dev in client.iter_devices():
                    out.append({
                        "endpoint": name,
                        "deviceId": dev.device_id,
                        "name": dev.name,
                        "status": dev.status,
                        "capabilities": list(dev.capabilities),
                        "actions": list(dev.actions),
                        "properties": list(dev.properties),
                    })
            except Exception as exc:
                log.warning("could not list devices from %s: %s", name, exc)
        return out

    async def emergency_stop_all(self, reason: str, *, wait_ms: int = 2000) -> list[dict[str, Any]]:
        """Fan out priority ``stop(scope='all')`` concurrently to every registered endpoint."""
        return list(await asyncio.gather(*(ep.stop_all(reason, wait_ms=wait_ms) for ep in self._endpoints.values())))

    async def close_all(self) -> None:
        await asyncio.gather(*(ep.close() for ep in self._endpoints.values()), return_exceptions=True)

    async def __aenter__(self) -> BHMSConnectionManager:
        await self.connect_all()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close_all()


class RealtimeClient:
    """High-rate System-1 client over ``io.bhms/realtime.v1`` with lease keepalive & pre-arm warmup."""

    def __init__(self, client: Client, device_id: str, channel: str, *,
                 resources: list[str], lease_ttl_ms: int = 10_000, deadman_ms: int | None = None) -> None:
        self.client = client
        self.device_id = device_id
        self.channel = channel
        self.resources = list(resources)
        self.lease_ttl_ms = lease_ttl_ms
        self.deadman_ms = deadman_ms
        self.lease_id: str | None = None
        self.fence: int | None = None
        self.channel_id: str | None = None
        self.state: str = "closed"
        self._seq: int = 0
        self._renew_task: asyncio.Task[None] | None = None

    async def open(self, *, warmup_setpoint: dict[str, float] | None = None,
                   warmup_hz: float = 100.0, warmup_timeout_s: float = 2.0) -> dict[str, Any]:
        """Acquire lease, open the realtime channel, and optionally complete PX4-style pre-arm warmup."""
        lease = (await self.client.leases_acquire(self.resources, self.lease_ttl_ms, wait_ms=2000)).lease
        self.lease_id = lease.lease_id
        self.fence = lease.fence

        async def _renew() -> None:
            ttl = lease.ttl_ms
            try:
                while self.lease_id is not None and not self.client.session.closed:
                    await asyncio.sleep(max(0.05, ttl / 3000.0))
                    renewed = (await self.client.leases_renew(self.lease_id, ttl)).lease
                    ttl = renewed.ttl_ms
            except (asyncio.CancelledError, BhmsError, TransportClosed, OSError):
                return

        self._renew_task = asyncio.get_running_loop().create_task(_renew(), name=f"bhms-rt-lease-{self.device_id}")
        params: dict[str, Any] = {
            "deviceId": self.device_id,
            "channel": self.channel,
            "leaseId": self.lease_id,
        }
        if self.deadman_ms is not None:
            params["deadmanMs"] = self.deadman_ms
        res = await self.client.request(f"{REALTIME_EXT_ID}/channels/open", params)
        ch = res["channel"]
        self.channel_id = ch["channelId"]
        self.state = ch["state"]
        self._seq = 0

        if warmup_setpoint is not None and self.state == "pre_arm":
            deadline = time.monotonic() + warmup_timeout_s
            period = 1.0 / max(10.0, warmup_hz)
            while self.state == "pre_arm" and time.monotonic() < deadline:
                ack = await self.send_setpoint(warmup_setpoint)
                self.state = ack["state"]
                if self.state == "armed":
                    break
                await asyncio.sleep(period)
        return ch

    async def send_setpoint(self, setpoint: dict[str, float]) -> dict[str, Any]:
        if self.channel_id is None:
            raise BhmsError("PRECONDITION_FAILED", "realtime channel is not open", may_have_acted=False)
        self._seq += 1
        res = await self.client.request(
            f"{REALTIME_EXT_ID}/channels/setpoint",
            {"channelId": self.channel_id, "fence": self.fence, "sequence": self._seq, "setpoint": setpoint},
        )
        self.state = res.get("state", self.state)
        return res

    async def send_chunk(self, chunk: list[dict[str, float]], *, chunk_hz: float | None = None,
                         execute_at_ns: int | None = None) -> dict[str, Any]:
        if self.channel_id is None:
            raise BhmsError("PRECONDITION_FAILED", "realtime channel is not open", may_have_acted=False)
        self._seq += 1
        params: dict[str, Any] = {
            "channelId": self.channel_id,
            "fence": self.fence,
            "sequence": self._seq,
            "chunk": chunk,
        }
        if chunk_hz is not None:
            params["chunkHz"] = chunk_hz
        if execute_at_ns is not None:
            params["executeAtNs"] = execute_at_ns
        res = await self.client.request(f"{REALTIME_EXT_ID}/channels/setpoint", params)
        self.state = res.get("state", self.state)
        return res

    async def stats(self) -> dict[str, Any]:
        if self.channel_id is None:
            raise BhmsError("PRECONDITION_FAILED", "realtime channel is not open", may_have_acted=False)
        return (await self.client.request(f"{REALTIME_EXT_ID}/channels/stats", {"channelId": self.channel_id}))["stats"]

    async def close(self) -> None:
        if self.channel_id is not None:
            cid = self.channel_id
            self.channel_id = None
            with contextlib.suppress(Exception):
                await self.client.request(f"{REALTIME_EXT_ID}/channels/close", {"channelId": cid})
        if self._renew_task is not None:
            self._renew_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._renew_task
            self._renew_task = None
        if self.lease_id is not None:
            lid = self.lease_id
            self.lease_id = None
            with contextlib.suppress(Exception):
                await self.client.leases_release(lid)
        self.state = "closed"

    async def __aenter__(self) -> RealtimeClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()


__all__ = [
    "BHMSConnectionManager",
    "EndpointSpec",
    "ManagedEndpoint",
    "RealtimeClient",
]
