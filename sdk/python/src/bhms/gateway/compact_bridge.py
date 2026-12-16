"""The gateway's BHMS-Compact bridge: serves a microcontroller endpoint as an ordinary BHMS device server.

A gateway upstream of ``type = "compact"`` (``examples/bhms/compact-gateway.toml``) is a :class:`CompactBridge`: a
:class:`~bhms.server.server.DeviceServer` in the gateway's process whose one device is an endpoint speaking the compact
binary binding (spec/bhms/11-compact-binding.md) over a serial port, pty, Unix or TCP stream. The gateway talks JSON-RPC to
it over an in-memory transport exactly as it does to any other upstream, so everything durable stays where it already is:
the gateway's pending-forward rows and ``unknown`` records, and this server's journal, in which every operation lives from
``dispatching`` on (BHMS-OPS-003). Nothing here re-implements the journal; the bridge only translates.

**Description by sidecar.** The endpoint cannot describe itself in JSON; the full ``DeviceDescription`` (with the ``compact``
layouts of §4.8) lives in a sidecar file. The bridge computes its digest and serves the device only when HELLO reports the
first 8 bytes of that digest (BHMS-DEV-021); a mismatch is logged and the device is never served (and is taken offline if
it was). Layouts are used by index and field order, never by name order (BHMS-CMP-011).

**Invoke.** Arguments are encoded with the one codec of :mod:`bhms.transport.compact`, which refuses what the wire cannot
carry exactly (BHMS-CMP-010) before anything is sent. The operation's u16 handle (strictly increasing per epoch, BHMS-CMP-030)
and dispatch epoch are written to the store with a barrier *before* the INVOKE is sent. Then:

* RESULT -> ``completed`` / ``failed`` (device fault number) / ``canceled`` / not started; STATUS -> running, progress, cancel
  acknowledgement; ERROR -> the mapped BHMS code. Every ERROR except HANDLE_UNKNOWN, SESSION_MISMATCH and HANDLE_CONFLICT
  proves the endpoint did not start the operation and is recorded as such; those three leave it ``unknown`` (a
  SESSION_MISMATCH answering the very first transmission is also a proof: the endpoint refuses a frame of another session
  without effect, BHMS-CMP-021).
* With no reply, the bridge can retry the identical INVOKE only for a ``PERSISTENT_EPOCH`` endpoint in the same
  epoch while dispatch remains authorized. After stop or loss of authority, even a persistent endpoint may receive
  only QUERY for this operation. Without persistence, the bridge always uses QUERY (BHMS-CMP-033). QUERY also
  polls running operations and recovers lost results. Continued silence leaves the operation ``unknown`` (BHMS-OPS-004).

**Epochs.** A HELLO with a new epoch (or, for an endpoint without ``PERSISTENT_EPOCH``, any HELLO) makes every operation
dispatched earlier and not yet terminal ``unknown``, emits ``device.epoch`` and re-sends nothing (BHMS-CMP-022). Only a
``PERSISTENT_EPOCH`` endpoint whose epoch advanced, or an accepted NEW_SESSION, proves the old work was purged: then, and
only then, the resource inhibition of BHMS-OPS-042 is lifted (the operations stay ``unknown``; their outcome is not known).
A confirmed stop lifts it through the ordinary stop path.

**Reconciliation** (BHMS-CMP-034, BHMS-OPS-005) is by evidence only: an ``unknown`` operation dispatched in the *current*
epoch is QUERYed; the endpoint's RESULT settles it, HANDLE_UNKNOWN or silence leaves it ``unknown``. An operation dispatched
in an earlier epoch is never QUERYed. An operation whose handle was never journaled provably never reached the wire.

**Stop** sends STOP (any session) the moment the stop procedure runs, waits for STOP_ACK and, for ``initiated``, for the
second ack that confirms it with the evidence the description declares (BHMS-CMP-050). **Reads** are READ/VALUE; invalid
and unknown values stay invalid and unknown, with the endpoint's boot epoch and VALUE sequence in the observation
(BHMS-CMP-060); unsolicited VALUEs are published.

Thread-safety: one event loop (the gateway's).
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import json
import logging
import math
import os
import secrets
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from bhms.protocol.errors import BhmsError
from bhms.runtime.authority import Policy
from bhms.runtime.operations import OperationRecord
from bhms.runtime.store import StoreError
from bhms.server.context import ActionContext, Canceled, DeviceFault, Reading, Reconciled
from bhms.server.device import Device
from bhms.server.executor import record_late_report
from bhms.server.server import DeviceServer
from bhms.testing.memory import connect_in_process
from bhms.transport import compact as cp
from bhms.transport.base import Transport

log = logging.getLogger("bhms.gateway.compact")

FIRST_INCARNATION = 2  # the durable counter reserves 0 (no record) and 1 (legacy link)
MAX_PURGE_IDS = 200  # operation ids one purge proof may name (spec 9.2); the rest stay inhibited
HANDLE_ROTATE_AT = 65_000  # start a new session well before handle 65535 (BHMS-CMP-030)
STOP_REASON_GATEWAY = 3
STOP_REARMS = 5  # HELLOs a stop in progress outlives (each one re-sends it); more and it ends failed
_RESULT_STATE = {cp.ST_COMPLETED: "completed", cp.ST_FAILED: "failed", cp.ST_CANCELED: "canceled",
                 cp.ST_REJECTED: "rejected"}
MAX_WIRE_FRAME_BYTES = 2 * (20 + 192 + 2) + 2  # header, largest payload and FCS all stuffed, plus the two flags (11.1)
ENDED_REMEMBERED = 64  # recently ended operations whose late RESULT is still recognised (BHMS-OPS-072)
ENDPOINT_STOP = "endpoint-originated stop"  # the `reason` of the stop event for a STOP_ACK with token 0 (BHMS-CMP-050)
PROBE_HANDLE = 0xFFFF  # QUERY of a handle no INVOKE has used: answered HANDLE_UNKNOWN, proves liveness and the epoch

# What each ERROR code that proves "not started" is reported as (spec 11.2).
_ERROR_CODE = {cp.E_MALFORMED: "INVALID_ARGUMENT", cp.E_UNKNOWN_ACTION: "UNKNOWN_ACTION",
               cp.E_UNKNOWN_PROPERTY: "INVALID_ARGUMENT", cp.E_OUT_OF_RANGE: "OUT_OF_RANGE", cp.E_FENCED: "FENCED",
               cp.E_LEASE_REQUIRED: "LEASE_REQUIRED", cp.E_BUSY: "BUSY", cp.E_EXPIRED: "DEADLINE_EXCEEDED",
               cp.E_UNSUPPORTED: "UNSUPPORTED", cp.E_PRECONDITION: "STALE", cp.E_INHIBITED: "DEVICE_UNAVAILABLE",
               cp.E_INTERNAL: "INTERNAL"}


@dataclass(frozen=True)
class Timing:
    """Time bounds of the link, in seconds. The defaults suit a 115200 baud serial line to a small board."""

    reply: float = 1.0  # wait for the reply to one request before retransmitting or QUERYing
    retries: int = 3  # further tries after the first before an operation becomes unknown
    poll: float = 2.0  # QUERY period of a running operation (the RESULT is sent once, so a lost one must be asked for)
    probe: float = 2.0  # liveness probe period of an idle link
    probe_misses: int = 3  # unanswered probes before the link is declared down and HELLO is repeated
    hello: float = 1.0  # wait for one HELLO (a board that just reset needs a moment; HELLO_REQ repeats)
    stop_confirm: float = 5.0  # wait for the second STOP_ACK when the stop description declares no bound

    def link_allowance_ms(self, baud: int) -> int:
        """What the link may add to an action's ``maxDurationMs`` (the endpoint's execution bound, BHMS-CMP-052): getting the
        INVOKE to the endpoint and learning its RESULT, each with up to ``retries`` retransmissions of a largest frame
        (every byte stuffed) at ``baud``, plus one ``poll`` period to ask for a lost RESULT."""
        frame = MAX_WIRE_FRAME_BYTES * 10 / max(1, baud)
        return math.ceil(1000 * (2 * (self.retries + 1) * (self.reply + 2 * frame) + self.poll))


class _StopSignal(enum.Enum):
    """What a stop in progress is told besides its acks."""

    CLOSED = "the bridge is closing: no ack can reach the stop any more"
    HELLO = "the endpoint said HELLO: it forgot the stop's token, so the stop is sent again (BHMS-CMP-050)"


class _Rearm(Exception):  # noqa: N818 - control flow inside _stop, never raised out of it
    pass


class OutcomeUnknown(Exception):  # noqa: N818 - a state of knowledge, not an error condition
    """The endpoint may or may not have acted; the executor records the operation ``unknown`` (BHMS-OPS-004).
    ``lift``: an epoch advance proved the old work purged, so the resource inhibition is lifted (BHMS-OPS-042)."""

    def __init__(self, message: str, *, lift: bool = False) -> None:
        super().__init__(message)
        self.lift = lift


@dataclass(frozen=True)
class LinkEvent:
    """Told to every waiting operation when HELLO changes what is known about the endpoint."""

    kind: str  # "epoch" (a new epoch), "reset" (same epoch value, no persistent counter), "up" (link restored)
    proven: bool = False  # the old work is proven purged (persistent epoch advanced or accepted NEW_SESSION)


@dataclass
class Info:
    """What the bridge durably records about one operation before sending its INVOKE."""

    handle: int
    epoch: int
    persistent: bool
    action: int
    incarnation: int = 0
    """The gateway's count of endpoint incarnations at dispatch (:attr:`CompactBridge.incarnation`): an epoch value can recur and a
    handle is only unique within one incarnation, so an operation is asked about only while this equals the current one (0 =
    a record of a bridge that did not count: never asked)."""

    def dump(self) -> str:
        return json.dumps({"handle": self.handle, "epoch": self.epoch, "persistent": self.persistent,
                           "action": self.action, "inc": self.incarnation}, separators=(",", ":"))

    @staticmethod
    def load(text: str) -> Info:
        raw = json.loads(text)
        return Info(raw["handle"], raw["epoch"], raw["persistent"], raw["action"], raw.get("inc", 0))


def gateway_policy() -> Policy:
    """The bridge's policy: the gateway (this process's uid) is the only caller and may use ``g-`` keys (BHMS-OPS-037)."""
    return Policy({"gateway": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": True}})


def _initial_stop_token() -> int:
    """Where a bridge's STOP token counter starts: random, because a restarted bridge that counted from the same value would
    reuse its predecessor's tokens (BHMS-CMP-050). 0..254; the first token is this value plus one."""
    return secrets.randbelow(255)


