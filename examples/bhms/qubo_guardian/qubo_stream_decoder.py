"""Qubo Cam360 3MP low-latency RTSPS->JPEG frame decoder and deterministic room simulator.

Reuses the proven HEVC-in-H.264-RTP depacketizer from ``qubo_studio.rtsp_ingest`` and pipes
Annex-B video directly into an async ``ffmpeg`` MJPEG transcoder (zero temp-file I/O),
emitting clean JPEG frames + measured ambient luminance + automatic Wowza session re-minting.

Also provides ``SyntheticRoomRenderer`` for high-fidelity offline / CI / stress testing with
programmable lighting (day/night), movable objects, people/child entering the room, and
simulated PTZ camera panning.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import math
import os
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

LOGGER = logging.getLogger("bhms.qubo_guardian.decoder")

# Ensure qubo_studio package is importable for the proven HEVC-in-H.264-RTP depacketizer
_REPO_ROOT = Path(__file__).resolve().parents[3]
_QUBO_STUDIO_ROOT = _REPO_ROOT / "qubo_studio"
if str(_QUBO_STUDIO_ROOT) not in sys.path and _QUBO_STUDIO_ROOT.exists():
    sys.path.append(str(_QUBO_STUDIO_ROOT))

SOI = b"\xff\xd8"
EOI = b"\xff\xd9"


def compute_ambient_luma(jpeg_bytes: bytes) -> tuple[float, int, int]:
    """Decode JPEG dimensions and mean BT.601 Y luminance (0..255)."""
    with Image.open(io.BytesIO(jpeg_bytes)) as im:
        w, h = im.size
        gray = im.convert("L")
        arr = np.asarray(gray, dtype=np.float32)
        return float(arr.mean()), w, h


class MjpegFrameSplitter:
    """Incremental parser extracting complete JPEG frames (FFD8..FFD9) from ffmpeg image2pipe."""

    def __init__(self, max_buffer_bytes: int = 4 * 1024 * 1024) -> None:
        self._buf = bytearray()
        self._max_buffer_bytes = max_buffer_bytes

    def feed(self, chunk: bytes) -> list[bytes]:
        if not chunk:
            return []
        self._buf.extend(chunk)
        frames: list[bytes] = []
        while True:
            start = self._buf.find(SOI)
            if start < 0:
                if len(self._buf) > 2:
                    del self._buf[:-2]
                break
            if start > 0:
                del self._buf[:start]
            end = self._buf.find(EOI, 2)
            if end < 0:
                if len(self._buf) > self._max_buffer_bytes:
                    # Drop oversized/corrupt incomplete frame
                    del self._buf[:-2]
                break
            frame = bytes(self._buf[: end + 2])
            del self._buf[: end + 2]
            if len(frame) > 128:
                frames.append(frame)
        return frames


FrameCallback = Callable[[bytes, int, int, float, dict[str, Any]], Awaitable[None]]
UrlFactory = Callable[[], Awaitable[tuple[str, Callable[[], Awaitable[None]] | None]]]
ReconnectCallback = Callable[[int, str], Awaitable[None] | None]


class QuboLiveJpegDecoder:
    """Connects to Qubo Wowza RTSPS (auto-reminting on rotation/EOF) and emits decoded JPEG frames."""

    def __init__(
        self,
        url_factory: UrlFactory,
        on_frame: FrameCallback,
        *,
        on_reconnect: ReconnectCallback | None = None,
        target_fps: float = 3.0,
        scale_width: int = 960,
        jpeg_quality: int = 4,
        ffmpeg_bin: str = "ffmpeg",
        stall_timeout_s: float = 20.0,
    ) -> None:
        self._url_factory = url_factory
        self._on_frame = on_frame
        self._on_reconnect = on_reconnect
        self.target_fps = max(0.25, min(15.0, float(target_fps)))
        self.scale_width = int(scale_width)
        self.jpeg_quality = int(jpeg_quality)
        self.ffmpeg_bin = ffmpeg_bin
        self.stall_timeout_s = float(stall_timeout_s)

        self._stop_event = asyncio.Event()
        self._reconnect_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.running = False
        self.frames_decoded = 0
        self.reconnect_count = 0
        self.last_frame_at: float | None = None
        self._last_frame_mono: float = 0.0
        self.last_luma: float = 128.0
        self.last_error: str | None = None
        self._fps_window: list[float] = []

    @property
    def frame_age_s(self) -> float | None:
        if self.last_frame_at is None:
            return None
        return round(max(0.0, time.time() - self.last_frame_at), 2)

    @property
    def measured_fps(self) -> float:
        now = time.monotonic()
        cutoff = now - 5.0
        while self._fps_window and self._fps_window[0] < cutoff:
            self._fps_window.pop(0)
        if not self._fps_window or (now - self._last_frame_mono) > 5.0:
            return 0.0
        if len(self._fps_window) >= 2:
            span = max(0.5, now - self._fps_window[0])
            return round(len(self._fps_window) / span, 2)
        return round(1.0 / max(1.0, now - self._fps_window[0]), 2)

    def force_reconnect(self, reason: str = "manual-reconnect") -> None:
        """Abort current RTSPS/ffmpeg session immediately and trigger fresh Wowza URL re-mint."""
        self.last_error = reason
        self._reconnect_event.set()

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._reconnect_event.clear()
        self.running = True
        self.last_error = None
        self._task = asyncio.create_task(self._run_loop(), name="bhms-qubo-live-decoder")

    async def stop(self) -> None:
        self._stop_event.set()
        self._reconnect_event.set()
        self.running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    async def _run_loop(self) -> None:
        from qubo_studio.rtsp_ingest import stream_rtsp_over_tls

        backoff = 1.0
        attempt = 0
        while not self._stop_event.is_set():
            attempt += 1
            self._reconnect_event.clear()
            session_stop = asyncio.Event()
            stop_cb: Callable[[], Awaitable[None]] | None = None
            ffmpeg_proc: asyncio.subprocess.Process | None = None
            reader_task: asyncio.Task[None] | None = None
            writer_task: asyncio.Task[None] | None = None
            watchdog_task: asyncio.Task[None] | None = None
            rtsp_task: asyncio.Task[int] | None = None
            v_r_fd = v_w_fd = -1
            v_queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=64)
            session_started_mono = time.monotonic()
            session_frames_start = self.frames_decoded
            session_last_frame_mono = session_started_mono

            try:
                url, stop_cb = await self._url_factory()
                if attempt > 1:
                    self.reconnect_count += 1
                    LOGGER.info("Re-minted Qubo Wowza RTSPS session (reconnect #%d)", self.reconnect_count)
                    if self._on_reconnect is not None:
                        r = self._on_reconnect(self.reconnect_count, self.last_error or "wowza-session-remint")
                        if asyncio.iscoroutine(r):
                            await r

                v_r_fd, v_w_fd = os.pipe()
                os.set_inheritable(v_r_fd, True)
                loop = asyncio.get_running_loop()

                async def _pipe_writer() -> None:
                    nonlocal v_w_fd
                    try:
                        while not session_stop.is_set() and not self._stop_event.is_set():
                            chunk = await v_queue.get()
                            if chunk is None or v_w_fd < 0:
                                break
                            await asyncio.wait_for(
                                loop.run_in_executor(None, os.write, v_w_fd, chunk),
                                timeout=3.0,
                            )
                    except (asyncio.CancelledError, asyncio.TimeoutError, OSError):
                        session_stop.set()

                async def _on_codec(codec: str, _has_audio: bool) -> None:
                    nonlocal ffmpeg_proc, reader_task, writer_task, v_r_fd
                    in_fmt = "hevc" if codec == "hevc" else "h264"
                    cmd = [
                        self.ffmpeg_bin,
                        "-hide_banner",
                        "-loglevel", "error",
                        "-fflags", "+genpts+nobuffer+discardcorrupt",
                        "-flags", "low_delay",
                        "-use_wallclock_as_timestamps", "1",
                        "-f", in_fmt,
                        "-i", f"pipe:{v_r_fd}",
                        "-vf", f"fps={self.target_fps:.3f},scale={self.scale_width}:-2",
                        "-f", "image2pipe",
                        "-vcodec", "mjpeg",
                        "-q:v", str(self.jpeg_quality),
                        "pipe:1",
                    ]
                    # DEVNULL on stderr guarantees ffmpeg can NEVER deadlock on a full stderr pipe
                    ffmpeg_proc = await asyncio.create_subprocess_exec(
                        *cmd,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        pass_fds=(v_r_fd,),
                    )
                    os.close(v_r_fd)
                    v_r_fd = -1
                    writer_task = asyncio.create_task(_pipe_writer(), name="bhms-qubo-video-writer")
                    reader_task = asyncio.create_task(
                        self._read_mjpeg_stdout(ffmpeg_proc, session_stop),
                        name="bhms-qubo-mjpeg-reader",
                    )

                async def _on_video(chunk: bytes) -> None:
                    if session_stop.is_set() or self._stop_event.is_set():
                        return
                    if v_queue.full():
                        with contextlib.suppress(asyncio.QueueEmpty):
                            v_queue.get_nowait()
                    with contextlib.suppress(asyncio.QueueFull):
                        v_queue.put_nowait(chunk)

                async def _on_audio(_chunk: bytes) -> None:
                    return

                async def _stall_watchdog() -> None:
                    nonlocal session_last_frame_mono
                    stall_limit = min(self.stall_timeout_s, 10.0)
                    first_frame_grace = max(stall_limit, 16.0)
                    while not session_stop.is_set() and not self._stop_event.is_set():
                        await asyncio.sleep(1.0)
                        if self._reconnect_event.is_set():
                            session_stop.set()
                            if rtsp_task is not None and not rtsp_task.done():
                                rtsp_task.cancel()
                            break
                        if self._last_frame_mono > session_last_frame_mono:
                            session_last_frame_mono = self._last_frame_mono
                        if ffmpeg_proc is not None and ffmpeg_proc.returncode is not None:
                            self.last_error = f"ffmpeg-exited-{ffmpeg_proc.returncode}"
                            LOGGER.warning("Qubo ffmpeg exited (%s); forcing RTSPS re-mint", ffmpeg_proc.returncode)
                            session_stop.set()
                            if rtsp_task is not None and not rtsp_task.done():
                                rtsp_task.cancel()
                            break
                        got_any = self.frames_decoded > session_frames_start
                        age = time.monotonic() - (session_last_frame_mono if got_any else session_started_mono)
                        limit = stall_limit if got_any else first_frame_grace
                        if age > limit:
                            self.last_error = f"frame-stall-{age:.1f}s"
                            LOGGER.warning("No decoded JPEG frame for %.1fs; forcing Wowza RTSPS re-mint", age)
                            session_stop.set()
                            if rtsp_task is not None and not rtsp_task.done():
                                rtsp_task.cancel()
                            break

                watchdog_task = asyncio.create_task(_stall_watchdog(), name="bhms-qubo-stall-watchdog")
                rtsp_task = asyncio.create_task(
                    stream_rtsp_over_tls(
                        url,
                        on_codec_detected=_on_codec,
                        on_video_bytes=_on_video,
                        on_audio_bytes=_on_audio,
                        stop_event=session_stop,
                        read_timeout=min(self.stall_timeout_s, 10.0),
                    ),
                    name="bhms-qubo-rtsp-session",
                )
                bytes_rx = await rtsp_task
                if bytes_rx > 10_000 or self.frames_decoded > session_frames_start:
                    backoff = 1.0  # Healthy session rotated by Wowza; reconnect promptly
            except asyncio.CancelledError:
                if self._stop_event.is_set():
                    break
                backoff = 1.0
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                LOGGER.warning("Qubo RTSPS session ended (%s); reconnecting in %.1fs", self.last_error, backoff)
            finally:
                session_stop.set()
                for t in (watchdog_task, rtsp_task, writer_task, reader_task):
                    if t is not None and not t.done():
                        t.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await t
                if v_w_fd >= 0:
                    with contextlib.suppress(OSError):
                        os.close(v_w_fd)
                if v_r_fd >= 0:
                    with contextlib.suppress(OSError):
                        os.close(v_r_fd)
                if ffmpeg_proc is not None:
                    if ffmpeg_proc.returncode is None:
                        with contextlib.suppress(ProcessLookupError):
                            ffmpeg_proc.terminate()
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(ffmpeg_proc.wait(), timeout=2.0)
                        if ffmpeg_proc.returncode is None:
                            with contextlib.suppress(ProcessLookupError):
                                ffmpeg_proc.kill()
                            with contextlib.suppress(Exception):
                                await asyncio.wait_for(ffmpeg_proc.wait(), timeout=1.0)
                if stop_cb is not None:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(stop_cb(), timeout=4.0)

            if not self._stop_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 1.5, 8.0)

    async def _read_mjpeg_stdout(self, proc: asyncio.subprocess.Process, session_stop: asyncio.Event) -> None:
        assert proc.stdout is not None
        splitter = MjpegFrameSplitter()
        while not self._stop_event.is_set() and not session_stop.is_set():
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            for jpeg in splitter.feed(chunk):
                now = time.monotonic()
                self.frames_decoded += 1
                self.last_frame_at = time.time()
                self._last_frame_mono = now
                self._fps_window.append(now)
                cutoff = now - 5.0
                while self._fps_window and self._fps_window[0] < cutoff:
                    self._fps_window.pop(0)
                try:
                    luma, w, h = compute_ambient_luma(jpeg)
                    self.last_luma = luma
                except Exception:
                    luma, w, h = self.last_luma, self.scale_width, int(self.scale_width * 9 / 16)
                await self._on_frame(
                    jpeg, w, h, luma,
                    {"source": "qubo-live-rtsps", "frameIndex": self.frames_decoded, "ambientLuma": round(luma, 1)},
                )


# --------------------------------------------------------------------------- High-Fidelity Room Simulator


@dataclass
class SimSceneState:
    """Mutable physical room state for deterministic testing & stress testing."""

    width: int = 640
    height: int = 360
    ambient_light: float = 0.85  # 0.08 = dark night, 0.85 = bright daylight
    night_vision_ir_active: bool = False
    pan_deg: float = 0.0
    tilt_deg: float = 0.0
    privacy_shutter_closed: bool = False
    mug_pos: tuple[int, int] = (460, 230)
    laptop_pos: tuple[int, int] = (230, 210)
    child_present: bool = False
    child_pos: tuple[int, int] = (320, 200)
    adult_present: bool = False
    adult_pos: tuple[int, int] = (140, 175)
    sofa_present: bool = False
    bag_pos: tuple[int, int] | None = None  # centre of the bag
    door_closed: bool | None = None  # None means out of view
    anomaly_box_present: bool = False
    anomaly_box_pos: tuple[int, int] = (510, 260)
    custom_photo_jpeg: bytes | None = None
    frame_counter: int = 0
    extra_objects: list[dict[str, Any]] = field(default_factory=list)


def render_sim_room_jpeg(scene: SimSceneState, *, quality: int = 85) -> tuple[bytes, int, int, float]:
    """Render a realistic 640x360 room image reflecting PTZ, lighting, objects, and people."""
    if scene.privacy_shutter_closed:
        im = Image.new("RGB", (scene.width, scene.height), (12, 12, 14))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=quality)
        raw = buf.getvalue()
        return raw, scene.width, scene.height, 12.0

    if scene.custom_photo_jpeg is not None:
        # Allow injecting real photographs (e.g., for GPU model accuracy tests!)
        luma, w, h = compute_ambient_luma(scene.custom_photo_jpeg)
        return scene.custom_photo_jpeg, w, h, luma

    w, h = scene.width, scene.height
    light = max(0.05, min(1.0, scene.ambient_light))
    ir = scene.night_vision_ir_active and light < 0.35
    scale = 0.72 if ir else light

    def _c(r: int, g: int, b: int) -> tuple[int, int, int]:
        if ir:
            y = int((0.299 * r + 0.587 * g + 0.114 * b) * scale)
            return (y, y, y)
        return (int(r * scale), int(g * scale), int(b * scale))

    im = Image.new("RGB", (w, h), _c(215, 208, 195))
    draw = ImageDraw.Draw(im)

    # Subtle PTZ viewport offset
    dx = int(-scene.pan_deg * 0.6)
    dy = int(scene.tilt_deg * 0.5)

    # Floor & baseboard
    draw.rectangle([0, 260 + dy, w, h], fill=_c(140, 108, 78))
    draw.rectangle([0, 252 + dy, w, 262 + dy], fill=_c(235, 230, 222))

    # Window on left wall
    draw.rectangle([30 + dx, 45 + dy, 155 + dx, 175 + dy], fill=_c(165, 205, 240), outline=_c(90, 75, 65), width=4)
    draw.line([92 + dx, 45 + dy, 92 + dx, 175 + dy], fill=_c(90, 75, 65), width=3)
    draw.line([30 + dx, 110 + dy, 155 + dx, 110 + dy], fill=_c(90, 75, 65), width=3)

    # Desk
    draw.rectangle([185 + dx, 235 + dy, 540 + dx, 258 + dy], fill=_c(115, 82, 52), outline=_c(70, 50, 32), width=2)
    draw.rectangle([198 + dx, 258 + dy, 214 + dx, 345 + dy], fill=_c(95, 66, 42))
    draw.rectangle([510 + dx, 258 + dy, 526 + dx, 345 + dy], fill=_c(95, 66, 42))

    # Laptop on desk
    lx, ly = scene.laptop_pos[0] + dx, scene.laptop_pos[1] + dy
    draw.rectangle([lx, ly - 48, lx + 82, ly], fill=_c(42, 48, 58), outline=_c(180, 185, 195), width=2)
    draw.rectangle([lx + 6, ly - 42, lx + 76, ly - 6], fill=_c(75, 130, 195))
    draw.polygon([(lx - 6, ly + 18), (lx + 88, ly + 18), (lx + 82, ly), (lx, ly)], fill=_c(165, 170, 178))

    # Bright red coffee mug on desk (movable!)
    mx, my = scene.mug_pos[0] + dx, scene.mug_pos[1] + dy
    draw.rectangle([mx, my - 28, mx + 26, my + 6], fill=_c(210, 48, 42), outline=_c(120, 25, 20), width=2)
    draw.arc([mx + 20, my - 22, mx + 34, my - 2], -90, 90, fill=_c(210, 48, 42), width=3)

    if scene.door_closed is not None:
        door_color = _c(170, 200, 60) if scene.door_closed else _c(230, 115, 25)
        draw.rectangle([548 + dx, 46 + dy, 632 + dx, 260 + dy], fill=door_color)
        if not scene.door_closed:
            draw.rectangle([574 + dx, 46 + dy, 632 + dx, 260 + dy], fill=_c(45, 35, 30))
        draw.ellipse([557 + dx, 147 + dy, 566 + dx, 156 + dy], fill=_c(65, 55, 45))
    if scene.sofa_present:
        draw.rounded_rectangle([24 + dx, 196 + dy, 205 + dx, 296 + dy], radius=15, fill=_c(25, 170, 95))
        draw.line([36 + dx, 248 + dy, 192 + dx, 248 + dy], fill=_c(20, 125, 70), width=4)

    # Optional child / small person figure
    if scene.child_present:
        cx, cy = scene.child_pos[0] + dx, scene.child_pos[1] + dy
        # Head
        draw.ellipse([cx - 18, cy - 55, cx + 18, cy - 19], fill=_c(230, 185, 150), outline=_c(90, 60, 45), width=2)
        draw.arc([cx - 18, cy - 58, cx + 18, cy - 34], 180, 360, fill=_c(45, 32, 22), width=8)
        # Eyes & smile
        draw.ellipse([cx - 8, cy - 42, cx - 3, cy - 37], fill=_c(30, 25, 20))
        draw.ellipse([cx + 3, cy - 42, cx + 8, cy - 37], fill=_c(30, 25, 20))
        # Bright blue/yellow shirt
        draw.rounded_rectangle([cx - 24, cy - 18, cx + 24, cy + 48], radius=8, fill=_c(45, 120, 225))
        # Arms & legs
        draw.line([cx - 24, cy - 10, cx - 42, cy + 25], fill=_c(45, 120, 225), width=10)
        draw.line([cx + 24, cy - 10, cx + 42, cy + 25], fill=_c(45, 120, 225), width=10)
        draw.rectangle([cx - 18, cy + 48, cx - 4, cy + 102], fill=_c(55, 65, 95))
        draw.rectangle([cx + 4, cy + 48, cx + 18, cy + 102], fill=_c(55, 65, 95))

    # Optional adult intruder figure
    if scene.adult_present:
        ax, ay = scene.adult_pos[0] + dx, scene.adult_pos[1] + dy
        draw.ellipse([ax - 22, ay - 92, ax + 22, ay - 48], fill=_c(215, 170, 140), outline=_c(70, 50, 40), width=2)
        draw.rounded_rectangle([ax - 34, ay - 46, ax + 34, ay + 55], radius=10, fill=_c(48, 52, 62))
        draw.rectangle([ax - 26, ay + 55, ax - 5, ay + 145], fill=_c(35, 38, 45))
        draw.rectangle([ax + 5, ay + 55, ax + 26, ay + 145], fill=_c(35, 38, 45))

    if scene.bag_pos is not None:
        bx, by = scene.bag_pos[0] + dx, scene.bag_pos[1] + dy
        draw.arc([bx - 12, by - 35, bx + 12, by - 6], 180, 360, fill=_c(195, 40, 150), width=5)
        draw.rounded_rectangle([bx - 25, by - 20, bx + 25, by + 20], radius=5, fill=_c(195, 40, 150))

    # Optional unexpected anomaly package/box
    if scene.anomaly_box_present:
        bx, by = scene.anomaly_box_pos[0] + dx, scene.anomaly_box_pos[1] + dy
        draw.rectangle([bx - 30, by - 35, bx + 30, by + 25], fill=_c(215, 165, 90), outline=_c(120, 80, 35), width=3)
        draw.line([bx - 30, by - 5, bx + 30, by - 5], fill=_c(185, 50, 40), width=4)

    # Subtle realistic sensor noise (deterministic per frame)
    scene.frame_counter += 1
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality)
    raw = buf.getvalue()
    arr = np.asarray(im.convert("L"), dtype=np.float32)
    luma = float(arr.mean())
    return raw, w, h, luma


class SimRoomStreamProducer:
    """Async producer pushing rendered ``SimSceneState`` frames at ``target_fps``."""

    def __init__(self, scene: SimSceneState, on_frame: FrameCallback, *, target_fps: float = 5.0) -> None:
        self.scene = scene
        self._on_frame = on_frame
        self.target_fps = max(0.5, min(30.0, float(target_fps)))
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.running = False
        self.frames_decoded = 0
        self.reconnect_count = 0
        self.last_frame_at: float | None = None
        self.last_luma: float = 128.0
        self.measured_fps: float = 0.0
        self.last_error: str | None = None

    @property
    def frame_age_s(self) -> float | None:
        if self.last_frame_at is None:
            return None
        return round(max(0.0, time.time() - self.last_frame_at), 2)

    def force_reconnect(self, reason: str = "sim-reconnect") -> None:
        self.reconnect_count += 1
        self.last_error = reason

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self.running = True
        self._task = asyncio.create_task(self._loop(), name="bhms-qubo-sim-producer")

    async def stop(self) -> None:
        self._stop_event.set()
        self.running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        period = 1.0 / self.target_fps
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            raw, w, h, luma = render_sim_room_jpeg(self.scene)
            self.frames_decoded += 1
            self.last_frame_at = time.time()
            self.last_luma = luma
            self.measured_fps = self.target_fps
            await self._on_frame(
                raw, w, h, luma,
                {"source": "qubo-sim-room", "frameIndex": self.frames_decoded, "ambientLuma": round(luma, 1)},
            )
            dt = time.monotonic() - t0
            sleep_s = max(0.005, period - dt)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=sleep_s)
            except asyncio.TimeoutError:
                pass
