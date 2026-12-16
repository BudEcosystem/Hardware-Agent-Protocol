"""Binary blobs and flow-controlled bidirectional frame streams (spec/bhms/16-streams-and-blobs.md, v0.3/v0.4)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import mmap
import os
import secrets
import socket
import struct
import tempfile
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import iso, now_ns

DELIVERIES = ("inline-base64", "blob-ref", "ws-binary", "http-octet", "http-chunked", "unix-shm")
DROP_POLICIES = ("drop-oldest", "drop-newest", "block-producer")
DIRECTIONS = ("source", "sink", "duplex")


@dataclass
class _BlobEntry:
    descriptor: dict[str, Any]
    data: bytes | None
    expires_mono_ns: int | None
    creator: str | None = None
    pin_count: int = 0
    spill_path: Path | None = None
    byte_length: int = 0


class BlobStore:
    """Bounded binary blob store with SHA-256 integrity, creator ownership, TTL/LRU eviction,
    playback refcount pinning, and optional disk spillover for large media payloads."""

    def __init__(self, *, max_bytes: int = 64 * 1024 * 1024, max_blobs: int = 1024,
                 default_ttl_ms: int | None = 300_000, max_blob_bytes: int = 16 * 1024 * 1024,
                 spill_dir: str | os.PathLike[str] | None = None,
                 spill_threshold_bytes: int = 2 * 1024 * 1024) -> None:
        self.max_bytes = max_bytes
        self.max_blobs = max_blobs
        self.default_ttl_ms = default_ttl_ms
        self.max_blob_bytes = max_blob_bytes
        self.spill_dir = Path(spill_dir) if spill_dir is not None else None
        self.spill_threshold_bytes = spill_threshold_bytes
        self._items: OrderedDict[str, _BlobEntry] = OrderedDict()
        self._total_bytes = 0

    def _evict_expired(self) -> None:
        now_m = time.monotonic_ns()
        expired = [
            bid for bid, ent in self._items.items()
            if ent.pin_count <= 0 and ent.expires_mono_ns is not None and now_m >= ent.expires_mono_ns
        ]
        for bid in expired:
            self._remove(bid)

    def _remove(self, blob_id: str) -> bool:
        ent = self._items.pop(blob_id, None)
        if ent is None:
            return False
        self._total_bytes = max(0, self._total_bytes - ent.byte_length)
        if ent.spill_path is not None:
            with contextlib.suppress(OSError):
                ent.spill_path.unlink(missing_ok=True)
        return True

    def _evict_one_unpinned(self) -> bool:
        for bid, ent in list(self._items.items()):
            if ent.pin_count <= 0:
                return self._remove(bid)
        return False

    def write(self, data: bytes, media_type: str, *, ttl_ms: int | None = None,
              creator: str | None = None) -> dict[str, Any]:
        self._evict_expired()
        n = len(data)
        if n > self.max_blob_bytes:
            raise BhmsError("OUT_OF_RANGE", f"blob size {n} exceeds maximum {self.max_blob_bytes}",
                            field="dataBase64", bound={"maximum": self.max_blob_bytes},
                            hint="split or downsample the payload before uploading")
        if n > self.max_bytes:
            raise BhmsError("OUT_OF_RANGE", f"blob size {n} exceeds store limit {self.max_bytes}",
                            field="dataBase64", bound={"maximum": self.max_bytes},
                            hint="reduce blob size")
        while self._items and (len(self._items) >= self.max_blobs or self._total_bytes + n > self.max_bytes):
            if not self._evict_one_unpinned():
                raise BhmsError("BUSY", "blob store full of pinned blobs", field="dataBase64",
                                retry="backoff", hint="release active playback pins or delete blobs")
        blob_id = f"blob-{secrets.token_hex(12)}"
        created_ns = now_ns()
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        effective_ttl = ttl_ms if ttl_ms is not None else self.default_ttl_ms
        desc: dict[str, Any] = {
            "blobId": blob_id,
            "mediaType": media_type,
            "byteLength": n,
            "digest": digest,
            "createdAt": iso(created_ns),
        }
        exp_mono: int | None = None
        if effective_ttl is not None:
            desc["expiresAt"] = iso(created_ns + effective_ttl * 1_000_000)
            exp_mono = time.monotonic_ns() + effective_ttl * 1_000_000

        spill_path: Path | None = None
        mem_data: bytes | None = bytes(data)
        if self.spill_dir is not None and n >= self.spill_threshold_bytes:
            self.spill_dir.mkdir(parents=True, exist_ok=True)
            spill_path = self.spill_dir / f"{blob_id}.bin"
            spill_path.write_bytes(data)
            mem_data = None
        self._items[blob_id] = _BlobEntry(
            desc, mem_data, exp_mono, creator=creator, pin_count=0, spill_path=spill_path, byte_length=n
        )
        self._total_bytes += n
        return dict(desc)

    def creator_of(self, blob_id: str) -> str | None:
        self._evict_expired()
        ent = self._items.get(blob_id)
        return ent.creator if ent is not None else None

    def exists(self, blob_id: str) -> bool:
        self._evict_expired()
        return blob_id in self._items

    def pin(self, blob_id: str) -> bool:
        """Increment playback refcount so active display/media blobs cannot be evicted."""
        self._evict_expired()
        ent = self._items.get(blob_id)
        if ent is None:
            return False
        ent.pin_count += 1
        return True

    def unpin(self, blob_id: str) -> bool:
        ent = self._items.get(blob_id)
        if ent is None:
            return False
        ent.pin_count = max(0, ent.pin_count - 1)
        return True

    def read(self, blob_id: str, *, offset: int | None = None, length: int | None = None) -> tuple[dict[str, Any], bytes]:
        self._evict_expired()
        ent = self._items.get(blob_id)
        if ent is None:
            raise BhmsError("INVALID_ARGUMENT", f"no blob {blob_id!r} (missing or expired)", field="blobId",
                            hint="upload or re-capture the blob before reading")
        self._items.move_to_end(blob_id)
        start = offset or 0
        if start > ent.byte_length:
            raise BhmsError("OUT_OF_RANGE", f"offset {start} exceeds blob byteLength {ent.byte_length}",
                            field="offset", bound={"maximum": ent.byte_length},
                            hint="request a slice within byteLength")
        if ent.data is not None:
            chunk = ent.data[start:start + length] if length is not None else ent.data[start:]
        else:
            assert ent.spill_path is not None
            with ent.spill_path.open("rb") as fh:
                fh.seek(start)
                chunk = fh.read(length) if length is not None else fh.read()
        return dict(ent.descriptor), chunk

    def delete(self, blob_id: str, *, principal_id: str | None = None, is_admin: bool = True) -> bool:
        self._evict_expired()
        ent = self._items.get(blob_id)
        if ent is None:
            return False
        if not is_admin and ent.creator is not None and ent.creator != principal_id:
            raise BhmsError("UNAUTHORIZED", f"blob {blob_id!r} belongs to another principal",
                            hint="only the blob creator or an admin principal may delete it (BHMS-STR-004)")
        return self._remove(blob_id)

    def close(self) -> None:
        for bid in list(self._items):
            self._remove(bid)

    @property
    def capability(self) -> dict[str, Any]:
        return {
            "maxBytes": self.max_blob_bytes,
            **({"defaultTtlMs": self.default_ttl_ms} if self.default_ttl_ms is not None else {}),
        }


# --------------------------------------------------------------------------- zero-copy memfd + SCM_RIGHTS

_SHM_HEADER_BYTES = 32  # [magic:4][ver:4][write_seq:8][read_seq:8][data_size:8]
_SHM_MAGIC = b"BSHM"


class ShmRing:
    """Synchronized circular byte buffer backed by ``os.memfd_create`` (falling back to an unlinked temp file).

    Bytes ``0..32`` hold a metadata header ``(magic, version, write_seq, read_seq, data_size)`` so concurrent
    readers can detect wraparound / tearing cleanly.
    """

    def __init__(self, size: int = 1024 * 1024, *, name: str = "bhms-shm") -> None:
        self.data_size = max(4096, size)
        self.size = self.data_size + _SHM_HEADER_BYTES
        try:
            fd = os.memfd_create(name, getattr(os, "MFD_CLOEXEC", 0))
            os.ftruncate(fd, self.size)
            self.fd = fd
            self._tmp = None
        except (AttributeError, OSError):
            tmp = tempfile.TemporaryFile()
            os.ftruncate(tmp.fileno(), self.size)
            self._tmp = tmp
            self.fd = tmp.fileno()
        self.buf = mmap.mmap(self.fd, self.size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        self._write_pos = 0
        self._write_seq = 0
        self._read_seq = 0
        struct.pack_into("<4sIQQQ", self.buf, 0, _SHM_MAGIC, 1, 0, 0, self.data_size)

    def write_frame(self, payload: bytes) -> int:
        n = len(payload)
        if n > self.data_size:
            raise ValueError(f"frame ({n} B) exceeds SHM ring capacity ({self.data_size} B)")
        if self._write_pos + n > self.data_size:
            self._write_pos = 0
        offset = _SHM_HEADER_BYTES + self._write_pos
        self.buf[offset:offset + n] = payload
        self._write_pos += n
        self._write_seq += 1
        struct.pack_into("<Q", self.buf, 8, self._write_seq)
        return offset

    def read_slice(self, offset: int, length: int) -> bytes:
        seq_before = struct.unpack_from("<Q", self.buf, 8)[0]
        raw = bytes(self.buf[offset:offset + length])
        self._read_seq = seq_before
        struct.pack_into("<Q", self.buf, 16, self._read_seq)
        return raw

    @property
    def write_seq(self) -> int:
        return struct.unpack_from("<Q", self.buf, 8)[0]

    @property
    def read_seq(self) -> int:
        return struct.unpack_from("<Q", self.buf, 16)[0]

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.buf.close()
        if self._tmp is not None:
            with contextlib.suppress(Exception):
                self._tmp.close()
            self._tmp = None
        elif self.fd >= 0:
            with contextlib.suppress(OSError):
                os.close(self.fd)
            self.fd = -1


def send_shm_fd(sock: socket.socket, fd: int, metadata: dict[str, Any]) -> None:
    """Pass a shared-memory ``memfd`` descriptor with JSON metadata over a Unix domain socket (``SCM_RIGHTS``)."""
    payload = json.dumps(metadata, separators=(",", ":")).encode("utf-8")
    sock.sendmsg([payload], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("i", fd))])


def recv_shm_fd(sock: socket.socket, *, max_meta_bytes: int = 4096) -> tuple[int, dict[str, Any]]:
    """Receive an ``SCM_RIGHTS`` descriptor + JSON metadata from a Unix domain socket."""
    fds: list[int] = []
    msg, ancdata, _flags, _addr = sock.recvmsg(max_meta_bytes, socket.CMSG_SPACE(struct.calcsize("i")))
    for cmsg_level, cmsg_type, cmsg_data in ancdata:
        if cmsg_level == socket.SOL_SOCKET and cmsg_type == socket.SCM_RIGHTS:
            count = len(cmsg_data) // struct.calcsize("i")
            fds.extend(struct.unpack(f"{count}i", cmsg_data[:count * struct.calcsize("i")]))
    if not fds:
        raise OSError("no SCM_RIGHTS descriptor received")
    meta = json.loads(msg.decode("utf-8")) if msg else {}
    return fds[0], meta


# --------------------------------------------------------------------------- stream manager

FrameCallback = Callable[[dict[str, Any], bytes], Awaitable[None] | None]
SinkConsumer = Callable[[dict[str, Any], bytes], Awaitable[None] | None]
SinkStopHook = Callable[[str, str], Awaitable[None] | None]


@dataclass
class _OpenStream:
    stream_id: str
    device_id: str
    source: str
    delivery: str
    drop_policy: str
    max_buffered: int
    media_type: str | None
    direction: str = "source"
    principal_id: str | None = None
    lease_id: str | None = None
    on_lease_loss: str = "blank"
    buffer: deque[tuple[dict[str, Any], bytes]] = field(default_factory=deque)
    wake: asyncio.Condition = field(default_factory=asyncio.Condition)
    produced: int = 0
    delivered: int = 0
    dropped: int = 0
    closed: bool = False
    shm: ShmRing | None = None
    on_frame: FrameCallback | None = None
    disconnect: asyncio.Task[None] | None = None
    binary_session: Any = None
    sink_consumer: SinkConsumer | None = None
    stop_hook: SinkStopHook | None = None
    underruns: int = 0

    def descriptor(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "streamId": self.stream_id,
            "deviceId": self.device_id,
            "source": self.source,
            "delivery": self.delivery,
            "dropPolicy": self.drop_policy,
            "maxBuffered": self.max_buffered,
        }
        if self.direction != "source":
            out["direction"] = self.direction
        if self.media_type is not None:
            out["mediaType"] = self.media_type
        if self.lease_id is not None:
            out["leaseId"] = self.lease_id
        return out

    def stats(self) -> dict[str, Any]:
        return {
            "produced": self.produced,
            "delivered": self.delivered,
            "dropped": self.dropped,
            "buffered": len(self.buffer),
            "closed": self.closed,
        }

    def detailed_stats(self) -> dict[str, Any]:
        return {
            **self.stats(),
            "direction": self.direction,
            "creditsAvailable": max(0, self.max_buffered - len(self.buffer)),
            "underruns": self.underruns,
        }


@dataclass
class _StreamPipe:
    pipe_id: str
    source_device: str
    source_stream: str
    sink_device: str
    sink_stream: str
    source_stream_id: str
    sink_stream_id: str
    on_source_lost: str = "blank"
    principal_id: str | None = None
    lease_id: str | None = None
    on_close: Callable[[], Awaitable[None]] | None = None
    cleanup: asyncio.Task[None] | None = None
    frames_piped: int = 0
    bytes_piped: int = 0
    closed: bool = False
    task: asyncio.Task[None] | None = None


class StreamManager:
    """Per-stream flow-controlled bidirectional frame distributor supporting BHMS v0.3/v0.4 delivery modes,
    sink ingest, direct device-to-device piping, ws-binary callbacks, and stop/lease-loss safe blanking."""

    _CLOSED_HISTORY = 64

    def __init__(self, blobs: BlobStore, *, max_streams: int = 32, default_max_buffered: int = 16,
                 shm_ring_bytes: int = 2 * 1024 * 1024) -> None:
        self.blobs = blobs
        self.max_streams = max_streams
        self._remote_streams = 0
        self.default_max_buffered = default_max_buffered
        self.shm_ring_bytes = shm_ring_bytes
        self._streams: dict[str, _OpenStream] = {}
        self._pipes: dict[str, _StreamPipe] = {}
        self._closed_streams: OrderedDict[str, None] = OrderedDict()
        self._closed_pipes: OrderedDict[str, None] = OrderedDict()
        self._sink_handlers: dict[tuple[str, str], tuple[SinkConsumer, SinkStopHook | None]] = {}
        self._global_frame_listeners: list[FrameCallback] = []

    def register_sink(self, device_id: str, sink_name: str, consumer: SinkConsumer, *,
                      on_stop: SinkStopHook | None = None) -> None:
        """Bind a device-side sink consumer (e.g. display/projector/speaker renderer) and optional stop/blank hook."""
        self._sink_handlers[(device_id, sink_name)] = (consumer, on_stop)

    def add_frame_listener(self, cb: FrameCallback) -> None:
        """Register a listener invoked whenever a frame is emitted on any stream (e.g. notifications/stream/frame)."""
        self._global_frame_listeners.append(cb)

    @property
    def capability(self) -> dict[str, Any]:
        return {
            "maxConcurrent": self.max_streams,
            # The local ring and send_shm_fd helper need a separate descriptor channel.
            "transports": ["inline-base64", "blob-ref", "ws-binary", "http-octet"],
        }

    def _check_capacity(self) -> None:
        active = self._remote_streams + sum(1 for s in self._streams.values() if not s.closed)
        if active >= self.max_streams:
            raise BhmsError("BUSY", f"maximum active streams ({self.max_streams}) reached", field="deviceId",
                            bound=self.max_streams, retry="backoff", hint="close an idle stream and retry")

    def reserve_remote(self) -> None:
        """Charge a gateway endpoint before awaiting the upstream's opening reply."""
        self._check_capacity()
        self._remote_streams += 1

    def release_remote(self) -> None:
        self._remote_streams -= 1

    def open(self, device_id: str, source: str, *, delivery: str | None = None, max_buffered: int | None = None,
             drop_policy: str | None = None, mime_type: str | None = None,
             direction: str = "source", principal_id: str | None = None,
             lease_id: str | None = None, on_lease_loss: str = "blank",
             on_frame: FrameCallback | None = None) -> dict[str, Any]:
        self._check_capacity()
        deliv = delivery or "inline-base64"
        if deliv not in DELIVERIES:
            raise BhmsError("INVALID_ARGUMENT", f"unsupported delivery {deliv!r}", field="delivery",
                            bound=list(DELIVERIES), hint=f"use one of {', '.join(DELIVERIES)}")
        policy = drop_policy or "drop-oldest"
        if policy not in DROP_POLICIES:
            raise BhmsError("INVALID_ARGUMENT", f"unsupported dropPolicy {policy!r}", field="dropPolicy",
                            bound=list(DROP_POLICIES), hint=f"use one of {', '.join(DROP_POLICIES)}")
        if direction not in DIRECTIONS:
            raise BhmsError("INVALID_ARGUMENT", f"unsupported direction {direction!r}", field="direction",
                            bound=list(DIRECTIONS), hint=f"use one of {', '.join(DIRECTIONS)}")
        cap = max_buffered or self.default_max_buffered
        stream_id = f"str-{secrets.token_hex(10)}"
        shm = ShmRing(self.shm_ring_bytes, name=stream_id) if deliv == "unix-shm" else None
        sink_consumer: SinkConsumer | None = None
        stop_hook: SinkStopHook | None = None
        if direction in ("sink", "duplex"):
            pair = self._sink_handlers.get((device_id, source))
            if pair is not None:
                sink_consumer, stop_hook = pair
        st = _OpenStream(
            stream_id=stream_id,
            device_id=device_id,
            source=source,
            delivery=deliv,
            drop_policy=policy,
            max_buffered=cap,
            media_type=mime_type,
            direction=direction,
            principal_id=principal_id,
            lease_id=lease_id,
            on_lease_loss=on_lease_loss,
            shm=shm,
            on_frame=on_frame,
            sink_consumer=sink_consumer,
            stop_hook=stop_hook,
        )
        self._streams[stream_id] = st
        return st.descriptor()

    def get_stream(self, stream_id: str) -> _OpenStream | None:
        return self._streams.get(stream_id)

    def require_owner(self, stream_id: str, principal_id: str) -> None:
        st = self._streams.get(stream_id)
        if st is not None and st.principal_id is not None and st.principal_id != principal_id:
            raise BhmsError("UNAUTHORIZED", "stream belongs to another principal")

    def bind_binary_session(self, stream_id: str, session: Any) -> None:
        """Bind a binary WebSocket stream to its opening session."""
        self.bind_session(stream_id, session)

    def bind_session(self, stream_id: str, session: Any) -> None:
        """End this stream with the connection, including sink stop hooks."""
        st = self._streams[stream_id]
        if st.delivery == "ws-binary":
            st.binary_session = session

        async def disconnected() -> None:
            await session.wait_closed()
            await self.close(stream_id, reason="disconnect")

        st.disconnect = asyncio.create_task(disconnected())

    def get_shm(self, stream_id: str) -> ShmRing | None:
        st = self._streams.get(stream_id)
        return st.shm if st is not None else None

    async def push_sink(self, stream_id: str, payload: bytes, *, media_type: str | None = None,
                        pts_ns: int | None = None, metadata: dict[str, Any] | None = None,
                        eos: bool = False) -> dict[str, Any]:
        """Client/Producer -> Device ingest onto an open ``sink`` or ``duplex`` stream."""
        st = self._streams.get(stream_id)
        if st is None:
            raise BhmsError("INVALID_ARGUMENT", f"no stream {stream_id!r}", field="streamId",
                            hint="open a sink stream with streams/open(direction='sink') first")
        if st.direction not in ("sink", "duplex"):
            raise BhmsError("INVALID_ARGUMENT", f"stream {stream_id!r} is direction={st.direction!r}, not a sink",
                            field="streamId", hint="open the stream with direction='sink' or 'duplex'")
        if st.closed:
            raise BhmsError("STALE", f"sink stream {stream_id!r} is closed", field="streamId",
                            hint="re-open the sink stream")
        raw = bytes(payload)
        mime = media_type or st.media_type or "application/octet-stream"
        at_ns = now_ns()
        st.produced += 1
        frame: dict[str, Any] = {
            "streamId": st.stream_id,
            "deviceId": st.device_id,
            "source": st.source,
            "sequence": st.produced,
            "acquiredAt": iso(at_ns),
            "mediaType": mime,
            "byteLength": len(raw),
            "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
            "delivery": st.delivery,
            "direction": "sink",
        }
        if pts_ns is not None:
            frame["ptsNs"] = int(pts_ns)
        if metadata is not None:
            frame["metadata"] = dict(metadata)
        if eos:
            frame["eos"] = True
        if st.sink_consumer is not None:
            res = st.sink_consumer(frame, raw)
            if inspect_awaitable(res):
                await res
            st.delivered += 1
        else:
            async with st.wake:
                if len(st.buffer) >= st.max_buffered:
                    if st.drop_policy == "drop-oldest":
                        st.buffer.popleft()
                        st.dropped += 1
                    elif st.drop_policy == "drop-newest":
                        st.dropped += 1
                        return {"accepted": False, "sequence": frame["sequence"], "creditsAvailable": 0,
                                "frame": frame, "creditsRemaining": 0}
                    else:
                        while len(st.buffer) >= st.max_buffered and not st.closed:
                            await st.wake.wait()
                        if st.closed:
                            raise BhmsError("STALE", f"sink stream {stream_id!r} closed while waiting")
                st.buffer.append((frame, raw))
                st.wake.notify_all()
        if eos:
            # A sink without a driver can still drain the final frame.
            await self.close(stream_id, reason="eos")
        return {
            "accepted": True,
            "frame": frame,
            "creditsRemaining": max(0, st.max_buffered - len(st.buffer)),
            "sequence": frame["sequence"],
            "creditsAvailable": max(0, st.max_buffered - len(st.buffer)),
        }

    async def push(self, device_id: str, source: str, payload: bytes, *, media_type: str,
                   width: int | None = None, height: int | None = None,
                   pts_ns: int | None = None, metadata: dict[str, Any] | None = None) -> int:
        targets = [
            s for s in self._streams.values()
            if s.device_id == device_id and s.source == source and s.direction in ("source", "duplex") and not s.closed
        ]
        if not targets:
            return 0
        raw = bytes(payload)
        dig = "sha256:" + hashlib.sha256(raw).hexdigest()
        at = iso(now_ns())
        delivered_count = 0
        for st in targets:
            frame: dict[str, Any] | None = None
            async with st.wake:
                if st.closed:
                    continue
                st.produced += 1
                if len(st.buffer) >= st.max_buffered:
                    if st.drop_policy == "drop-oldest":
                        st.buffer.popleft()
                        st.dropped += 1
                    elif st.drop_policy == "drop-newest":
                        st.dropped += 1
                        st.wake.notify_all()
                        continue
                    else:  # block-producer
                        while len(st.buffer) >= st.max_buffered and not st.closed:
                            await st.wake.wait()
                        if st.closed:
                            continue
                frame = {
                    "streamId": st.stream_id,
                    "deviceId": device_id,
                    "source": source,
                    "sequence": st.produced,
                    "acquiredAt": at,
                    "mediaType": media_type,
                    "byteLength": len(raw),
                    "digest": dig,
                    "delivery": st.delivery,
                }
                if width is not None:
                    frame["width"] = width
                if height is not None:
                    frame["height"] = height
                if pts_ns is not None:
                    frame["ptsNs"] = int(pts_ns)
                if metadata is not None:
                    frame["metadata"] = dict(metadata)
                if st.delivery == "inline-base64":
                    frame["dataBase64"] = base64.b64encode(raw).decode("ascii")
                elif st.delivery == "blob-ref":
                    frame["blobId"] = self.blobs.write(raw, media_type, creator=st.principal_id)["blobId"]
                elif st.delivery == "unix-shm" and st.shm is not None:
                    frame["shmOffset"] = st.shm.write_frame(raw)
                st.buffer.append((frame, raw))
                delivered_count += 1
                st.wake.notify_all()
            if frame is not None:
                if st.on_frame is not None:
                    with contextlib.suppress(Exception):
                        res = st.on_frame(frame, raw)
                        if inspect_awaitable(res):
                            await res
                for cb in list(self._global_frame_listeners):
                    with contextlib.suppress(Exception):
                        res = cb(frame, raw)
                        if inspect_awaitable(res):
                            await res
        return delivered_count

    async def pipe(self, source_device: str, source_stream: str, sink_device: str, sink_stream: str, *,
                   on_source_lost: str = "blank", max_buffered: int = 8,
                   principal_id: str | None = None, lease_id: str | None = None,
                   on_close: Callable[[], Awaitable[None]] | None = None,
                   pull_source: Callable[[int], Awaitable[list[tuple[dict[str, Any], bytes]]]] | None = None,
                   push_target: Callable[[dict[str, Any], bytes], Awaitable[None]] | None = None) -> dict[str, Any]:
        """Connect a device stream source directly to a device stream sink (zero LLM/JSON-RPC data plane)."""
        pipe_id = f"pipe-{secrets.token_hex(8)}"
        src_sid = ""
        sink_sid = ""
        if pull_source is None:
            src_desc = self.open(source_device, source_stream, delivery="http-octet", max_buffered=max_buffered,
                                 drop_policy="drop-oldest", direction="source", principal_id=principal_id)
            src_sid = src_desc["streamId"]
        if push_target is None:
            try:
                sink_desc = self.open(sink_device, sink_stream, delivery="http-octet", max_buffered=max_buffered,
                                      drop_policy="drop-oldest", direction="sink", principal_id=principal_id,
                                      lease_id=lease_id)
            except Exception:
                if src_sid:
                    await self.close(src_sid)
                raise
            sink_sid = sink_desc["streamId"]

        rec = _StreamPipe(
            pipe_id=pipe_id,
            principal_id=principal_id,
            lease_id=lease_id,
            on_close=on_close,
            source_device=source_device,
            source_stream=source_stream,
            sink_device=sink_device,
            sink_stream=sink_stream,
            source_stream_id=src_sid,
            sink_stream_id=sink_sid,
            on_source_lost=on_source_lost,
        )
        self._pipes[pipe_id] = rec

        async def _pump() -> None:
            try:
                while not rec.closed:
                    if pull_source is not None:
                        batch = await pull_source(250)
                    else:
                        batch = await self.pull_raw(src_sid, max_frames=max(16, max_buffered), timeout_ms=250)
                    if not batch:
                        if src_sid:
                            st = self._streams.get(src_sid)
                            if st is None or st.closed:
                                break
                        continue
                    for hdr, raw in batch:
                        if rec.closed:
                            break
                        if push_target is not None:
                            await push_target(hdr, raw)
                        else:
                            await self.push_sink(sink_sid, raw, media_type=hdr.get("mediaType"),
                                                 pts_ns=hdr.get("ptsNs"), metadata=hdr.get("metadata"))
                        rec.frames_piped += 1
                        rec.bytes_piped += len(raw)
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
            finally:
                await asyncio.shield(self._finish_pipe(rec))

        rec.task = asyncio.create_task(_pump(), name=f"bhms-pipe-{pipe_id}")
        return self.pipe_info(pipe_id)

    def pipe_info(self, pipe_id: str) -> dict[str, Any]:
        rec = self._pipes.get(pipe_id)
        if rec is None:
            raise BhmsError("INVALID_ARGUMENT", f"no pipe {pipe_id!r}", field="pipeId")
        return {
            "pipeId": rec.pipe_id,
            "source": {"deviceId": rec.source_device, "stream": rec.source_stream},
            "sink": {"deviceId": rec.sink_device, "stream": rec.sink_stream},
            "onSourceLost": rec.on_source_lost,
            "framesPiped": rec.frames_piped,
            "bytesPiped": rec.bytes_piped,
            "closed": rec.closed,
        }

    def _finish_pipe(self, rec: _StreamPipe) -> asyncio.Task[None]:
        # A pump can be cancelled before its first tick. Give cleanup its own lifetime.
        rec.closed = True
        if rec.cleanup is None:
            async def cleanup() -> None:
                for sid in (rec.sink_stream_id, rec.source_stream_id):
                    if sid:
                        with contextlib.suppress(Exception):
                            await self.close(sid)
                try:
                    if rec.on_close is not None:
                        await rec.on_close()
                finally:
                    rec.on_close = None
                    self._closed_pipes[rec.pipe_id] = None
                    if len(self._closed_pipes) > self._CLOSED_HISTORY:
                        self._pipes.pop(self._closed_pipes.popitem(last=False)[0], None)

            rec.cleanup = asyncio.create_task(cleanup(), name=f"bhms-close-{rec.pipe_id}")
        return rec.cleanup

    def _halt_pipe(self, rec: _StreamPipe) -> None:
        if not rec.closed and rec.task is not None:
            rec.task.cancel()
        self._finish_pipe(rec)

    async def close_pipe(self, pipe_id: str, *, principal_id: str | None = None) -> bool:
        rec = self._pipes.get(pipe_id)
        if rec is None:
            return False
        if principal_id is not None and rec.principal_id is not None and principal_id != rec.principal_id:
            raise BhmsError("UNAUTHORIZED", "pipe belongs to another principal")
        self._halt_pipe(rec)
        if rec.task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await rec.task
        await asyncio.shield(self._finish_pipe(rec))
        return True

    async def pull(self, stream_id: str, *, max_frames: int = 16, timeout_ms: int = 0) -> dict[str, Any]:
        st = self._streams.get(stream_id)
        if st is None:
            raise BhmsError("INVALID_ARGUMENT", f"no stream {stream_id!r}", field="streamId",
                            hint="open a stream with streams/open first")
        async with st.wake:
            if not st.buffer and not st.closed and timeout_ms > 0:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(st.wake.wait(), timeout_ms / 1000.0)
            frames: list[dict[str, Any]] = []
            while st.buffer and len(frames) < max_frames:
                frame, _ = st.buffer.popleft()
                st.delivered += 1
                frames.append(frame)
            if frames:
                st.wake.notify_all()
            return {"frames": frames, "dropped": st.dropped, "closed": st.closed}

    async def pull_raw(self, stream_id: str, *, max_frames: int = 16, timeout_ms: int = 0) -> list[tuple[dict[str, Any], bytes]]:
        st = self._streams.get(stream_id)
        if st is None:
            raise BhmsError("INVALID_ARGUMENT", f"no stream {stream_id!r}", field="streamId",
                            hint="open a stream with streams/open first")
        async with st.wake:
            if not st.buffer and not st.closed and timeout_ms > 0:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(st.wake.wait(), timeout_ms / 1000.0)
            out: list[tuple[dict[str, Any], bytes]] = []
            while st.buffer and len(out) < max_frames:
                item = st.buffer.popleft()
                st.delivered += 1
                out.append(item)
            if out:
                st.wake.notify_all()
            return out

    def stats(self, stream_id: str) -> dict[str, Any]:
        st = self._streams.get(stream_id)
        if st is None:
            raise BhmsError("INVALID_ARGUMENT", f"no stream {stream_id!r}", field="streamId",
                            hint="open a stream with streams/open first")
        return st.stats()

    async def close(self, stream_id: str, *, reason: str = "closed") -> bool:
        st = self._streams.get(stream_id)
        if st is None:
            return False
        was_open = not st.closed
        async with st.wake:
            st.closed = True
            if st.disconnect is not None and st.disconnect is not asyncio.current_task():
                st.disconnect.cancel()
            st.disconnect = None
            st.binary_session = None
            st.on_frame = None
            if reason != "eos":
                st.buffer.clear()
            st.wake.notify_all()
        if was_open and st.direction in ("sink", "duplex") and st.stop_hook is not None:
            with contextlib.suppress(Exception):
                res = st.stop_hook(st.stream_id, reason)
                if inspect_awaitable(res):
                    await res
        if st.shm is not None:
            st.shm.close()
            st.shm = None
        st.stop_hook = None
        st.sink_consumer = None
        # Retain a bounded window for late stats/close requests. Never evict an active stream.
        self._closed_streams[stream_id] = None
        if len(self._closed_streams) > self._CLOSED_HISTORY:
            self._streams.pop(self._closed_streams.popitem(last=False)[0], None)
        return True

    def _halt_stream(self, st: _OpenStream, reason: str) -> None:
        st.closed = True
        st.buffer.clear()
        if st.shm is not None:
            st.shm.close()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            # Wake readers and blocked producers even though admission is synchronous.
            loop.create_task(self.close(st.stream_id, reason=reason))
        if st.stop_hook is not None:
            with contextlib.suppress(Exception):
                res = st.stop_hook(st.stream_id, reason)
                if inspect_awaitable(res):
                    if loop is not None:
                        loop.create_task(res)
                    else:
                        res.close()

    def stop_device(self, device_id: str, reason: str = "stop") -> list[str]:
        """Immediately close every active sink/duplex stream and pipe touching this device."""
        closed: list[str] = []
        for pid, pipe in list(self._pipes.items()):
            if not pipe.closed and device_id in (pipe.sink_device, pipe.source_device):
                self._halt_pipe(pipe)
                closed.append(pid)
        for sid, st in list(self._streams.items()):
            if not st.closed and st.device_id == device_id and st.direction in ("sink", "duplex"):
                self._halt_stream(st, reason)
                closed.append(sid)
        return closed

    def on_lease_revoked(self, lease_id: str) -> list[str]:
        """Fence both sides of a pipe and stop its sinks when the bound lease ends."""
        closed: list[str] = []
        for pid, pipe in list(self._pipes.items()):
            if not pipe.closed and pipe.lease_id == lease_id:
                self._halt_pipe(pipe)
                closed.append(pid)
        for sid, st in list(self._streams.items()):
            if not st.closed and st.lease_id == lease_id:
                self._halt_stream(st, "lease_lost")
                closed.append(sid)
        return closed

    async def close_all(self) -> None:
        for pid in list(self._pipes):
            await self.close_pipe(pid)
        for sid in list(self._streams):
            await self.close(sid)


def inspect_awaitable(obj: Any) -> bool:
    return obj is not None and hasattr(obj, "__await__")


__all__ = [
    "BlobStore",
    "DELIVERIES",
    "DIRECTIONS",
    "DROP_POLICIES",
    "ShmRing",
    "StreamManager",
    "recv_shm_fd",
    "send_shm_fd",
]