def advanced(old: int, new: int) -> bool:
    """Whether ``new`` is a later boot epoch than ``old`` (u32 counter that skips 0 when it wraps, BHMS-CMP-020)."""
    return 0 < (new - old) % 2**32 < 2**31


@dataclass
class _Link:
    link: cp.CompactLink
    pump: asyncio.Task[None] | None = None


class CompactBridge:
    """One compact endpoint served as a device server; see the module docstring.

    Args:
        name: the upstream's name (the gateway prefixes the device id with it).
        port: ``/dev/ttyACM0``, ``pty:/dev/pts/3``, or ``unix:/path`` (:func:`bhms.transport.compact.open_stream`); a networked link is refused (BHMS-SEC-050).
        sidecar: the full ``DeviceDescription`` (without ``digest``) with ``compact`` layouts, as a dict or a JSON file path.
        baud: serial speed.
        state_dir: directory of the bridge's journal (``None``: in memory, a new epoch and no durability; tests only).
        timing: :class:`Timing`.
        opener: ``await opener(port, baud)`` returns the byte stream (replaceable in tests).
    """

    def __init__(self, name: str, port: str, sidecar: dict[str, Any] | str | os.PathLike[str], *, baud: int = 115200,
                 state_dir: str | os.PathLike[str] | None = None, timing: Timing | None = None,
                 opener: Callable[[str, int], Awaitable[cp.ByteStream]] = cp.open_stream,
                 link_allowance_ms: int | None = None, node_id: int | None = None,
                 prefer_v3: bool = False, strict_hello: bool = False, require_session_tag: bool = False) -> None:
        cp.refuse_networked(port)  # BHMS-SEC-050 (a replaced opener may use any label, but never a network URL)
        self.name, self.port, self.baud, self.timing = name, port, baud, timing or Timing()
        self.node_id = node_id
        self.require_session_tag = require_session_tag
        self.prefer_v3 = prefer_v3 or require_session_tag or (node_id is not None)
        self.strict_hello = strict_hello
        if link_allowance_ms is not None and link_allowance_ms < 0:
            raise ValueError("link_allowance_ms must be 0 or more")
        self.link_allowance_ms = (self.timing.link_allowance_ms(baud) if link_allowance_ms is None
                                  else link_allowance_ms)
        """Added to every action's ``maxDurationMs`` for the operation's bound (BHMS-CMP-052)."""
        self.opener = opener
        raw = json.loads(Path(sidecar).read_text()) if isinstance(sidecar, str | os.PathLike) else dict(sidecar)
        problems = cp.layout_problems(raw)
        if problems:
            raise ValueError("the sidecar violates the compact layout rules: " + "; ".join(f"{r}: {m}" for r, m in problems[:5]))
        self.layouts = cp.layouts_from_description(raw)
        self.prefer_v3 |= any(a.get("onLeaseLoss") == "hold" for a in raw.get("actions", {}).values())
        self.sidecar = {k: v for k, v in raw.items() if k != "digest"}
        self.digest8 = cp.digest8_of(self.sidecar)
        self.device_id: str = self.sidecar["deviceId"]
        self._sidecar_path = Path(sidecar) if isinstance(sidecar, str | os.PathLike) else None
        self.prefix = f"compact/{self.device_id}/"
        self.state_dir = Path(state_dir) if state_dir is not None else None
        options: dict[str, Any] = {"state_dir": state_dir} if state_dir is not None else {"store": None}
        self.server = DeviceServer(f"compact-{name}", policy=gateway_policy(), programs=False, **options)
        self._load_sibling_manual()
        self.device: Device | None = None
        self.hello: cp.Hello | None = None
        self.epoch: int | None = None
        self.persistent = False
        self.incarnation = 0
        """Bumped (durably) at the first HELLO, at every epoch change and at every HELLO that may follow a reset: a HELLO of an
        endpoint without a persistent epoch (or whose previous HELLO had none) proves nothing about continuity (BHMS-CMP-020)."""
        self.next_handle = 1
        self.up = False
        self.mismatch = False
        self._hello_checked = asyncio.Event()
        self._link: cp.CompactLink | None = None
        self._waiters: dict[tuple[str, int], asyncio.Queue[Any]] = {}
        self._legacy_hold_lock = asyncio.Lock()
        self._ambiguous_hold_session: int | None = None
        self._active_holds: dict[str, tuple[int, int]] = {}  # operation -> (incarnation, handle) once sent
        self._hello_waiter: tuple[int, asyncio.Future[cp.Incoming]] | None = None
        self._assign_lock = asyncio.Lock()  # preserve handle order across durable allocation
        self._endpoint_stops = 0
        self._hello_lock = asyncio.Lock()  # one HELLO_REQ conversation at a time (the session task and a NEW_SESSION rotation)
        self._stop_waiters: list[asyncio.Queue[cp.Incoming | _StopSignal]] = []
        self._stop_token = _initial_stop_token()
        self._stop_tokens_live: set[int] = set()  # tokens of the _stop calls in progress: an ack counts only for its own call
        self._stop_tokens_sent: set[int] = set()
        """Tokens of the STOP frames sent since the endpoint's last HELLO (one answering our HELLO_REQ). The endpoint forgets a
        stop's token at every HELLO it sends, so an ack carrying any other token is not the answer to a STOP of this session
        and counts for nothing."""
        self._stop_tokens_unresolved: set[int] = set()
        """Tokens of stops sent since the last HELLO that ended without their confirmation: the endpoint may still be carrying
        such a stop out and confirm it with that token, so it is never given to another stop before the next HELLO
        (BHMS-CMP-050)."""
        self._hello_session: int | None = None  # the full session of the newest HELLO answering our HELLO_REQ
        self._version_refused: int | None = None
        self._by_handle: dict[tuple[int, int], str] = {}  # (incarnation, handle) -> operation id
        self._ended: OrderedDict[tuple[int, int], str] = OrderedDict()  # handles of recently ended operations
        self._action_names = {a.index: n for n, a in self.layouts.actions.items()}
        self._property_names = {p.index: n for n, p in self.layouts.properties.items()}
        self._request = 0
        self.observation_generation = 0
        self._value_sequences: dict[int, int] = {}
        self._observing = False
        self._needs_hello = asyncio.Event()
        self._frame_seen = asyncio.Event()
        self._runner: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._reconcile_pending = False
        self._closing = False
        self._started = False

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        """Open the journal and start supervising the link (idempotent). The device appears once HELLO matches."""
        if self._started:
            return
        self._started = True
        if self.state_dir is not None:
            self.state_dir.mkdir(parents=True, exist_ok=True)
        await self.server.start()
        self.server.journal.on_settled.append(self._settled)
        self._runner = asyncio.get_running_loop().create_task(self._run(), name=f"bhms-compact-{self.name}")

    async def close(self) -> None:
        self._closing = True
        tasks = [t for t in (self._runner, *self._tasks) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._link is not None:
            await self._link.close()
            self._link = None
        for queue in list(self._stop_waiters):  # no ack can reach a stop in progress now: it ends before the server closes
            queue.put_nowait(_StopSignal.CLOSED)
        if self._started:
            await self.server.close()
            self._started = False

    async def connector(self) -> Transport:
        """What a gateway's ``UpstreamConfig(connector=...)`` calls: an in-memory connection to this server."""
        await self.start()
        assert self.server.rpc is not None
        return await connect_in_process(self.server.rpc)

    aclose = close

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _load_sibling_manual(self) -> None:
        """Auto-load ``device.md`` or ``<stem>.manual.md`` beside the sidecar JSON if present (zero MCU RAM overhead)."""
        if self._sidecar_path is None:
            return
        stem = self._sidecar_path.name
        candidates = [self._sidecar_path.with_name("device.md")]
        if stem.endswith(".sidecar.json"):
            candidates.insert(0, self._sidecar_path.with_name(stem[: -len(".sidecar.json")] + ".manual.md"))
        else:
            candidates.insert(0, self._sidecar_path.with_suffix(".manual.md"))
        for cand in candidates:
            if cand.is_file():
                from bhms.runtime.manuals import ManualDocument

                doc = ManualDocument.from_file(cand, provenance="operator-commissioned")
                self.server.manuals.set_device_manual(self.device_id, doc)
                return

    async def reload_sidecar(self, sidecar: dict[str, Any] | str | os.PathLike[str], *,
                             port: str | None = None) -> bytes:
        """Atomically swap the sidecar description, recompute ``digest8``, and reconnect/re-HELLO live.

        Enables Mode B ``io.bhms.provisioning.v1`` firmware flash & hot-reload without restarting the Gateway.
        """
        raw = json.loads(Path(sidecar).read_text()) if isinstance(sidecar, str | os.PathLike) else dict(sidecar)
        problems = cp.layout_problems(raw)
        if problems:
            raise ValueError("the sidecar violates the compact layout rules: "
                             + "; ".join(f"{r}: {m}" for r, m in problems[:5]))
        new_layouts = cp.layouts_from_description(raw)
        new_sidecar = {k: v for k, v in raw.items() if k != "digest"}
        new_digest8 = cp.digest8_of(new_sidecar)
        new_dev_id = new_sidecar["deviceId"]
        if port is not None:
            cp.refuse_networked(port)
            self.port = port
        old_dev_id = self.device_id
        self.layouts = new_layouts
        self.sidecar = new_sidecar
        self.prefer_v3 |= any(a.get("onLeaseLoss") == "hold" for a in new_sidecar.get("actions", {}).values())
        self.digest8 = new_digest8
        self.device_id = new_dev_id
        self.prefix = f"compact/{self.device_id}/"
        self._sidecar_path = Path(sidecar) if isinstance(sidecar, str | os.PathLike) else None
        self._action_names = {a.index: n for n, a in self.layouts.actions.items()}
        self._property_names = {p.index: n for n, p in self.layouts.properties.items()}
        self._load_sibling_manual()
        # Stop active link supervision cleanly so _run() opens the newly flashed endpoint on self.port
        if self._runner is not None:
            self._runner.cancel()
            with contextlib.suppress(BaseException):
                await self._runner
            self._runner = None
        if self._link is not None:
            with contextlib.suppress(Exception):
                await self._link.close()
            self._link = None
        if old_dev_id in self.server.devices:
            del self.server.devices[old_dev_id]
            self.server.subscriptions.devices_changed()
        self.device = None
        self.up = False
        self.mismatch = False
        self._needs_hello.clear()
        if self._started and not self._closing:
            self._runner = asyncio.get_running_loop().create_task(self._run(), name=f"bhms-compact-{self.name}")
        return new_digest8

    @property
    def ready(self) -> bool:
        return self.up and self._observing and self._link is not None and not self._link.closed and self.hello is not None

    async def wait_hello(self) -> None:
        """Wait for a verified Compact HELLO before admitting a newly discovered line."""
        await self._hello_checked.wait()
        if not self.ready:
            raise BhmsError("PRECONDITION_FAILED", "Compact HELLO did not match the installed sidecar or protocol",
                            may_have_acted=False)

    # ------------------------------------------------------------------ link supervision

    async def _run(self) -> None:
        attempt = 0
        while not self._closing:
            try:
                stream = await self.opener(self.port, self.baud)
            except (OSError, ConnectionError) as exc:
                log.warning("compact %s: cannot open %s: %s", self.name, self.port, exc)
                await asyncio.sleep(min(0.2 * 2 ** attempt, 5.0))
                attempt = min(attempt + 1, 5)
                continue
            attempt = 0
            link = cp.CompactLink(stream, node_id=self.node_id)
            link.start()
            self._link = link
            pump = asyncio.get_running_loop().create_task(self._pump(link))
            try:
                await self._session(link, pump)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a failing session ends this connection; the loop reopens it
                log.exception("compact %s: session failed", self.name)
            finally:
                pump.cancel()
                await asyncio.gather(pump, return_exceptions=True)
                self._go_down("the link to the endpoint ended")
                await link.close()
                self._link = None
            if not self._closing:
                await asyncio.sleep(0.2)

    async def _session(self, link: cp.CompactLink, pump: asyncio.Task[None]) -> None:
        """HELLO, then watch the link until it is lost or an epoch change asks for a new HELLO."""
        while not pump.done():
            hello = await self._race(self._handshake(link), pump)
            if hello is None:
                return
            if not await self._adopt(hello, link):
                await self._race(asyncio.sleep(max(self.timing.probe, 1.0)), pump)
                continue
            await self._race(self._monitor(link), pump)

    @staticmethod
    async def _race(coro: Awaitable[Any], pump: asyncio.Task[None]) -> Any:
        """Run ``coro`` unless the link's pump ends first (then None)."""
        work = asyncio.ensure_future(coro)
        try:
            await asyncio.wait({work, pump}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not work.done():
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
        return work.result() if work.done() and not work.cancelled() else None

    async def _handshake(self, link: cp.CompactLink, *, new_session: bool = False) -> cp.Hello:
        """HELLO_REQ until the endpoint answers (a board that just reset may take a while)."""
        flags = cp.HELLO_NEW_SESSION if new_session else 0
        async with self._hello_lock:
            while True:
                nonce = secrets.randbits(32) or 1
                if nonce == (self._hello_session or 0) >> 32:
                    nonce = nonce % 0xFFFFFFFF + 1
                future: asyncio.Future[cp.Incoming] = asyncio.get_running_loop().create_future()
                self._hello_waiter = (nonce, future)
                req_ver = cp.COMPACT_VERSION_V3 if self.prefer_v3 else cp.COMPACT_VERSION
                requested = flags | (cp.HELLO_SESSION_TAG if self.prefer_v3 else 0)
                link.send(cp.HelloReq(nonce, requested, version=req_ver), session=self._stop_session())
                try:
                    reply = await asyncio.wait_for(asyncio.shield(future), self.timing.hello)
                except asyncio.TimeoutError:
                    continue
                finally:
                    self._hello_waiter = None
                if isinstance(reply.message, cp.Error) and req_ver == cp.COMPACT_VERSION_V3:
                    if self.require_session_tag:
                        self._go_down("the endpoint does not support tagged Compact sessions")
                        self._hello_checked.set()
                        await asyncio.sleep(max(1.0, self.timing.probe))
                    else:
                        self.prefer_v3 = False
                    continue
                assert isinstance(reply.message, cp.Hello)
                return reply.message

    async def _monitor(self, link: cp.CompactLink) -> None:
        """Probe an idle link, ask for a new HELLO on evidence of a restart, reconcile unknown operations."""
        misses = 0
        last_reconcile = 0.0
        while True:
            self._frame_seen.clear()
            try:
                await asyncio.wait_for(self._needs_hello.wait(), self.timing.probe)
            except asyncio.TimeoutError:
                pass
            if self._needs_hello.is_set():
                self._needs_hello.clear()
                log.info("compact %s: the endpoint's epoch changed; asking for a new HELLO", self.name)
                return
            if self._frame_seen.is_set():
                misses = 0
            else:
                link.send(cp.Query(PROBE_HANDLE))
                try:
                    await asyncio.wait_for(self._frame_seen.wait(), self.timing.reply)
                    misses = 0
                except asyncio.TimeoutError:
                    misses += 1
                    if misses >= self.timing.probe_misses:
                        self._go_down(f"no answer to {misses} probes")
                        return
            if time.monotonic() - last_reconcile >= max(5.0, self.timing.probe) and self._unknown_operations():
                last_reconcile = time.monotonic()
                self._kick_reconcile()

    def _suspend_observations(self) -> None:
        """Revoke old samples and wake pending reads in wire order, before waiting for HELLO."""
        if not self._observing:
            return
        self._observing = False
        self.observation_generation += 1
        if self.device is not None:
            self.server.observations.reset_device(self.device)
        for (kind, _), queue in self._waiters.items():
            if kind in ("r", "hold"):
                queue.put_nowait(LinkEvent("reset"))

    def _go_down(self, why: str) -> None:
        self._suspend_observations()
        self._hello_checked.clear()
        was_up = self.up
        self.up = False
        self.hello = None
        if was_up:
            log.warning("compact %s: %s", self.name, why)
        if self.device is not None:
            self.device.set_status("offline")

    # ------------------------------------------------------------------ incoming frames

    async def _pump(self, link: cp.CompactLink) -> None:
        try:
            while True:
                incoming = await link.receive()
                assert incoming is not None
                try:
                    self._on_incoming(incoming)
                except Exception:  # noqa: BLE001 - one bad frame must not end the link
                    log.exception("compact %s: handling %r failed", self.name, incoming.message)
        except cp.LinkClosed:
            return

    def _on_incoming(self, incoming: cp.Incoming) -> None:
        message = incoming.message
        self._frame_seen.set()
        if self.device is not None and self.up:
            self.device.report_alive()
        if isinstance(message, cp.Hello):
            waiter = self._hello_waiter
            if waiter is not None and waiter[0] == message.nonce and not waiter[1].done():
                if incoming.session != message.frame_session or (message.tagged and not self.prefer_v3):
                    # The endpoint may have switched sessions even though this reply is unusable.
                    self._suspend_observations()
                    self._hello_checked.set()
                    self._needs_hello.set()
                    return
                if (message.frame_session != self._hello_session or not self.persistent or not message.persistent
                        or message.digest8 != self.digest8):
                    self._suspend_observations()
                waiter[1].set_result(incoming)
                if message.version in (cp.COMPACT_VERSION, cp.COMPACT_VERSION_V3) and message.digest8 == self.digest8:
                    self._hello_session = message.frame_session
                    self._endpoint_said_hello()
            return
        # A reconnect can deliver buffered frames before its first HELLO. Even
        # an active waiter with a matching handle may belong to a different boot.
        # Keep STOP live while disconnected and accept negotiation errors only.
        handshake_error = isinstance(message, cp.Error) and message.request_type == cp.HELLO_REQ
        if not self._observing and not isinstance(message, cp.StopAck) and not handshake_error:
            return
        stale = self.hello is not None and incoming.session != self.hello.frame_session
        if stale:
            self._suspend_observations()
            self._needs_hello.set()  # another boot or connection, continuity must be rechecked
            if not (isinstance(message, cp.StopAck) or isinstance(message, cp.Error)
                    and (message.code == cp.E_SESSION_MISMATCH or message.request_type == cp.HELLO_REQ)):
                return
        if isinstance(message, cp.StopAck):
            if message.token == cp.STOP_TOKEN_NONE:
                self._endpoint_stop(message)  # reported, never a gateway stop's confirmation
            elif message.token not in self._stop_tokens_sent:
                log.warning("compact %s: ignored a STOP_ACK with token %d, which no STOP since the last HELLO carried "
                            "(BHMS-CMP-050)", self.name, message.token)
                return
            for queue in list(self._stop_waiters):  # a token 0 ack too: a waiting stop reports what it saw instead
                queue.put_nowait(incoming)
            return
        if isinstance(message, cp.Error) and message.request_type == cp.HELLO_REQ:
            if message.code == cp.E_UNSUPPORTED:
                waiter = self._hello_waiter
                if self.prefer_v3 and waiter is not None and not waiter[1].done():
                    waiter[1].set_result(incoming)
                    return
                self._refuse_version(message.detail)
            return
        if isinstance(message, cp.Error):
            if message.request_type == cp.RUN_PERMIT:
                # A rejected refresh says nothing about earlier motion.
                if message.code == cp.E_SESSION_MISMATCH:
                    self._needs_hello.set()
                return
            if message.request_type == cp.HOLD:
                key = ("hold", message.ident)
            else:
                key = ("r", message.ident) if message.request_type == cp.READ else self._hkey(self.incarnation, message.ident)
        elif isinstance(message, cp.HoldAck):
            key = ("hold", message.handle or 0)
        elif isinstance(message, cp.Value):
            if message.request and ("r", message.request) not in self._waiters:
                return
            if not self.persistent and message.prop in self._property_names:
                # A restarted VALUE sequence can be the first indication of a silent
                # reboot. Treat ambiguity as a reason to recheck HELLO, never as
                # evidence that pending operations were purged (CMP-020/022).
                if message.sequence <= self._value_sequences.get(message.prop, -1):
                    self._suspend_observations()
                    self._needs_hello.set()
                    return
                self._value_sequences[message.prop] = message.sequence
            if message.request == 0:
                if self.ready:
                    self._spawn(self._publish(message, self.observation_generation))
                return
            key = ("r", message.request)
        elif isinstance(message, cp.GuardTrip):
            self._guard_trip(message)
            return
        elif isinstance(message, cp.Status | cp.Result | cp.RunChallenge):
            key = self._hkey(self.incarnation, message.handle)
        else:
            return
        waiter_queue = self._waiters.get(key)
        if waiter_queue is not None:
            waiter_queue.put_nowait(incoming)
        elif isinstance(message, cp.Result):
            if not self._late_result(message):
                self._kick_reconcile()  # a RESULT nobody waits for: an operation that was unknown may be settled by it

    def _guard_trip(self, trip: cp.GuardTrip) -> None:
        # A RESULT can precede this report. Keep the terminal outcome immutable.
        key = (self.incarnation, trip.handle)
        op_id = self._by_handle.get(key) or self._ended.get(key)
        rec = self.server.journal.get(op_id) if op_id is not None else None
        if rec is None or rec.op.get("fence") != trip.fence or self.device is None:
            return
        layout = self.layouts.actions.get(rec.op.get("action", ""))
        if layout is None or layout.run_guard_ms is None:
            return
        held = trip.status == cp.HOLD_REPORTED
        detail = ("Run permit expired. Controller reported HOLD. Physical state unverified." if held else
                  "Run permit expired. HOLD unconfirmed. Inspect the device before continuing.")
        with contextlib.suppress(StoreError):
            self.device.emit("device.fault", {"code": "RUN_GUARD_EXPIRED", "holdReported": held},
                             severity="warning" if held else "error", message=detail, operation_id=op_id)
            self.server.journal.annotate(rec, "evidence", detail)

    def _late_result(self, message: cp.Result) -> bool:
        """A RESULT for an operation the bridge already ended (its duration bound and link allowance passed, BHMS-CMP-052):
        the record does not change (BHMS-OPS-071); a RESULT that says something else than the record is journaled and
        surfaced as an ``operation.late_report`` event (BHMS-OPS-072). True when the RESULT was such a late one."""
        op_id = self._ended.get((self.incarnation, message.handle))
        rec = self.server.journal.get(op_id) if op_id is not None else None
        if rec is None:
            return False
        outcome = _RESULT_STATE.get(message.state, "failed")
        if outcome != rec.state:
            evidence = {cp.EVIDENCE_MEASURED: "measured", cp.EVIDENCE_REPORTED: "reported"}.get(message.evidence, "none")
            record_late_report(self.server, rec, self.device_id, outcome, evidence,
                               f"RESULT {outcome} for handle {message.handle} (fault {message.fault})", correction=True)
        return True

    @staticmethod
    def _hkey(incarnation: int, handle: int) -> tuple[str, int]:
        """The waiter key of an operation handle: handles are unique only within one incarnation of the endpoint."""
        return ("h", incarnation << 16 | handle)

    def _endpoint_stop(self, ack: cp.StopAck) -> None:
        """A STOP_ACK with the reserved token 0, an endpoint-originated stop (BHMS-CMP-050): its hardware stop input, or a
        stop it was carrying out when it last said HELLO (whose token it forgot then)."""
        self._endpoint_stops += 1
        outcome = {cp.STOPACK_INITIATED: "initiated", cp.STOPACK_CONFIRMED: "confirmed"}.get(ack.outcome, "failed")
        with contextlib.suppress(StoreError):
            self.server.events.append("stop", severity="warning", device_id=self.device_id,
                                      message="the endpoint reported a stop of its own: its stop input, or a stop begun "
                                              "before its last HELLO (not this gateway's stop in progress)",
                                      data={"outcome": outcome, "reason": ENDPOINT_STOP, "canceled": ack.canceled})

    def _refuse_version(self, version: int) -> None:
        """Say that an endpoint of another compact version is not served: once at ERROR per version, then at DEBUG (the
        bridge keeps asking about once a second, since the endpoint may be reflashed)."""
        level = logging.DEBUG if self._version_refused == version else logging.ERROR
        self._version_refused = version
        log.log(level, "compact %s: the endpoint speaks compact version %d; this bridge speaks %d: the device is not served "
                "(BHMS-CMP-050 needs the STOP token of version 2)", self.name, version, cp.COMPACT_VERSION)

    def _endpoint_said_hello(self) -> None:
        """The answer to our HELLO_REQ arrived (the bridge adopts it next). The endpoint forgot the token of any stop in
        progress when it sent it (BHMS-CMP-050): acks with earlier tokens count for nothing from now on, and every stop in
        progress is sent again with a new token, the only way it can still be confirmed. Done here, in frame order, so a
        token 0 ack the endpoint sends after its HELLO reaches a stop only after it has been re-armed."""
        self._stop_tokens_sent.clear()
        self._stop_tokens_unresolved.clear()
        for queue in list(self._stop_waiters):
            queue.put_nowait(_StopSignal.HELLO)

    def _stop_session(self) -> int:
        """The session a STOP frame carries: the full session of the newest HELLO, even before the bridge has adopted it (a stop
        re-armed by that HELLO is sent at once). The endpoint accepts STOP in any session (BHMS-CMP-050); the frame still
        names the current one."""
        return self._hello_session if self._hello_session is not None else (self.epoch or 0)

    def _next_stop_token(self) -> int:
        """A non-zero token that neither a running ``_stop`` call nor an unresolved stop of this session uses (the ack carries
        nothing else to tell stops apart, BHMS-CMP-050). 0 when all 255 are taken: the STOP is still sent (and carried out),
        it cannot be confirmed with token 0, and a new HELLO is asked for, after which the stop is sent again with a fresh
        token."""
        taken = self._stop_tokens_live | self._stop_tokens_unresolved
        for _ in range(255):
            self._stop_token = self._stop_token % 255 + 1
            if self._stop_token not in taken:
                return self._stop_token
        log.warning("compact %s: every STOP token of this session belongs to a stop in progress or unconfirmed; sending "
                    "STOP with token 0 and asking for a new HELLO so the stop can be confirmed (BHMS-CMP-050)", self.name)
        self._needs_hello.set()
        return cp.STOP_TOKEN_NONE

    def _register(self, key: tuple[str, int]) -> asyncio.Queue[Any]:
        queue: asyncio.Queue[Any] = asyncio.Queue()
        self._waiters[key] = queue
        return queue

    def _unregister(self, key: tuple[str, int]) -> None:
        self._waiters.pop(key, None)

    def _broadcast(self, event: LinkEvent) -> None:
        for key, queue in list(self._waiters.items()):
            if key[0] == "h":
                queue.put_nowait(event)

    # ------------------------------------------------------------------ HELLO and epochs (BHMS-CMP-020..023)

    async def _adopt(self, hello: cp.Hello, link: cp.CompactLink, *, new_session: bool = False) -> bool:
        """Apply a HELLO: check the digest, handle the epoch, serve the device. Returns whether the endpoint is served.
        ``new_session``: this HELLO answers the bridge's own NEW_SESSION request (and only then can it prove a purge)."""
        if hello.version not in (cp.COMPACT_VERSION, cp.COMPACT_VERSION_V3):
            self._go_down("compact version mismatch")
            self._refuse_version(hello.version)
            self._hello_checked.set()
            return False
        if self.require_session_tag and not hello.tagged:
            self._go_down("the endpoint did not negotiate a required Compact session tag")
            self._hello_checked.set()
            log.error("compact %s: session tag required and unavailable", self.name)
            return False
        self._version_refused = None
        if hello.digest8 != self.digest8:
            self.mismatch = True
            self._go_down("digest mismatch")
            self._hello_checked.set()
            log.error("compact %s: the endpoint reports description digest %s but the sidecar %s has %s; the device is "
                      "not served (BHMS-DEV-021)", self.name, hello.digest8.hex(), self.device_id, self.digest8.hex())
            return False
        self.mismatch = False
        if self.strict_hello and (not hello.epoch or hello.ring < 4 or not hello.max_active
                                  or (self.sidecar["safety"].get("stop") == "supported" and not hello.stop_supported)):
            self._go_down("invalid Compact HELLO limits or missing stop support")
            self._hello_checked.set()
            log.error("compact %s: incompatible HELLO epoch, limits or stop support", self.name)
            return False
        state = self._link_state()
        known = self.epoch if self.epoch is not None else state.get("epoch")
        was_persistent = bool(state.get("persistent", False))
        changed = known is not None and known != hello.epoch
        # Only a persistent counter that was persistent at the previous HELLO too proves that an unchanged value means no reset
        # (a failed epoch store makes the next boot repeat the value, BHMS-CMP-020): any other repeated HELLO may follow a reset.
        possible_reset = known is not None and known == hello.epoch and not (hello.persistent and was_persistent)
        proven = known is not None and changed and (new_session or (hello.persistent and advanced(known, hello.epoch)))
        # Never backwards (a failed link-state save must not repeat a number) and never 0: 0 marks the records of a bridge that did
        # not count incarnations, which are never asked about (a journal written before this field existed is migrated by this).
        self.incarnation = max(FIRST_INCARNATION - 1, self.incarnation, int(state.get("inc", 0)))
        if known is None or changed or possible_reset:
            self.incarnation += 1
        self.hello, self.epoch, self.persistent = hello, hello.epoch, hello.persistent
        link.session = hello.frame_session
        if changed or known is None:
            link.reset_sequence()
        base = 1 if changed or known is None else state.get("next_handle", 1)
        self.next_handle = max(base, hello.last_handle + 1)
        # The pump keeps reading STOP_ACKs while the incarnation becomes durable. No
        # command may use a half-adopted session, or one superseded during the wait.
        self.up = False
        self._needs_hello.clear()
        try:
            await self.server.store.meta_set_durable(self.prefix + "link", self._link_json())
        except StoreError as exc:
            self.server.journal_failed(exc)
            self._go_down("could not persist the endpoint incarnation")
            self._hello_checked.set()
            return False
        if self.hello is not hello or self._link is not link or link.closed or self._needs_hello.is_set():
            return False
        self._load_handles()
        if changed or possible_reset:
            if known is not None:
                self._emit_epoch(hello, changed, proven)
            self._broadcast(LinkEvent("epoch" if changed else "reset", proven))
        else:
            self._broadcast(LinkEvent("up"))
        if proven:
            self._lift_inhibitions(f"the endpoint reported boot epoch {hello.epoch} after {known} "
                                   f"({'persistent counter advanced' if hello.persistent else 'accepted NEW_SESSION'}), so it "
                                   "has purged the old work (BHMS-CMP-022, BHMS-OPS-042)")
        # A read attempted while offline can itself have left an invalid sample.
        if self.device is not None and not self._observing:
            self.server.observations.reset_device(self.device)
        self._value_sequences.clear()
        volatile = self.server.observations.volatile_sources
        if hello.persistent:
            volatile.discard(self.device_id)
        else:
            volatile.add(self.device_id)
        self._observing = True
        self.up = True
        self._serve()
        self._hello_checked.set()
        self._kick_reconcile()
        return True

    def _emit_epoch(self, hello: cp.Hello, changed: bool, proven: bool) -> None:
        reason = ("the endpoint reports a new boot epoch" if changed else
                  "the endpoint has no persistent epoch, so every HELLO may follow a reset (BHMS-CMP-020)")
        purge: dict[str, Any] = {}
        if proven:
            ids, more = self._purged_operation_ids()
            purge = {"operationIds": ids, **({"truncated": True} if more else {})}
            if more:
                log.warning("compact %s: the purge proof covers more than %d operations; the rest stay inhibited until a "
                            "confirmed stop or an operator resolves them", self.name, MAX_PURGE_IDS)
        with contextlib.suppress(StoreError):
            self.server.events.append("device.epoch", severity="warning", device_id=self.device_id,
                                      message=f"{reason}; operations dispatched before are unknown",
                                      data={"epoch": hello.epoch, "persistent": hello.persistent, "purged": proven, **purge})

    def _purged_operation_ids(self, limit: int = MAX_PURGE_IDS) -> tuple[list[str], bool]:
        """The not-yet-terminal operations dispatched in an earlier incarnation: exactly the work a proven purge covers. The
        gateway lifts the inhibition of these and of nothing else (spec 9.2); more than ``limit`` are left inhibited."""
        ids = []
        for row in self.server.store.operations_in_states(["accepted", "dispatching", "running", "unknown"]):
            if row.record.get("kind") != "action" or row.record.get("deviceId") != self.device_id:
                continue
            info = self._info(row.id)
            if info is not None and info.incarnation != self.incarnation:
                ids.append(row.id)
        return sorted(ids)[:limit], len(ids) > limit

    def _serve(self) -> None:
        if self.device is None:
            self.device = self.server.device_from_description(
                self.sidecar, run=self._action_handler, read=self._property_getter, hold=self._hold,
                stop=self._stop if self.sidecar["safety"].get("stop") == "supported" else None,
                read_timeout_ms=int(self.timing.reply * 1000 * 2))
            self.device.liveness_s = max(10.0, self.timing.probe * 5)
            self.device.bound_allowance_ms = self.link_allowance_ms  # maxDurationMs is the endpoint's own (BHMS-CMP-052)
            self.device.reconcile(self._reconcile)
            log.info("compact %s: serving %s (epoch %d, persistent %s, ring %d, fencing %s, stop %s)", self.name,
                     self.device_id, self.epoch, self.persistent, self.hello.ring if self.hello else 0,
                     self.hello.fencing if self.hello else False, self.hello.stop_supported if self.hello else False)
        self.device.set_status(None)
        self.device.report_alive()

    # ------------------------------------------------------------------ durable records

    def _link_state(self) -> dict[str, Any]:
        raw = self.server.store.meta_get(self.prefix + "link")
        return json.loads(raw) if raw else {}

    def _link_json(self) -> str:
        return json.dumps({"epoch": self.epoch, "persistent": self.persistent, "next_handle": self.next_handle,
                           "inc": self.incarnation})

    def _info(self, op_id: str) -> Info | None:
        raw = self.server.store.meta_get(f"{self.prefix}ops/{op_id}")
        return Info.load(raw) if raw else None

    def _load_handles(self) -> None:
        self._by_handle.clear()
        for key, raw in self.server.store.meta_prefix(self.prefix + "ops/").items():
            info = Info.load(raw)
            self._by_handle[(info.incarnation, info.handle)] = key.rsplit("/", 1)[1]

    def _settled(self, rec: OperationRecord) -> None:
        if rec.op.get("deviceId") != self.device_id or not rec.terminal:
            return
        info = self._info(rec.id)
        if info is not None:
            self._by_handle.pop((info.incarnation, info.handle), None)
            self._ended[(info.incarnation, info.handle)] = rec.id  # a RESULT may still arrive (BHMS-OPS-072)
            while len(self._ended) > ENDED_REMEMBERED:
                self._ended.popitem(last=False)
            with contextlib.suppress(StoreError):
                self.server.store.meta_delete(f"{self.prefix}ops/{rec.id}")

    def _unknown_operations(self) -> list[OperationRecord]:
        found = []
        for row in self.server.store.operations_in_states(["unknown"]):
            if row.record.get("kind") == "action" and row.record.get("deviceId") == self.device_id:
                rec = self.server.journal.get(row.id)
                if rec is not None:
                    found.append(rec)
        return found

    def _lift_inhibitions(self, why: str) -> None:
        """Operations dispatched before the proven purge stay unknown but no longer block their resources (BHMS-OPS-042)."""
        for rec in self._unknown_operations():
            info = self._info(rec.id)
            if info is not None and info.incarnation == self.incarnation:
                continue
            self.server.executor.lift_inhibition(rec)
            with contextlib.suppress(StoreError):
                self.server.journal.mark_private(rec, inhibitionLifted=True)
                self.server.journal.annotate(rec, "evidence", why)
        self.server.executor.pump()

    # ------------------------------------------------------------------ actions

    def _action_handler(self, name: str) -> Callable[..., Awaitable[Any]]:
        layout = self.layouts.actions[name]
        cancellable = self.sidecar["actions"][name]["cancel"] == "supported"

        async def run(ctx: ActionContext, **arguments: Any) -> Any:
            return await self._invoke(ctx, name, layout, cancellable, arguments)

        run.__name__ = name
        return run

    async def _hold(self, ctx: ActionContext) -> None:
        """One request for the exact live INVOKE. Never substitute another resource or a later operation."""
        target = self._active_holds.get(ctx.operation_id)
        if (target is None or not self.ready or self.hello is None or not self.hello.hold_handle
                or self.incarnation != target[0]):
            raise BhmsError("DEVICE_UNAVAILABLE", "the original Compact operation is no longer reachable")
        ack = await self._exchange_hold(cp.Hold(0, ctx.fence or 0, target[1]))
        if ack.status != cp.HOLD_REPORTED:
            raise BhmsError("UNVERIFIED", "the endpoint did not report applying HOLD")
        rec = self.server.journal.get(ctx.operation_id)
        if rec is not None:
            self.server.journal.annotate(rec, "evidence", f"endpoint reported HOLD for handle {target[1]}, "
                                         f"resource mask {ack.resource_mask:#04x}. Physical state unverified.")

    async def send_hold(self, resource_mask: int = 1, fence: int = 0) -> cp.HoldAck | None:
        """Explicit resource HOLD. A legacy reply has no request id. Never share its waiter."""
        if type(resource_mask) is not int or not 1 <= resource_mask <= 0xFF:
            raise ValueError("resource_mask must be a nonzero byte")
        if type(fence) is not int or not 0 <= fence <= 0xFFFFFFFF:
            raise ValueError("fence must fit an unsigned 32-bit integer")
        hello = self.hello
        if (not self.ready or hello is None or hello.version != cp.COMPACT_VERSION_V3
                or not hello.v3_caps & cp.V3_HOLD):
            return None
        async with self._legacy_hold_lock:
            if not self.ready or self.hello is not hello:
                raise BhmsError("DEVICE_UNAVAILABLE", "the session changed before HOLD was sent")
            if self._ambiguous_hold_session == hello.frame_session:
                raise BhmsError("UNVERIFIED", "an unanswered HOLD in this session makes a reply ambiguous")
            return await self._exchange_hold(cp.Hold(resource_mask, fence))

    async def _exchange_hold(self, request: cp.Hold) -> cp.HoldAck:
        link, hello = self._link, self.hello
        assert link is not None and hello is not None
        key = ("hold", request.handle or 0)
        if key in self._waiters:
            raise BhmsError("BUSY", "a HOLD for this handle is already pending")
        queue = self._register(key)
        answered = False
        try:
            link.send(request)
            item = await asyncio.wait_for(queue.get(), self.timing.reply)
            if isinstance(item, LinkEvent) or item.session != hello.frame_session:
                raise BhmsError("DEVICE_UNAVAILABLE", "Compact session changed during HOLD")
            ack = item.message
            if isinstance(ack, cp.Error):
                answered = True
                raise BhmsError(_ERROR_CODE.get(ack.code, "DEVICE_FAULT"), f"endpoint refused HOLD: {ack.name}")
            if (not isinstance(ack, cp.HoldAck) or ack.handle != request.handle
                    or (request.handle is None and ack.resource_mask != request.resource_mask)
                    or ack.status not in (cp.HOLD_UNCONFIRMED, cp.HOLD_REPORTED)):
                raise BhmsError("UNVERIFIED", "invalid or mismatched HOLD acknowledgement")
            answered = True
            return ack
        finally:
            self._unregister(key)
            if request.handle is None and not answered:
                self._ambiguous_hold_session = hello.frame_session
                if hello.tagged:
                    self._needs_hello.set()

    @staticmethod
    def _refusal(message: str, code: str, proof: str) -> DeviceFault:
        return DeviceFault(message, proof=proof, effect="none", code=code)

    def _stops(self) -> tuple[int, int]:
        return self.server.stopper.generation.get(self.device_id, 0), self._endpoint_stops

    async def _invoke(self, ctx: ActionContext, name: str, layout: cp.ActionLayout, cancellable: bool,
                      arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            args = cp.encode_fields(layout.args, arguments)
        except cp.CompactValueError as exc:
            raise self._refusal(str(exc), exc.code, "refused by the bridge before sending (BHMS-CMP-010); "
                                                    "nothing reached the endpoint") from None
        hello = self.hello
        if not self.ready or hello is None:
            raise self._refusal(f"{self.device_id} is not reachable", "DEVICE_UNAVAILABLE",
                                "the link was down when the operation was dispatched; nothing was sent")
        if len(args) > hello.max_args:
            raise self._refusal(f"{name}: {len(args)} argument bytes exceed the endpoint's limit of {hello.max_args}",
                                "OUT_OF_RANGE", "refused by the bridge before sending; nothing reached the endpoint")
        fence = ctx.fence or 0
        if fence > 0xFFFFFFFF:
            raise self._refusal("the lease fence does not fit the 32-bit fence field; start a new session",
                                "FENCED", "refused by the bridge before sending; nothing reached the endpoint")
        stops = self._stops()

        def check(expected: cp.Hello | None) -> None:
            if stops != self._stops():
                raise Canceled(effect="none", detail="stopped before the bridge sent INVOKE")
            if not self.ready or expected is None or self.hello is not expected:
                raise self._refusal("Compact session changed before dispatch", "DEVICE_UNAVAILABLE",
                                    "the handle was not sent to the endpoint")
            if layout.run_guard_ms is not None and (not expected.run_guard or not fence or not ctx.lease_id):
                raise self._refusal("runGuardMs requires a fenced lease and tagged Compact v3 run guard",
                                    "UNSUPPORTED", "the bridge refused before sending GUARDED_INVOKE")
            if self.sidecar["actions"][name].get("onLeaseLoss") == "hold" and not expected.hold_handle:
                raise self._refusal("onLeaseLoss hold requires Compact v3 HOLD by operation handle",
                                    "UNSUPPORTED", "the bridge refused before sending INVOKE")
            ctx.check_before_send()

        async with self._assign_lock:
            check(hello)
            if self.next_handle >= HANDLE_ROTATE_AT:
                await self._rotate()
                hello = self.hello
                check(hello)
            if self.next_handle > 0xFFFF:
                raise self._refusal("the endpoint's operation handles are exhausted and a new session could not be started "
                                    "(an operation is active)", "BUSY", "nothing was sent; retry when the endpoint is idle")
            handle = await self._assign(ctx.operation_id, layout.index)
            check(hello)
        generation = self.observation_generation
        message = cp.Invoke(handle, layout.index, args, fence, 0, guarded=layout.run_guard_ms is not None)
        try:
            result, evidence = await self._drive(ctx, handle, message, layout, cancellable)
        except OutcomeUnknown as unknown:
            if unknown.lift:  # the epoch advance proved the old work purged: the resources are free (BHMS-OPS-042)
                rec = self.server.journal.get(ctx.operation_id)
                if rec is not None:
                    with contextlib.suppress(StoreError):
                        self.server.journal.mark_private(rec, inhibitionLifted=True)
                        self.server.journal.annotate(rec, "evidence", "the endpoint's boot epoch advanced: it purged this "
                                                     "operation's work; the outcome stays unknown (BHMS-CMP-022)")
            raise
        await self._verify(ctx, name, evidence, generation, layout, arguments)
        return result

    async def _verify(self, ctx: ActionContext, name: str, evidence: int, generation: int,
                      layout: cp.ActionLayout, arguments: dict[str, Any]) -> None:
        """BHMS-CMP-036: a RESULT ``completed`` with evidence ``measured`` makes the effect ``verified`` only through the
        action's ``verifiedBy`` properties, read fresh right after the RESULT: each valid, measured VALUE is attached as the
        operation's evidence (BHMS-OPS-006). Without ``measured`` evidence, ``verifiedBy`` or a valid measured reading the
        effect stays ``unverified`` (and ``require: verified`` ends ``UNVERIFIED``)."""
        if self.layouts.actions.get(name) is not layout:
            return  # never substitute a replacement's verification rules
        action = self.sidecar["actions"][name]
        if evidence != cp.EVIDENCE_MEASURED or action.get("completionEvidence") != "measured":
            return
        if generation != self.observation_generation or not self._observing:
            return  # a measurement on a replacement cannot verify this RESULT
        checks = {check.property: check for check in layout.checks}
        for prop in action.get("verifiedBy") or ():
            def confirms(value: Any, check: cp.EffectCheck | None = checks.get(prop)) -> bool:
                return (generation == self.observation_generation and self._observing
                        and self.layouts.actions.get(name) is layout
                        and (check is None or check.matches(value, arguments)))

            try:
                await ctx.verify(prop, confirms)
            except Exception as exc:  # noqa: BLE001 - an unreadable verification leaves the effect unverified
                log.warning("compact %s: verifying %s by %s failed (%s); the effect stays unverified", self.name, name,
                            prop, exc)


    async def _assign(self, op_id: str, action: int) -> int:
        """Take the next handle and record it with its epoch durably, before anything is sent (BHMS-CMP-030)."""
        assert self.epoch is not None
        handle = self.next_handle
        self.next_handle += 1
        info = Info(handle, self.epoch, self.persistent, action, self.incarnation)
        try:
            await self.server.store.meta_set_many_durable({
                f"{self.prefix}ops/{op_id}": info.dump(), self.prefix + "link": self._link_json()})
        except StoreError as exc:
            self.server.journal_failed(exc)
            raise self._refusal("the bridge journal cannot be written", "BUSY",
                                "nothing was sent: the handle could not be recorded first") from None
        self._by_handle[(info.incarnation, handle)] = op_id
        return handle

    async def _rotate(self) -> None:
        """Begin a new session before the handle space runs out; the endpoint honours it only while idle (BHMS-CMP-023)."""
        link = self._link
        if link is None or not self.ready or any(key[0] == "h" for key in self._waiters):
            return
        try:
            hello = await asyncio.wait_for(self._handshake(link, new_session=True), self.timing.hello * 4)
        except asyncio.TimeoutError:
            return
        await self._adopt(hello, link, new_session=True)

    def _permit(self, ctx: ActionContext, challenge: cp.RunChallenge, window: int, link: cp.CompactLink) -> None:
        """Only an actively supervised operation can answer. Never refresh from QUERY or recovery."""
        if (ctx.lease_id is None or ctx.cancelled.is_set() or self._closing or challenge.fence != ctx.fence
                or challenge.duration_ms != window):
            return
        lease = self.server.leases.get(ctx.lease_id)  # applies a pending expiry synchronously
        if (lease is None or lease.state != "active" or lease.fence != challenge.fence
                or lease.principal != ctx.principal or ctx.cancelled.is_set()):
            return
        duration = int(min(window, ctx.remaining_ms, (lease.expires_mono - time.monotonic()) * 1000))
        if duration > 0:
            link.send(cp.RunPermit(challenge.handle, challenge.fence, challenge.round, duration))

    async def _drive(self, ctx: ActionContext, handle: int, invoke: cp.Invoke, layout: cp.ActionLayout,
                     cancellable: bool) -> tuple[dict[str, Any], int]:
        """Send the INVOKE and follow it to a terminal outcome; see the module docstring for the policy."""
        sent_inc = self.incarnation
        stops = self._stops()
        key = self._hkey(sent_inc, handle)
        queue = self._register(key)
        loop = asyncio.get_running_loop()
        link = self._link
        assert link is not None
        timing = self.timing
        sent_persistent = self.persistent  # what the endpoint was when this INVOKE went out, not what it later says it is
        invokes, queries, silent = 1, 0, 0
        heard, cancel_wanted, cancel_sent = False, False, False
        link.send(invoke)
        if self.hello is not None and self.hello.hold_handle:
            # A new session tag on the same persistent boot can still address this handle.
            self._active_holds[ctx.operation_id] = (sent_inc, handle)
        next_try = loop.time() + timing.reply
        try:
            while True:
                kind, item = await self._next(queue, ctx, next_try - loop.time(),
                                              watch_cancel=cancellable and not cancel_wanted)
                if kind == "cancel":
                    cancel_wanted = True  # CANCEL goes out once the endpoint has answered: until then it may not know the handle
                elif kind == "timeout":
                    silent += 1
                    if silent > timing.retries:
                        raise OutcomeUnknown(f"the endpoint did not answer {invokes} INVOKE and {queries} QUERY "
                                             f"transmissions for handle {handle}")
                    if not self.ready or self._link is not link or self.incarnation != sent_inc:
                        # Wait for the ordered HELLO event before using a replacement link.
                        next_try = loop.time() + timing.reply
                        continue
                    # The first frame may have been lost completely. A retransmission after
                    # stop could therefore be a brand new effect. Only query the old handle.
                    if not heard and sent_persistent and stops == self._stops() and not ctx.cancelled.is_set():
                        # BHMS-CMP-033: only to an endpoint that was persistent at dispatch and has not said a HELLO that may be a
                        # reset since (a LinkEvent would have ended this loop)
                        link.send(invoke)
                        invokes += 1
                    else:
                        link.send(cp.Query(handle))
                        queries += 1
                    next_try = loop.time() + (timing.poll if heard else timing.reply)
                elif kind == "event":
                    if item.kind in ("epoch", "reset"):
                        raise OutcomeUnknown(
                            "the endpoint restarted (it reports a new boot epoch)" if item.kind == "epoch" else
                            "the endpoint answered HELLO without a persistent epoch, so it may have restarted",
                            lift=item.proven)
                    # Only an unchanged persistent boot can rejoin this operation.
                    # The link object and its negotiated tag both belong to the new
                    # connection. A handle the board has already seen needs QUERY.
                    if self.ready and self._link is not None and self.hello is not None and self.incarnation == sent_inc:
                        link = self._link
                        heard = heard or self.hello.last_handle >= handle
                    next_try = loop.time()
                else:
                    message = item.message
                    if isinstance(message, cp.RunChallenge):
                        if (layout.run_guard_ms is not None and message.handle == handle and message.fence == invoke.fence
                                and self.ready and self._link is link and self.incarnation == sent_inc
                                and self.hello is not None and self.hello.run_guard and item.session == self.hello.frame_session
                                and stops == self._stops()):
                            self._permit(ctx, message, layout.run_guard_ms, link)
                            heard, silent = True, 0
                            next_try = loop.time() + timing.poll
                        continue
                    silent = 0
                    if isinstance(message, cp.Error):
                        self._on_error(ctx, message, invokes, queries)
                    else:
                        heard = True
                        next_try = loop.time() + timing.poll
                        if isinstance(message, cp.Result):
                            return self._finish(message, layout), message.evidence
                        await self._on_status(ctx, message)
                        if message.state == cp.ST_REJECTED:
                            raise DeviceFault("the endpoint rejected the operation", effect="none",
                                              proof="the endpoint reported the operation rejected: it did not start")
                if (heard and cancel_wanted and ctx.cancel_reason != "hold" and not cancel_sent and self.ready
                        and self._link is link and self.incarnation == sent_inc):
                    link.send(cp.Cancel(handle))
                    cancel_sent = True
        finally:
            self._active_holds.pop(ctx.operation_id, None)
            self._unregister(key)

    async def _next(self, queue: asyncio.Queue[Any], ctx: ActionContext, timeout: float, *, watch_cancel: bool
                    ) -> tuple[str, Any]:
        """The next thing to react to: a message, a link event, the cancel request or a timeout."""
        getter = asyncio.ensure_future(queue.get())
        watchers: set[asyncio.Future[Any]] = {getter}
        cancel = asyncio.ensure_future(ctx.cancelled.wait()) if watch_cancel else None
        if cancel is not None:
            watchers.add(cancel)
        try:
            done, _ = await asyncio.wait(watchers, timeout=max(0.0, timeout), return_when=asyncio.FIRST_COMPLETED)
        finally:
            for future in watchers:
                if not future.done():
                    future.cancel()
            await asyncio.gather(*watchers, return_exceptions=True)
        if getter in done and not getter.cancelled():
            item = getter.result()
            return ("event", item) if isinstance(item, LinkEvent) else ("message", item)
        if cancel is not None and cancel in done:
            return "cancel", None
        return "timeout", None

    def _on_error(self, ctx: ActionContext, message: cp.Error, invokes: int, queries: int) -> None:
        """React to an ERROR for this handle: raise the operation's outcome, or return when it only concerns a CANCEL."""
        code = message.code
        detail = f" (detail {message.detail})" if message.detail else ""
        if message.request_type == cp.CANCEL:
            if code == cp.E_HANDLE_UNKNOWN:
                raise OutcomeUnknown("the endpoint no longer knows the handle (HANDLE_UNKNOWN answering CANCEL)")
            self._spawn(ctx.refuse_cancel(f"the endpoint refused the cancellation: {message.name}{detail}"))
            return
        if code == cp.E_SESSION_MISMATCH:
            self._needs_hello.set()
            if message.request_type in (cp.INVOKE, cp.GUARDED_INVOKE) and invokes == 1 and queries == 0:
                raise self._refusal(f"the endpoint restarted before it saw the command (SESSION_MISMATCH{detail})", "STALE",
                                    "the endpoint refused a frame of another session without effect (BHMS-CMP-021)")
            raise OutcomeUnknown("the endpoint restarted (SESSION_MISMATCH) after the command may have reached it")
        if code in (cp.E_HANDLE_UNKNOWN, cp.E_HANDLE_CONFLICT):
            raise OutcomeUnknown(f"the endpoint answered {message.name} for the handle: it may have executed the command "
                                 "and no longer holds the outcome" if code == cp.E_HANDLE_UNKNOWN else
                                 "the endpoint holds another command under this handle (HANDLE_CONFLICT, a bridge bug)")
        mapped = _ERROR_CODE.get(code, "INTERNAL")
        raise self._refusal(f"the endpoint refused the command: {message.name}{detail}", mapped,
                            f"the endpoint answered {message.name}, which guarantees it did not start the operation")

    async def _on_status(self, ctx: ActionContext, status: cp.Status) -> None:
        if status.state == cp.ST_RUNNING:
            await ctx.running()
        if status.progress != cp.PROGRESS_UNKNOWN and status.progress <= 100:
            await ctx.progress(status.progress / 100)
        if status.cancel == cp.CANCEL_ACK:
            await ctx.acknowledge_cancel()
        elif status.cancel == cp.CANCEL_REFUSED:
            await ctx.refuse_cancel("the endpoint refused the cancellation")

    def _finish(self, message: cp.Result, layout: cp.ActionLayout) -> dict[str, Any]:
        if message.state == cp.ST_COMPLETED:
            try:
                return cp.decode_fields(layout.result, message.fields)
            except cp.CompactError as exc:
                raise OutcomeUnknown(f"the endpoint's RESULT cannot be read ({exc})") from None
        if message.state == cp.ST_FAILED:
            raise DeviceFault(f"the endpoint reported device fault {message.fault}",
                              partial=f"evidence {message.evidence}" if message.evidence else None)
        if message.state == cp.ST_CANCELED:
            if layout.run_guard_ms is not None and message.fault == cp.GUARD_EXPIRED:
                raise Canceled(detail="the endpoint reported cancellation after local run permit expiry")
            raise Canceled(detail="the endpoint reported the operation canceled")
        raise DeviceFault("the endpoint rejected the operation", proof="the endpoint's RESULT says rejected: it did not start",
                          effect="none")

    # ------------------------------------------------------------------ reconciliation (BHMS-CMP-034)

    def _kick_reconcile(self) -> None:
        if self._reconcile_pending or self._closing or not self._started:
            return
        self._reconcile_pending = True

        async def run() -> None:
            await asyncio.sleep(0.05)
            self._reconcile_pending = False
            if self.ready and self.device is not None:
                with contextlib.suppress(Exception):
                    await self.server.reconcile(self.device_id)

        self._spawn(run())

    async def _reconcile(self, op: dict[str, Any]) -> Reconciled | None:
        info = self._info(op["operationId"])
        if info is None:
            return Reconciled("failed", evidence="the bridge journaled no handle for this operation, so no INVOKE was ever "
                              "sent to the endpoint", may_have_acted=False, effect="none", code="INTERNAL",
                              message="the operation was dispatched but its command never reached the wire")
        if not self.ready or info.incarnation == 0 or info.incarnation != self.incarnation:
            return None  # earlier incarnation: unknown stays (BHMS-CMP-022); link down: ask again when it is up
        reply = await self._ask(info.incarnation, info.handle)
        if reply is None:
            return None
        message = reply.message
        layout = self.layouts.actions[self._action_names[info.action]]
        if isinstance(message, cp.Result):
            where = "the endpoint answered QUERY with its RESULT"
            if message.state == cp.ST_COMPLETED:
                try:
                    return Reconciled("completed", evidence=where, result=cp.decode_fields(layout.result, message.fields))
                except cp.CompactError:
                    return None
            if message.state == cp.ST_FAILED:
                return Reconciled("failed", evidence=f"{where}: device fault {message.fault}",
                                  message=f"the endpoint reported device fault {message.fault}")
            if message.state == cp.ST_CANCELED:
                if layout.run_guard_ms is not None and message.fault == cp.GUARD_EXPIRED:
                    return Reconciled("canceled", evidence=f"{where}: canceled after local run permit expiry")
                return Reconciled("canceled", evidence=f"{where}: canceled")
            return Reconciled("failed", evidence=f"{where}: rejected, it did not start", may_have_acted=False, effect="none")
        return None  # still running (its RESULT will arrive unprompted), HANDLE_UNKNOWN or a mismatch: evidence is missing

    async def _ask(self, incarnation: int, handle: int) -> cp.Incoming | None:
        """QUERY ``handle`` of the current incarnation and return the endpoint's STATUS or RESULT, or None (silence, an ERROR)."""
        link = self._link
        key = self._hkey(incarnation, handle)
        if link is None or key in self._waiters or incarnation == 0 or incarnation != self.incarnation:
            return None
        queue = self._register(key)
        loop = asyncio.get_running_loop()
        try:
            for _ in range(2):
                link.send(cp.Query(handle))
                deadline = loop.time() + self.timing.reply
                while True:
                    try:
                        item = await asyncio.wait_for(queue.get(), max(0.0, deadline - loop.time()))
                    except asyncio.TimeoutError:
                        break
                    if isinstance(item, cp.Incoming):  # (link events are not for a bare QUERY)
                        return item if isinstance(item.message, cp.Result | cp.Status) else None
            return None
        finally:
            self._unregister(key)

    # ------------------------------------------------------------------ stop (BHMS-CMP-050)

    async def _stop(self, ctx: Any) -> None:
        if self._link is None or self._link.closed:
            raise ConnectionError("no link to the endpoint: STOP could not be sent")
        spec = self.server.devices[self.device_id].stop_spec
        assert spec is not None
        bound = (spec.max_duration_ms or self.timing.stop_confirm * 1000) / 1000
        queue: asyncio.Queue[cp.Incoming | _StopSignal] = asyncio.Queue()
        self._stop_waiters.append(queue)
        loop = asyncio.get_running_loop()
        token = 0

        endpoint_stop = ("the endpoint reported an endpoint-originated stop (its own stop input, or a stop begun before its "
                         "last HELLO) and no confirmation of this one; the device may be stopped \N{EM DASH} read its state "
                         "(BHMS-CMP-050: only an acknowledgement carrying this stop's token confirms it)")
        seen_endpoint_stop = False

        async def own_ack(until: float, *, begun: bool) -> cp.StopAck | None:
            """The next STOP_ACK of this stop before ``until``. Once this stop is ``begun`` (the endpoint said ``initiated``
            with its token), an endpoint-originated ``confirmed`` means the endpoint replaced the token (BHMS-CMP-050): this
            stop will not be confirmed and the wait ends at once. Before that the stop's own acks may still be on their way.
            A HELLO of the endpoint re-arms the stop (``_Rearm``)."""
            nonlocal seen_endpoint_stop
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), max(0.0, until - loop.time()))
                except asyncio.TimeoutError:
                    return None
                if item is _StopSignal.CLOSED:
                    raise ConnectionError("the gateway's bridge to the endpoint closed before the stop was confirmed; the "
                                          "device may or may not be stopped: read its state")
                if item is _StopSignal.HELLO:
                    raise _Rearm
                assert isinstance(item, cp.Incoming)
                message = item.message
                assert isinstance(message, cp.StopAck)
                if token != cp.STOP_TOKEN_NONE and message.token == token:  # an ack of another stop is no evidence
                    return message
                if message.token == cp.STOP_TOKEN_NONE and message.outcome == cp.STOPACK_CONFIRMED:
                    seen_endpoint_stop = True
                    if begun:
                        raise RuntimeError(endpoint_stop)

        async def attempt() -> cp.StopAck:
            """Send STOP with ``token`` (retransmitting it) and wait for its confirmation."""
            ack: cp.StopAck | None = None
            for _ in range(self.timing.retries + 1):
                link = self._link
                if link is None or link.closed:
                    raise ConnectionError("the link to the endpoint was lost before the stop was acknowledged; the device "
                                          "may or may not be stopped: read its state")
                if token != cp.STOP_TOKEN_NONE:
                    self._stop_tokens_sent.add(token)
                link.send(cp.Stop(STOP_REASON_GATEWAY, token), session=self._stop_session())
                ack = await own_ack(loop.time() + self.timing.reply, begun=False)
                if ack is not None:
                    break
            if ack is None:
                if seen_endpoint_stop:
                    raise RuntimeError(endpoint_stop)
                raise TimeoutError(f"the endpoint did not acknowledge {self.timing.retries + 1} STOP transmissions")
            if ack.outcome == cp.STOPACK_INITIATED:
                deadline = loop.time() + bound
                while ack is not None and ack.outcome != cp.STOPACK_CONFIRMED:
                    ack = await own_ack(deadline, begun=True)
                if ack is None:
                    raise TimeoutError(f"the endpoint began the stop but did not confirm it within {bound:g} s")
            return ack

        confirmed = False
        try:
            for rearm in range(STOP_REARMS + 1):
                self._stop_tokens_live.discard(token)
                token = self._next_stop_token()  # a new token after a HELLO: the endpoint forgot the old one
                if token != cp.STOP_TOKEN_NONE:
                    self._stop_tokens_live.add(token)
                try:
                    ack = await attempt()
                    break
                except _Rearm:
                    if rearm == STOP_REARMS:  # not sent again: the stop ends failed
                        raise RuntimeError(f"the endpoint said HELLO {STOP_REARMS + 1} times during the stop and never "
                                           "confirmed it; the device may or may not be stopped: read its state") from None
                    log.info("compact %s: the endpoint said HELLO during a stop: STOP sent again (BHMS-CMP-050)", self.name)
            if ack.outcome == cp.STOPACK_UNSUPPORTED:
                raise RuntimeError("the endpoint has no stop procedure although its description declares one")
            if ack.outcome != cp.STOPACK_CONFIRMED:
                raise RuntimeError(f"the endpoint returned unexpected STOP_ACK outcome {ack.outcome}; stop is not confirmed")
            if ack.evidence < (cp.EVIDENCE_MEASURED if spec.evidence == "measured" else cp.EVIDENCE_REPORTED):
                raise RuntimeError(f"the endpoint confirmed STOP with evidence {ack.evidence}, weaker than the declared "
                                   f"{spec.evidence}: a stop without the declared evidence is never confirmed (BHMS-AUTH-022)")
            confirmed = True
        finally:
            self._stop_waiters.remove(queue)
            self._stop_tokens_live.discard(token)
            if not confirmed and token != cp.STOP_TOKEN_NONE and token in self._stop_tokens_sent:
                self._stop_tokens_unresolved.add(token)  # its ack may still come: not reused before the next HELLO

    # ------------------------------------------------------------------ properties (BHMS-CMP-060)

    def _property_getter(self, name: str) -> Callable[..., Awaitable[Reading]]:
        layout = self.layouts.properties[name]
        retry = self.sidecar["properties"][name].get("readEffect", "none") == "none"
        checked = any(c.property == name for action in self.layouts.actions.values() for c in action.checks)

        async def read(*, challenge: str | None = None) -> Reading:
            link = self._link
            if not self.ready or link is None:
                raise ConnectionError(f"{self.device_id} is not reachable")
            generation = self.observation_generation

            def check_source() -> None:
                if (not self.ready or self._link is not link
                        or self.observation_generation != generation):
                    raise BhmsError("STALE", "the Compact source changed during acquisition",
                                    field="fresh", bound=True, may_have_acted=not retry,
                                    retry="backoff" if retry else "never",
                                    hint="Check the new device session before another acquisition.")

            nonce = None
            if challenge is not None:
                if (self.hello is None or self.hello.version < cp.COMPACT_VERSION_V3
                        or not self.hello.v3_caps & cp.V3_READ_CHALLENGE):
                    raise BhmsError("UNSUPPORTED", "the endpoint did not negotiate Compact READ challenges",
                                    field="challenge", hint="Use a v3 endpoint advertising READ_CHALLENGE.")
                # The public string identifies this request. Use a fresh link-local
                # u32, even if a caller repeats a string or a request ID wraps.
                nonce = secrets.randbits(32)
            self._request = self._request % 0xFFFF + 1
            while ("r", self._request) in self._waiters:
                self._request = self._request % 0xFFFF + 1
            request = self._request
            key = ("r", request)
            queue = self._register(key)
            try:
                for _ in range(2 if retry else 1):
                    check_source()
                    link.send(cp.Read(request, layout.index, cp.READ_FRESH, challenge=nonce))
                    try:
                        item = await asyncio.wait_for(queue.get(), self.timing.reply)
                    except asyncio.TimeoutError:
                        continue
                    check_source()
                    if isinstance(item.message, cp.Error):
                        refused = item.message
                        if refused.code == cp.E_SESSION_MISMATCH:  # the endpoint restarted: not the caller's argument
                            self._needs_hello.set()
                            raise BhmsError("STALE", "the endpoint restarted since the last HELLO (SESSION_MISMATCH); read again "
                                            "once the link has said HELLO", hint="retry the read shortly")
                        raise BhmsError(_ERROR_CODE.get(refused.code, "INTERNAL"),
                                        f"the endpoint refused READ: {refused.name}")
                    value = item.message
                    if not isinstance(value, cp.Value) or value.prop != layout.index:
                        raise BhmsError("STALE", "Compact VALUE does not match the requested property",
                                        field="property", may_have_acted=not retry, retry="never")
                    echoed = bool(value.evidence & cp.VEV_CHALLENGE_BIT)
                    if (echoed != (nonce is not None)
                            or nonce is not None and value.raw[-4:] != nonce.to_bytes(4, "little")):
                        raise BhmsError("STALE", "Compact VALUE does not match the requested challenge",
                                        field="challenge", may_have_acted=not retry, retry="never",
                                        hint="Discard this reading and check the endpoint before reading again.")
                    # ObservationHub ages from before this getter began, including every READ retry.
                    # Only the endpoint's pre-existing sample age is additional (BHMS-CMP-061).
                    reading = self._reading(value, layout)
                    # A checked property promises acquisition for this FRESH read. Preserve the
                    # original value and age for diagnosis, including an unbounded acquisition.
                    if checked and value.age_ms != 0 and reading.quality == "valid":
                        return replace(reading, quality="stale")
                    return reading
                raise asyncio.TimeoutError(f"no VALUE for {name}")
            finally:
                self._unregister(key)

        return read

    def _reading(self, message: cp.Value, layout: cp.PropertyLayout) -> Reading:
        quality = cp.QUALITY_NAMES.get(message.quality, "unknown")
        evidence = cp.VALUE_EVIDENCE_NAMES.get(message.evidence & ~cp.VEV_CHALLENGE_BIT)
        if evidence is None:
            # None on a Reading means use the declaration. Unknown wire evidence cannot inherit measured.
            raise cp.CompactError("VALUE has an unknown evidence code")
        value = None
        raw = message.raw
        if (message.evidence & cp.VEV_CHALLENGE_BIT) and len(raw) >= 4:
            raw = raw[:-4]
        if message.quality in (cp.Q_VALID, cp.Q_STALE):
            value = cp.decode_value(layout.type, layout.scale, raw)
        elif raw:
            raise cp.CompactError("VALUE with quality invalid/unknown must carry no value bytes (BHMS-CMP-060)")
        # Unsolicited telemetry has no READ start to bound time in transit. The age
        # field only describes the sample at the endpoint, even when it says zero.
        age = None if not message.request or message.age_ms == cp.AGE_UNKNOWN else float(message.age_ms)
        # A volatile counter can repeat after a restart. Keep the original
        # spelling on first admission and qualify subsequent incarnations.
        epoch = f"compact:{self.epoch}"
        if self.incarnation > FIRST_INCARNATION:
            epoch += f":{self.incarnation}"
        return Reading(value, quality, evidence, latency_ms=age, sequence=message.sequence, epoch=epoch)

    async def _publish(self, message: cp.Value, generation: int) -> None:
        if not self.ready or self.observation_generation != generation:
            return
        name = self._property_names.get(message.prop)
        if name is None or self.device is None:
            return
        layout = self.layouts.properties[name]
        try:
            reading = self._reading(message, layout)
            await self.server.observations.publish(
                self.device, name, reading.value, quality=reading.quality, evidence=reading.evidence,
                latency_ms=reading.latency_ms, sequence=reading.sequence, epoch=reading.epoch)
        except Exception:  # noqa: BLE001 - an unreadable unsolicited VALUE is dropped
            log.warning("compact %s: dropped an unsolicited VALUE for property %d", self.name, message.prop, exc_info=True)


@dataclass
class CompactUpstream:
    """The ``connector`` of a gateway upstream with ``type = "compact"``: starts the bridge on first use and connects the
    gateway to it in memory, again after every gateway reconnect (the bridge and its link outlive a connection).
    ``aclose`` is called by the gateway when the upstream closes."""

    bridge: CompactBridge
    name: str = field(init=False)

    def __post_init__(self) -> None:
        self.name = self.bridge.name

    @property
    def observation_generation(self) -> int:
        return self.bridge.observation_generation

    def local_observation_age(self, device_id: str, prop: str, observation: dict[str, Any]) -> int | None:
        """The in-process router and the Compact acquisition use the same monotonic clock."""
        return self.bridge.server.observations.local_age(device_id, prop, observation)

    async def __call__(self) -> Transport:
        return await self.bridge.connector()

    async def aclose(self) -> None:
        await self.bridge.close()


_TIMING_KEYS = {"reply_timeout_ms": "reply", "poll_interval_ms": "poll", "probe_interval_ms": "probe",
                "hello_timeout_ms": "hello", "stop_confirm_ms": "stop_confirm"}
COMPACT_KEYS = frozenset({"type", "port", "baud", "sidecar", "retries", "probe_misses", "link_allowance_ms",
                          "node_id", "prefer_v3", "require_session_tag", *_TIMING_KEYS})


def upstream_from_config(name: str, entry: dict[str, Any], base: Path, state_dir: Path) -> CompactUpstream:
    """The connector of an ``[[upstream]]`` with ``type = "compact"`` (see :mod:`bhms.gateway.config`). Raises ``ValueError``
    naming the key at fault."""
    import shlex
    import sys

    where = f"upstream {name!r}"
    for key in ("port", "sidecar"):
        if not isinstance(entry.get(key), str) or not entry[key]:
            raise ValueError(f"{where}: type = \"compact\" needs {key} (a string)")
    for key in ("stdio", "url", "token_env", "token_file", "env"):
        if key in entry:
            raise ValueError(f"{where}: {key} does not apply to type = \"compact\" (the device is reached through port)")
    timing: dict[str, Any] = {attr: float(entry[key]) / 1000 for key, attr in _TIMING_KEYS.items() if key in entry}
    for key in ("retries", "probe_misses"):
        if key in entry:
            timing[key] = int(entry[key])
    port = entry["port"]
    try:
        cp.refuse_networked(port)  # BHMS-SEC-050: the gateway does not start with a networked compact link
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from None
    if port.startswith("spawn:"):
        port = "spawn:" + port[len("spawn:"):].replace("{python}", shlex.quote(sys.executable)).replace(
            "{config_dir}", shlex.quote(str(base)))
    elif port.startswith("unix:") and not port[5:].startswith(("/", "//")):
        port = f"unix:{base / port[5:]}"
    sidecar = Path(entry["sidecar"]).expanduser()
    sidecar = sidecar if sidecar.is_absolute() else base / sidecar
    try:
        allowance = int(entry["link_allowance_ms"]) if "link_allowance_ms" in entry else None
        node_id = int(entry["node_id"]) if "node_id" in entry else None
        for flag in ("prefer_v3", "require_session_tag"):
            if flag in entry and not isinstance(entry[flag], bool):
                raise ValueError(f"{flag} must be a boolean")
        prefer_v3 = entry.get("prefer_v3", False)
        bridge = CompactBridge(name, port, sidecar, baud=int(entry.get("baud", 115200)), state_dir=state_dir / "compact",
                               timing=Timing(**timing), link_allowance_ms=allowance, node_id=node_id,
                               prefer_v3=prefer_v3, require_session_tag=entry.get("require_session_tag", False))
    except (OSError, ValueError, KeyError) as exc:
        raise ValueError(f"{where}: sidecar {sidecar}: {exc}") from None
    return CompactUpstream(bridge)


__all__ = ["COMPACT_KEYS", "CompactBridge", "CompactUpstream", "upstream_from_config", "Info", "LinkEvent", "OutcomeUnknown", "Timing", "advanced", "gateway_policy"]
