"""Expose commissioned, single-word Modbus TCP registers on a BHMS device server.

Only use on an operator-assigned link. Modbus TCP has no authenticated device identity.
Each profile describes one unit with passive reads and optional absolute, reversible
setpoints. No broadcast, probing for addresses, command registers or automatic retries.
A readback is reported state. It cannot verify the physical effect of writing a register.
"""

from __future__ import annotations

import asyncio
import math
import struct
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Literal

from bhms.protocol.canonical import digest
from bhms.server.context import ActionContext, DeviceFault, DeviceLost, Reconciled
from bhms.server.decorators import Range
from bhms.server.server import DeviceServer


def _word(value: Any) -> bool:
    return type(value) is int and 0 <= value <= 0xffff


def _finite(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class Register:
    """One zero-based address. Engineering value = (signed or unsigned count - offset) * scale."""

    name: str
    address: int
    table: Literal["holding", "input"]
    unit: str | None
    description: str
    scale: float = 1.0
    signed: bool = False
    evidence: str = "reported"
    minimum: float | None = None
    maximum: float | None = None
    writable: bool = False
    boolean: bool = False
    invalid_raw: int | None = None
    offset: int = 0

    def __post_init__(self) -> None:
        if not _word(self.address) or self.table not in ("input", "holding"):
            raise ValueError("expected holding or input register at a zero-based 16-bit address")
        if self.invalid_raw is not None and not _word(self.invalid_raw):
            raise ValueError("invalid_raw must be an unsigned word")
        if any(type(flag) is not bool for flag in (self.writable, self.signed, self.boolean)):
            raise ValueError("register flags must be booleans")
        if self.writable and (self.table != "holding" or self.evidence != "reported"):
            raise ValueError("only reported holding registers can be setpoints")
        if not _finite(self.scale) or self.scale <= 0 or type(self.offset) is not int or abs(self.offset) > 65535:
            raise ValueError("expected a positive finite scale and a bounded integer count offset")
        if self.boolean:
            if (self.signed or self.scale != 1 or self.offset or self.minimum is not None or self.maximum is not None
                    or self.unit is not None or self.invalid_raw in (0, 1)):
                raise ValueError("boolean registers must use plain 0 and 1")
            return
        if not self.unit:
            raise ValueError('numeric registers require a unit (use "1" for dimensionless values)')
        if self.writable and (self.minimum is None or self.maximum is None):
            raise ValueError("numeric writes require explicit minimum and maximum")
        if not all(v is None or _finite(v) for v in (self.minimum, self.maximum)):
            raise ValueError("nonfinite register bound")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("reversed register bounds")
        for bound in (self.minimum, self.maximum):
            if bound is not None and self._value(self.encode(bound)) != bound:
                raise ValueError("register bounds must round-trip exactly through the declared scale")
        if self.writable and self.invalid_raw is not None:
            if self.minimum <= self._value(self.invalid_raw) <= self.maximum:
                raise ValueError("a sentinel cannot be in the writable range")

    def _value(self, raw: int) -> float:
        count = raw - 65536 if self.signed and raw >= 32768 else raw
        return float(Decimal(count - self.offset) * Decimal(str(self.scale)))

    def decode(self, raw: int) -> float | bool:
        if not _word(raw) or raw == self.invalid_raw:
            raise ValueError(f"{self.name}: invalid or missing reading")
        if self.boolean:
            if raw not in (0, 1):
                raise ValueError(f"{self.name}: expected 0 or 1")
            return bool(raw)
        value = self._value(raw)
        if (not math.isfinite(value) or (self.minimum is not None and value < self.minimum)
                or (self.maximum is not None and value > self.maximum)):
            raise ValueError(f"{self.name}: reading outside the declared range")
        return value

    def encode(self, value: float | bool) -> int:
        """Only convert representable values, using the BHMS-DEV-071 multipleOf tolerance."""
        if self.boolean:
            if type(value) is not bool:
                raise ValueError("expected boolean")
            return int(value)
        if not _finite(value):
            raise ValueError("expected finite register value")
        if (self.minimum is not None and value < self.minimum) or (self.maximum is not None and value > self.maximum):
            raise ValueError(f"{self.name}: value outside the declared range")
        q = value / self.scale
        if not math.isfinite(q) or abs(q - round(q)) > max(1e-9, 1e-12 * abs(q)):
            raise ValueError(f"{self.name}: value must be a multiple of {self.scale}")
        count = round(q) + self.offset
        low, high = (-32768, 32767) if self.signed else (0, 65535)
        if not low <= count <= high:
            raise ValueError(f"{self.name}: value does not fit in a register")
        raw = count if count >= 0 else 65536 + count
        if raw == self.invalid_raw:
            raise ValueError(f"{self.name}: reserved sentinel")
        return raw

    def schema(self) -> Any:
        return bool if self.boolean else Range(self.minimum, self.maximum, unit=self.unit, step=self.scale)


@dataclass(frozen=True)
class ModbusProfile:
    """Reviewed map of one unit. A tag register is only for devices that journal command tokens."""

    device_id: str
    name: str
    description: str
    capabilities: tuple[str, ...]
    registers: tuple[Register, ...]
    slave: int = 1
    tag_register: int | None = None
    safety_summary: str | None = None

    def __post_init__(self) -> None:
        if type(self.slave) is not int or not 1 <= self.slave <= 247:
            raise ValueError("expected a unicast unit ID from 1 through 247")
        if not isinstance(self.registers, tuple) or not self.registers:
            raise ValueError("expected a nonempty tuple of registers")
        if len({r.name for r in self.registers}) != len(self.registers):
            raise ValueError("duplicate register name")
        addresses = {(r.table, r.address) for r in self.registers}
        if len(addresses) != len(self.registers):
            raise ValueError("ambiguous register address")
        if self.tag_register is not None and (not _word(self.tag_register) or ("holding", self.tag_register) in addresses):
            raise ValueError("expected a separate tag register")


class _Refused(Exception):
    """A matching exception 1, 2 or 3 proves this request was rejected."""


class ModbusLink:
    """One unit on an assigned TCP endpoint. Serializes each write and its readback."""

    def __init__(self, host: str, port: int, slave: int, timeout_s: float = 1.0) -> None:
        if not isinstance(host, str) or not host or not _word(port) or not port:
            raise ValueError("expected an assigned host and TCP port")
        if type(slave) is not int or not 1 <= slave <= 247 or not _finite(timeout_s) or timeout_s <= 0:
            raise ValueError("expected a unicast unit and a finite positive timeout")
        self._host, self._port, self._slave = host, port, slave
        self._timeout = timeout_s
        self._lock = asyncio.Lock()
        self._stream: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None
        self._tid = 0
        self._closed = False
        self._last_attempt: tuple[str, str] | None = None

    def _drop(self) -> None:
        if self._stream is not None:
            self._stream[1].close()
            self._stream = None

    async def close(self) -> None:
        self._closed = True
        async with self._lock:
            self._drop()

    async def _connect(self) -> None:
        if self._closed:
            raise ConnectionError("Modbus link closed")
        if self._stream and (self._stream[0].at_eof() or self._stream[1].is_closing() or self._tid >= 65533):
            self._drop()
        if not self._stream:
            async with asyncio.timeout(self._timeout):
                self._stream = await asyncio.open_connection(self._host, self._port)
            self._tid = 0

    async def _exchange(self, function: int, address: int, word: int) -> int:
        # Exactly one request in flight. Discard the stream on interruption so
        # no future request can consume a delayed or truncated reply.
        assert self._stream is not None
        reader, writer = self._stream
        self._tid += 1
        frame = struct.pack(">HHHBBHH", self._tid, 0, 6, self._slave, function, address, word)
        try:
            async with asyncio.timeout(self._timeout):
                writer.write(frame)
                await writer.drain()
                tid, protocol, length, unit = struct.unpack(">HHHB", await reader.readexactly(7))
                expected = 6 if function == 6 else 5
                if (tid, protocol, unit) != (self._tid, 0, self._slave) or length not in (3, expected):
                    raise DeviceLost("mismatched Modbus TCP header")
                body = await reader.readexactly(length - 1)
                if length == 3 and body[0] == (function | 0x80):
                    if body[1] in (1, 2, 3):
                        raise _Refused(f"Modbus exception {body[1]} at register {address}")
                    raise DeviceLost(f"Modbus exception {body[1]} at register {address}")
                if function == 6 and body == frame[7:]:
                    return word
                if function in (3, 4) and len(body) == 4 and body[:2] == bytes((function, 2)):
                    return int.from_bytes(body[2:], "big")
                raise DeviceLost("unexpected Modbus function, value, address or word count")
        except _Refused:
            raise
        except BaseException:
            self._drop()
            raise

    async def read(self, register: Register) -> int:
        async with self._lock:
            await self._connect()
            return await self._exchange(3 if register.table == "holding" else 4, register.address, 1)

    async def _write_setpoint(self, ctx: ActionContext, register: Register, raw: int) -> int:
        async with self._lock:
            try:
                await self._connect()
            except OSError as exc:
                raise DeviceFault("Modbus connection unavailable", proof="no write sent", effect="none") from exc
            ctx.check_before_send()
            self._last_attempt = ctx.operation_id, ctx.device.digest
            await self._before_write(ctx)
            try:
                await self._exchange(6, register.address, raw)
            except _Refused as exc:
                raise DeviceFault(str(exc), proof="write explicitly refused", effect="none") from exc
            try:
                return await self._exchange(3, register.address, 1)
            except _Refused as exc:
                raise DeviceLost("readback refused after write") from exc

    async def _before_write(self, ctx: ActionContext) -> None:
        """Simulation hook for tagging the following command on the same connection."""

    async def _set_value(self, ctx: ActionContext, register: Register, value: Any) -> dict[str, Any]:
        if not register.writable:
            raise ValueError("not a setpoint")
        requested = register.encode(value)
        try:
            raw = await self._write_setpoint(ctx, register, requested)
        except (OSError, asyncio.IncompleteReadError) as exc:
            raise DeviceLost("Modbus connection lost during setpoint change") from exc
        if raw != requested:
            raise DeviceFault(f"{register.name} returned word {raw} after writing {requested}",
                              partial="setpoint write acknowledged but readback differs",
                              hint="inspect the instrument before continuing")
        return {"value": register.decode(raw)}

    def _attach(self, server: DeviceServer, profile: ModbusProfile, *, tags: tuple[str, ...],
                requires_lease: bool, reconcile_setpoints: bool) -> None:
        if type(requires_lease) is not bool or type(reconcile_setpoints) is not bool:
            raise ValueError("lease and reconciliation options must be boolean")
        resource = f"{profile.device_id}/registers"
        binding = digest({"profile": asdict(profile), "host": self._host, "port": self._port})
        device = server.device(profile.device_id, name=profile.name, description=profile.description,
                               capabilities=profile.capabilities, resources=[resource],
                               tags=list(dict.fromkeys([*tags, "adapter", "modbus"])),
                               safety_summary=profile.safety_summary,
                               extensions={"io.bhms/modbus-tcp.v1": {"bindingDigest": binding, "unitId": self._slave,
                                                                    "reconcileSetpoints": reconcile_setpoints}})

        def declare(reg: Register) -> None:
            async def read_value():
                return reg.decode(await self.read(reg))

            device.property(read_value, name=reg.name, schema=reg.schema(), evidence=reg.evidence,
                            description=f"{reg.description} (Modbus {reg.table} register {reg.address})")

            if not reg.writable:
                return

            async def write_value(ctx, value):
                return await self._set_value(ctx, reg, value)

            write_value.__annotations__["value"] = reg.schema()
            device.action(write_value, name=f"set_{reg.name}", description=f"Write {reg.description}.",
                          output={"value": bool if reg.boolean else reg.unit},
                          effect="reversible", idempotency="absolute", completion_evidence="reported",
                          requires_lease=requires_lease, max_duration_ms=10_000, resources=[resource])

        for register in profile.registers:
            declare(register)

        probe = next((r for r in profile.registers if not r.writable), profile.registers[0])

        @device.liveness
        async def alive() -> bool:
            # A valid response with an invalid sensor value still proves reachability.
            await self.read(probe)
            return True

        if reconcile_setpoints:
            actions = {f"set_{r.name}": r for r in profile.registers if r.writable}

            @device.reconcile
            async def reconcile(op: dict[str, Any]) -> Reconciled | None:
                reg = actions.get(op.get("action"))
                rec = server.journal.get(op["operationId"])
                if reg is None or rec is None:
                    return None
                # A direct, unpinned invocation can only be matched in this live attachment.
                # After restart require a durable pin covering the register map and endpoint.
                if (self._last_attempt != (rec.id, device.digest)
                        and rec.private.get("descriptionDigest") != device.digest):
                    return None
                args = op.get("admittedArguments", op.get("arguments", {}))
                try:
                    expected = reg.encode(args["value"])
                    actual = await self.read(reg)
                except (KeyError, ValueError, _Refused, DeviceLost, OSError, asyncio.IncompleteReadError):
                    return None
                if actual != expected:
                    return None
                value = reg.decode(actual)
                return Reconciled("completed", evidence=f"read back {reg.name} = {value}",
                                  result={"value": value}, effect="unverified")


def attach_modbus_tcp(server: DeviceServer, profile: ModbusProfile, host: str, port: int = 502, *,
                      timeout_s: float = 1.0, tags: tuple[str, ...] = (), requires_lease: bool = True,
                      reconcile_setpoints: bool = False) -> ModbusLink:
    """Add a reviewed register map before starting the server. Close the link after the server.

    This adapter only supports passive reads and reversible absolute setpoints. If an
    exact register value suffices to recover an uncertain setpoint on an exclusive link,
    opt into reconciliation and pin the device description when invoking the action.
    A direct invocation without a pin can only be reconciled in the same live attachment.
    The recovered effect remains unverified. Never use this for pulses or command registers.
    """
    if profile.tag_register is not None:
        raise ValueError("a command tag needs an instrument-specific adapter")
    link = ModbusLink(host, port, profile.slave, timeout_s)
    link._attach(server, profile, tags=tags, requires_lease=requires_lease, reconcile_setpoints=reconcile_setpoints)
    return link
