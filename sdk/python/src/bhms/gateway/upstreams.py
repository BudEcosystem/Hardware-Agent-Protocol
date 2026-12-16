"""Upstream connection management: one :class:`Upstream` per configured device server (BHMS-SEC-061).

Each upstream owns

* a **connection task** that connects (spawning a ``stdio`` server, or dialling ``url``/``connector``), runs
  ``server/discover``, loads the device list and every description (verifying each digest, BHMS-SEC-022), opens one
  ``subscriptions/listen`` stream (``devicesListChanged``, all operations, events) and then supervises the link; when it
  breaks the task marks the upstream ``down`` and reconnects with exponential backoff (0.1 s to 5 s);
* a **health probe** (``server/discover`` every ``health_interval_ms``, also triggered at once by any call timeout): a probe
  that is not answered within ``health_timeout_ms`` marks the upstream ``stalled``; its devices read as unavailable and
  requests fail fast with ``DEVICE_UNAVAILABLE`` instead of queueing behind a dead peer. A later answer restores it;
* a **bounded call queue**: at most ``max_inflight`` calls run at once and at most ``queue_size`` wait (a worker task
  drains the queue); beyond that a call is refused with ``BUSY`` (retry with the same key) so one slow upstream cannot grow
  the gateway's memory or starve others. A call that exceeds ``timeout_ms`` fails with ``DEADLINE_EXCEEDED``,
  ``mayHaveActed: true`` (the caller records ``unknown`` for operations).

``stop`` and lease release use ``priority=True``: they bypass the queue and the concurrency limit and are attempted even
while the upstream is ``stalled`` (BHMS-AUTH-020) — a message written to a paused peer is still executed when it resumes.

States: ``connecting`` -> ``up`` <-> ``stalled``; any -> ``down`` -> ``connecting``; ``closed``. The owner is told about
every change through :class:`UpstreamHooks` (the gateway marks operations ``unknown``, emits events, reconciles).

Thread-safety: one event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from bhms.client.client import Client, open_transport
from bhms.gateway.config import UpstreamConfig
from bhms.jsonrpc.session import ClientStream
from bhms.protocol.canonical import digest
from bhms.protocol.errors import BhmsError
from bhms.protocol.stop_scope import STOP_SCOPE, supports_exact_targets
from bhms.protocol.types import Principal, to_wire
from bhms.protocol.schema import schema_bounds_problem
from bhms.transport.base import Transport, TransportClosed

log = logging.getLogger("bhms.gateway.upstream")

DESCRIBE_CONCURRENCY = 16
_BACKOFF = (0.1, 0.2, 0.5, 1.0, 2.0, 5.0)


def _authority(principal: Principal | None) -> tuple[str, frozenset[str]] | None:
    return (principal.id, frozenset(principal.scopes)) if principal else None


@runtime_checkable
class _CommissionedConnector(Protocol):
    """An operator-approved connector that verifies the device across sessions."""

    grant: str
    retired: bool

    @property
    def recovery_binding(self) -> str | None: ...

    def retire(self) -> None: ...

    async def validate_inventory(self, client: Client, descriptions: dict[str, Any],
                                 cursor: str | None) -> str | None: ...


class UpstreamHooks:
    """What the gateway wants to hear from an upstream; the defaults do nothing."""

    def status_changed(self, upstream: Upstream, old: str, new: str, cause: str) -> None: ...

    def catalog_changed(self, upstream: Upstream) -> None: ...

    def notification(self, upstream: Upstream, method: str, params: dict[str, Any]) -> None: ...

    def events_gap(self, upstream: Upstream) -> None: ...


@dataclass(slots=True)
class _Queued:
    client: Client
    method: str
    params: dict[str, Any]
    timeout: float
    trace: dict[str, Any] | None
    future: asyncio.Future[dict[str, Any]]
    device_id: str | None = None
    before_send: Callable[[], None] | None = None
    aborted: bool = False


class Upstream:
    """One upstream device server; see the module docstring.

    ``summaries`` and ``descriptions`` map the upstream's own device ids to its latest ``DeviceSummary`` and verified
    ``DeviceDescription``; ``epoch`` and ``capabilities`` come from its ``server/discover``.
    """

    def __init__(self, cfg: UpstreamConfig, hooks: UpstreamHooks, *, event_cursor: str | None = None) -> None:
        self.cfg = cfg
        self._commissioned = cfg.connector if isinstance(cfg.connector, _CommissionedConnector) else None
        self.name = cfg.name
        self.expected_server_name = cfg.expected_server_name
        self.hooks = hooks
        self.status = "connecting"
        self.cause = "not connected yet"
        self.client: Client | None = None
        self.epoch: str | None = None
        self.server_name: str | None = None
        self.principal_id: str | None = None
        self.authorization_lost = False
        self.capabilities: dict[str, Any] = {}
        self.summaries: dict[str, dict[str, Any]] = {}
        self.descriptions: dict[str, dict[str, Any]] = {}
        self.event_cursor = event_cursor
        self.connections = 0
        self.timeouts = 0
        self._queue: asyncio.Queue[_Queued] = asyncio.Queue(cfg.queue_size)
        self._waiting_slot: _Queued | None = None
        self._slots = asyncio.Semaphore(cfg.max_inflight)
        self._closing = False
        self._runner: asyncio.Task[None] | None = None
        self._worker: asyncio.Task[None] | None = None
        self._probe = asyncio.Event()
        self._resync = asyncio.Event()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._ready = asyncio.Event()
        self.latency_ms: deque[float] = deque(maxlen=256)
        self._ws_binary_forwards: dict[str, Callable[[bytes], Awaitable[None]]] = {}

    def register_ws_binary_forward(self, stream_id: str, sender: Callable[[bytes], Awaitable[None]]) -> None:
        """Forward incoming ``ws-binary`` frames for ``stream_id`` from this upstream to a downstream WS sender."""
        self._ws_binary_forwards[stream_id] = sender
        transport = getattr(getattr(self.client, "session", None), "transport", None)
        if transport is not None and hasattr(transport, "on_binary") and transport.on_binary is None:
            transport.on_binary = self._on_upstream_ws_binary

    def unregister_ws_binary_forward(self, stream_id: str) -> None:
        self._ws_binary_forwards.pop(stream_id, None)

    async def _on_upstream_ws_binary(self, frame: bytes) -> None:
        from bhms.transport.websocket import decode_ws_binary_frame_ex

        with contextlib.suppress(Exception):
            sid, _seq, _mime, _payload, _pts, _flags = decode_ws_binary_frame_ex(frame)
            sender = self._ws_binary_forwards.get(sid)
            if sender is not None:
                await sender(frame)

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._worker = asyncio.get_running_loop().create_task(self._drain(), name=f"bhms-up-queue-{self.name}")
        self._runner = asyncio.get_running_loop().create_task(self._run(), name=f"bhms-up-{self.name}")

    async def wait_ready(self, timeout: float) -> bool:
        """Wait until the first connection attempt has either succeeded (devices loaded) or failed."""
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._ready.wait(), timeout)
        return self.status == "up"

    async def close(self) -> None:
        self._closing = True
        self._set_status("closed", "the gateway is shutting down")
        for task in [self._runner, self._worker, *self._tasks]:
            if task is not None:
                task.cancel()
        await asyncio.gather(*[t for t in [self._runner, self._worker, *self._tasks] if t is not None],
                             return_exceptions=True)
        client, self.client = self.client, None
        if client is not None:
            await client.close()
        closer = getattr(self.cfg.connector, "aclose", None)  # a connector that owns something (a compact bridge's link)
        if closer is not None:
            await closer()
        while not self._queue.empty():
            item = self._queue.get_nowait()
            if not item.future.done():
                item.future.set_exception(self.unavailable())

    @property
    def available(self) -> bool:
        return self.status == "up"

    @property
    def journal_identity(self) -> list[Any]:
        """Bind durable references to the authenticated peer and its caller-specific journal."""
        return [self.epoch, self.server_name, self.principal_id, self.commissioned_identity]

    @property
    def recovery_binding(self) -> str | None:
        if self._commissioned is None or not self.principal_id or not self.event_cursor:
            return None
        return self._commissioned.recovery_binding

    @property
    def commissioned_identity(self) -> list[str] | None:
        """Stable across credential rotation and restarts, independent of a reusable gateway namespace."""
        if self.cfg.commissioned_fingerprint and self.expected_server_name:
            identity = [self.cfg.commissioned_fingerprint, self.expected_server_name]
            if self._commissioned is not None:
                # Reapproval after a replacement must not inherit pending work or orphan leases.
                identity.append(self._commissioned.grant)
            return identity
        return None

    def _set_status(self, new: str, cause: str) -> None:
        old, self.status, self.cause = self.status, new, cause
        if old != new:
            if old == "up" and self.session_bound:
                # Work admitted on this connection cannot wait for another one or a new lease.
                if self._waiting_slot is not None and not self._waiting_slot.future.done():
                    self._waiting_slot.future.set_exception(self.unavailable())
                while not self._queue.empty():
                    item = self._queue.get_nowait()
                    if not item.future.done():
                        item.future.set_exception(self.unavailable())
            try:
                self.hooks.status_changed(self, old, new, cause)
            except Exception:  # noqa: BLE001 - a hook must not break connection supervision
                log.exception("status hook failed for upstream %s", self.name)

    def unavailable(self) -> BhmsError:
        """``DEVICE_UNAVAILABLE`` for a call that was refused before anything was sent (``mayHaveActed: false``)."""
        return BhmsError("DEVICE_UNAVAILABLE", f"upstream {self.name!r} is {self.status}: {self.cause}",
                         may_have_acted=False, retry="same-key",
                         hint=f"the devices of {self.name}/ are unavailable until the gateway reconnects; "
                              "nothing was sent (gateway rule: isolation:upstream-unavailable)")

    # ------------------------------------------------------------------ calls

    def require_writable(self) -> None:
        if self.cfg.read_only:
            raise BhmsError("UNAUTHORIZED", f"upstream {self.name!r} is commissioned for guest reads only",
                            may_have_acted=False)

    async def call(self, method: str, params: dict[str, Any], *, timeout: float | None = None, priority: bool = False,
                   trace: dict[str, Any] | None = None, queued: asyncio.Event | None = None,
                   device_id: str | None = None, before_send: Callable[[], None] | None = None,
                   exact_stop: bool = False) -> dict[str, Any]:
        """Send ``method`` upstream and return its result object.

        ``params`` excludes ``_meta`` (added here with the protocol version, the gateway's client info and ``trace`` —
        ``traceparent``/``tracestate``, BHMS-LIF-018). Raises the upstream's :class:`BhmsError` unchanged, ``BUSY`` when
        the bounded queue is full, ``DEVICE_UNAVAILABLE`` when the upstream is not up, and ``DEADLINE_EXCEEDED``
        (``mayHaveActed: true``) when ``timeout`` (default ``timeout_ms``) passes.
        """
        if method not in {"properties/read", "devices/describe", "devices/list", "server/discover",
                          "manuals/read", "manuals/toc", "operations/get", "operations/wait",
                          "events/read", "blobs/read", "streams/pull", "streams/stats", "streams/close",
                          "stop"} and not (method == "streams/open" and params.get("direction", "source") == "source"):
            self.require_writable()
        client = self.client
        usable = self.status == "up" or (priority and self.status in ("up", "stalled"))
        if client is None or not usable:
            raise self.unavailable()
        if exact_stop:
            if not supports_exact_targets(client.server):
                raise BhmsError("UNSUPPORTED", "peer cannot preserve the caller's stop scope",
                                may_have_acted=False, hint="use independent controls and review coupled stop permissions")
            trace = {**(trace or {}), STOP_SCOPE: {"exactTargets": True}}
        if method == "stop" and client.server is not None:
            # Use the peer on this connection, including after a reconnect. Zero is a valid limit.
            params = {**params, "waitMs": min(params.get("waitMs", 0), client.server.limits.max_wait_ms)}
        seconds = timeout if timeout is not None else self.cfg.timeout_ms / 1000
        if priority:
            if before_send:
                before_send()
            return await self._send(client, method, params, seconds, trace, queued)
        if not self._slots.locked() and self._queue.empty():
            async with self._slots:
                if before_send:
                    before_send()
                return await self._send(client, method, params, seconds, trace)
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        try:
            self._queue.put_nowait(_Queued(client, method, params, seconds, trace, future,
                                           device_id=device_id, before_send=before_send))
        except asyncio.QueueFull:
            raise BhmsError("BUSY", f"upstream {self.name!r} has {self.cfg.max_inflight} calls running and "
                            f"{self.cfg.queue_size} waiting", may_have_acted=False, retry="same-key",
                            hint="retry shortly with the same operationKey (gateway rule: isolation:queue-bounded)"
                            ) from None
        return await future

    def abort_queued(self, device_ids: Sequence[str] | set[str]) -> int:
        """Abort queued calls targeting ``device_ids`` before dispatch (prevents post-stop motion race)."""
        wanted = set(device_ids)
        kept: list[_Queued] = []
        aborted = 0
        waiting = self._waiting_slot
        if waiting is not None and not waiting.aborted:
            target_id = waiting.device_id or waiting.params.get("deviceId")
            if waiting.method == "actions/invoke" and (not wanted or target_id in wanted):
                waiting.aborted = True
                if not waiting.future.done():
                    waiting.future.set_exception(BhmsError(
                        "DEVICE_UNAVAILABLE", f"stopped before dispatching to {target_id or self.name}",
                        may_have_acted=False, retry="same-key",
                        hint="nothing was sent because stop intervened before dispatch"))
                aborted += 1
        while not self._queue.empty():
            item = self._queue.get_nowait()
            target_id = item.device_id or item.params.get("deviceId")
            if item.method == "actions/invoke" and (not wanted or target_id in wanted):
                item.aborted = True
                if not item.future.done():
                    item.future.set_exception(BhmsError(
                        "DEVICE_UNAVAILABLE", f"stopped before dispatching to {target_id or self.name}",
                        may_have_acted=False, retry="same-key",
                        hint="nothing was sent because stop intervened before dispatch"))
                aborted += 1
            else:
                kept.append(item)
        for item in kept:
            self._queue.put_nowait(item)
        return aborted

    async def _send(self, client: Client, method: str, params: dict[str, Any], seconds: float,
                    trace: dict[str, Any] | None, queued: asyncio.Event | None = None) -> dict[str, Any]:
        meta = client._meta(method)
        if trace:
            meta.update(trace)
        started = time.perf_counter()
        try:
            return await client.session.request(method, {**params, "_meta": meta}, timeout=seconds, queued=queued)
        except BhmsError as exc:
            if exc.bhms_code == "DEADLINE_EXCEEDED" and exc.may_have_acted and method != "server/discover":
                self.timeouts += 1
                self._probe.set()  # is the peer alive at all? decide in seconds, not after every caller's timeout
            raise
        finally:
            self.latency_ms.append((time.perf_counter() - started) * 1000)

    async def _drain(self) -> None:
        """Worker of the bounded queue: start a queued call as soon as a slot is free."""
        while True:
            item = await self._queue.get()
            if item.aborted or item.future.done():
                continue
            self._waiting_slot = item
            try:
                await self._slots.acquire()
            except asyncio.CancelledError:
                if not item.future.done():
                    item.future.set_exception(self.unavailable())
                raise
            finally:
                self._waiting_slot = None
            client = self.client
            if item.aborted or item.future.done():
                self._slots.release()
                continue
            if client is not item.client or self.status != "up":
                self._slots.release()
                if not item.future.done():
                    item.future.set_exception(self.unavailable())
                continue
            self._spawn(self._run_queued(client, item))

    async def _run_queued(self, client: Client, item: _Queued) -> None:
        try:
            if client is not self.client or not self.available:
                raise self.unavailable()
            if item.before_send:
                item.before_send()
            result = await self._send(client, item.method, item.params, item.timeout, item.trace)
            if not item.future.done():
                item.future.set_result(result)
        except asyncio.CancelledError:
            # A removed upstream can cancel this worker after the peer accepted
            # a command. Preserve its pending record for same-key reconciliation.
            if not item.future.done():
                item.future.set_exception(TransportClosed("upstream closed during dispatch"))
            raise
        except BaseException as exc:  # noqa: BLE001 - delivered to the caller
            if not item.future.done():
                item.future.set_exception(exc)
        finally:
            self._slots.release()

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def open_stream(self, notifications: dict[str, Any]) -> ClientStream:
        """Open a ``subscriptions/listen`` stream (the caller reads the acknowledgement and cancels it)."""
        client = self.client
        if client is None or self.status != "up":
            raise self.unavailable()
        meta = client._meta()
        return await client.session.stream("subscriptions/listen", {"_meta": meta, "notifications": notifications})

    # ------------------------------------------------------------------ supervision

    async def _run(self) -> None:
        attempt = 0
        while not self._closing:
            client: Client | None = None
            try:
                client = await self._open()
                if self.expected_server_name is not None and (
                        client.server is None or client.server.server_info.name != self.expected_server_name):
                    raise BhmsError("PRECONDITION_FAILED", "upstream server name changed since commissioning",
                                    may_have_acted=False)
                self.client = client
                monitor = await self._sync(client)
                attempt = 0
                self.connections += 1
                self.authorization_lost = False
                self._set_status("up", "connected")
                self._ready.set()
                await self._supervise(client, monitor)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - any failure to connect or load is retried
                log.warning("upstream %s: %s", self.name, exc if isinstance(exc, BhmsError) else repr(exc))
                self._set_status("down", f"{type(exc).__name__}: {exc}"[:300])
                self._ready.set()
            finally:
                self.client = None
                if client is not None:
                    with contextlib.suppress(Exception):
                        await client.close()
            if self._closing or (self._commissioned is not None and self._commissioned.retired):
                return
            if self.status != "down":
                self._set_status("down", "the connection ended")
            await asyncio.sleep(_BACKOFF[min(attempt, len(_BACKOFF) - 1)])
            attempt += 1
            self._set_status("connecting", "reconnecting")

    async def _open(self) -> Client:
        cfg = self.cfg
        if cfg.connector is not None:
            transport: Transport = await cfg.connector()
        elif cfg.stdio is not None:
            from bhms.transport.stdio import spawn_stdio

            transport = await spawn_stdio(cfg.stdio, cwd=cfg.cwd, env=_child_env(cfg))
        else:
            transport = await open_transport(cfg.target, token=cfg.token)
        if self._ws_binary_forwards and hasattr(transport, "on_binary"):
            transport.on_binary = self._on_upstream_ws_binary
        credential = cfg.token if cfg.target.startswith(("tcp://", "tcps://")) else None
        return await Client.from_transport(transport, credential=credential,
                                           client_info={"name": "bhms-gateway", "version": "0.1.0"},
                                           timeout=cfg.timeout_ms / 1000)

    async def _supervise(self, client: Client, monitor: ClientStream | None) -> None:
        """Run the event stream, the health probe and the resync loop until the link breaks."""
        tasks = [asyncio.create_task(self._listen(client, monitor), name=f"bhms-up-listen-{self.name}"),
                 asyncio.create_task(self._health(client), name=f"bhms-up-health-{self.name}"),
                 asyncio.create_task(self._resyncer(client), name=f"bhms-up-resync-{self.name}"),
                 asyncio.create_task(client.session.wait_closed(), name=f"bhms-up-closed-{self.name}")]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task.exception() is not None and not isinstance(task.exception(), asyncio.CancelledError):
                    log.warning("upstream %s: %r", self.name, task.exception())
            self._set_status("down", "the connection to the upstream ended")
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _health(self, client: Client) -> None:
        interval, limit = self.cfg.health_interval_ms / 1000, self.cfg.health_timeout_ms / 1000
        while True:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._probe.wait(), interval)
            self._probe.clear()
            try:
                if self._commissioned is None:
                    peer = await asyncio.wait_for(client.session.request(
                        "server/discover", {"_meta": client._meta()}, timeout=limit), limit + 0.5)
                    if (peer.get("epoch") != self.epoch or peer["serverInfo"]["name"] != self.server_name
                            or (peer.get("principal") or {}).get("id") != self.principal_id):
                        self._set_status("down", "the upstream journal identity changed")
                        return
                else:
                    previous = client.server
                    current = await asyncio.wait_for(client.discover(timeout=limit), limit + 0.5)
                    if (not previous or current.epoch != previous.epoch
                            or current.server_info.name != previous.server_info.name
                            or _authority(current.principal) != _authority(previous.principal)
                            or bool(current.capabilities.events) != bool(previous.capabilities.events)):
                        self._set_status("down", "the commissioned server identity or authority changed")
                        return
            except (BhmsError, asyncio.TimeoutError, TransportClosed) as exc:
                if client.session.closed:
                    return
                if self.status == "up":
                    self._set_status("stalled", f"no answer to a liveness probe within {limit:g} s ({type(exc).__name__})")
                elif self.status == "stalled" and self.session_bound:
                    return  # a half-open connection cannot follow the device to a new address
                continue
            if self.status == "stalled":
                try:
                    await self._sync(client)
                except (BhmsError, TransportClosed, asyncio.TimeoutError):
                    continue
                self._set_status("up", "the upstream answers again")

    async def _catch_up(self, client: Client) -> None:
        """Restore the event log of a fixed mount before publishing it as reachable.

        A newly connected instrument may never have emitted an event. Save its current
        position anyway, or a first stop during an outage is lost at the next startup.
        """
        replay = self.event_cursor is not None
        after = self.event_cursor
        limit = min(250, client.server.capabilities.events.max_page_size)
        while True:
            page = await client.events_read(after=after, limit=limit, timeout=self.cfg.timeout_ms / 1000,
                                            types=None if replay else ["device.replaced"])
            if not page.cursor or (page.events and page.cursor == after):
                raise ValueError("invalid upstream event cursor")
            if page.gap:
                self.hooks.events_gap(self)
            if replay:
                for event in page.events:
                    self.hooks.notification(self, "notifications/event", {"event": to_wire(event)})
                    self.event_cursor = event.cursor
            after = page.cursor
            # A short page can stay nonempty on a busy connection. The subscription
            # replays anything that follows this cursor, including the handoff interval.
            if len(page.events) < limit:
                self.event_cursor = after
                return

    async def _subscribe(self, client: Client) -> ClientStream:
        notifications: dict[str, Any] = {"devicesListChanged": True, "operations": {"all": True},
                                         "events": {"after": self.event_cursor} if self.event_cursor else {}}
        return await client.session.stream("subscriptions/listen", {"_meta": client._meta(),
            "notifications": notifications})

    async def _monitor_before_admission(self, client: Client) -> ClientStream:
        """Check continuity again after the server has started queuing live events."""
        assert self._commissioned is not None and self.event_cursor
        stream = await self._subscribe(client)
        try:
            first = await asyncio.wait_for(anext(stream), self.cfg.timeout_ms / 1000)
            ack = first.get("params") or {}
            if (first.get("method") != "notifications/subscriptions/acknowledged"
                    or (ack.get("notifications") or {}).get("events") != {"after": self.event_cursor}):
                raise ValueError("the commissioned server did not accept the replacement monitor")
            page = await client.events_read(after=self.event_cursor, types=["device.replaced"], limit=1, timeout=3)
            if ack.get("eventsGap") or page.gap or page.events:
                self._commissioned.retire()
                raise ValueError("device replacement or missing history during connection setup")
            self._resync.set()
            return stream
        except BaseException:
            await stream.cancel()
            raise

    async def _listen(self, client: Client, monitor: ClientStream | None = None) -> None:
        stream = monitor or await self._subscribe(client)
        try:
            async for message in stream:
                method, params = message["method"], message.get("params") or {}
                if method == "notifications/subscriptions/acknowledged":
                    if params.get("eventsGap"):
                        if self._commissioned is not None:
                            self._set_status("down", "lost the approved server's event history")
                            self._commissioned.retire()
                            return
                        self.hooks.events_gap(self)
                    # A device that appeared (or changed) between the initial sync and this subscription (a board saying
                    # HELLO late) was never announced to us: load the list again now that changes will be.
                    self._resync.set()
                    continue
                if method == "notifications/devices/listChanged":
                    self._resync.set()
                    continue
                if method == "notifications/event":
                    if self._commissioned is not None and (params.get("event") or {}).get("type") == "policy.changed":
                        self._probe.set()
                    if self._commissioned is not None and (params.get("event") or {}).get("type") == "device.replaced":
                        self._set_status("down", "a commissioned device was replaced")
                        self._commissioned.retire()
                        return
                    cursor = (params.get("event") or {}).get("cursor")
                    if cursor:
                        self.event_cursor = cursor
                    if (params.get("event") or {}).get("type") in ("device.online", "device.offline", "device.degraded"):
                        self._resync.set()  # the served status follows the device's (BHMS-DEV-012)
                self.hooks.notification(self, method, params)
        finally:
            await stream.cancel()
        if (stream.result or {}).get("endReason") == "unauthorized":
            # Refuse new work immediately. A command sent just before the change
            # can still have a definitive refusal in flight on the same socket.
            self.authorization_lost = True
            self._set_status("down", "the upstream revoked subscription access")
            await client.session.drain_replies(min(1.0, self.cfg.timeout_ms / 1000))
            return
        # the server ended the subscription (overflow, shutdown): resubscribing is the supervisor's job
        raise TransportClosed("the upstream ended the subscription")

    async def _resyncer(self, client: Client) -> None:
        while True:
            await self._resync.wait()
            self._resync.clear()
            await asyncio.sleep(0.05)  # coalesce bursts of listChanged
            self._resync.clear()
            try:
                await self._sync(client)
            except (BhmsError, TransportClosed, asyncio.TimeoutError) as exc:
                log.warning("upstream %s: resync failed: %s", self.name, exc)

    # ------------------------------------------------------------------ device catalog of this upstream

    @property
    def session_bound(self) -> bool:
        return self._commissioned is not None or getattr(self.cfg.connector, "session_bound", False) is True

    async def _sync(self, client: Client) -> ClientStream | None:
        """Load the device list and the descriptions that are new or changed; tell the hooks when it differs."""
        # Account changes also close the old subscription. An automatic reconnect
        # must not silently adopt the replacement account (a different key space).
        principal_id = client.server.principal.id if client.server and client.server.principal else None
        # Commissioned connections validate the complete contract (including
        # the principal) below before accepting any address or catalog change.
        if self._commissioned is None and self.connections and principal_id != self.principal_id:
            self.authorization_lost = True
            raise BhmsError("UNAUTHORIZED", "the upstream principal changed since this mount connected",
                            hint="restore the original account or review and remount the upstream")
        summaries: dict[str, dict[str, Any]] = {}
        cursor: str | None = None
        cursors: set[str] = set()
        while True:
            params: dict[str, Any] = {"limit": 500}
            if cursor:
                params["cursor"] = cursor
            page = await self._send(client, "devices/list", params, self.cfg.timeout_ms / 1000, None)
            for summary in page["devices"]:
                if isinstance(summary, dict) and isinstance(summary.get("deviceId"), str) and \
                        isinstance(summary.get("digest"), str):
                    if summary["deviceId"] in summaries:
                        raise ValueError("duplicate device in upstream inventory")
                    summaries[summary["deviceId"]] = summary
                elif self._commissioned is not None:
                    raise ValueError("malformed commissioned device summary")
                else:
                    log.error("upstream %s: ignoring a malformed device summary", self.name)
            cursor = page.get("nextCursor")
            if not cursor:
                break
            if not isinstance(cursor, str) or cursor in cursors or len(cursors) >= 4096:
                raise ValueError("invalid upstream inventory pagination")
            cursors.add(cursor)
        by_digest = {d["digest"]: d for d in self.descriptions.values()}
        wanted = {uid: s for uid, s in summaries.items()
                  if uid not in self.descriptions or self.descriptions[uid]["digest"] != s["digest"]}
        fresh: dict[str, dict[str, Any]] = {}
        gate = asyncio.Semaphore(DESCRIBE_CONCURRENCY)

        async def describe(uid: str, summary: dict[str, Any]) -> None:
            cached = by_digest.get(summary["digest"])
            if cached is not None and cached["deviceId"] == uid:
                fresh[uid] = cached
                return
            async with gate:
                reply = await self._send(client, "devices/describe", {"deviceId": uid},
                                         self.cfg.timeout_ms / 1000, None)
            description = reply["description"]
            problem = _description_problem(description, uid)
            if problem is not None:
                log.error("upstream %s: not serving %s: %s (BHMS-SEC-022)", self.name, uid, problem)
                return
            fresh[uid] = description

        await asyncio.gather(*(describe(uid, s) for uid, s in wanted.items()))
        descriptions = {uid: fresh.get(uid) or self.descriptions[uid] for uid in summaries
                        if uid in fresh or uid in self.descriptions}
        monitor = None
        if self._commissioned is not None:
            if any(descriptions.get(uid, {}).get("digest") != s["digest"] for uid, s in summaries.items()):
                raise ValueError("cannot verify a commissioned device description")
            self.event_cursor = await self._commissioned.validate_inventory(client, descriptions, self.event_cursor)
            if self.status == "connecting" and self.event_cursor:
                monitor = await self._monitor_before_admission(client)
        # A rejected endpoint must not contribute its advertised extensions to the gateway.
        self.capabilities = to_wire(client.server.capabilities) if client.server else {}
        self.epoch = client.server.epoch if client.server else None
        self.server_name = client.server.server_info.name if client.server else None
        self.principal_id = principal_id
        summaries = {uid: s for uid, s in summaries.items() if uid in descriptions}
        changed = descriptions != self.descriptions or summaries != self.summaries
        self.summaries, self.descriptions = summaries, descriptions
        if self.status == "connecting" and self._commissioned is None and client.server and client.server.capabilities.events:
            async with asyncio.timeout(self.cfg.timeout_ms / 1000):
                await self._catch_up(client)
        if changed or self.status == "connecting":
            self.hooks.catalog_changed(self)
        return monitor


def _description_problem(description: dict[str, Any], expected_id: str) -> str | None:
    """Why a description must not be served, or None (BHMS-SEC-022, BHMS-DEV-021). Full schema validation (milliseconds
    per description) runs afterwards in the background (:meth:`bhms.gateway.gateway.Gateway._validate_loop`), so a start-up
    with ten thousand devices is not spent in a validator."""
    if not isinstance(description, dict):
        return "it is not a JSON object"
    if description.get("deviceId") != expected_id:
        return f"it describes {description.get('deviceId')!r}, not {expected_id!r}"
    for member, kind in (("actions", dict), ("properties", dict), ("resources", list), ("capabilities", list),
                         ("safety", dict)):
        if not isinstance(description.get(member), kind):
            return f"its {member} member is missing or is not a {kind.__name__}"
    if not all(isinstance(a, dict) and isinstance(a.get("input"), dict) for a in description["actions"].values()):
        return "an action has no input schema"
    body = {k: v for k, v in description.items() if k != "digest"}
    if digest(body) != description.get("digest"):
        return "its digest does not match its content"
    embedded = [(f"actions.{name}.{member}", action.get(member)) for name, action in description["actions"].items()
                for member in ("input", "output") if member in action]
    embedded += [(f"properties.{name}.schema", p["schema"]) for name, p in description["properties"].items()
                 if isinstance(p, dict) and "schema" in p]
    embedded += [(f"events.{name}.data", e["data"]) for name, e in (description.get("events") or {}).items()
                 if isinstance(e, dict) and "data" in e]
    for where, node in embedded:  # BHMS-SEC-021 and BHMS-DEV-040: bounded, and no $ref that leaves the schema (never fetched)
        problem = schema_bounds_problem(node, where)
        if problem:
            return f"an embedded schema is not acceptable: {problem}"
    return None


def _child_env(cfg: UpstreamConfig) -> dict[str, str] | None:
    if not cfg.env:
        return None
    import os

    return {**os.environ, **cfg.env}


__all__ = ["Upstream", "UpstreamHooks"]
