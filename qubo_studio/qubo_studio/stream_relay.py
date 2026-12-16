"""Multi-viewer fragmented-MP4 live stream relay, snapshotter, and recorder.

Maintains a single upstream connection (Qubo Cloud Wowza RTSPS with auto-remint,
direct RTSP URL, or synthetic demo test pattern) and fans out consistent H.264 +
AAC fragmented MP4 segments to unlimited browser WebSocket/HTTP clients while
supporting simultaneous `.mp4` stream capture and instant JPEG snapshots.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import struct
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from qubo_studio.rtsp_ingest import stream_rtsp_over_tls

LOGGER = logging.getLogger("qubo_studio.stream_relay")


def parse_moov_codecs(moov_box: bytes) -> tuple[str, bool]:
    """Inspect a `moov` MP4 box and return (mse_mime_type, has_audio)."""
    codecs: list[str] = []
    # Locate avcC box for exact H.264 profile/compatibility/level bytes
    avcc_idx = moov_box.find(b"avcC")
    if avcc_idx != -1 and avcc_idx + 8 <= len(moov_box):
        # avcC payload starts at avcc_idx + 4: [configVersion, profile, compat, level]
        profile = moov_box[avcc_idx + 5]
        compat = moov_box[avcc_idx + 6]
        level = moov_box[avcc_idx + 7]
        codecs.append(f"avc1.{profile:02x}{compat:02x}{level:02x}")
    else:
        codecs.append("avc1.42E01E")

    has_audio = (b"mp4a" in moov_box) or (b"soun" in moov_box)
    if has_audio:
        codecs.append("mp4a.40.2")

    return f'video/mp4; codecs="{", ".join(codecs)}"', has_audio


class MP4BoxSplitter:
    """Incremental parser splitting an fMP4 byte stream into init + moof/mdat fragments."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._ftyp: bytes | None = None
        self._pending_moof: bytes | None = None

    def feed(self, data: bytes) -> tuple[bytes | None, list[bytes]]:
        """Feed raw bytes. Returns (new_init_segment_or_None, list_of_media_fragments)."""
        self._buf.extend(data)
        new_init: bytes | None = None
        fragments: list[bytes] = []

        while len(self._buf) >= 8:
            size, box_type = struct.unpack(">I4s", self._buf[:8])
            header_len = 8
            if size == 1:
                if len(self._buf) < 16:
                    break
                size = struct.unpack(">Q", self._buf[8:16])[0]
                header_len = 16
            elif size == 0:
                # Unbounded box — wait for more data
                break

            if size < header_len:
                # Corrupt framing; discard one byte and resync
                del self._buf[:1]
                continue

            if len(self._buf) < size:
                break

            box = bytes(self._buf[:size])
            del self._buf[:size]

            if box_type == b"ftyp":
                self._ftyp = box
            elif box_type == b"moov":
                if self._ftyp is not None:
                    new_init = self._ftyp + box
                else:
                    new_init = box
            elif box_type == b"moof":
                self._pending_moof = box
            elif box_type == b"mdat":
                if self._pending_moof is not None:
                    fragments.append(self._pending_moof + box)
                    self._pending_moof = None

        return new_init, fragments


@dataclass
class ActiveRecording:
    filename: str
    temp_path: Path
    final_path: Path
    started_at: float
    bytes_written: int = 0
    fragments_written: int = 0
    fh: Any = field(default=None, repr=False)


UrlFactory = Callable[[], Awaitable[tuple[str, Callable[[], Awaitable[None]] | None]]]


