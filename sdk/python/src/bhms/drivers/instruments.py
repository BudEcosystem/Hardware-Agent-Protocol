"""Scientific & industrial instrument protocol helpers: IEEE 488.2 SCPI and CANopen SDO/PDO."""

from __future__ import annotations

import asyncio
import struct
from typing import Any

from bhms.drivers.lifecycle import Driver
from bhms.drivers.serial import AsyncByteChannel, LoopbackByteChannel


class SCPIDriver(Driver):
    """IEEE 488.2 SCPI instrument driver over any :class:`AsyncByteChannel`."""

    def __init__(self, resource: str, *, channel: AsyncByteChannel | None = None,
                 delimiter: bytes = b"\n", timeout_s: float = 2.0) -> None:
        self.name = f"scpi:{resource}"
        self.resource = resource
        self.channel = channel if channel is not None else LoopbackByteChannel()
        self.delimiter = delimiter
        self.timeout_s = timeout_s
        self.lock = asyncio.Lock()
        self.connected = False

    async def connect(self) -> None:
        await self.channel.open()
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        await self.channel.close()

    async def write(self, cmd: str) -> None:
        raw = cmd.encode("ascii")
        if not raw.endswith(self.delimiter):
            raw = raw + self.delimiter
        async with self.lock:
            await self.channel.write(raw)

    async def query(self, cmd: str, *, timeout_s: float | None = None) -> str:
        raw = cmd.encode("ascii")
        if not raw.endswith(self.delimiter):
            raw = raw + self.delimiter
        wait = self.timeout_s if timeout_s is None else timeout_s
        async with self.lock:
            await self.channel.write(raw)
            reply = await self.channel.read_until(self.delimiter, timeout_s=wait)
            return reply.decode("ascii", errors="replace").strip()

    async def idn(self) -> str:
        return await self.query("*IDN?")

    async def reset(self) -> None:
        await self.write("*RST")
        await self.query("*OPC?")


class CANOpenDriver(Driver):
    """CANopen CiA-301 SDO/PDO framing helper over a pluggable CAN send/recv callback."""

    def __init__(self, bus_name: str, node_id: int, *, exchange_fn: Any = None,
                 bus_lock: asyncio.Lock | None = None) -> None:
        if not 1 <= node_id <= 127:
            raise ValueError("CANopen node_id must be 1..127")
        self.name = f"canopen:{bus_name}#{node_id}"
        self.node_id = node_id
        self.exchange_fn = exchange_fn
        self.lock = bus_lock or asyncio.Lock()
        self.connected = False

    async def connect(self) -> None:
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False

    @staticmethod
    def encode_sdo_read(node_id: int, index: int, subindex: int) -> tuple[int, bytes]:
        return 0x600 + node_id, struct.pack("<BHBB3x", 0x40, index, subindex, 0)[:8].ljust(8, b"\x00")

    @staticmethod
    def encode_sdo_write_u32(node_id: int, index: int, subindex: int, value: int) -> tuple[int, bytes]:
        if type(value) is not int or not 0 <= value <= 0xffffffff:
            raise ValueError("expected an unsigned 32-bit SDO value")
        return 0x600 + node_id, struct.pack("<BHBI", 0x23, index, subindex, value)

    async def _sdo(self, request: tuple[int, bytes], expected: int) -> bytes:
        cob_id, payload = request
        async with self.lock:
            if self.exchange_fn is None:
                raise RuntimeError("CANOpenDriver requires exchange_fn to communicate with a bus")
            res = self.exchange_fn(cob_id, payload)
            reply = await res if hasattr(res, "__await__") else res
            if not isinstance(reply, tuple) or len(reply) != 2:
                raise OSError("missing SDO response")
            rx_id, data = reply
            if (rx_id != 0x580 + self.node_id or not isinstance(data, (bytes, bytearray)) or len(data) != 8
                    or data[1:4] != payload[1:4]):
                raise OSError("unexpected SDO node, index, subindex or length")
            if data[0] == 0x80:
                raise OSError(f"SDO abort 0x{int.from_bytes(data[4:], 'little'):08x}")
            if data[0] != expected:
                raise OSError("unexpected SDO response type or payload size")
            return bytes(data)

    async def sdo_read_u32(self, index: int, subindex: int = 0) -> int:
        data = await self._sdo(self.encode_sdo_read(self.node_id, index, subindex), 0x43)
        return struct.unpack_from("<I", data, 4)[0]

    async def sdo_write_u32(self, index: int, subindex: int, value: int) -> None:
        await self._sdo(self.encode_sdo_write_u32(self.node_id, index, subindex, value), 0x60)


__all__ = ["CANOpenDriver", "SCPIDriver"]
