"""Shared physical bus drivers (I2C, SPI, Modbus RTU) with mutual-exclusion locking."""

from __future__ import annotations

import asyncio
import struct
from collections.abc import Callable
from typing import Any

from bhms.drivers.lifecycle import Driver


def modbus_crc16(frame: bytes) -> int:
    """Compute standard Modbus RTU CRC-16 (little-endian on wire)."""
    crc = 0xFFFF
    for byte in frame:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


class BusDriver(Driver):
    """Base driver owning/sharing an ``asyncio.Lock`` per physical bus."""

    def __init__(self, bus_name: str, *, bus_lock: asyncio.Lock | None = None) -> None:
        self.name = bus_name
        self.lock = bus_lock or asyncio.Lock()
        self.connected = False

    async def connect(self) -> None:
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False

    async def health_check(self) -> bool:
        return self.connected


class I2CDriver(BusDriver):
    """I2C peripheral driver over a pluggable register/transfer backend."""

    def __init__(self, bus_name: str, address: int, *,
                 backend: Callable[[str, int, int, bytes], Any] | None = None,
                 bus_lock: asyncio.Lock | None = None) -> None:
        super().__init__(f"i2c:{bus_name}@0x{address:02x}", bus_lock=bus_lock)
        self.address = address
        self._mem: dict[int, bytes] = {}
        self._backend = backend

    async def read_register(self, register: int, length: int = 1) -> bytes:
        async with self.lock:
            if self._backend is not None:
                res = self._backend("read", self.address, register, bytes([length]))
                return await res if hasattr(res, "__await__") else bytes(res)
            return self._mem.get(register, bytes(length))[:length].ljust(length, b"\x00")

    async def write_register(self, register: int, data: bytes) -> None:
        async with self.lock:
            if self._backend is not None:
                res = self._backend("write", self.address, register, bytes(data))
                if hasattr(res, "__await__"):
                    await res
                return
            self._mem[register] = bytes(data)


class SPIDriver(BusDriver):
    """SPI full-duplex transfer driver with shared bus mutex."""

    def __init__(self, bus_name: str, chip_select: int = 0, *,
                 transfer_fn: Callable[[int, bytes], Any] | None = None,
                 bus_lock: asyncio.Lock | None = None) -> None:
        super().__init__(f"spi:{bus_name}.cs{chip_select}", bus_lock=bus_lock)
        self.chip_select = chip_select
        self._transfer_fn = transfer_fn

    async def transfer(self, tx: bytes) -> bytes:
        async with self.lock:
            if self._transfer_fn is not None:
                res = self._transfer_fn(self.chip_select, bytes(tx))
                return await res if hasattr(res, "__await__") else bytes(res)
            return bytes(tx)


class ModbusDriver(BusDriver):
    """Modbus RTU register driver with CRC-16 framing and shared RS-485 bus lock."""

    def __init__(self, bus_name: str, unit_id: int = 1, *,
                 exchange_fn: Callable[[bytes], Any] | None = None,
                 bus_lock: asyncio.Lock | None = None) -> None:
        super().__init__(f"modbus:{bus_name}#{unit_id}", bus_lock=bus_lock)
        if type(unit_id) is not int or not 1 <= unit_id <= 247:
            raise ValueError("a Modbus request expecting a reply needs a unicast unit ID")
        self.unit_id = unit_id
        self._exchange_fn = exchange_fn
        self._regs: dict[int, int] = {}

    @staticmethod
    def build_pdu(unit_id: int, func: int, body: bytes) -> bytes:
        hdr = struct.pack(">BB", unit_id, func) + body
        return hdr + struct.pack("<H", modbus_crc16(hdr))

    @staticmethod
    def verify_pdu(frame: bytes) -> tuple[int, int, bytes]:
        if len(frame) < 4:
            raise ValueError("modbus frame too short")
        expected = struct.unpack_from("<H", frame, len(frame) - 2)[0]
        actual = modbus_crc16(frame[:-2])
        if expected != actual:
            raise ValueError(f"modbus CRC mismatch: expected 0x{actual:04x}, got 0x{expected:04x}")
        return frame[0], frame[1], frame[2:-2]

    @classmethod
    def read_request(cls, unit: int, start: int, count: int) -> bytes:
        if (type(unit) is not int or not 1 <= unit <= 247 or type(start) is not int or type(count) is not int
                or not 1 <= count <= 125 or not 0 <= start <= 65536 - count):
            raise ValueError("invalid unicast Modbus holding register range")
        return cls.build_pdu(unit, 0x03, struct.pack(">HH", start, count))

    @classmethod
    def _reply(cls, frame: bytes, unit: int, function: int) -> bytes:
        source, code, body = cls.verify_pdu(frame)
        if source != unit:
            raise OSError("Modbus reply from a different unit")
        if code == (function | 0x80) and len(body) == 1:
            raise OSError(f"Modbus exception 0x{body[0]:02x}")
        if code != function:
            raise OSError("unexpected Modbus function")
        return body

    @classmethod
    def holding_reply(cls, frame: bytes, unit: int, count: int) -> list[int]:
        body = cls._reply(frame, unit, 0x03)
        if len(body) != 1 + count * 2 or body[0] != count * 2:
            raise OSError("unexpected Modbus register count")
        return list(struct.unpack_from(f">{count}H", body, 1))

    async def read_holding_registers(self, start: int, count: int) -> list[int]:
        req = self.read_request(self.unit_id, start, count)
        async with self.lock:
            if self._exchange_fn is not None:
                raw = self._exchange_fn(req)
                resp = await raw if hasattr(raw, "__await__") else bytes(raw)
                return self.holding_reply(resp, self.unit_id, count)
            return [self._regs.get(start + i, 0) for i in range(count)]

    async def write_single_register(self, address: int, value: int) -> None:
        if any(type(x) is not int or not 0 <= x <= 0xffff for x in (address, value)):
            raise ValueError("Modbus register address and value must be unsigned 16-bit integers")
        async with self.lock:
            if self._exchange_fn is not None:
                req = self.build_pdu(self.unit_id, 0x06, struct.pack(">HH", address, value))
                raw = self._exchange_fn(req)
                resp = await raw if hasattr(raw, "__await__") else bytes(raw)
                if self._reply(resp, self.unit_id, 0x06) != req[2:-2]:
                    raise OSError("Modbus write acknowledgement does not echo the request")
                return
            self._regs[address] = value


__all__ = ["BusDriver", "I2CDriver", "ModbusDriver", "SPIDriver", "modbus_crc16"]
