"""Managed hardware driver lifecycle: connect, health watchdog, exponential backoff reconnect, clean stop."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bhms.server.device import Device

log = logging.getLogger("bhms.drivers.lifecycle")


class DriverState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    READY = "ready"
    DEGRADED = "degraded"
    STOPPED = "stopped"
    CLOSED = "closed"


class Driver:
    """Base lifecycle interface for physical hardware drivers."""

    name: str = "driver"

    async def connect(self) -> None:
        raise NotImplementedError

    async def disconnect(self) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def emergency_stop(self, reason: str = "stop") -> None:
        raise NotImplementedError(f"{self.name} has no emergency stop procedure")


class ManagedDevice:
    """Supervises a :class:`Driver` bound to a BHMS :class:`Device` with health watchdog and backoff reconnect."""

    def __init__(self, device: Device | None, driver: Driver, *, health_interval_s: float = 2.0,
                 backoff_initial_s: float = 0.05, backoff_max_s: float = 5.0,
                 on_reconnect: Callable[[], Awaitable[None]] | None = None) -> None:
        self._transition = asyncio.Lock()
        self.on_reconnect = on_reconnect
        self.device = device
        self.driver = driver
        self.health_interval_s = health_interval_s
        self.backoff_initial_s = backoff_initial_s
        self.backoff_max_s = backoff_max_s
        self.state = DriverState.DISCONNECTED
        self.connect_attempts = 0
        self.reconnects = 0
        self.last_error: str | None = None
        self._stop = asyncio.Event()
        self._ready = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def _mark_alive(self) -> None:
        if self.device is not None:
            self.device.report_alive()

    def _mark_unreachable(self) -> None:
        if self.device is not None:
            self.device.report_unreachable()

    async def start(self, *, wait_ready_s: float | None = 5.0) -> None:
        """Start supervision. An explicit start is also required to rearm after emergency_stop."""
        async with self._transition:
            if self._task is not None and not self._task.done():
                return
            if self.state == DriverState.STOPPED:
                await self.driver.disconnect()
            self._stop.clear()
            self._ready.clear()
            self._task = asyncio.create_task(self._run(), name=f"bhms-drv-{self.driver.name}")
        if wait_ready_s is not None and wait_ready_s > 0:
            ready = asyncio.create_task(self._ready.wait())
            try:
                await asyncio.wait((ready, self._task), timeout=wait_ready_s, return_when=asyncio.FIRST_COMPLETED)
            finally:
                ready.cancel()
                await asyncio.gather(ready, return_exceptions=True)

    async def _run(self) -> None:
        delay = self.backoff_initial_s
        while not self._stop.is_set():
            if self.state != DriverState.READY:
                self.state = DriverState.CONNECTING
                self.connect_attempts += 1
                try:
                    await self.driver.connect()
                    if self._stop.is_set():
                        return
                    if self.connect_attempts > 1 and self.on_reconnect:
                        await self.on_reconnect()
                    if self._stop.is_set():
                        return
                except Exception as exc:  # noqa: BLE001
                    if self._stop.is_set():
                        return
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    self.state = DriverState.DEGRADED
                    self._ready.clear()
                    self._mark_unreachable()
                    with contextlib.suppress(Exception):
                        await self.driver.disconnect()
                    await self._wait_stop(delay)
                    delay = min(self.backoff_max_s, delay * 2.0)
                    continue
                if self.connect_attempts > 1:
                    self.reconnects += 1
                delay = self.backoff_initial_s
                self.last_error = None
                self.state = DriverState.READY
                self._ready.set()
                self._mark_alive()

            await self._wait_stop(self.health_interval_s)
            if self._stop.is_set():
                break
            try:
                ok = await self.driver.health_check()
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                ok = False
            if self._stop.is_set():
                return
            if not ok:
                self.state = DriverState.DEGRADED
                self._ready.clear()
                self._mark_unreachable()
                with contextlib.suppress(Exception):
                    await self.driver.disconnect()
            else:
                self._mark_alive()

    async def _wait_stop(self, timeout_s: float) -> None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._stop.wait(), timeout_s)

    def _halt_watchdog(self) -> None:
        self._stop.set()
        self._ready.clear()
        if self._task is not None:
            self._task.cancel()

    async def _join_watchdog(self) -> None:
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def emergency_stop(self, reason: str = "stop") -> None:
        """Latch supervision off even when the physical stop fails or is unsupported."""
        async with self._transition:
            self._halt_watchdog()
            self.state = DriverState.STOPPED
            self._mark_unreachable()
            try:
                # Dispatch before waiting for cancellation of a stalled health check.
                await self.driver.emergency_stop(reason)
            finally:
                await self._join_watchdog()

    async def close(self) -> None:
        async with self._transition:
            self._halt_watchdog()
            await self._join_watchdog()
            with contextlib.suppress(Exception):
                await self.driver.disconnect()
            self.state = DriverState.CLOSED
            self._mark_unreachable()


__all__ = ["Driver", "DriverState", "ManagedDevice"]
