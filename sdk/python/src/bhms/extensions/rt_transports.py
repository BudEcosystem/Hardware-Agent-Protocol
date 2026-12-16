"""Hard Real-Time Binary Transports for BHMS ``io.bhms/realtime.v1``.

Provides three zero-fsync, low-jitter binary transports complementing JSON-RPC:
1. ``ws-binary`` (BHRT v1 multiplexed over an authenticated WebSocket connection)
2. ``udp-bhrt`` (BHRT v2 PROFIsafe-style black-channel UDP with CRC32C + HMAC-SHA256-128)
3. ``unix-shm`` (Lock-free POSIX shared-memory SPSC ring matching C11 ``BHMS_RT_SHM_V1``)

All transports preserve BHMS's authority model: channels are opened, leased, fenced,
stopped, and re-armed over the authenticated BHMS control plane, while high-rate
setpoints (200-1,000+ Hz) flow over binary frames or lock-free shared memory.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import math
import mmap
import os
import secrets
import struct
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# BHRT v1 (ws-binary / local): [magic="BR"][ver=1][flags][seq:u64][fence:u64][exec:u64][cid_len:u8][n:u8][cid][f64*n]
# BHRT v2 (udp-bhrt authenticated): [magic="BR"][ver=2][flags][seq:u64][fence:u64][exec:u64][cid_len:u8][n:u8][cid][f64*n][crc32c:u32][hmac16:16B]
RT_MAGIC = b"BR"
RT_VER_V1 = 1
RT_VER_V2 = 2
RT_FLAG_ACK = 0x01
RT_FLAG_ACK_REQ = 0x02
RT_FLAG_CLAMPED = 0x04
RT_FLAG_FAILSAFE = 0x08

# BHMS_RT_SHM_V1 exact C11 layout (sdk/c/include/bhms_rt.h)
SHM_MAGIC = b"BRSH"
SHM_VERSION = 1
SHM_HEADER_SIZE = 512
SHM_SLOT_SIZE = 128
SHM_MAX_AXES = 8

SHM_STATES = {
    0: "idle",
    1: "pre_arm",
    2: "armed",
    3: "failsafe",
    4: "stop_latched",
}
SHM_REJECTS = {
    0: "ok",
    1: "bad_crc",
    2: "stale_fence",
    3: "bad_seq",
    4: "non_finite",
    5: "out_of_range",
    6: "stop_latched",
    7: "expired_age",
    8: "bad_axes",
}


# --------------------------------------------------------------------------- CRC32C (Castagnoli)

def _build_crc32c_table() -> tuple[int, ...]:
    tbl: list[int] = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0x82F63B78 if (c & 1) else (c >> 1)
        tbl.append(c)
    return tuple(tbl)


_CRC32C_TABLE = _build_crc32c_table()


def crc32c(data: bytes | bytearray | memoryview) -> int:
    """Bit-exact Castagnoli CRC32C matching ``bhms_rt_crc32c`` in ``sdk/c/src/bhms_rt_ring.c``."""
    crc = 0xFFFFFFFF
    tbl = _CRC32C_TABLE
    for b in data:
        crc = tbl[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


# --------------------------------------------------------------------------- BHRT v2 (Authenticated Black-Channel UDP)

def encode_rt_frame_v2(
    channel_id: str,
    sequence: int,
    fence: int,
    values: list[float] | tuple[float, ...],
    session_key: bytes,
    *,
    execute_at_ns: int = 0,
    flags: int = 0,
) -> bytes:
    """Pack a PROFIsafe-style authenticated BHRT v2 frame (CRC32C + 16-byte HMAC-SHA256)."""
    if len(session_key) < 16:
        raise ValueError("session_key must be at least 16 bytes")
    cid_b = channel_id.encode("ascii")
    if not 1 <= len(cid_b) <= 255:
        raise ValueError("channel_id must be 1..255 ASCII bytes")
    if len(values) > 64:
        raise ValueError("at most 64 float64 values per BHRT v2 frame")
    hdr = struct.pack(
        ">2sBBQQQBB",
        RT_MAGIC, RT_VER_V2, flags & 0xFF, sequence, fence, execute_at_ns, len(cid_b), len(values),
    )
    body = struct.pack(f">{len(values)}d", *(float(v) for v in values)) if values else b""
    core = hdr + cid_b + body
    crc = struct.pack(">I", crc32c(core))
    tag = hmac.new(session_key, core + crc, hashlib.sha256).digest()[:16]
    return core + crc + tag


def decode_rt_frame_v2(
    frame: bytes,
    key_lookup: Callable[[str], bytes | None],
) -> tuple[str, int, int, int, int, tuple[float, ...]]:
    """Verify CRC32C + constant-time HMAC-SHA256-128 and unpack a BHRT v2 frame."""
    if len(frame) < 50 or frame[:2] != RT_MAGIC:
        raise ValueError("invalid BHRT v2 frame header")
    _, ver, flags, seq, fence, exec_at_ns, cid_len, n_vals = struct.unpack_from(">2sBBQQQBB", frame, 0)
    if ver != RT_VER_V2:
        raise ValueError(f"expected BHRT v2, got version {ver}")
    core_len = 30 + cid_len + 8 * n_vals
    if len(frame) != core_len + 20:
        raise ValueError(f"BHRT v2 length {len(frame)} != expected {core_len + 20}")
    cid = frame[30 : 30 + cid_len].decode("ascii")
    expected_crc = struct.unpack_from(">I", frame, core_len)[0]
    if crc32c(frame[:core_len]) != expected_crc:
        raise ValueError("BHRT v2 CRC32C mismatch")
    key = key_lookup(cid)
    if key is None:
        raise PermissionError(f"unknown or unauthenticated channel {cid!r}")
    rx_tag = frame[core_len + 4 : core_len + 20]
    calc_tag = hmac.new(key, frame[: core_len + 4], hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(rx_tag, calc_tag):
        raise PermissionError("BHRT v2 HMAC authentication failed")
    vals = struct.unpack_from(f">{n_vals}d", frame, 30 + cid_len) if n_vals else ()
    return cid, seq, fence, exec_at_ns, flags, vals


# --------------------------------------------------------------------------- UDP BHRT Endpoint & Client

class _UdpServerProto(asyncio.DatagramProtocol):
    def __init__(self, endpoint: UdpRealtimeEndpoint) -> None:
        self._ep = endpoint
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self._ep._on_datagram(data, addr)


class UdpRealtimeEndpoint:
    """Asyncio UDP listener accepting authenticated BHRT v2 setpoints for ``RealtimeExtension``."""

    def __init__(self, rt_ext: Any, *, host: str = "127.0.0.1", port: int = 0) -> None:
        self._rt = rt_ext
        self._host = host
        self._port = port
        self._transport: asyncio.DatagramTransport | None = None
        self._keys: dict[str, bytes] = {}
        self.rx_ok: int = 0
        self.rx_bad: int = 0

    @property
    def address(self) -> tuple[str, int]:
        if self._transport is None:
            return (self._host, self._port)
        sockname = self._transport.get_extra_info("sockname")
        return (str(sockname[0]), int(sockname[1]))

    async def start(self) -> tuple[str, int]:
        if self._transport is not None:
            return self.address
        loop = asyncio.get_running_loop()
        transport, _proto = await loop.create_datagram_endpoint(
            lambda: _UdpServerProto(self),
            local_addr=(self._host, self._port),
        )
        self._transport = transport
        return self.address

    def register_key(self, channel_id: str) -> str:
        key = secrets.token_bytes(32)
        self._keys[channel_id] = key
        return base64.urlsafe_b64encode(key).decode("ascii")

    def unregister_key(self, channel_id: str) -> None:
        self._keys.pop(channel_id, None)

    def _on_datagram(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            cid, seq, fence, exec_at_ns, flags, vals = decode_rt_frame_v2(data, self._keys.get)
        except Exception:
            self.rx_bad += 1
            return
        self.rx_ok += 1
        asyncio.get_running_loop().create_task(self._dispatch(cid, seq, fence, exec_at_ns, flags, vals, addr))

    async def _dispatch(
        self,
        cid: str,
        seq: int,
        fence: int,
        exec_at_ns: int,
        flags: int,
        vals: tuple[float, ...],
        addr: tuple[str, int],
    ) -> None:
        ch = self._rt._channels.get(cid)
        if ch is None:
            self.rx_bad += 1
            return
        fields = ch.spec.fields
        if len(vals) != len(fields):
            ch.rejected_frames += 1
            self.rx_bad += 1
            return
        sp = {fields[i]: vals[i] for i in range(len(fields))}
        try:
            res = await self._rt.push_setpoint(
                principal_id=ch.principal_id,
                channel_id=cid,
                setpoint=sp,
                sequence=seq,
                fence=fence,
                execute_at_ns=exec_at_ns or None,
            )
            if (flags & RT_FLAG_ACK_REQ) and self._transport is not None:
                key = self._keys.get(cid)
                if key is not None:
                    ack_flags = RT_FLAG_ACK | (RT_FLAG_CLAMPED if res.get("clamped") else 0)
                    ack = encode_rt_frame_v2(cid, res["sequence"], fence, (), key, execute_at_ns=res.get("monotonicNs", 0), flags=ack_flags)
                    self._transport.sendto(ack, addr)
        except Exception:
            self.rx_bad += 1

    def close(self) -> None:
        self._keys.clear()
        if self._transport is not None:
            self._transport.close()
            self._transport = None


class _UdpClientProto(asyncio.DatagramProtocol):
    def __init__(self, key: bytes) -> None:
        self._key = key
        self._pending: dict[int, asyncio.Future[tuple[int, int]]] = {}
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, _addr: tuple[str, int]) -> None:
        try:
            _cid, seq, _fence, mono_ns, flags, _vals = decode_rt_frame_v2(data, lambda _: self._key)
        except Exception:
            return
        fut = self._pending.pop(seq, None)
        if fut is not None and not fut.done():
            fut.set_result((flags, mono_ns))


class UdpRealtimeClient:
    """Low-jitter client sender for authenticated BHRT v2 UDP real-time channels."""

    def __init__(self, host: str, port: int, channel_id: str, fence: int, session_key_b64: str) -> None:
        self._host = host
        self._port = port
        self.channel_id = channel_id
        self.fence = fence
        self._key = base64.urlsafe_b64decode(session_key_b64.encode("ascii"))
        self._transport: asyncio.DatagramTransport | None = None
        self._proto: _UdpClientProto | None = None
        self._seq = 0

    async def connect(self) -> None:
        loop = asyncio.get_running_loop()
        transport, proto = await loop.create_datagram_endpoint(
            lambda: _UdpClientProto(self._key),
            remote_addr=(self._host, self._port),
        )
        self._transport = transport
        self._proto = proto

    def send_nowait(self, values: list[float] | tuple[float, ...], *, execute_at_ns: int = 0) -> int:
        if self._transport is None:
            raise RuntimeError("UdpRealtimeClient is not connected")
        self._seq += 1
        pkt = encode_rt_frame_v2(self.channel_id, self._seq, self.fence, values, self._key, execute_at_ns=execute_at_ns)
        self._transport.sendto(pkt)
        return self._seq

    async def send_ack(self, values: list[float] | tuple[float, ...], *, timeout_s: float = 0.05) -> dict[str, Any]:
        if self._transport is None or self._proto is None:
            raise RuntimeError("UdpRealtimeClient is not connected")
        self._seq += 1
        seq = self._seq
        fut: asyncio.Future[tuple[int, int]] = asyncio.get_running_loop().create_future()
        self._proto._pending[seq] = fut
        pkt = encode_rt_frame_v2(
            self.channel_id, seq, self.fence, values, self._key, flags=RT_FLAG_ACK_REQ,
        )
        self._transport.sendto(pkt)
        try:
            flags, mono_ns = await asyncio.wait_for(fut, timeout=timeout_s)
            return {"sequence": seq, "acked": True, "clamped": bool(flags & RT_FLAG_CLAMPED), "monotonicNs": mono_ns}
        finally:
            self._proto._pending.pop(seq, None)

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None
            self._proto = None


# --------------------------------------------------------------------------- Zero-Copy POSIX SHM Ring (BHMS_RT_SHM_V1)

@dataclass
class ShmRtTelemetry:
    state: str
    last_reject: str
    write_idx: int
    read_idx: int
    expected_fence: int
    stop_latched: bool
    ticks_total: int
    applied_count: int
    clamped_count: int
    rejected_count: int
    failsafe_trips: int
    deadline_misses: int
    last_tick_ns: int
    last_cmd_ns: int
    last_applied_seq: int
    last_failsafe_ns: int
    jitter_p50_ns: int
    jitter_p99_ns: int
    jitter_max_ns: int
    last_output: tuple[float, ...]

    def wire(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "lastReject": self.last_reject,
            "writeIdx": self.write_idx,
            "readIdx": self.read_idx,
            "expectedFence": self.expected_fence,
            "stopLatched": self.stop_latched,
            "ticksTotal": self.ticks_total,
            "appliedCount": self.applied_count,
            "clampedCount": self.clamped_count,
            "rejectedCount": self.rejected_count,
            "failsafeTrips": self.failsafe_trips,
            "deadlineMisses": self.deadline_misses,
            "lastTickNs": self.last_tick_ns,
            "lastCmdNs": self.last_cmd_ns,
            "lastAppliedSeq": self.last_applied_seq,
            "lastFailsafeNs": self.last_failsafe_ns,
            "jitterP50Us": round(self.jitter_p50_ns / 1000.0, 2),
            "jitterP99Us": round(self.jitter_p99_ns / 1000.0, 2),
            "jitterMaxUs": round(self.jitter_max_ns / 1000.0, 2),
            "lastOutput": list(self.last_output),
        }


class ShmRealtimeRing:
    """Zero-copy Python interface to the C11 ``BHMS_RT_SHM_V1`` lock-free SPSC shared-memory ring.

    Byte-for-byte compatible with ``sdk/c/include/bhms_rt.h`` and ``bhms_rt_daemon``.
    """

    def __init__(self, path: str | Path, fd: int, mm: mmap.mmap, *, owns_file: bool = False) -> None:
        self.path = Path(path)
        self._fd = fd
        self._mm = mm
        self._owns_file = owns_file
        magic, ver, cap, slot_bytes, n_axes = struct.unpack_from("<4sIIII", mm, 0)
        if magic != SHM_MAGIC or ver != SHM_VERSION or slot_bytes != SHM_SLOT_SIZE:
            self.close()
            raise ValueError(f"invalid BHMS_RT_SHM_V1 header in {path}")
        self.capacity = cap
        self.n_axes = n_axes
        self._mask = cap - 1
        self._seq = 0

    @classmethod
    def create(
        cls,
        path: str | Path | None = None,
        *,
        n_axes: int,
        rate_hz: float = 1000.0,
        deadman_ms: int = 50,
        pre_arm_min_frames: int = 3,
        pre_arm_duration_ms: int = 10,
        max_cmd_age_ms: int = 0,
        capacity: int = 256,
        initial_fence: int = 1,
        barrier_mode: str = "clamp",
        min_bounds: list[float | None] | tuple[float | None, ...] = (),
        max_bounds: list[float | None] | tuple[float | None, ...] = (),
        failsafe_values: list[float] | tuple[float, ...] = (),
        norm_axes_mask: int = 0,
        max_l2_norm: float = 0.0,
    ) -> ShmRealtimeRing:
        if capacity < 2 or (capacity & (capacity - 1)) != 0:
            raise ValueError("capacity must be a power of 2 >= 2")
        if not 1 <= n_axes <= SHM_MAX_AXES:
            raise ValueError(f"n_axes must be 1..{SHM_MAX_AXES}")
        owns_file = path is None
        if path is None:
            fd, tmp = tempfile.mkstemp(prefix="bhms_rt_", suffix=".shm")
            os.fchmod(fd, 0o600)
            p = Path(tmp)
        else:
            p = Path(path)
            fd = os.open(str(p), os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        total = SHM_HEADER_SIZE + capacity * SHM_SLOT_SIZE
        os.ftruncate(fd, total)
        mm = mmap.mmap(fd, total, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        mm[:] = b"\x00" * total

        period_ns = max(100_000, int(1_000_000_000 / rate_hz))
        deadman_ns = max(1_000_000, int(deadman_ms) * 1_000_000)
        pre_arm_ns = max(0, int(pre_arm_duration_ms) * 1_000_000)
        max_age_ns = max(0, int(max_cmd_age_ms) * 1_000_000)
        b_mode = 1 if barrier_mode == "reject" else 0

        # Cache line 0 (offset 0..63)
        struct.pack_into(
            "<4sIIIIIQQQQII", mm, 0,
            SHM_MAGIC, SHM_VERSION, capacity, SHM_SLOT_SIZE, n_axes, pre_arm_min_frames,
            period_ns, deadman_ns, pre_arm_ns, max_age_ns, b_mode, 0,
        )
        # Cache line 1 (offset 64..127)
        struct.pack_into("<QQQIIIId", mm, 64, 0, 0, initial_fence, 0, 0, 0, norm_axes_mask, float(max_l2_norm))
        # Cache line 2: rt_state = PRE_ARM (1)
        struct.pack_into("<QII", mm, 128, 0, 1, 0)

        # Cache lines 4..7 (offset 256..511): min_bounds, max_bounds, failsafe_values, last_output
        mins = [math.nan] * SHM_MAX_AXES
        maxs = [math.nan] * SHM_MAX_AXES
        fs = [0.0] * SHM_MAX_AXES
        for i in range(n_axes):
            if i < len(min_bounds) and min_bounds[i] is not None:
                mins[i] = float(min_bounds[i])
            if i < len(max_bounds) and max_bounds[i] is not None:
                maxs[i] = float(max_bounds[i])
            if i < len(failsafe_values):
                fs[i] = float(failsafe_values[i])
        struct.pack_into("<8d", mm, 256, *mins)
        struct.pack_into("<8d", mm, 320, *maxs)
        struct.pack_into("<8d", mm, 384, *fs)
        struct.pack_into("<8d", mm, 448, *fs)
        return cls(p, fd, mm, owns_file=owns_file)

    @classmethod
    def attach(cls, path: str | Path) -> ShmRealtimeRing:
        p = Path(path)
        fd = os.open(str(p), os.O_RDWR)
        size = os.fstat(fd).st_size
        mm = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        return cls(p, fd, mm, owns_file=False)

    def push(
        self,
        values: list[float] | tuple[float, ...],
        *,
        fence: int,
        sequence: int | None = None,
        execute_at_ns: int = 0,
        flags: int = 0,
        sent_mono_ns: int | None = None,
    ) -> bool:
        """Lock-free single-producer push into ``BHMS_RT_SHM_V1`` ring."""
        if len(values) != self.n_axes:
            raise ValueError(f"expected {self.n_axes} axis values, got {len(values)}")
        w = struct.unpack_from("<Q", self._mm, 64)[0]
        r = struct.unpack_from("<Q", self._mm, 128)[0]
        if (w - r) >= self.capacity:
            return False
        if sequence is None:
            self._seq += 1
            seq = self._seq
        else:
            seq = int(sequence)
            self._seq = max(self._seq, seq)
        now_m = time.monotonic_ns() if sent_mono_ns is None else int(sent_mono_ns)
        padded = [0.0] * SHM_MAX_AXES
        for i, v in enumerate(values):
            padded[i] = float(v)
        hdr_part = struct.pack("<QQQQII", seq, int(fence), now_m, int(execute_at_ns), int(flags), self.n_axes)
        vals_part = struct.pack("<8d", *padded)
        crc = crc32c(hdr_part + vals_part)
        slot_off = SHM_HEADER_SIZE + (w & self._mask) * SHM_SLOT_SIZE
        struct.pack_into("<QQQQIIII8d", self._mm, slot_off, seq, int(fence), now_m, int(execute_at_ns),
                         int(flags), self.n_axes, crc, 0, *padded)
        struct.pack_into("<Q", self._mm, 72, now_m)
        struct.pack_into("<Q", self._mm, 64, w + 1)
        return True

    def set_fence(self, fence: int) -> None:
        struct.pack_into("<Q", self._mm, 80, int(fence))

    def latch_stop(self) -> None:
        struct.pack_into("<I", self._mm, 88, 1)

    def rearm(self) -> None:
        struct.pack_into("<I", self._mm, 88, 0)
        cur = struct.unpack_from("<I", self._mm, 92)[0]
        struct.pack_into("<I", self._mm, 92, (cur + 1) & 0xFFFFFFFF)

    def request_shutdown(self) -> None:
        struct.pack_into("<I", self._mm, 96, 1)

    def telemetry(self) -> ShmRtTelemetry:
        w, _hb, exp_fence, stop_flag = struct.unpack_from("<QQQI", self._mm, 64)
        r, state_i, rej_i, ticks, applied, clamped, rej_cnt, fs_trips, misses = struct.unpack_from(
            "<QIIQQQQQQ", self._mm, 128,
        )
        last_tick, last_cmd, last_seq, last_fs, p50, p99, jmax = struct.unpack_from("<QQQQQQQ", self._mm, 192)
        out_all = struct.unpack_from("<8d", self._mm, 448)
        return ShmRtTelemetry(
            state=SHM_STATES.get(state_i, f"unknown({state_i})"),
            last_reject=SHM_REJECTS.get(rej_i, f"unknown({rej_i})"),
            write_idx=w,
            read_idx=r,
            expected_fence=exp_fence,
            stop_latched=bool(stop_flag),
            ticks_total=ticks,
            applied_count=applied,
            clamped_count=clamped,
            rejected_count=rej_cnt,
            failsafe_trips=fs_trips,
            deadline_misses=misses,
            last_tick_ns=last_tick,
            last_cmd_ns=last_cmd,
            last_applied_seq=last_seq,
            last_failsafe_ns=last_fs,
            jitter_p50_ns=p50,
            jitter_p99_ns=p99,
            jitter_max_ns=jmax,
            last_output=tuple(out_all[: self.n_axes]),
        )

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._mm.close()
        if self._fd >= 0:
            with contextlib.suppress(OSError):
                os.close(self._fd)
            self._fd = -1
        if self._owns_file:
            with contextlib.suppress(OSError):
                self.path.unlink(missing_ok=True)


__all__ = [
    "RT_FLAG_ACK",
    "RT_FLAG_ACK_REQ",
    "RT_FLAG_CLAMPED",
    "RT_FLAG_FAILSAFE",
    "RT_MAGIC",
    "RT_VER_V1",
    "RT_VER_V2",
    "SHM_HEADER_SIZE",
    "SHM_MAGIC",
    "SHM_MAX_AXES",
    "SHM_SLOT_SIZE",
    "SHM_VERSION",
    "ShmRealtimeRing",
    "ShmRtTelemetry",
    "UdpRealtimeClient",
    "UdpRealtimeEndpoint",
    "crc32c",
    "decode_rt_frame_v2",
    "encode_rt_frame_v2",
]
