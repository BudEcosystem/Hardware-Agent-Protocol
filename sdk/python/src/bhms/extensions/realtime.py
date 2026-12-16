"""Opt-in Extension ``io.bhms/realtime.v1`` — Sub-Millisecond System-1 Control Plane for BHMS.

Bridges the gap between BHMS's durable System-2 operations (SQLite WAL + fsync, ~500 ops/s) and
high-rate real-time physical AI hardware (200–1,000 Hz drones, quadrupeds, humanoids, dexterous
manipulators, and VLA action-chunk policies such as pi0 / Helix / GR00T).

Design guarantees (without weakening Layer 0 Core):
* **Lease & Fence Bound:** Opening a real-time channel requires an active BHMS lease on the
  device's exclusive resources and pins the lease's monotonic ``fence``. Lease expiry, revocation,
  or ``stop`` immediately disarms the channel and triggers the hardware failsafe.
* **Zero-Fsync Hot Path:** Setpoints and VLA action chunks never touch SQLite; they run in-memory
  with finite validation, fence checks, and deterministic Safety Barrier (CBF) filtering.
* **PX4-Style Pre-Arm Warmup:** A channel starts in ``pre_arm`` and transitions to ``armed`` only
  after receiving steady valid setpoints for ``pre_arm_duration_ms`` (and ``pre_arm_min_frames``),
  preventing cold-start control transients.
* **Monotonic Deadman Watchdog:** A monotonic clock watchdog continuously monitors time since the
  last valid setpoint; exceeding ``deadman_ms`` autonomously invokes the device's deterministic
  ``failsafe_action`` (``hover``, ``land``, ``rtl``, ``hold``, ``settle_then_cut``, ``cut``).
* **Deterministic Safety Barrier (CBF):** Clamps or rejects out-of-envelope commands (axis limits,
  geofence, speed norm, custom CBF projector) before commands reach actuators.
* **Post-Stop Safety Lockout & Re-arm:** Wired into ``DeviceServer.register_stop_hook`` so an
  emergency stop immediately cuts all channels and latches lockout until explicitly re-armed.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import secrets
import struct
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import iso, now_ns

REALTIME_EXT_ID = "io.bhms.realtime.v1"
REALTIME_EXT_KEY = "io.bhms/realtime.v1"

FAILSAFE_ACTIONS = ("hover", "land", "rtl", "hold", "settle_then_cut", "cut")
CLOCK_DOMAINS = ("monotonic_ns", "ptp_tai_ns", "ntp_utc_ns", "device_tick")

# Compact binary setpoint frame for ws-binary / unix-dgram / in-process real-time loops:
# [magic:2="BR"][ver:1=1][flags:1][seq:8][fence:8][exec_at_ns:8][cid_len:1][n_vals:1][cid][f64 * n_vals]
_RT_MAGIC = b"BR"
_RT_VER = 1


def encode_rt_frame(channel_id: str, sequence: int, fence: int, values: list[float] | tuple[float, ...], *,
                    execute_at_ns: int = 0, flags: int = 0) -> bytes:
    """Pack a compact binary real-time setpoint frame (30 + len(channel_id) + 8*N bytes)."""
    cid_b = channel_id.encode("ascii")
    if not 1 <= len(cid_b) <= 255:
        raise ValueError("channel_id must be 1..255 ASCII bytes")
    if len(values) > 64:
        raise ValueError("at most 64 float64 values per compact real-time frame")
    hdr = struct.pack(">2sBBQQQBB", _RT_MAGIC, _RT_VER, flags & 0xFF, sequence, fence, execute_at_ns, len(cid_b), len(values))
    body = struct.pack(f">{len(values)}d", *(float(v) for v in values)) if values else b""
    return hdr + cid_b + body


def decode_rt_frame(frame: bytes) -> tuple[str, int, int, int, int, tuple[float, ...]]:
    """Unpack a compact binary real-time setpoint frame -> ``(channel_id, seq, fence, exec_at_ns, flags, values)``."""
    if len(frame) < 30 or frame[:2] != _RT_MAGIC:
        raise ValueError("invalid real-time frame header")
    _, ver, flags, seq, fence, exec_at_ns, cid_len, n_vals = struct.unpack_from(">2sBBQQQBB", frame, 0)
    if ver != _RT_VER:
        raise ValueError(f"unsupported real-time frame version {ver}")
    expected = 30 + cid_len + 8 * n_vals
    if len(frame) != expected:
        raise ValueError(f"real-time frame length {len(frame)} != expected {expected}")
    cid = frame[30 : 30 + cid_len].decode("ascii")
    vals = struct.unpack_from(f">{n_vals}d", frame, 30 + cid_len) if n_vals else ()
    return cid, seq, fence, exec_at_ns, flags, vals


@dataclass
class SafetyBarrier:
    """Deterministic Control Barrier Function (CBF) / envelope filter for real-time setpoints.

    Args:
        limits: per-field ``(min_val, max_val)`` hard bounds.
        norm_limits: list of ``(field_names, max_l2_norm)`` vector magnitude bounds (e.g. max 3D speed).
        mode: ``"clamp"`` (project smoothly onto safe set) or ``"reject"`` (refuse with ``OUT_OF_RANGE``).
        custom_filter: optional ``fn(setpoint: dict[str, float]) -> tuple[dict[str, float], bool]``
            returning ``(safe_setpoint, was_clamped)`` or raising ``BhmsError``.
    """

    limits: dict[str, tuple[float | None, float | None]] = field(default_factory=dict)
    norm_limits: tuple[tuple[tuple[str, ...], float], ...] = ()
    mode: str = "clamp"  # "clamp" | "reject"
    custom_filter: Callable[[dict[str, float]], tuple[dict[str, float], bool]] | None = None

    def apply(self, raw: dict[str, Any]) -> tuple[dict[str, float], bool]:
        if not isinstance(raw, dict):
            raise BhmsError("INVALID_ARGUMENT", "setpoint must be an object of numeric fields", field="setpoint")
        clean: dict[str, float] = {}
        for k, v in raw.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise BhmsError("INVALID_ARGUMENT", f"setpoint.{k} must be a finite number", field=f"setpoint.{k}")
            fv = float(v)
            if not math.isfinite(fv):
                raise BhmsError("INVALID_ARGUMENT", f"setpoint.{k} must be finite", field=f"setpoint.{k}")
            clean[str(k)] = fv

        clamped = False
        for fname, (lo, hi) in self.limits.items():
            if fname not in clean:
                continue
            val = clean[fname]
            if lo is not None and val < lo:
                if self.mode == "reject":
                    raise BhmsError("OUT_OF_RANGE", f"setpoint.{fname}={val} below barrier minimum {lo}",
                                    field=f"setpoint.{fname}", bound={"minimum": lo})
                clean[fname] = lo
                clamped = True
            elif hi is not None and val > hi:
                if self.mode == "reject":
                    raise BhmsError("OUT_OF_RANGE", f"setpoint.{fname}={val} above barrier maximum {hi}",
                                    field=f"setpoint.{fname}", bound={"maximum": hi})
                clean[fname] = hi
                clamped = True

        for group, max_norm in self.norm_limits:
            if all(k in clean for k in group):
                norm = math.sqrt(sum(clean[k] ** 2 for k in group))
                if norm > max_norm and norm > 0.0:
                    if self.mode == "reject":
                        raise BhmsError("OUT_OF_RANGE", f"norm({','.join(group)})={norm:.4f} exceeds {max_norm}",
                                        field="setpoint", bound={"maximum": max_norm})
                    scale = max_norm / norm
                    for k in group:
                        clean[k] *= scale
                    clamped = True

        if self.custom_filter is not None:
            clean, custom_clamped = self.custom_filter(clean)
            clamped = clamped or custom_clamped
        return clean, clamped


@dataclass
class RealtimeChannelSpec:
    """Device-declared profile for a System-1 real-time control channel."""

    device_id: str
    channel_name: str
    rate_hz: float
    deadman_ms: int = 200
    pre_arm_duration_ms: int = 250
    pre_arm_min_frames: int = 5
    failsafe_action: str = "hold"
    fields: tuple[str, ...] = ()
    units: dict[str, str] = field(default_factory=dict)
    frame: str | None = None
    clock_domain: str = "monotonic_ns"
    clock_uncertainty_ns: int = 100_000
    max_chunk_size: int = 64
    resources: tuple[str, ...] = ()
    barrier: SafetyBarrier = field(default_factory=SafetyBarrier)
    on_setpoint: Callable[[dict[str, float], dict[str, Any]], Any] | None = None
    on_failsafe: Callable[[str, str], Any] | None = None
    on_rearm: Callable[[], Any] | None = None
    stop_lockout: bool = True

    def __post_init__(self) -> None:
        if self.rate_hz <= 0 or not math.isfinite(self.rate_hz):
            raise ValueError("rate_hz must be a positive finite number")
        if self.deadman_ms < 5:
            raise ValueError("deadman_ms must be at least 5 ms")
        if self.failsafe_action not in FAILSAFE_ACTIONS:
            raise ValueError(f"failsafe_action must be one of {FAILSAFE_ACTIONS}")
        if self.clock_domain not in CLOCK_DOMAINS:
            raise ValueError(f"clock_domain must be one of {CLOCK_DOMAINS}")

    def wire(self) -> dict[str, Any]:
        return {
            "deviceId": self.device_id,
            "channel": self.channel_name,
            "rateHz": self.rate_hz,
            "deadmanMs": self.deadman_ms,
            "preArmDurationMs": self.pre_arm_duration_ms,
            "preArmMinFrames": self.pre_arm_min_frames,
            "failsafeAction": self.failsafe_action,
            "fields": list(self.fields),
            "units": dict(self.units),
            **({"frame": self.frame} if self.frame else {}),
            "clockDomain": self.clock_domain,
            "clockUncertaintyNs": self.clock_uncertainty_ns,
            "maxChunkSize": self.max_chunk_size,
            "resources": list(self.resources),
            "stopLockout": self.stop_lockout,
        }


@dataclass
class _ActiveChannel:
    channel_id: str
    spec: RealtimeChannelSpec
    principal_id: str
    lease_id: str
    fence: int
    deadman_ms: int
    opened_mono_ns: int
    opened_at: str
    state: str = "pre_arm"  # "pre_arm" | "armed" | "failsafe" | "closed"
    first_rx_mono_ns: int | None = None
    last_rx_mono_ns: int | None = None
    last_seq: int = 0
    rx_frames: int = 0
    applied_frames: int = 0
    clamped_frames: int = 0
    rejected_frames: int = 0
    late_frames: int = 0
    failsafe_triggers: int = 0
    failsafe_reason: str | None = None
    last_setpoint: dict[str, float] | None = None
    chunk_queue: deque[tuple[int, dict[str, float]]] = field(default_factory=deque)
    inter_arrival_us: deque[float] = field(default_factory=lambda: deque(maxlen=512))
    dispatch_latency_us: deque[float] = field(default_factory=lambda: deque(maxlen=512))
    transport_mode: str = "rpc"  # "rpc" | "ws-binary" | "udp-bhrt" | "unix-shm"
    binary_session: Any = None
    shm_ring: Any = None
    udp_session_key_b64: str | None = None
    watchdog_task: asyncio.Task[None] | None = None
    chunk_task: asyncio.Task[None] | None = None

    def wire(self) -> dict[str, Any]:
        return {
            "channelId": self.channel_id,
            "deviceId": self.spec.device_id,
            "channel": self.spec.channel_name,
            "transport": self.transport_mode,
            "state": self.state,
            "leaseId": self.lease_id,
            "fence": self.fence,
            "rateHz": self.spec.rate_hz,
            "deadmanMs": self.deadman_ms,
            "preArmDurationMs": self.spec.pre_arm_duration_ms,
            "failsafeAction": self.spec.failsafe_action,
            "clockDomain": self.spec.clock_domain,
            "openedAt": self.opened_at,
            "rxFrames": self.rx_frames,
            "appliedFrames": self.applied_frames,
            "clampedFrames": self.clamped_frames,
            "failsafeTriggers": self.failsafe_triggers,
            **({"failsafeReason": self.failsafe_reason} if self.failsafe_reason else {}),
        }

    def stats(self) -> dict[str, Any]:
        def _pcts(samples: deque[float]) -> dict[str, float]:
            if not samples:
                return {"count": 0, "p50Us": 0.0, "p95Us": 0.0, "p99Us": 0.0, "maxUs": 0.0}
            ordered = sorted(samples)
            n = len(ordered)
            return {
                "count": n,
                "p50Us": round(ordered[int(0.50 * (n - 1))], 2),
                "p95Us": round(ordered[int(0.95 * (n - 1))], 2),
                "p99Us": round(ordered[int(0.99 * (n - 1))], 2),
                "maxUs": round(ordered[-1], 2),
            }

        age_ms = (
            round((time.monotonic_ns() - self.last_rx_mono_ns) / 1_000_000.0, 3)
            if self.last_rx_mono_ns is not None else None
        )
        return {
            **self.wire(),
            "lastSequence": self.last_seq,
            "rejectedFrames": self.rejected_frames,
            "lateFrames": self.late_frames,
            "bufferedChunkSteps": len(self.chunk_queue),
            "lastRxAgeMs": age_ms,
            "interArrival": _pcts(self.inter_arrival_us),
            "dispatchLatency": _pcts(self.dispatch_latency_us),
            **({"shmTelemetry": self.shm_ring.telemetry().wire()} if self.shm_ring is not None else {}),
        }


class RealtimeExtension:
    """Implements ``io.bhms/realtime.v1`` on a :class:`DeviceServer`."""

    def __init__(self, *, udp_host: str = "127.0.0.1", udp_port: int = 0) -> None:
        self._specs: dict[tuple[str, str], RealtimeChannelSpec] = {}
        self._channels: dict[str, _ActiveChannel] = {}
        self._stop_locked: set[str] = set()
        self._server: Any = None
        self._udp_host = udp_host
        self._udp_port = udp_port
        self._udp_endpoint: Any = None

    @property
    def capability(self) -> dict[str, Any]:
        return {
            "version": 1,
            "channels": [s.wire() for s in self._specs.values()],
            "actionChunks": True,
            "binaryFrame": True,
            "transports": ["rpc", "ws-binary", "udp-bhrt", "unix-shm"],
            "clockDomains": list(CLOCK_DOMAINS),
        }

    def register_channel(self, spec: RealtimeChannelSpec) -> None:
        self._specs[(spec.device_id, spec.channel_name)] = spec

    def is_stop_locked(self, device_id: str) -> bool:
        return device_id in self._stop_locked

    def _trigger_failsafe(self, ch: _ActiveChannel, reason: str, *, close_after: bool = False) -> None:
        if ch.state == "closed":
            return
        if ch.state != "failsafe":
            ch.state = "failsafe"
            ch.failsafe_triggers += 1
            ch.failsafe_reason = reason
            ch.chunk_queue.clear()
            if ch.spec.on_failsafe is not None:
                with contextlib.suppress(Exception):
                    res = ch.spec.on_failsafe(ch.spec.failsafe_action, reason)
                    if asyncio.iscoroutine(res):
                        asyncio.ensure_future(res)
            if self._server is not None and getattr(self._server, "events", None) is not None:
                with contextlib.suppress(Exception):
                    self._server.events.append(
                        "device.fault",
                        severity="warning",
                        device_id=ch.spec.device_id,
                        message=f"realtime channel {ch.channel_id} triggered failsafe '{ch.spec.failsafe_action}': {reason}",
                        data={
                            "code": "REALTIME_FAILSAFE",
                            "channelId": ch.channel_id,
                            "failsafeAction": ch.spec.failsafe_action,
                            "reason": reason,
                        },
                    )
        if close_after:
            self._close_channel_sync(ch)

    def _close_channel_sync(self, ch: _ActiveChannel) -> None:
        ch.state = "closed"
        ch.chunk_queue.clear()
        if ch.watchdog_task is not None and not ch.watchdog_task.done():
            ch.watchdog_task.cancel()
        if ch.chunk_task is not None and not ch.chunk_task.done():
            ch.chunk_task.cancel()
        if self._udp_endpoint is not None:
            self._udp_endpoint.unregister_key(ch.channel_id)
        if ch.shm_ring is not None:
            with contextlib.suppress(Exception):
                ch.shm_ring.set_fence(0)
            ch.shm_ring.close()
            ch.shm_ring = None
        ch.binary_session = None
        self._channels.pop(ch.channel_id, None)

    def close(self) -> None:
        """Close all active channels and stop any UDP real-time listener."""
        for ch in list(self._channels.values()):
            self._close_channel_sync(ch)
        if self._udp_endpoint is not None:
            self._udp_endpoint.close()
            self._udp_endpoint = None

    def stop_device(self, device_id: str, reason: str) -> int:
        """Immediately halt all real-time channels on ``device_id`` and latch lockout when configured."""
        spec_lockout = any(s.stop_lockout for s in self._specs.values() if s.device_id == device_id)
        if spec_lockout:
            self._stop_locked.add(device_id)
        count = 0
        for ch in list(self._channels.values()):
            if ch.spec.device_id == device_id:
                if ch.shm_ring is not None:
                    with contextlib.suppress(Exception):
                        ch.shm_ring.latch_stop()
                self._trigger_failsafe(ch, f"stop: {reason}", close_after=True)
                count += 1
        return count

    def on_lease_ended(self, lease_id: str, reason: str) -> None:
        for ch in list(self._channels.values()):
            if ch.lease_id == lease_id:
                if ch.shm_ring is not None:
                    with contextlib.suppress(Exception):
                        ch.shm_ring.set_fence(0)
                self._trigger_failsafe(ch, f"lease {reason}", close_after=True)

    async def _watchdog_loop(self, ch: _ActiveChannel) -> None:
        period_s = max(0.002, min(0.02, (ch.deadman_ms / 1000.0) / 4.0))
        deadman_ns = ch.deadman_ms * 1_000_000
        try:
            while ch.state in ("pre_arm", "armed"):
                await asyncio.sleep(period_s)
                if ch.state not in ("pre_arm", "armed"):
                    return
                # Verify lease is still active on the server
                if self._server is not None and getattr(self._server, "leases", None) is not None:
                    active_leases = {l.lease_id: l for l in self._server.leases.active()}
                    lease = active_leases.get(ch.lease_id)
                    if lease is None or lease.fence != ch.fence:
                        self._trigger_failsafe(ch, "lease expired or fenced", close_after=True)
                        return
                now_m = time.monotonic_ns()
                ref_ns = ch.last_rx_mono_ns if ch.last_rx_mono_ns is not None else ch.opened_mono_ns
                # Only fire deadman after armed, OR if no warmup frame arrives within 3x deadman_ms
                limit_ns = deadman_ns if ch.state == "armed" else max(deadman_ns * 3, ch.spec.pre_arm_duration_ms * 2_000_000)
                if now_m - ref_ns > limit_ns:
                    self._trigger_failsafe(ch, f"deadman timeout ({ch.deadman_ms} ms exceeded)")
                    return
        except asyncio.CancelledError:
            return

    async def _chunk_player_loop(self, ch: _ActiveChannel) -> None:
        step_s = 1.0 / ch.spec.rate_hz
        try:
            while ch.state in ("pre_arm", "armed"):
                if ch.chunk_queue and ch.state == "armed":
                    due_ns, sp = ch.chunk_queue[0]
                    now_m = time.monotonic_ns()
                    if due_ns <= now_m:
                        ch.chunk_queue.popleft()
                        await self._apply_setpoint(ch, sp, {"fromChunk": True, "sequence": ch.last_seq})
                        continue
                    await asyncio.sleep(min(step_s, (due_ns - now_m) / 1e9))
                else:
                    await asyncio.sleep(min(step_s, 0.01))
        except asyncio.CancelledError:
            return

    async def _apply_setpoint(self, ch: _ActiveChannel, sp: dict[str, float], meta: dict[str, Any]) -> None:
        ch.last_setpoint = sp
        ch.applied_frames += 1
        if ch.spec.on_setpoint is not None:
            res = ch.spec.on_setpoint(sp, meta)
            if asyncio.iscoroutine(res):
                await res

    def _validate_channel_access(self, ch: _ActiveChannel, principal_id: str, fence: int | None) -> None:
        if ch.principal_id != principal_id:
            raise BhmsError("UNAUTHORIZED", "realtime channel belongs to another principal", field="channelId")
        if ch.spec.device_id in self._stop_locked:
            raise BhmsError("PRECONDITION_FAILED", f"{ch.spec.device_id} is in post-stop safety lockout",
                            may_have_acted=False, hint="call io.bhms.realtime.v1/rearm after confirming physical safety")
        if fence is not None and int(fence) != ch.fence:
            raise BhmsError("FENCED", f"stale fence {fence}; channel requires {ch.fence}", field="fence",
                            bound=ch.fence)
        if ch.state == "failsafe":
            raise BhmsError("PRECONDITION_FAILED", f"channel {ch.channel_id} is in failsafe ({ch.failsafe_reason})",
                            field="channelId", hint="close and re-open the channel after checking device safety")
        if ch.state == "closed":
            raise BhmsError("STALE", f"channel {ch.channel_id} is closed", field="channelId")
        # Live lease check (zero-allocation fast path)
        if self._server is not None and getattr(self._server, "leases", None) is not None:
            lease = self._server.leases._leases.get(ch.lease_id)
            if lease is None or lease.state != "active" or lease.fence != ch.fence:
                self._trigger_failsafe(ch, "lease no longer active", close_after=True)
                raise BhmsError("LEASE_EXPIRED", f"lease {ch.lease_id} for realtime channel expired or was revoked",
                                field="leaseId")

    async def open_channel(
        self,
        *,
        principal: Any,
        device_id: str,
        channel_name: str,
        lease_id: str,
        deadman_ms: int | None = None,
        transport_mode: str = "rpc",
        ctx: Any = None,
        shm_path: str | None = None,
    ) -> dict[str, Any]:
        if transport_mode not in ("rpc", "ws-binary", "udp-bhrt", "unix-shm"):
            raise BhmsError("INVALID_ARGUMENT", f"unsupported realtime transport {transport_mode!r}", field="transport")
        spec = self._specs.get((device_id, channel_name))
        if spec is None:
            raise BhmsError("UNKNOWN_ACTION", f"no realtime channel {device_id}/{channel_name}", field="channel")
        if device_id in self._stop_locked:
            raise BhmsError("PRECONDITION_FAILED", f"{device_id} is in post-stop safety lockout",
                            may_have_acted=False, hint="call io.bhms.realtime.v1/rearm after confirming physical safety")
        dev = self._server.visible_device(principal, device_id)
        if dev.is_stop_latched:
            raise BhmsError("PRECONDITION_FAILED", f"{device_id} is stop-latched", may_have_acted=False)
        if not principal.can_invoke(device_id, channel_name, dev.capabilities, True) and not principal.can_invoke(
            device_id, channel_name, dev.capabilities, False
        ):
            raise BhmsError("UNAUTHORIZED", f"opening realtime channel {device_id}/{channel_name} requires invoke scope")
        req_resources = spec.resources or dev.resources
        lease = self._server.leases.admit(
            principal, lease_id, req_resources, required=True, action_ref=f"{device_id}/{channel_name}",
        )
        assert lease is not None
        # Only one active controller per (device, channel) at a time
        for existing in list(self._channels.values()):
            if existing.spec.device_id == device_id and existing.spec.channel_name == channel_name:
                if existing.fence < lease.fence:
                    self._trigger_failsafe(existing, "preempted by newer fence", close_after=True)
                else:
                    raise BhmsError("LEASE_CONFLICT", f"realtime channel {device_id}/{channel_name} is already open",
                                    field="channel")
        eff_deadman = spec.deadman_ms if deadman_ms is None else max(5, min(int(deadman_ms), spec.deadman_ms))
        cid = f"rt-{secrets.token_hex(6)}"
        now_m = time.monotonic_ns()
        extra_wire: dict[str, Any] = {}
        binary_session = None
        shm_ring = None
        udp_key_b64 = None

        if transport_mode == "ws-binary":
            session = getattr(ctx, "session", None)
            ws_tr = getattr(session, "transport", None)
            if ws_tr is None or not hasattr(ws_tr, "send_binary") or not hasattr(ws_tr, "on_binary"):
                raise BhmsError("UNSUPPORTED", "ws-binary realtime transport requires a WebSocket session",
                                field="transport")
            if not spec.fields:
                raise BhmsError("UNSUPPORTED", f"channel {channel_name} has no ordered fields for binary frames",
                                field="channel")
            binary_session = session
            self._install_ws_binary_mux(ws_tr, session)

        elif transport_mode == "udp-bhrt":
            if not spec.fields:
                raise BhmsError("UNSUPPORTED", f"channel {channel_name} has no ordered fields for binary UDP frames",
                                field="channel")
            from bhms.extensions.rt_transports import UdpRealtimeEndpoint

            if self._udp_endpoint is None:
                self._udp_endpoint = UdpRealtimeEndpoint(self, host=self._udp_host, port=self._udp_port)
            host, port = await self._udp_endpoint.start()
            udp_key_b64 = self._udp_endpoint.register_key(cid)
            extra_wire["udpEndpoint"] = {
                "host": host,
                "port": port,
                "sessionKey": udp_key_b64,
                "protocol": "bhrt-v2",
            }

        elif transport_mode == "unix-shm":
            if not spec.fields:
                raise BhmsError("UNSUPPORTED", f"channel {channel_name} has no ordered fields for unix-shm",
                                field="channel")
            from bhms.extensions.rt_transports import ShmRealtimeRing

            mins = [spec.barrier.limits.get(f, (None, None))[0] for f in spec.fields]
            maxs = [spec.barrier.limits.get(f, (None, None))[1] for f in spec.fields]
            norm_mask = 0
            max_norm = 0.0
            if spec.barrier.norm_limits:
                grp, lim = spec.barrier.norm_limits[0]
                max_norm = float(lim)
                for idx, fname in enumerate(spec.fields):
                    if fname in grp:
                        norm_mask |= (1 << idx)
            shm_ring = ShmRealtimeRing.create(
                path=shm_path,
                n_axes=len(spec.fields),
                rate_hz=spec.rate_hz,
                deadman_ms=eff_deadman,
                pre_arm_min_frames=spec.pre_arm_min_frames,
                pre_arm_duration_ms=spec.pre_arm_duration_ms,
                initial_fence=lease.fence,
                barrier_mode=spec.barrier.mode,
                min_bounds=mins,
                max_bounds=maxs,
                norm_axes_mask=norm_mask,
                max_l2_norm=max_norm,
            )
            extra_wire["shmEndpoint"] = {
                "path": str(shm_ring.path),
                "layout": "BHMS_RT_SHM_V1",
                "capacity": shm_ring.capacity,
                "nAxes": shm_ring.n_axes,
            }

        ch = _ActiveChannel(
            channel_id=cid,
            spec=spec,
            principal_id=principal.id,
            lease_id=lease.lease_id,
            fence=lease.fence,
            deadman_ms=eff_deadman,
            opened_mono_ns=now_m,
            opened_at=iso(now_ns()),
            state="armed" if (spec.pre_arm_duration_ms == 0 and spec.pre_arm_min_frames == 0) else "pre_arm",
            transport_mode=transport_mode,
            binary_session=binary_session,
            shm_ring=shm_ring,
            udp_session_key_b64=udp_key_b64,
        )
        ch.watchdog_task = asyncio.get_running_loop().create_task(self._watchdog_loop(ch), name=f"bhms-rt-wd-{cid}")
        ch.chunk_task = asyncio.get_running_loop().create_task(self._chunk_player_loop(ch), name=f"bhms-rt-chunk-{cid}")
        self._channels[cid] = ch
        return {**ch.wire(), **extra_wire}

    def _install_ws_binary_mux(self, ws_transport: Any, session: Any) -> None:
        """Multiplex ``BR`` real-time binary frames alongside ``streams/*`` ws-binary frames."""
        if getattr(ws_transport, "_bhms_rt_mux_installed", False):
            return
        prev_handler = getattr(ws_transport, "on_binary", None)

        async def _mux(data: bytes) -> Any:
            if len(data) >= 2 and data[:2] == _RT_MAGIC:
                await self._handle_ws_binary_frame(ws_transport, session, data)
                return None
            if prev_handler is not None:
                res = prev_handler(data)
                if asyncio.iscoroutine(res):
                    return await res
                return res
            from bhms.transport.base import TransportClosed

            raise TransportClosed("unexpected binary frame on WebSocket")

        ws_transport.on_binary = _mux
        ws_transport._bhms_rt_mux_installed = True

    async def _handle_ws_binary_frame(self, ws_transport: Any, session: Any, data: bytes) -> None:
        from bhms.extensions.rt_transports import RT_FLAG_ACK, RT_FLAG_ACK_REQ, RT_FLAG_CLAMPED

        cid, seq, fence, exec_at_ns, flags, vals = decode_rt_frame(data)
        ch = self._channels.get(cid)
        if ch is None or ch.binary_session is not session:
            raise BhmsError("UNAUTHORIZED", f"ws-binary realtime frame rejected for channel {cid!r}")
        fields = ch.spec.fields
        if len(vals) != len(fields):
            ch.rejected_frames += 1
            raise BhmsError("INVALID_ARGUMENT", f"expected {len(fields)} values, got {len(vals)}")
        sp = {fields[i]: vals[i] for i in range(len(fields))}
        res = await self.push_setpoint(
            principal_id=ch.principal_id,
            channel_id=cid,
            setpoint=sp,
            sequence=seq,
            fence=fence,
            execute_at_ns=exec_at_ns or None,
        )
        if flags & RT_FLAG_ACK_REQ:
            ack_flags = RT_FLAG_ACK | (RT_FLAG_CLAMPED if res.get("clamped") else 0)
            ack = encode_rt_frame(cid, res["sequence"], fence, (), execute_at_ns=res.get("monotonicNs", 0), flags=ack_flags)
            await ws_transport.send_binary(ack)

    async def push_setpoint(
        self,
        *,
        principal_id: str,
        channel_id: str,
        setpoint: dict[str, Any] | None = None,
        chunk: list[dict[str, Any]] | None = None,
        chunk_hz: float | None = None,
        sequence: int | None = None,
        fence: int | None = None,
        execute_at_ns: int | None = None,
    ) -> dict[str, Any]:
        """Zero-fsync real-time setpoint or VLA action-chunk ingestion."""
        t0 = time.monotonic_ns()
        ch = self._channels.get(channel_id)
        if ch is None:
            raise BhmsError("STALE", f"unknown or closed realtime channel {channel_id!r}", field="channelId")
        self._validate_channel_access(ch, principal_id, fence)
        if sequence is not None:
            seq_i = int(sequence)
            if seq_i <= ch.last_seq:
                ch.late_frames += 1
                return {
                    "channelId": channel_id,
                    "state": ch.state,
                    "applied": False,
                    "droppedOutOfOrder": True,
                    "sequence": seq_i,
                    "lastSequence": ch.last_seq,
                }
            ch.last_seq = seq_i
        else:
            ch.last_seq += 1

        if ch.last_rx_mono_ns is not None:
            ch.inter_arrival_us.append((t0 - ch.last_rx_mono_ns) / 1000.0)
        if ch.first_rx_mono_ns is None:
            ch.first_rx_mono_ns = t0
        ch.last_rx_mono_ns = t0
        ch.rx_frames += 1

        # Pre-arm -> armed promotion (PX4 offboard proof-of-life handshake)
        if ch.state == "pre_arm":
            elapsed_ms = (t0 - ch.first_rx_mono_ns) / 1_000_000.0
            if elapsed_ms >= ch.spec.pre_arm_duration_ms and ch.rx_frames >= ch.spec.pre_arm_min_frames:
                ch.state = "armed"

        clamped_any = False
        applied_now: dict[str, float] | None = None
        if chunk is not None:
            if not isinstance(chunk, list) or not (1 <= len(chunk) <= ch.spec.max_chunk_size):
                ch.rejected_frames += 1
                raise BhmsError("OUT_OF_RANGE", f"chunk must have 1..{ch.spec.max_chunk_size} setpoints", field="chunk")
            hz = float(chunk_hz) if chunk_hz is not None else ch.spec.rate_hz
            if not math.isfinite(hz) or hz <= 0:
                raise BhmsError("INVALID_ARGUMENT", "chunkHz must be positive", field="chunkHz")
            step_ns = int(1_000_000_000 / hz)
            base_ns = int(execute_at_ns) if execute_at_ns is not None else t0
            validated: list[tuple[int, dict[str, float]]] = []
            for idx, item in enumerate(chunk):
                try:
                    safe, was_clamped = ch.spec.barrier.apply(item)
                except BhmsError:
                    ch.rejected_frames += 1
                    raise
                if was_clamped:
                    clamped_any = True
                    ch.clamped_frames += 1
                validated.append((base_ns + idx * step_ns, safe))
            ch.chunk_queue.clear()
            # Apply step 0 immediately if armed & due now, queue remaining steps
            if ch.state == "armed" and validated[0][0] <= t0:
                applied_now = validated[0][1]
                await self._apply_setpoint(ch, applied_now, {"sequence": ch.last_seq, "fromChunk": True, "clamped": clamped_any})
                for pair in validated[1:]:
                    ch.chunk_queue.append(pair)
            else:
                for pair in validated:
                    ch.chunk_queue.append(pair)
        elif setpoint is not None:
            try:
                safe, was_clamped = ch.spec.barrier.apply(setpoint)
            except BhmsError:
                ch.rejected_frames += 1
                raise
            if was_clamped:
                clamped_any = True
                ch.clamped_frames += 1
            ch.chunk_queue.clear()
            if ch.state == "armed":
                applied_now = safe
                await self._apply_setpoint(ch, safe, {"sequence": ch.last_seq, "fromChunk": False, "clamped": was_clamped})
            else:
                ch.last_setpoint = safe
        else:
            raise BhmsError("INVALID_ARGUMENT", "either setpoint or chunk is required", field="setpoint")

        t1 = time.monotonic_ns()
        ch.dispatch_latency_us.append((t1 - t0) / 1000.0)
        return {
            "channelId": channel_id,
            "state": ch.state,
            "sequence": ch.last_seq,
            "applied": ch.state == "armed" and applied_now is not None,
            "clamped": clamped_any,
            "bufferedSteps": len(ch.chunk_queue),
            **({"effectiveSetpoint": applied_now} if applied_now is not None else {}),
            "dispatchUs": round((t1 - t0) / 1000.0, 2),
            "monotonicNs": t1,
        }

    def close_channel(self, principal_id: str, channel_id: str, *, is_admin: bool = False) -> bool:
        ch = self._channels.get(channel_id)
        if ch is None:
            return False
        if ch.principal_id != principal_id and not is_admin:
            raise BhmsError("UNAUTHORIZED", "cannot close another principal's realtime channel", field="channelId")
        self._trigger_failsafe(ch, "closed by client", close_after=True)
        return True

    def rearm_device(self, device_id: str) -> dict[str, Any]:
        self._stop_locked.discard(device_id)
        if self._server is not None and device_id in self._server.devices:
            self._server.devices[device_id].rearm()
        for spec in self._specs.values():
            if spec.device_id == device_id and spec.on_rearm is not None:
                spec.on_rearm()
        return {"deviceId": device_id, "rearmed": True, "stopLocked": False}

    def attach(self, server: Any) -> None:
        """Attach ``io.bhms/realtime.v1`` to a :class:`DeviceServer` and wire stop/lease safety hooks."""
        self._server = server
        server.register_stop_hook(self.stop_device)
        # Wrap _lease_ended if present so lease expiry/revocation immediately halts real-time channels
        orig_lease_end = getattr(server, "_lease_ended", None)
        if callable(orig_lease_end):
            def _wrapped_lease_end(lease: Any, reason: str) -> None:
                self.on_lease_ended(lease.lease_id, reason)
                orig_lease_end(lease, reason)

            server._lease_ended = _wrapped_lease_end

        def _auth(ctx: Any) -> Any:
            return server.auth.authenticate(ctx) if hasattr(server, "auth") else server.authenticate(ctx)

        async def _list(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "listing realtime channels requires read scope")
            return {
                "specs": [s.wire() for s in self._specs.values()],
                "active": [c.wire() for c in self._channels.values() if p.admin or c.principal_id == p.id],
                "stopLockedDevices": sorted(self._stop_locked),
            }

        async def _open(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not isinstance(params, dict):
                raise BhmsError("INVALID_ARGUMENT", "params must be an object")
            for req in ("deviceId", "channel", "leaseId"):
                if not isinstance(params.get(req), str) or not params.get(req):
                    raise BhmsError("INVALID_ARGUMENT", f"{req} is required", field=req)
            ch = await self.open_channel(
                principal=p,
                device_id=params["deviceId"],
                channel_name=params["channel"],
                lease_id=params["leaseId"],
                deadman_ms=params.get("deadmanMs"),
                transport_mode=str(params.get("transport") or "rpc"),
                ctx=ctx,
                shm_path=params.get("shmPath"),
            )
            return {"channel": ch}

        async def _setpoint(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not isinstance(params, dict) or not isinstance(params.get("channelId"), str):
                raise BhmsError("INVALID_ARGUMENT", "channelId is required", field="channelId")
            return await self.push_setpoint(
                principal_id=p.id,
                channel_id=params["channelId"],
                setpoint=params.get("setpoint"),
                chunk=params.get("chunk"),
                chunk_hz=params.get("chunkHz"),
                sequence=params.get("sequence"),
                fence=params.get("fence"),
                execute_at_ns=params.get("executeAtNs"),
            )

        async def _stats(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "reading realtime stats requires read scope")
            cid = params.get("channelId") if isinstance(params, dict) else None
            ch = self._channels.get(cid) if isinstance(cid, str) else None
            if ch is None:
                raise BhmsError("INVALID_ARGUMENT", f"no active realtime channel {cid!r}", field="channelId")
            if ch.principal_id != p.id and not p.admin:
                raise BhmsError("UNAUTHORIZED", "cannot inspect another principal's realtime channel")
            return {"stats": ch.stats()}

        async def _close(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            cid = params.get("channelId") if isinstance(params, dict) else None
            if not isinstance(cid, str) or not cid:
                raise BhmsError("INVALID_ARGUMENT", "channelId is required", field="channelId")
            return {"closed": self.close_channel(p.id, cid, is_admin=p.admin)}

        async def _rearm(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not isinstance(params, dict) or not isinstance(params.get("deviceId"), str):
                raise BhmsError("INVALID_ARGUMENT", "deviceId is required", field="deviceId")
            did = params["deviceId"]
            if not (p.admin or p.can_stop(did)):
                raise BhmsError("UNAUTHORIZED", f"re-arming {did} requires admin or stop:{did} scope")
            if params.get("confirmSafe") is not True:
                raise BhmsError("PRECONDITION_FAILED", "re-arming requires confirmSafe=true after physical inspection",
                                field="confirmSafe", may_have_acted=False)
            return self.rearm_device(did)

        server.extension(
            REALTIME_EXT_KEY,
            self.capability,
            {
                f"{REALTIME_EXT_ID}/channels/list": _list,
                f"{REALTIME_EXT_ID}/channels/open": _open,
                f"{REALTIME_EXT_ID}/channels/setpoint": _setpoint,
                f"{REALTIME_EXT_ID}/channels/stats": _stats,
                f"{REALTIME_EXT_ID}/channels/close": _close,
                f"{REALTIME_EXT_ID}/rearm": _rearm,
            },
        )


__all__ = [
    "CLOCK_DOMAINS",
    "FAILSAFE_ACTIONS",
    "REALTIME_EXT_ID",
    "REALTIME_EXT_KEY",
    "RealtimeChannelSpec",
    "RealtimeExtension",
    "SafetyBarrier",
    "decode_rt_frame",
    "encode_rt_frame",
]