class StreamRelay:
    """Manages one upstream stream, multi-viewer fMP4 fan-out, snapshots, and MP4 recording."""

    def __init__(
        self,
        captures_dir: Path,
        ffmpeg_bin: str = "ffmpeg",
        on_status_change: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    ) -> None:
        self.captures_dir = captures_dir
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        self.ffmpeg_bin = ffmpeg_bin
        self._on_status_change = on_status_change

        self._lock = asyncio.Lock()
        self._running = False
        self._mode: str | None = None  # "live" | "demo" | "url"
        self._device_id: str | None = None
        self._device_name: str | None = None
        self._quality: str = "high"
        self._started_at: float | None = None
        self._last_fragment_at: float | None = None
        self._reconnect_count: int = 0
        self._total_bytes: int = 0
        self._total_fragments: int = 0
        self._last_error: str | None = None
        self._state: str = "idle"  # idle | starting | streaming | reconnecting | error

        self._init_segment: bytes | None = None
        self._mime_type: str = 'video/mp4; codecs="avc1.42E01E, mp4a.40.2"'
        self._has_audio: bool = False
        self._latest_fragment: bytes | None = None
        self._init_ready = asyncio.Event()

        self._subscribers: set[asyncio.Queue[tuple[str, bytes | str]]] = set()
        self._recording: ActiveRecording | None = None

        self._tasks: list[asyncio.Task[Any]] = []
        self._muxer_proc: asyncio.subprocess.Process | None = None
        self._upstream_proc: asyncio.subprocess.Process | None = None
        self._stop_event = asyncio.Event()

    @property
    def is_running(self) -> bool:
        return self._running

    def get_status(self) -> dict[str, Any]:
        now = time.time()
        rec_info = None
        if self._recording is not None:
            rec_info = {
                "filename": self._recording.filename,
                "duration_seconds": round(now - self._recording.started_at, 1),
                "bytes_written": self._recording.bytes_written,
                "fragments_written": self._recording.fragments_written,
            }
        return {
            "running": self._running,
            "state": self._state,
            "mode": self._mode,
            "device_id": self._device_id,
            "device_name": self._device_name,
            "quality": self._quality,
            "mime_type": self._mime_type,
            "has_audio": self._has_audio,
            "has_init": self._init_segment is not None,
            "viewers": len(self._subscribers),
            "uptime_seconds": round(now - self._started_at, 1) if self._started_at else 0.0,
            "reconnect_count": self._reconnect_count,
            "total_bytes": self._total_bytes,
            "total_fragments": self._total_fragments,
            "last_fragment_age": (
                round(now - self._last_fragment_at, 2) if self._last_fragment_at else None
            ),
            "last_error": self._last_error,
            "recording": rec_info,
        }

    def _emit_status(self) -> None:
        if self._on_status_change is None:
            return
        try:
            res = self._on_status_change(self.get_status())
            if asyncio.iscoroutine(res):
                asyncio.create_task(res)
        except Exception:
            pass

    async def start_demo(
        self,
        device_id: str = "demo-cam",
        device_name: str = "Synthetic Test Stream",
        quality: str = "high",
    ) -> dict[str, Any]:
        """Start a synthetic H.264 + AAC test stream (for offline verification)."""
        async with self._lock:
            await self._stop_unlocked()
            self._reset_metrics("demo", device_id, device_name, quality)
            self._running = True
            self._state = "starting"
            self._stop_event.clear()
            task = asyncio.create_task(self._run_demo_loop(), name="qubo-demo-stream")
            self._tasks.append(task)
            self._emit_status()
            return self.get_status()

    async def start_live(
        self,
        device_id: str,
        device_name: str,
        url_factory: UrlFactory,
        quality: str = "high",
        stall_timeout: float = 18.0,
    ) -> dict[str, Any]:
        """Start streaming from a real Qubo camera via Wowza RTSPS with auto-remint."""
        async with self._lock:
            await self._stop_unlocked()
            self._reset_metrics("live", device_id, device_name, quality)
            self._running = True
            self._state = "starting"
            self._stop_event.clear()
            task = asyncio.create_task(
                self._run_live_pipeline(url_factory=url_factory, stall_timeout=stall_timeout),
                name="qubo-live-stream",
            )
            self._tasks.append(task)
            self._emit_status()
            return self.get_status()

    async def stop(self) -> dict[str, Any]:
        """Stop active streaming and finalize any active recording."""
        async with self._lock:
            await self._stop_unlocked()
            self._emit_status()
            return self.get_status()

    def _reset_metrics(self, mode: str, device_id: str, device_name: str, quality: str) -> None:
        self._mode = mode
        self._device_id = device_id
        self._device_name = device_name
        self._quality = quality
        self._started_at = time.time()
        self._last_fragment_at = None
        self._reconnect_count = 0
        self._total_bytes = 0
        self._total_fragments = 0
        self._last_error = None
        self._init_segment = None
        self._latest_fragment = None
        self._has_audio = False
        self._init_ready = asyncio.Event()

    async def _stop_unlocked(self) -> None:
        if self._recording is not None:
            await self._finalize_recording_unlocked()

        self._stop_event.set()
        self._running = False
        self._state = "idle"

        for proc in (self._upstream_proc, self._muxer_proc):
            await self._terminate_proc(proc)
        self._upstream_proc = None
        self._muxer_proc = None

        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks.clear()

        for q in list(self._subscribers):
            self._push_queue(q, ("eof", b""))

    @staticmethod
    async def _terminate_proc(proc: asyncio.subprocess.Process | None) -> None:
        if proc is None or proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await proc.wait()

    @staticmethod
    def _push_queue(q: asyncio.Queue[tuple[str, bytes | str]], item: tuple[str, bytes | str]) -> None:
        if q.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                q.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            q.put_nowait(item)

    def subscribe(self) -> asyncio.Queue[tuple[str, bytes | str]]:
        """Subscribe a viewer to receive ('mime', str), ('init', bytes), ('frag', bytes)."""
        q: asyncio.Queue[tuple[str, bytes | str]] = asyncio.Queue(maxsize=48)
        self._subscribers.add(q)
        if self._init_segment is not None:
            self._push_queue(q, ("mime", self._mime_type))
            self._push_queue(q, ("init", self._init_segment))
            if self._latest_fragment is not None:
                self._push_queue(q, ("frag", self._latest_fragment))
        self._emit_status()
        return q

    def unsubscribe(self, q: asyncio.Queue[tuple[str, bytes | str]]) -> None:
        self._subscribers.discard(q)
        self._emit_status()

    async def wait_for_init(self, timeout: float = 15.0) -> bool:
        try:
            await asyncio.wait_for(self._init_ready.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def _broadcast_init(self, init_bytes: bytes) -> None:
        mime, has_audio = parse_moov_codecs(init_bytes)
        self._init_segment = init_bytes
        self._mime_type = mime
        self._has_audio = has_audio
        self._init_ready.set()
        for q in list(self._subscribers):
            self._push_queue(q, ("mime", mime))
            self._push_queue(q, ("init", init_bytes))
        self._emit_status()

    def _broadcast_fragment(self, frag_bytes: bytes) -> None:
        self._latest_fragment = frag_bytes
        self._last_fragment_at = time.time()
        self._total_bytes += len(frag_bytes)
        self._total_fragments += 1
        if self._state != "streaming":
            self._state = "streaming"
            self._last_error = None
            self._emit_status()

        if self._recording is not None and self._recording.fh is not None:
            try:
                self._recording.fh.write(frag_bytes)
                self._recording.fh.flush()
                self._recording.bytes_written += len(frag_bytes)
                self._recording.fragments_written += 1
            except Exception as exc:
                LOGGER.warning("Recording write error: %s", exc)

        for q in list(self._subscribers):
            self._push_queue(q, ("frag", frag_bytes))

    async def _consume_fmp4_stdout(self, proc: asyncio.subprocess.Process) -> None:
        splitter = MP4BoxSplitter()
        assert proc.stdout is not None
        while not self._stop_event.is_set():
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            new_init, frags = splitter.feed(chunk)
            if new_init is not None:
                self._broadcast_init(new_init)
            for frag in frags:
                self._broadcast_fragment(frag)

    async def _run_demo_loop(self) -> None:
        size = "1280x720" if self._quality == "high" else "640x360"
        cmd = [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "warning",
            "-re",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={size}:rate=25",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:beep_factor=4:sample_rate=44100",
            "-c:v",
            "libx264",
            "-profile:v",
            "baseline",
            "-level",
            "3.1",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            "-tune",
            "zerolatency",
            "-g",
            "25",
            "-keyint_min",
            "25",
            "-sc_threshold",
            "0",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-ar",
            "44100",
            "-ac",
            "1",
            "-movflags",
            "frag_keyframe+empty_moov+default_base_moof",
            "-flush_packets",
            "1",
            "-f",
            "mp4",
            "pipe:1",
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._muxer_proc = proc
            await self._consume_fmp4_stdout(proc)
            await proc.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._last_error = str(exc)
            self._state = "error"
            LOGGER.exception("Demo stream failed")
        finally:
            await self._terminate_proc(self._muxer_proc)
            self._muxer_proc = None
            if not self._stop_event.is_set():
                self._running = False
                if self._state != "error":
                    self._state = "idle"
                self._emit_status()

    async def _start_dual_pipe_muxer(
        self, video_codec: str, has_audio: bool, v_read_fd: int, a_read_fd: int | None
    ) -> asyncio.subprocess.Process:
        max_width = 1280 if self._quality == "high" else 854
        cmd = [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "warning",
            "-fflags",
            "+genpts+nobuffer",
            "-flags",
            "low_delay",
            "-use_wallclock_as_timestamps",
            "1",
            "-f",
            video_codec,
            "-i",
            f"pipe:{v_read_fd}",
        ]
        pass_fds: list[int] = [v_read_fd]
        if has_audio and a_read_fd is not None:
            cmd.extend(
                [
                    "-use_wallclock_as_timestamps",
                    "1",
                    "-f",
                    "aac",
                    "-i",
                    f"pipe:{a_read_fd}",
                ]
            )
            pass_fds.append(a_read_fd)

        cmd.extend(
            [
                "-map",
                "0:v:0",
                "-vf",
                f"scale='min({max_width},iw)':-2",
                "-c:v",
                "libx264",
                "-profile:v",
                "baseline",
                "-level",
                "3.1",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-g",
                "20",
                "-keyint_min",
                "20",
                "-sc_threshold",
                "0",
            ]
        )
        if has_audio and a_read_fd is not None:
            cmd.extend(
                [
                    "-map",
                    "1:a:0",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "64k",
                    "-ar",
                    "44100",
                    "-ac",
                    "1",
                ]
            )
        cmd.extend(
            [
                "-movflags",
                "frag_keyframe+empty_moov+default_base_moof",
                "-flush_packets",
                "1",
                "-f",
                "mp4",
                "pipe:1",
            ]
        )
        return await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            pass_fds=tuple(pass_fds),
        )

    async def _run_live_pipeline(self, url_factory: UrlFactory, stall_timeout: float) -> None:
        backoff = 2.0
        muxer_reader_task: asyncio.Task[Any] | None = None
        muxer_stderr_task: asyncio.Task[Any] | None = None
        v_writer_task: asyncio.Task[Any] | None = None
        a_writer_task: asyncio.Task[Any] | None = None
        v_write_fd: int | None = None
        a_write_fd: int | None = None
        v_queue: asyncio.Queue[bytes] | None = None
        a_queue: asyncio.Queue[bytes] | None = None
        current_codec: str | None = None
        current_has_audio: bool | None = None

        async def _drain_stderr(stream: asyncio.StreamReader | None, label: str) -> None:
            if stream is None:
                return
            try:
                while not self._stop_event.is_set():
                    line = await stream.readline()
                    if not line:
                        break
                    msg = line.decode("utf-8", errors="replace").strip()
                    if msg:
                        LOGGER.warning("[%s] %s", label, msg)
            except Exception:
                pass

        async def _pipe_writer(fd: int, q: asyncio.Queue[bytes], label: str) -> None:
            try:
                while not self._stop_event.is_set():
                    data = await q.get()
                    if not data:
                        continue
                    try:
                        await asyncio.to_thread(os.write, fd, data)
                    except OSError as exc:
                        LOGGER.warning("[%s pipe] write failed: %s", label, exc)
                        break
            except asyncio.CancelledError:
                raise

        async def close_muxer() -> None:
            nonlocal muxer_reader_task, muxer_stderr_task, v_writer_task, a_writer_task
            nonlocal v_write_fd, a_write_fd, v_queue, a_queue, current_codec, current_has_audio
            for t in (v_writer_task, a_writer_task, muxer_reader_task, muxer_stderr_task):
                if t is not None and not t.done():
                    t.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await t
            v_writer_task = a_writer_task = muxer_reader_task = muxer_stderr_task = None
            for fd in (v_write_fd, a_write_fd):
                if fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(fd)
            v_write_fd = a_write_fd = None
            v_queue = a_queue = None
            current_codec = None
            current_has_audio = None
            await self._terminate_proc(self._muxer_proc)
            self._muxer_proc = None

        async def ensure_muxer(video_codec: str, has_audio: bool) -> None:
            nonlocal muxer_reader_task, muxer_stderr_task, v_writer_task, a_writer_task
            nonlocal v_write_fd, a_write_fd, v_queue, a_queue, current_codec, current_has_audio
            if (
                self._muxer_proc is not None
                and self._muxer_proc.returncode is None
                and current_codec == video_codec
                and current_has_audio == has_audio
                and v_writer_task is not None
                and not v_writer_task.done()
            ):
                return

            await close_muxer()
            v_r, v_w = os.pipe()
            a_r: int | None = None
            a_w: int | None = None
            if has_audio:
                a_r, a_w = os.pipe()
            try:
                proc = await self._start_dual_pipe_muxer(video_codec, has_audio, v_r, a_r)
            except Exception:
                for fd in (v_r, v_w, a_r, a_w):
                    if fd is not None:
                        with contextlib.suppress(OSError):
                            os.close(fd)
                raise
            finally:
                # Close read ends in parent process; child owns them now
                with contextlib.suppress(OSError):
                    os.close(v_r)
                if a_r is not None:
                    with contextlib.suppress(OSError):
                        os.close(a_r)

            self._muxer_proc = proc
            v_write_fd = v_w
            a_write_fd = a_w
            v_queue = asyncio.Queue(maxsize=96)
            a_queue = asyncio.Queue(maxsize=160) if has_audio else None
            current_codec = video_codec
            current_has_audio = has_audio

            muxer_reader_task = asyncio.create_task(
                self._consume_fmp4_stdout(proc), name="qubo-fmp4-reader"
            )
            muxer_stderr_task = asyncio.create_task(
                _drain_stderr(proc.stderr, "muxer"), name="qubo-muxer-stderr"
            )
            v_writer_task = asyncio.create_task(
                _pipe_writer(v_w, v_queue, "video"), name="qubo-video-writer"
            )
            if a_w is not None and a_queue is not None:
                a_writer_task = asyncio.create_task(
                    _pipe_writer(a_w, a_queue, "audio"), name="qubo-audio-writer"
                )

        def _enqueue(q: asyncio.Queue[bytes] | None, data: bytes) -> None:
            if q is None:
                return
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(data)

        try:
            while not self._stop_event.is_set():
                stop_cb: Callable[[], Awaitable[None]] | None = None
                started_attempt = time.monotonic()
                upstream_bytes = 0
                try:
                    if self._reconnect_count > 0:
                        self._state = "reconnecting"
                        self._emit_status()

                    stream_url, stop_cb = await url_factory()

                    async def _on_codec(v_codec: str, has_aud: bool) -> None:
                        await ensure_muxer(v_codec, has_aud)

                    async def _on_video(data: bytes) -> None:
                        _enqueue(v_queue, data)

                    async def _on_audio(data: bytes) -> None:
                        _enqueue(a_queue, data)

                    upstream_bytes = await stream_rtsp_over_tls(
                        stream_url,
                        on_codec_detected=_on_codec,
                        on_video_bytes=_on_video,
                        on_audio_bytes=_on_audio,
                        stop_event=self._stop_event,
                        read_timeout=stall_timeout,
                    )

                    elapsed = time.monotonic() - started_attempt
                    if elapsed >= 10.0 and upstream_bytes > 0:
                        backoff = 2.0

                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._last_error = str(exc)
                    self._state = "reconnecting"
                    LOGGER.warning("Live upstream error (%s); retrying in %.0fs", exc, backoff)
                    self._emit_status()
                finally:
                    if stop_cb is not None:
                        with contextlib.suppress(Exception):
                            await stop_cb()

                if self._stop_event.is_set():
                    break

                self._reconnect_count += 1
                if (time.monotonic() - started_attempt) < 5.0:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                        break
                    except asyncio.TimeoutError:
                        backoff = min(backoff * 2.0, 20.0)
                else:
                    await asyncio.sleep(0.5)
        finally:
            await close_muxer()
            if not self._stop_event.is_set():
                self._running = False
                self._state = "idle"
                self._emit_status()

    async def capture_snapshot(self, label: str = "snapshot") -> dict[str, Any]:
        """Extract a single JPEG frame from the active stream and save it."""
        if self._init_segment is None or self._latest_fragment is None:
            raise RuntimeError("No active video frame available yet. Start the stream first.")

        sample_mp4 = self._init_segment + self._latest_fragment
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_label = "".join(c if c.isalnum() or c in "-_" else "_" for c in label)[:32]
        filename = f"{ts}_{safe_label}.jpg"
        out_path = self.captures_dir / filename

        cmd = [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "mp4",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_path),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(sample_mp4), timeout=10.0)
        if proc.returncode != 0 or not out_path.exists():
            raise RuntimeError(
                f"Snapshot extraction failed: {stderr.decode('utf-8', errors='replace')}"
            )
        return self._describe_capture(out_path)

    async def render_jpeg_frame(self) -> bytes | None:
        """Return JPEG bytes for the latest fragment (used by MJPEG fallback)."""
        if self._init_segment is None or self._latest_fragment is None:
            return None
        sample_mp4 = self._init_segment + self._latest_fragment
        cmd = [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "mp4",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-q:v",
            "5",
            "pipe:1",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(sample_mp4), timeout=5.0)
        return stdout if proc.returncode == 0 and stdout else None

    async def start_recording(self, label: str = "recording") -> dict[str, Any]:
        """Begin capturing the live fMP4 (video + audio) stream to disk."""
        async with self._lock:
            if not self._running or self._init_segment is None:
                raise RuntimeError("Start the stream and wait for video before recording.")
            if self._recording is not None:
                return self.get_status()["recording"]

            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_label = "".join(c if c.isalnum() or c in "-_" else "_" for c in label)[:32]
            filename = f"{ts}_{safe_label}.mp4"
            temp_path = self.captures_dir / f".{filename}.part.mp4"
            final_path = self.captures_dir / filename

            fh = open(temp_path, "wb")
            fh.write(self._init_segment)
            bytes_written = len(self._init_segment)
            frags = 0
            if self._latest_fragment is not None:
                fh.write(self._latest_fragment)
                bytes_written += len(self._latest_fragment)
                frags = 1
            fh.flush()

            self._recording = ActiveRecording(
                filename=filename,
                temp_path=temp_path,
                final_path=final_path,
                started_at=time.time(),
                bytes_written=bytes_written,
                fragments_written=frags,
                fh=fh,
            )
            self._emit_status()
            return self.get_status()["recording"]

    async def stop_recording(self) -> dict[str, Any]:
        """Stop capturing and finalize a clean faststart `.mp4` recording."""
        async with self._lock:
            result = await self._finalize_recording_unlocked()
            self._emit_status()
            return result

    async def _finalize_recording_unlocked(self) -> dict[str, Any]:
        rec = self._recording
        self._recording = None
        if rec is None:
            raise RuntimeError("No active recording.")

        try:
            if rec.fh is not None:
                rec.fh.flush()
                rec.fh.close()
        except Exception:
            pass

        # Remux fragmented MP4 into clean seekable faststart MP4
        cmd = [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(rec.temp_path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(rec.final_path),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()

        if proc.returncode != 0 or not rec.final_path.exists():
            # Fallback: keep raw fragmented MP4 (still playable in browsers/VLC)
            if rec.temp_path.exists():
                os.replace(rec.temp_path, rec.final_path)
        else:
            with contextlib.suppress(OSError):
                rec.temp_path.unlink()

        return self._describe_capture(rec.final_path)

    def list_captures(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for path in sorted(self.captures_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.name.startswith(".") or not path.is_file():
                continue
            if path.suffix.lower() not in (".mp4", ".jpg", ".jpeg", ".png"):
                continue
            items.append(self._describe_capture(path))
        return items

    def delete_capture(self, filename: str) -> bool:
        safe_name = Path(filename).name
        target = self.captures_dir / safe_name
        if not target.exists() or not target.is_file():
            return False
        target.unlink()
        return True

    def get_capture_path(self, filename: str) -> Path | None:
        safe_name = Path(filename).name
        target = self.captures_dir / safe_name
        if target.exists() and target.is_file():
            return target
        return None

    @staticmethod
    def _describe_capture(path: Path) -> dict[str, Any]:
        stat = path.stat()
        kind = "video" if path.suffix.lower() == ".mp4" else "image"
        return {
            "filename": path.name,
            "kind": kind,
            "size_bytes": stat.st_size,
            "created_at": stat.st_mtime,
            "url": f"/api/captures/{path.name}",
        }
