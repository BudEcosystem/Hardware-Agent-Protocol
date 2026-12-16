"""Async line/framed serial driver with mutex serialization and zero-dependency loopback backend."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from bhms.drivers.lifecycle import Driver


class AsyncByteChannel(Protocol):
    """Minimal async stream interface implemented by serial transports and test fakes."""

    async def open(self) -> None: ...
    async def close(self) -> None: ...
    async def write(self, data: bytes) -> None: ...
    async def read_until(self, delimiter: bytes = b"\n", *, timeout_s: float = 1.0) -> bytes: ...


class LoopbackByteChannel:
    """In-memory async request/response channel for testing without hardware or pyserial."""

    def __init__(self, responder: Any = None) -> None:
        self.responder = responder
        self.is_open = False
        self._rx = asyncio.Queue[bytes]()
        self._buf = bytearray()

    async def open(self) -> None:
        self.is_open = True

    async def close(self) -> None:
        self.is_open = False

    async def write(self, data: bytes) -> None:
        if not self.is_open:
            raise OSError("serial channel is closed")
        reply = self.responder(data) if self.responder is not None else data
        if hasattr(reply, "__await__"):
            reply = await reply
        if reply is not None:
            await self._rx.put(bytes(reply))

    async def read_until(self, delimiter: bytes = b"\n", *, timeout_s: float = 1.0) -> bytes:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while True:
            idx = self._buf.find(delimiter)
            if idx >= 0:
                end = idx + len(delimiter)
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            rem = deadline - loop.time()
            if rem <= 0:
                raise asyncio.TimeoutError("serial read timed out")
            chunk = await asyncio.wait_for(self._rx.get(), rem)
            self._buf.extend(chunk)


class SerialDriver(Driver):
    """Serialized request-response serial/UART/RS-232/RS-485 driver."""

    def __init__(self, port: str, *, channel: AsyncByteChannel | None = None,
                 delimiter: bytes = b"\n", timeout_s: float = 1.0, bus_lock: asyncio.Lock | None = None) -> None:
        self.name = f"serial:{port}"
        self.port = port
        self.channel: AsyncByteChannel = channel if channel is not None else LoopbackByteChannel()
        self.delimiter = delimiter
        self.timeout_s = timeout_s
        self.lock = bus_lock or asyncio.Lock()
        self.connected = False

    async def connect(self) -> None:
        await self.channel.open()
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        await self.channel.close()

    async def health_check(self) -> bool:
        return self.connected

    async def write_line(self, line: str | bytes) -> None:
        raw = line.encode("utf-8") if isinstance(line, str) else line
        if not raw.endswith(self.delimiter):
            raw = raw + self.delimiter
        async with self.lock:
            await self.channel.write(raw)

    async def query(self, command: str | bytes, *, timeout_s: float | None = None) -> bytes:
        raw = command.encode("utf-8") if isinstance(command, str) else command
        if not raw.endswith(self.delimiter):
            raw = raw + self.delimiter
        wait = self.timeout_s if timeout_s is None else timeout_s
        async with self.lock:
            await self.channel.write(raw)
            return await self.channel.read_until(self.delimiter, timeout_s=wait)

    async def query_text(self, command: str, *, timeout_s: float | None = None) -> str:
        raw = await self.query(command, timeout_s=timeout_s)
        return raw.decode("utf-8", errors="replace").rstrip("\r\n")


__all__ = ["AsyncByteChannel", "LoopbackByteChannel", "SerialDriver"]
