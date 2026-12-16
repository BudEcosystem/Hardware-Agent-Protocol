"""Camera/vision driver pushing captured frames directly into BHMS ``StreamManager`` or ``BlobStore``."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bhms.drivers.lifecycle import Driver

log = logging.getLogger("bhms.drivers.vision")

if TYPE_CHECKING:
    from bhms.server.device import Device


@dataclass(frozen=True, slots=True)
class FrameCapture:
    payload: bytes
    media_type: str = "image/png"
    width: int | None = None
    height: int | None = None
    metadata: dict[str, Any] | None = None


class CameraDriver(Driver):
    """Generic async camera driver backed by a pluggable frame capture callable."""

    def __init__(self, camera_id: str, capture_fn: Callable[[], Any], *,
                 media_type: str = "image/png", fps: float = 10.0) -> None:
        self.name = f"camera:{camera_id}"
        self.camera_id = camera_id
        self.capture_fn = capture_fn
        self.media_type = media_type
        self.fps = fps
        self.connected = False
        self._loop_task: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        await self.stop_streaming()

    async def capture(self) -> FrameCapture:
        if not self.connected:
            raise RuntimeError(f"{self.name} is not connected")
        res = self.capture_fn()
        if hasattr(res, "__await__"):
            res = await res
        if isinstance(res, FrameCapture):
            return res
        if isinstance(res, bytes):
            return FrameCapture(res, media_type=self.media_type)
        raise TypeError(f"capture_fn returned unsupported {type(res).__name__}")

    def start_streaming(self, device: Device, source: str) -> asyncio.Task[None]:
        if self._loop_task is not None and not self._loop_task.done():
            return self._loop_task

        async def _pump() -> None:
            interval = 1.0 / max(0.1, self.fps)
            backoff = min(0.5, interval)
            while self.connected:
                try:
                    frame = await self.capture()
                    await device.push_frame(
                        source, frame.payload, media_type=frame.media_type,
                        width=frame.width, height=frame.height, metadata=frame.metadata,
                    )
                    backoff = min(0.5, interval)
                    await asyncio.sleep(interval)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("%s frame capture/push failed (%s); retrying in %.2fs", self.name, exc, backoff)
                    await asyncio.sleep(backoff)
                    backoff = min(5.0, backoff * 2.0)

        self._loop_task = asyncio.get_running_loop().create_task(_pump(), name=f"bhms-cam-{self.camera_id}")
        return self._loop_task

    async def stop_streaming(self) -> None:
        if self._loop_task is not None:
            self._loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._loop_task
            self._loop_task = None


__all__ = ["CameraDriver", "FrameCapture"]
