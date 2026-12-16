"""``Gateway``: a BHMS server that is also a client of many device servers (spec/bhms/01-overview.md, 13-security.md).

A gateway aggregates its upstreams under namespaced device ids, enforces its own authority and policy, grants leases that
span upstreams, isolates failures, journals the operations it forwards so idempotency survives restarts, fans ``stop``
out to every upstream, fans their events in, and serves clients over a Unix socket, WebSocket, Streamable HTTP and stdio.

Run one from a configuration file (see ``examples/bhms/gateway.toml`` and :mod:`bhms.gateway.config`)::

    python -m bhms.gateway examples/bhms/gateway.toml

or embed it::

    from bhms.gateway import Gateway, GatewayConfig, UpstreamConfig

    config = GatewayConfig(id="lab", state_dir=Path("state"), listen=("unix:/run/lab.sock",),
                           upstreams=(UpstreamConfig(name="bench", stdio="python bench_stage.py"),))
    async with Gateway(config) as gateway:
        await gateway.listen("unix:/run/lab.sock")
        ...

Clients cannot tell a gateway from a device server except through ``capabilities.gateway``; every protocol method of the
:class:`~bhms.client.client.Client` works unchanged against it, including programs across mounted devices.

Parts (one module each): :mod:`~bhms.gateway.config`, :mod:`~bhms.gateway.upstreams` (connections, isolation),
:mod:`~bhms.gateway.catalog` (namespacing, descriptions), :mod:`~bhms.gateway.policy` (narrowing, named refusals),
:mod:`~bhms.gateway.journal` (forwarding journal), :mod:`~bhms.gateway.router` (the handlers),
:mod:`~bhms.gateway.leases` (cross-device leases), :mod:`~bhms.gateway.listen` (subscriptions, fan-in).

Lifecycle: :meth:`Gateway.start` opens the store, settles what a crash left in flight (every operation found
``dispatching``/``running`` is ``unknown`` until its upstream answers, BHMS-OPS-080), starts the upstream tasks and waits up
to ``connect_wait_ms`` for their first connection (an upstream that is not there yet does not prevent start-up: its devices
read ``offline`` until it connects). ``SIGHUP`` re-reads ``[principals]`` from the file and applies it to new admissions at
once (BHMS-SEC-012).

Thread-safety: one asyncio event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import ssl as ssl_module
from collections import deque
from collections.abc import Callable
from typing import Any

from bhms.gateway.catalog import Catalog, gateway_id
from bhms.gateway.config import GatewayConfig, UpstreamConfig, load_config
from bhms.gateway.programs import GatewayPrograms
from bhms.gateway.stop import interruption
from bhms.runtime.elicitation import ElicitationManager
from bhms.runtime.manuals import ManualStore
from bhms.runtime.stop_thread import StopWatchdogThread
from bhms.runtime.streams import BlobStore, StreamManager
from bhms.runtime.topology import ResourceTopology
from bhms.server.server import DEFAULT_PROGRAM_LIMITS
from bhms.gateway.journal import ForwardJournal
from bhms.gateway.leases import GatewayLeases
from bhms.gateway.listen import GatewayObservations, GatewaySubscriptions
from bhms.gateway.policy import GatewayPolicy
from bhms.gateway.router import Router
from bhms.gateway.upstreams import Upstream, UpstreamHooks
from bhms.jsonrpc.dispatcher import Server as RpcServer
from bhms.jsonrpc.session import RequestContext
from bhms.protocol import schema
from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Authenticator, Policy, Principal
from bhms.runtime.budgets import BudgetLedger, principal_wire
from bhms.runtime.events import EventLog
from bhms.runtime.heap import freeze_startup_heap
from bhms.runtime.leases import Lease
from bhms.runtime.store import Store, StoreError

log = logging.getLogger("bhms.gateway")


class _Hooks(UpstreamHooks):
    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway

    def status_changed(self, upstream: Upstream, old: str, new: str, cause: str) -> None:
        self.gateway.upstream_status(upstream, old, new, cause)

    def catalog_changed(self, upstream: Upstream) -> None:
        self.gateway.upstream_catalog(upstream)

    def notification(self, upstream: Upstream, method: str, params: dict[str, Any]) -> None:
        self.gateway.upstream_notification(upstream, method, params)

    def events_gap(self, upstream: Upstream) -> None:
        # During reconnect, the new inventory is verified but not yet visible.
        for local in upstream.descriptions:
            name = gateway_id(upstream.name, local)
            entry = self.gateway.catalog.get(name)
            if entry:
                entry.observation_generation = object()
            self.gateway.programs.stop_device(name, "upstream event history gap")
            # Report each affected device. A coordinator on the next hop may
            # have an intact local journal spanning this missing interval.
            self.gateway.record("device.fault", severity="warning", device_id=name,
                                data={"code": "UPSTREAM_EVENTS_GAP", "namespace": upstream.name})
        self.gateway.record("device.degraded", severity="warning",
                            message=f"events of upstream {upstream.name} may be missing (its retention no longer "
                                    "covers the gap since the gateway last read them)")


class Gateway:
    """A BHMS gateway; see the module docstring.

    Args:
        config: a :class:`~bhms.gateway.config.GatewayConfig` (``load_config(path)`` reads one from TOML).
        memory: keep the journal in memory (no durability, a new epoch every start): tests and throw-away gateways.
    """

    def __init__(self, config: GatewayConfig, *, memory: bool = False) -> None:
        self.config = config
        self.memory = memory
        self.policy = GatewayPolicy(Policy(config.principals, trust_same_uid=config.trust_same_uid))
        self.auth = Authenticator(lambda: self.policy.policy)
        self.catalog = Catalog()
        self.upstreams: dict[str, Upstream] = {}
        self._joining: dict[str, Upstream] = {}
        self.rpc: RpcServer | None = None
        self.listeners: list[Any] = []
        self.http_octet_listener: Any = None
        self._started = False
        self._closing: asyncio.Event | None = None
        self._journal_ok = True
        self._validator: asyncio.Task[None] | None = None
        self._unvalidated: deque[tuple[str, str]] = deque()  # (device id, upstream digest) awaiting schema validation
        self._wake_validator = asyncio.Event()
        self._validating = False
        self.observations: GatewayObservations
        self.subscriptions: GatewaySubscriptions
        self.leases: GatewayLeases
        self.programs: GatewayPrograms
        self.blobs: BlobStore
        self.streams: StreamManager
        self.router: Router
        self.journal: ForwardJournal
        self.events: EventLog
        self.store: Store
        self._topology_cache: tuple[int, ResourceTopology] | None = None
        self.manuals = ManualStore(config.id)
        self.elicitation = ElicitationManager()
        self._extensions: dict[str, dict[str, Any]] = {}
        self._extension_methods: dict[str, Any] = {}
        from bhms.protocol.stop_scope import STOP_SCOPE
        self.extension(STOP_SCOPE, {"exactTargets": True}, {})
        from bhms.protocol.lookup import install_lookup
        install_lookup(self, config.id)
        from bhms.protocol.catalog import install_catalog_search
        install_catalog_search(self, gateway=True)
        from bhms.protocol.registry import install_search
        install_search(self)
        self._stop_hooks: list[Any] = []
        self._stop_watchdog: StopWatchdogThread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.discovery: Any = None
        if config.discovery is not None:
            from bhms.extensions.discovery import DiscoveryExtension

            DiscoveryExtension.from_config(config.discovery).attach(self)

    def extension(self, key: str, info: dict[str, Any], methods: dict[str, Any]) -> None:
        """Register a Gateway-level opt-in extension (e.g. ``io.bhms/discovery.v1``, ``io.bhms/frames.v1``)."""
        self._extensions[key] = info
        self._extension_methods.update(methods)
        if self.rpc is not None:
            exts = dict(self.rpc.capabilities.get("extensions") or {})
            exts[key] = info
            self.rpc.capabilities["extensions"] = exts
            for m, h in methods.items():
                self.rpc.register(m, h)

    def set_manual(self, manual: Any) -> None:
        """Attach a system/workcell-level Agent Manual to this Gateway."""
        self.manuals.set_server_manual(manual)

    def register_stop_hook(self, fn: Any) -> None:
        """Register a synchronous ``fn(device_id, reason)`` hook invoked on ``stop``."""
        self._stop_hooks.append(fn)

    def attach_stop_watchdog(self, hardware_estop_fn: Any = None) -> StopWatchdogThread:
        """Attach a dedicated OS-thread E-stop watchdog immune to asyncio event loop starvation."""
        if self._stop_watchdog is None:
            captured_loop: asyncio.AbstractEventLoop | None = None
            with contextlib.suppress(RuntimeError):
                captured_loop = asyncio.get_running_loop()

            def _on_trigger(reason: str) -> None:
                if hardware_estop_fn is not None:
                    try:
                        hardware_estop_fn(reason)
                    except Exception:
                        log.exception("hardware E-stop callback failed")
                loop = self._loop or captured_loop

                def _loop_stop() -> None:
                    for did in list(self.catalog):
                        if getattr(self, "streams", None) is not None:
                            with contextlib.suppress(Exception):
                                self.streams.stop_device(did, reason)
                        for hook in list(self._stop_hooks):
                            with contextlib.suppress(Exception):
                                hook(did, reason)
                    if self._started:
                        from types import SimpleNamespace

                        admin = Principal("estop-watchdog", ("admin",))
                        p = SimpleNamespace(scope="all", device_ids=None, reason=reason, wait_ms=0)
                        ctx = SimpleNamespace(params={}, session=None, peer=None)

                        async def _do_stop() -> None:
                            try:
                                await self.router._stop_as(admin, p, ctx)
                            except Exception:
                                log.exception("watchdog gateway stop failed")

                        asyncio.ensure_future(_do_stop())

                if loop is not None and not loop.is_closed():
                    with contextlib.suppress(RuntimeError):
                        loop.call_soon_threadsafe(_loop_stop)

            self._stop_watchdog = StopWatchdogThread(_on_trigger)
        elif hardware_estop_fn is not None:
            self._stop_watchdog.register(hardware_estop_fn)
        return self._stop_watchdog

    async def add_upstream(self, entry: UpstreamConfig, *, wait_s: float | None = None) -> Upstream:
        """Dynamically attach and start a new upstream at runtime without restarting the Gateway."""
        return await self._mount_upstream(entry, wait_s=wait_s)

    async def _mount_upstream(self, entry: UpstreamConfig, *, wait_s: float | None = None,
                              on_ready: Callable[[Upstream], None] | None = None) -> Upstream:
        """Connect privately. Publish only after the operator's admission has committed."""
        if not self._started:
            raise BhmsError("DEVICE_UNAVAILABLE", "gateway is not running", may_have_acted=False)
        if entry.name in self.upstreams or entry.name in self._joining or (
                self.discovery is not None and self.discovery.reserved(entry.name)):
            raise BhmsError("INVALID_ARGUMENT", f"upstream {entry.name!r} already exists", field="name")
        up = Upstream(entry, UpstreamHooks(), event_cursor=self.store.meta_get(f"cursor:{entry.name}"))
        self._joining[entry.name] = up
        up.start()
        wait = self.config.connect_wait_ms / 1000.0 if wait_s is None else wait_s
        try:
            if not await up.wait_ready(wait) or not self._started or self._joining.get(entry.name) is not up:
                raise up.unavailable()
            if on_ready is not None:
                on_ready(up)
        except BaseException:
            await up.close()
            raise
        finally:
            self._joining.pop(entry.name, None)
        self.upstreams[entry.name] = up
        up.hooks = _Hooks(self)
        self.upstream_catalog(up)
        self.upstream_status(up, "connecting", "up", "connected")
        self._refresh_rpc_capabilities()
        return up

    async def remove_upstream(self, name: str) -> bool:
        """Dynamically disconnect and remove an upstream at runtime, dropping its devices from the catalog."""
        up = self.upstreams.get(name)
        forgotten = self.discovery.forget(name) if self.discovery is not None else False
        if up is None:
            return forgotten
        # Detach synchronously so a concurrent request cannot route through a stale catalog entry.
        self._joining[name] = up
        self.router.upstream_lost(up, "removed")
        streams = self.router.detach_streams(up)
        releases = self.leases.detach(name)
        relays = self.observations.detach(name)
        self.upstreams.pop(name)
        up.hooks = UpstreamHooks()
        if self.catalog.replace_upstream(name, {}, {}):
            if self._started:
                self.subscriptions.devices_changed()
        self._refresh_rpc_capabilities()
        try:
            await asyncio.gather(*releases, *relays,
                                 *(up.call("streams/close", {"streamId": sid}, priority=True, timeout=2.0)
                                   for sid in streams), return_exceptions=True)
        finally:
            try:
                await up.close()
            finally:
                self._joining.pop(name, None)
        return True

    def _aggregated_extensions(self) -> dict[str, dict[str, Any]]:
        from bhms.protocol.catalog import LOCAL_SEARCH_EXTENSIONS, local_extensions
        from bhms.protocol.stop_scope import STOP_SCOPE
        from bhms.protocol.stream_support import STREAM_EXTENSION

        exts: dict[str, dict[str, Any]] = {}
        for up in self.upstreams.values():
            up_exts = (up.capabilities or {}).get("extensions")
            if isinstance(up_exts, dict):
                for k, v in up_exts.items():
                    if k in ("org.bhms/conformance", STREAM_EXTENSION, STOP_SCOPE) or k in LOCAL_SEARCH_EXTENSIONS:
                        continue
                    exts.setdefault(k, dict(v) if isinstance(v, dict) else {"value": v})
        exts.update(local_extensions(self._extensions, self.store.epoch))
        return exts

    def _refresh_rpc_capabilities(self) -> None:
        if self.rpc is None:
            return
        gw_cap = dict(self.rpc.capabilities.get("gateway") or {"crossDeviceLeases": True})
        gw_cap["upstreams"] = len(self.upstreams)
        self.rpc.capabilities["gateway"] = gw_cap
        exts = self._aggregated_extensions()
        if exts:
            self.rpc.capabilities["extensions"] = exts
        elif "extensions" in self.rpc.capabilities:
            self.rpc.capabilities.pop("extensions", None)

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        """Open the journal, settle what a crash left, connect the upstreams and register every method (idempotent)."""
        if self._started:
            return
        self._loop = asyncio.get_running_loop()
        cfg = self.config
        self.store = Store(
            None if self.memory else cfg.state_dir / f"{cfg.id}.sqlite3",
            durability=cfg.durability,
            async_sync=cfg.async_sync,
        )
        try:
            self._closing = asyncio.Event()
            self.journal = ForwardJournal(self.store)
            self.events = EventLog(self.store, retention_s=cfg.event_retention_s)
            self.observations = GatewayObservations(self)
            self.leases = GatewayLeases(self)
            blob_kw: dict[str, Any] = {"max_blob_bytes": cfg.max_blob_bytes} if cfg.max_blob_bytes is not None else {}
            if not self.memory:
                blob_kw["spill_dir"] = cfg.state_dir / f"{cfg.id}_blobs"
            stream_kw = {"max_streams": cfg.max_concurrent_streams} if cfg.max_concurrent_streams is not None else {}
            self.blobs = BlobStore(**blob_kw)
            self.streams = StreamManager(self.blobs, **stream_kw)
            self.programs = GatewayPrograms(self)
            self.router = Router(self)
            self.subscriptions = GatewaySubscriptions(self)  # type: ignore[arg-type]
            self.journal.recover_forwarded()  # BHMS-OPS-080: before any request is answered
            self.journal.convert_all_pending()  # forwards whose answer was never recorded are unknown operations
            self.budgets = BudgetLedger(self.store, self.journal)  # per-principal budgets across upstreams (7.4.1)
            self.budgets.repair(self.journal.lookup_key, ((p, k) for p, _, k in (
                key[len("pending:"):].partition("\n") for key in self.journal.pending_all())))
            self.store.prune_operations(["completed", "failed", "canceled", "rejected"],
                                        _ns_ago(cfg.key_retention_s))
            self.events.prune()
            self.store.start_periodic_prune(
                key_retention_s=cfg.key_retention_s,
                event_retention_ns=cfg.event_retention_s * 1_000_000_000,
            )
            self.router.start()
            hooks = _Hooks(self)
            restored = self.discovery.restore() if self.discovery is not None else ()
            for entry in (*cfg.upstreams, *restored):
                up = Upstream(entry, hooks, event_cursor=self.store.meta_get(f"cursor:{entry.name}"))
                self.upstreams[entry.name] = up
                up.start()
            await asyncio.gather(*(up.wait_ready(cfg.connect_wait_ms / 1000) for up in self.upstreams.values()))
            self.policy.check_loadable(self.catalog)  # BHMS-SEC-011
            self.rpc = self._make_rpc()
            await self.programs.resume_after_restart()
            self._started = True
            self._validator = asyncio.get_running_loop().create_task(self._validate_loop(), name="bhms-gateway-validate")
        except BaseException:
            await self._teardown()
            raise

    def _make_rpc(self) -> RpcServer:
        cfg = self.config
        caps: dict[str, Any] = {
            "devices": {"listChanged": True},
            "observations": {"subscribe": True, "minIntervalMs": cfg.observation_min_interval_ms},
            "operations": {"durable": self.store.durable, "cancel": True, "resolve": True,
                           "keyRetentionS": cfg.key_retention_s if self.store.durable else 0},
            "stop": {}, "subscriptions": {"maxObservations": 256, "maxOperationIds": 256},
            "leases": self.leases.capability,
            "events": {"retentionS": cfg.event_retention_s, "maxPageSize": cfg.max_page_size},
            "programs": {"registry": True, "limits": DEFAULT_PROGRAM_LIMITS, "grants": True, "v3": True,
                         "resumable": self.store.durable},
            "topology": True,
            "blobs": self.blobs.capability,
            "streams": self.streams.capability,
            "manuals": {"scopes": ["server", "device"]},
            "elicitation": self.elicitation.capability,
            "gateway": {"crossDeviceLeases": True, "upstreams": len(self.upstreams)}}
        authority = self.policy.policy.authority_capability()
        if authority is not None:
            caps["authority"] = authority
        exts = self._aggregated_extensions()
        if exts:
            caps["extensions"] = exts

        def principal(ctx: RequestContext) -> dict[str, Any] | None:
            try:
                found = self.auth.principal_of(ctx)
            except BhmsError:  # a misplaced credential carrier: server/discover still answers, without a principal
                return None
            return principal_wire(found, self.budgets) if found is not None else None

        rpc = RpcServer(server_info={"name": cfg.id, "version": "0.1.0", "title": "BHMS gateway"}, capabilities=caps,
                        epoch=self.store.epoch, instructions=cfg.instructions, principal=principal,
                        max_page_size=cfg.max_page_size, max_wait_ms=cfg.max_wait_ms)
        self.router.register(rpc)
        for method, handler in self._extension_methods.items():
            rpc.register(method, handler)
        rpc.set_extension_fallback(self.router.forward_extension)
        return rpc

    async def _teardown(self) -> None:
        for task in (self._validator,):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self._validator = None
        if self._stop_watchdog is not None:
            self._stop_watchdog.close()
            self._stop_watchdog = None
        if getattr(self, "streams", None) is not None:
            await self.streams.close_all()
        if getattr(self, "blobs", None) is not None:
            self.blobs.close()
        for attr in ("programs", "router", "observations"):
            part = getattr(self, attr, None)
            if part is not None:
                await part.close()
        if getattr(self, "leases", None) is not None:
            self.leases.close()
        await asyncio.gather(*(up.close() for up in (*self.upstreams.values(), *self._joining.values())),
                             return_exceptions=True)
        self._joining.clear()
        self.upstreams.clear()
        if self.discovery is not None:
            await self.discovery.close()
        self.catalog = Catalog()
        self._topology_cache = None
        if getattr(self, "store", None) is not None:
            self.store.close()

    async def close(self) -> None:
        """End subscriptions (``endReason: shutdown``), close connections and upstreams, close the journal."""
        if not self._started:
            return
        self._started = False
        assert self._closing is not None
        self._closing.set()
        await self.subscriptions.drain(1.0)
        if self.rpc is not None:
            await self.rpc.close()  # connections first: a listener waits for its live connections to end
        for listener in self.listeners:
            await listener.close()
        self.listeners.clear()
        await self._teardown()

    async def __aenter__(self) -> Gateway:
        await self.start()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    # ------------------------------------------------------------------ serving

    async def listen(self, url: str, *, ssl: ssl_module.SSLContext | None = None,
                     allowed_origins: Any = None,
                     oauth_resource_metadata: dict[str, Any] | None = None) -> Any:
        """Accept clients on ``unix:<path>``, ``ws[s]://host:port`` or ``http[s]://host:port[/path]`` (Streamable HTTP).

        WebSocket and HTTP need a bearer token that maps to a principal of the policy (BHMS-SEC-001); a non-loopback
        address needs TLS (BHMS-SEC-004). Returns the listener (``await listener.close()``).
        """
        from bhms.transport import serve_unix, serve_websocket
        from bhms.transport.stream import is_loopback

        await self.start()
        assert self.rpc is not None
        if url.startswith("unix:"):
            path = url[len("unix:"):]
            listener = await serve_unix(path[2:] if path.startswith("//") else path, self.rpc.handle_connection)
        elif url.startswith(("ws://", "wss://", "http://", "https://")):
            scheme, host, port, path = _parse(url, default_path=self.config.http_path)
            if ssl is None and scheme in ("wss", "https"):
                ssl = self.config.tls_context()
            if scheme in ("wss", "https") and ssl is None:
                raise ValueError(f"refusing to serve {url} without a TLS context: {scheme}:// promises encryption "
                                 "(BHMS-SEC-007); set tls_cert and tls_key in [gateway], pass ssl=<SSLContext> to "
                                 "Gateway.listen, or listen on ws:// or http:// on a loopback address behind a "
                                 "TLS-terminating proxy")
            if scheme in ("ws", "http") and ssl is not None:
                raise ValueError(f"refusing to serve {url} with TLS: use {scheme}s:// so the scheme says what the "
                                 "listener does (BHMS-SEC-007)")
            if not is_loopback(host) and ssl is None:
                raise ValueError(f"refusing to serve {url} without TLS: a non-loopback listener must use TLS "
                                 "(BHMS-SEC-004); use wss:// or https:// with tls_cert/tls_key, or bind 127.0.0.1 "
                                 "behind a TLS-terminating proxy")
            loopback = is_loopback(host)

            def authenticate(token: str | None) -> bool:
                # A loopback WebSocket upgrade without Authorization is accepted: each request on it then carries
                # _meta["bhms/authorization"] or is refused (BHMS-SEC-005). HTTP requests carry the header itself.
                if token is None:
                    return loopback and scheme.startswith("ws")
                return self.policy.policy.by_token(token) is not None

            if scheme.startswith("ws"):
                listener = await serve_websocket(host, port, self.rpc.handle_connection, authenticate=authenticate,
                                                 ssl=ssl, allowed_origins=allowed_origins)
            else:
                from bhms.transport.http import serve_http

                listener = await serve_http(host, port, self.rpc, authenticate=authenticate, path=path, ssl=ssl,
                                            oauth_resource_metadata=oauth_resource_metadata)
        else:
            raise ValueError(f"unsupported listen url {url!r}; use unix:<path>, ws://host:port, http://host:port/bhms "
                             "or stdio")
        self.listeners.append(listener)
        return listener

    async def listen_http_octet(self, url: str, *, ssl: ssl_module.SSLContext | None = None) -> Any:
        """Serve the HTTP binary octet sideband (``/blobs``, ``/streams/{id}``) with gateway bearer auth."""
        from bhms.transport.http_octet import serve_http_octet
        from bhms.transport.stream import is_loopback

        await self.start()
        if not url.startswith(("http://", "https://")):
            raise ValueError(f"unsupported http_octet url {url!r}; expected http://host:port or https://host:port")
        scheme, host, port, _ = _parse(url, default_path="")
        if ssl is None and scheme == "https":
            ssl = self.config.tls_context()
        if scheme == "https" and ssl is None:
            raise ValueError(f"refusing to serve {url} without TLS (BHMS-SEC-007)")
        if scheme == "http" and ssl is not None:
            raise ValueError(f"refusing to serve {url} with TLS on http:// (BHMS-SEC-007)")
        if not is_loopback(host) and ssl is None:
            raise ValueError(f"refusing to serve {url} without TLS beyond loopback (BHMS-SEC-004)")

        def authenticate_principal(token: str | None) -> Any | None:
            if token is None:
                return None
            return self.policy.policy.by_token(token)

        async def _read_blob(blob_id: str, offset: int | None, length: int | None,
                             principal: Any) -> tuple[dict[str, Any], bytes]:
            return await self.router.resolve_blob(blob_id, offset=offset, length=length, principal=principal)

        async def _write_blob(raw: bytes, mime: str, ttl_ms: int | None, principal: Any | None,
                              target_device: str | None) -> dict[str, Any]:
            return await self.router.write_blob_for(raw, mime, ttl_ms, principal, target_device)

        async def _delete_blob(blob_id: str, principal: Any | None) -> bool:
            return await self.router.delete_blob_for(blob_id, principal)

        async def _pull_stream(stream_id: str, timeout_ms: int, principal: Any) -> list[tuple[dict[str, Any], bytes]]:
            return await self.router.resolve_stream_pull(stream_id, principal, timeout_ms=timeout_ms)

        async def _push_stream(stream_id: str, raw: bytes, mime: str | None, pts_ns: int | None,
                               principal: Any | None) -> dict[str, Any]:
            return await self.router.push_stream_for(stream_id, raw, mime, pts_ns, principal)

        listener = await serve_http_octet(
            host,
            port,
            self.blobs,
            self.streams,
            authenticate_principal=authenticate_principal,
            read_blob_for=_read_blob,
            write_blob=_write_blob,
            delete_blob=_delete_blob,
            pull_stream_for=_pull_stream,
            push_stream=_push_stream,
            ssl=ssl,
        )
        self.listeners.append(listener)
        self.http_octet_listener = listener
        return listener

    async def serve(self) -> None:
        """Serve ``config.listen`` until SIGINT/SIGTERM (or until the parent closes stdio when ``stdio`` is listed)."""
        await self.start()
        assert self.rpc is not None
        loop = asyncio.get_running_loop()
        stopped = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, stopped.set)
        with contextlib.suppress(NotImplementedError, RuntimeError, AttributeError):
            loop.add_signal_handler(signal.SIGHUP, self._sighup)
        try:
            # A gateway serving ten thousand devices holds hundreds of thousands of long-lived objects; a generation-2
            # collection over them pauses the loop for ~200 ms. They never die, so move them out of the collector's way.
            freeze_startup_heap()
            stdio = False
            for url in self.config.listen:
                if url == "stdio":
                    stdio = True
                else:
                    await self.listen(url)
                    log.info("gateway %s listening on %s", self.config.id, url)
            if self.config.http_octet:
                await self.listen_http_octet(self.config.http_octet)
                log.info("gateway %s http_octet listening on %s", self.config.id, self.config.http_octet)
            if stdio:
                await self.rpc.serve_stdio()
            else:
                await stopped.wait()
        finally:
            await self.close()

    def run(self) -> None:
        """Blocking entry point."""
        asyncio.run(self.serve())

    def _sighup(self) -> None:
        try:
            self.reload_policy()
            log.info("policy reloaded from %s", self.config.source)
        except Exception:  # noqa: BLE001 - a bad file must not take the gateway down; the old policy stays
            log.exception("policy reload failed; keeping the current policy")

    @property
    def devices(self) -> Catalog:
        """The catalog (the device view :class:`~bhms.server.listen.Subscriptions` expects of a server)."""
        return self.catalog

    def topology(self) -> ResourceTopology:
        """Resource ownership, aliasing and exclusivity graph across all gateway catalog devices plus ``[topology]``."""
        ver = self.catalog.version
        if self._topology_cache is not None and self._topology_cache[0] == ver:
            return self._topology_cache[1]
        parts = [ResourceTopology.from_wire(self.catalog._entries[did].description.get("topology"))
                 for did in self.catalog]
        if self.config.topology:
            parts.append(ResourceTopology.from_wire(self.config.topology))
        topo = ResourceTopology.merge(parts)
        self._topology_cache = (ver, topo)
        return topo

    # ------------------------------------------------------------------ authority

    def principal_of(self, ctx: RequestContext) -> Principal | None:
        return self.auth.principal_of(ctx)

    def set_policy(self, policy: Policy) -> None:
        """Replace the policy; new admissions follow it at once and ``policy.changed`` is recorded (BHMS-SEC-012).

        Raises ``ValueError`` (nothing changes) when a bound would widen a device's own (BHMS-SEC-011).
        """
        candidate = GatewayPolicy(policy)
        candidate.check_loadable(self.catalog)
        before = {p.id: p for p in self.policy.policy.principals}
        self.policy = candidate
        self.auth.reset()
        for principal_id, old in before.items():
            now = next((p for p in policy.principals if p.id == principal_id), None)
            if old.has("lease") and (now is None or not now.has("lease")):
                self.leases.manager.revoke_principal(principal_id)  # BHMS-AUTH-013
        self.record("policy.changed", message="the authorization policy changed")
        self.subscriptions.policy_changed()

    def reload_policy(self) -> None:
        """Re-read ``[principals]`` (and ``trust_same_uid``) from the configuration file and apply them."""
        if self.config.source is None:
            raise RuntimeError("this gateway was not loaded from a file; call set_policy() instead")
        fresh = load_config(self.config.source)
        self.set_policy(Policy(fresh.principals, trust_same_uid=fresh.trust_same_uid))

    # ------------------------------------------------------------------ journal health (BHMS-AUTH-025)

    @property
    def journal_ok(self) -> bool:
        return self._journal_ok

    def journal_failed(self, exc: Exception) -> None:
        if self._journal_ok:
            log.error("the journal cannot be written (%s); ordinary operations are refused until it can", exc)
        self._journal_ok = False

    def require_journal(self) -> None:
        if self._journal_ok or self.store.probe_writable():
            self._journal_ok = True
            return
        raise BhmsError("BUSY", "the gateway's journal cannot be written; new operations are refused until it can",
                        retry="same-key", hint="retry later with the same operationKey; stop remains available "
                                               "(gateway rule: isolation:journal)")

    # ------------------------------------------------------------------ events and upstream callbacks

    def record(self, type: str, **kw: Any) -> dict[str, Any] | None:
        """Append an event to the gateway's log; a journal failure is noted, never raised."""
        try:
            return self.events.append(type, **kw)
        except StoreError as exc:
            self.journal_failed(exc)
            return None

    def lease_ended(self, lease: Lease, reason: str) -> None:
        self.streams.on_lease_revoked(lease.lease_id)
        self.router.close_lease_streams(lease.lease_id)
        if getattr(self, "programs", None) is not None:
            self.programs.on_lease_end(lease, reason)
        if reason in ("expired", "revoked"):
            self.record(f"lease.{reason}", severity="warning" if reason == "revoked" else "info",
                        data={"leaseId": lease.lease_id})

    def upstream_status(self, up: Upstream, old: str, new: str, cause: str) -> None:
        if self._closing is not None and self._closing.is_set():
            return
        if new in ("down", "stalled"):
            if new == "down" and old in ("up", "stalled"):
                # The live monitor has ended. A subsequent step on a different
                # mount must not outlive an unobserved stop or a retired grant.
                for entry in self.catalog.entries_of(up.name):
                    self.programs.stop_device(entry.device_id, "lost upstream event monitor")
            self.router.upstream_lost(up, cause)
            if old == "up" and up.session_bound:
                self.router.detach_streams(up)
                self.leases.detach(up.name)
            if old in ("up", "stalled"):
                for entry in self.catalog.entries_of(up.name):
                    self.record("device.offline", severity="warning", device_id=entry.device_id,
                                message=f"{entry.device_id} is offline: upstream {up.name} is {new} ({cause})"[:1000])
        elif new == "up":
            if up.event_cursor and old == "connecting":
                # The vacant log has a cursor too. Save it before accepting work.
                try:
                    key = f"cursor:{up.name}"
                    if self.store.meta_get(key) != up.event_cursor:
                        self.store.meta_set(key, up.event_cursor)
                except StoreError as exc:
                    self.journal_failed(exc)
            if up.connections > 1 or old == "stalled":
                for entry in self.catalog.entries_of(up.name):
                    self.record("device.online", device_id=entry.device_id,
                                message=f"{entry.device_id} is online again (upstream {up.name})")
            self.router.upstream_back(up)
            self.router.spawn(self.leases.release_orphans(up.name))

    def upstream_catalog(self, up: Upstream) -> None:
        known = {e.device_id: e.upstream_description["digest"] for e in self.catalog.entries_of(up.name)}
        valid_descriptions: dict[str, dict[str, Any]] = {}
        valid_summaries: dict[str, dict[str, Any]] = {}
        for uid, description in up.descriptions.items():
            device_id = gateway_id(up.name, uid)
            if known.get(device_id) != description["digest"]:
                try:
                    schema.validate("DeviceDescription", description)
                except BhmsError as exc:
                    log.error("not serving %s: its description is not a valid DeviceDescription at %s: %s",
                              device_id, exc.field or "/", exc.message)
                    self.record("device.degraded", severity="error", device_id=device_id,
                                message="the upstream's description is invalid and the device is no longer served")
                    continue
            valid_descriptions[uid] = description
            if uid in up.summaries:
                valid_summaries[uid] = up.summaries[uid]
        if self.catalog.replace_upstream(up.name, valid_descriptions, valid_summaries):
            if self._started:
                self._refresh_rpc_capabilities()
                self.subscriptions.devices_changed()

    async def wait_validated(self, timeout: float = 300.0) -> bool:
        """Wait until every served description has been schema-validated; False on timeout."""
        deadline = asyncio.get_running_loop().time() + timeout
        while self._unvalidated or self._validating:
            if asyncio.get_running_loop().time() > deadline:
                return False
            await asyncio.sleep(0.05)
        return True

    async def _validate_loop(self) -> None:
        """Validate every newly served description against the schema (BHMS-SEC-021), one at a time, yielding to the
        event loop between descriptions; a device whose description is invalid stops being served."""
        while True:
            while not self._unvalidated:
                self._wake_validator.clear()
                await self._wake_validator.wait()
            device_id, upstream_digest = self._unvalidated.popleft()
            self._validating = True
            entry = self.catalog.get(device_id)
            if entry is None or entry.upstream_description["digest"] != upstream_digest:
                self._validating = False
                continue
            try:
                schema.validate("DeviceDescription", entry.upstream_description)
            except BhmsError as exc:
                log.error("not serving %s: its description is not a valid DeviceDescription at %s: %s",
                          device_id, exc.field or "/", exc.message)
                self.catalog.drop(device_id)
                self.record("device.degraded", severity="error", device_id=device_id,
                            message="the upstream's description is invalid and the device is no longer served")
                self.subscriptions.devices_changed()
            self._validating = False
            await asyncio.sleep(0)

    def upstream_notification(self, up: Upstream, method: str, params: dict[str, Any]) -> None:
        if method == "notifications/operation":
            self.router.on_operation_notification(up, params["operation"])
        elif method == "notifications/event":
            event = params["event"]
            if reason := interruption(event):
                self.router.interrupt_upstream(up, event.get("deviceId"), reason, invalidate_samples=event["type"] != "stop")
            if event.get("type") in ("device.epoch", "device.replaced") and event.get("deviceId"):
                detail = "device replaced" if event["type"] == "device.replaced" else "device epoch changed"
                self.programs.stop_device(gateway_id(up.name, event["deviceId"]), detail)
            try:
                with self.store.transaction():  # the event and the cursor it came from commit together: no duplicate
                    self._ingest(up, event)     # after a restart, no gap
                    self.store.meta_set(f"cursor:{up.name}", event["cursor"])
            except StoreError as exc:
                self.journal_failed(exc)

    def _ingest(self, up: Upstream, event: dict[str, Any]) -> None:
        """Re-record an upstream event in the gateway's log with the gateway's ids and cursor (see
        :mod:`bhms.gateway.listen`)."""
        kind = event["type"]
        if kind == "policy.changed":
            return  # the upstream's policy is not the gateway's
        op_id = event.get("operationId")
        gateway_op = self.router.gateway_operation_id(up.name, op_id) if op_id else None
        if kind == "operation.state" and gateway_op is None:
            return  # an operation the gateway did not forward is not this gateway's to report
        data = event.get("data")
        if kind.startswith("lease.") and isinstance(data, dict):
            mapped = self.leases.gateway_lease_of(data.get("leaseId", ""))
            data = {**data, "leaseId": mapped} if mapped else {k: v for k, v in data.items() if k != "leaseId"}
        device = event.get("deviceId")
        if device and kind in ("device.epoch", "device.replaced"):
            entry = self.catalog.get(gateway_id(up.name, device))
            # Compact tracks board generations synchronously. Local SCPI and BLE
            # servers can also replay their own startup epoch after the first read
            # has begun. Ignore only an exact match with the already pinned epoch.
            local_epoch = getattr(up.cfg.connector, "local_observation_epoch", None)
            current = local_epoch is not None and isinstance(data, dict) and data.get("epoch") == local_epoch
            if entry and (kind == "device.replaced" or (not current and not hasattr(up.cfg.connector, "observation_generation"))):
                entry.observation_generation = object()
        purged_ids: list[str] = []
        if kind == "device.epoch" and isinstance(data, dict) and data.get("purged") is True:
            ids = data.get("operationIds")
            purged_ids = [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []
            if data.get("truncated") is True:
                log.warning("upstream %s: the purge proof for %s named only part of the operations dispatched before it; the "
                            "others stay inhibited until a confirmed stop or an operator resolves them", up.name, device)
            mapped_ids = [g for g in (self.router.gateway_operation_id(up.name, i) for i in purged_ids) if g]
            data = {**{k: v for k, v in data.items() if k != "operationIds"}, "operationIds": mapped_ids}  # this gateway's ids
        if not device and (kind == "stop" or interruption(event)):
            # Preserve the reporting mount's scope when another gateway consumes
            # this log. A targetless event here would include every other mount.
            targets = [gateway_id(up.name, local) for local in up.descriptions]
        else:
            targets = [gateway_id(up.name, device) if device else None]
        for target in targets:
            self.events.append(kind, severity=event.get("severity", "info"),
                               device_id=target, operation_id=gateway_op,
                               message=event.get("message"), data=data or None)
        if purged_ids:
            self.router.endpoint_purged(up.name, purged_ids)



def _parse(url: str, *, default_path: str) -> tuple[str, str, int, str]:
    scheme, rest = url.split("://", 1)
    authority, _, path = rest.partition("/")
    host, sep, port = authority.rpartition(":")
    if not sep or not port.isdigit():
        raise ValueError(f"bad url {url!r}; expected {scheme}://host:port[/path]")
    return scheme, host.strip("[]"), int(port), "/" + path if path else default_path


def _ns_ago(seconds: int) -> int:
    from bhms.runtime.operations import now_ns

    return now_ns() - seconds * 1_000_000_000

