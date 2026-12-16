"""Operator-installed Bluetooth LE instrument profiles, bonds and per-device RPC adapters.

Advertisements select a local decoder. Only an authenticated, operator-paired link may serve it.
This module can parse profiles without loading the optional radio stack.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import stat
import struct
import tempfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from bhms.protocol.canonical import digest
from bhms.protocol.errors import BhmsError
from bhms.server.context import Canceled, DeviceFault, DeviceLost, Reading as Sample
from bhms.server.decorators import Range
from bhms.transport.base import Transport

_UUID = Annotated[str, Field(pattern=r"^(?:[0-9A-F]{4}|[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12})$")]
_Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
_Text = Annotated[str, Field(min_length=1, max_length=256)]
_FORMATS = {"u8": "<B", "i8": "<b", "u16le": "<H", "i16le": "<h", "u32le": "<I", "i32le": "<i"}


def peer_id(peer: str) -> str:
    """A stable local locator. Public addresses have the explicit /P qualifier."""
    if (not isinstance(peer, str) or not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}(?:/P)?", peer)
            or (not peer.endswith("/P") and (peer[0] not in "CDEF"
                                            or peer in ("C0:00:00:00:00:00", "FF:FF:FF:FF:FF:FF")))):
        raise ValueError("expected a static random address or a public address with /P")
    return "ble-" + hashlib.sha256(peer.encode()).hexdigest()[:28]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Scalar(_Record):
    encoding: Literal["u8", "i8", "u16le", "i16le", "u32le", "i32le"]
    unit: str = Field(min_length=1, max_length=32)
    minimum: FiniteFloat
    maximum: FiniteFloat
    scale: FiniteFloat = Field(default=1.0, gt=0)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if self.minimum >= self.maximum:
            raise ValueError("empty BLE range")
        self.pack(self.minimum)
        self.pack(self.maximum)
        return self

    def pack(self, value: float) -> bytes:
        if not self.minimum <= value <= self.maximum:
            raise ValueError("value outside profile")
        scale = Decimal(str(self.scale))
        raw = Decimal(str(value)) / scale
        if raw != raw.to_integral_value():
            raise ValueError("value is not representable on this characteristic")
        try:
            return struct.pack(_FORMATS[self.encoding], int(raw))
        except struct.error as exc:
            raise ValueError("value outside wire range") from exc

    def unpack(self, data: bytes) -> float:
        try:
            raw, = struct.unpack(_FORMATS[self.encoding], data)
        except struct.error as exc:
            raise ValueError("unexpected BLE characteristic width") from exc
        value = float(Decimal(raw) * Decimal(str(self.scale)))
        if not self.minimum <= value <= self.maximum:
            raise ValueError("invalid or out-of-range instrument reading")
        return value


class Characteristic(_Record):
    uuid: _UUID
    name: _Name
    description: _Text
    value: Scalar | Literal["boolean"]

    def schema_type(self) -> Any:
        if self.value == "boolean":
            return bool
        return Range(self.value.minimum, self.value.maximum, unit=self.value.unit, step=self.value.scale)

    def decode(self, data: bytes) -> float | bool:
        if self.value == "boolean":
            if data not in (b"\x00", b"\x01"):
                raise ValueError("invalid BLE boolean")
            return data == b"\x01"
        return self.value.unpack(data)


class Reading(Characteristic):
    passive: bool = False
    max_sample_age_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    evidence: Literal["reported", "measured", "simulated"] = "reported"


class Write(Characteristic):
    effect: Literal["reversible", "irreversible"]
    idempotency: Literal["absolute", "relative"]
    require_true: _Name | None = None


class Profile(_Record):
    service: _UUID
    device_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    name: str = Field(min_length=1, max_length=100)
    description: _Text
    capabilities: tuple[str, ...] = Field(min_length=1, max_length=32)
    properties: tuple[Reading, ...] = Field(min_length=1, max_length=64)
    actions: tuple[Write, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def unambiguous(self) -> Self:
        fields = self.properties + self.actions
        if len({f.name for f in fields}) != len(fields):
            raise ValueError("duplicate BLE field")
        for group in (self.properties, self.actions):
            if len({f.uuid for f in group}) != len(group):
                raise ValueError("ambiguous BLE characteristic mapping")
        for action in self.actions:
            if action.require_true and not any(
                p.name == action.require_true and p.passive and p.value == "boolean" and p.max_sample_age_ms == 0
                for p in self.properties
            ):
                raise ValueError("BLE guard must be a passive boolean sampled on read")
        return self

    @property
    def digest(self) -> str:
        return digest(self.model_dump(mode="json"))


@dataclass(frozen=True)
class BleSettings:
    hci: str
    address: str
    bonds: Path
    profiles: tuple[Profile, ...]
    scan_ms: int = 1500
    timeout_ms: int = 3000

    @classmethod
    def load(cls, raw: Any, base: Path) -> Self:
        if not isinstance(raw, dict) or set(raw) - {"hci", "address", "bonds", "profiles", "scan_ms", "timeout_ms"}:
            raise ValueError("unknown BLE configuration field")
        hci, addr, bonds, paths = (raw.get(k) for k in ("hci", "address", "bonds", "profiles"))
        if not isinstance(hci, str) or not re.fullmatch(r"usb:[0-9]{1,3}|serial:/dev/tty(?:ACM|USB|S|AMA)[0-9]+,[1-9][0-9]{3,6}", hci):
            raise ValueError("expected a dedicated local USB or serial HCI controller")
        peer_id(addr)
        if addr.endswith("/P") or not isinstance(bonds, str) or not bonds:
            raise ValueError("expected a static random local address and a private bond directory")
        if (not isinstance(paths, list) or not 1 <= len(paths) <= 32
                or any(not isinstance(p, str) or not p for p in paths)):
            raise ValueError("expected one to 32 local BLE profiles")
        profiles = tuple(Profile.model_validate_json((base / Path(p).expanduser()).read_bytes()) for p in paths)
        if len({p.service for p in profiles}) != len(profiles):
            raise ValueError("duplicate BLE service")
        scan, timeout = raw.get("scan_ms", 1500), raw.get("timeout_ms", 3000)
        if type(scan) is not int or not 100 <= scan <= 5000 or type(timeout) is not int or not 200 <= timeout <= 10000:
            raise ValueError("invalid BLE timeout")
        return cls(hci, addr, base / Path(bonds).expanduser(), profiles, scan, timeout)

    def bond_path(self, peer: str) -> Path:
        return self.bonds / (peer_id(peer) + ".json")

    @property
    def serial_port(self) -> str | None:
        return self.hci[7:].split(",", 1)[0] if self.hci.startswith("serial:") else None

    @staticmethod
    def _private(info: os.stat_result) -> bool:
        return info.st_uid == os.geteuid() and not info.st_mode & 0o077

    def _directory(self) -> None:
        info = self.bonds.lstat()
        if not stat.S_ISDIR(info.st_mode) or not self._private(info):
            raise PermissionError("BLE bond directory must be private to the gateway user")

    def prepare_bond(self, peer: str) -> Path:
        """Reject a conflicting record or unusable directory before changing the peer's pairing state."""
        path = self.bond_path(peer)
        self.bonds.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._directory()
        if os.path.lexists(path):
            raise FileExistsError("a local bond already exists for this device")
        with tempfile.TemporaryFile(dir=self.bonds):
            pass
        return path

    def save(self, peer: str, key: bytes) -> None:
        """Create a new bond only. Pairing never silently replaces a trusted peer."""
        if len(key) != 16 or key == bytes(16):
            raise ValueError("invalid bond")
        path = self.prepare_bond(peer)
        with tempfile.NamedTemporaryFile("w", dir=self.bonds, delete=False) as tmp:
            try:
                json.dump({"v": 1, "central": self.address, "peer": peer, "ltk": key.hex()}, tmp)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.link(tmp.name, path)
                directory = os.open(self.bonds, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                os.unlink(tmp.name)

    def load_key(self, peer: str) -> bytes | None:
        try:
            self._directory()
            fd = os.open(self.bond_path(peer), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(fd)
                if not self._private(info) or not stat.S_ISREG(info.st_mode) or info.st_size > 1024:
                    return None
                raw = json.loads(stream.read(1025))
            if (raw["v"] == 1 and raw["peer"] == peer and raw["central"] == self.address and raw["ltk"] != "0" * 32
                    and re.fullmatch("[0-9a-f]{32}", raw["ltk"])):
                return bytes.fromhex(raw["ltk"])
        except (KeyError, TypeError, ValueError, OSError):
            pass
        return None


@dataclass(frozen=True)
class BleBinding:
    settings: BleSettings
    peer: str
    profile: Profile
    fingerprint: str

    @staticmethod
    def _pin(settings: BleSettings, peer: str, profile: Profile, key: bytes) -> str:
        fields = [settings.hci, settings.address, peer, profile.digest]
        return "local-ble:" + hmac.digest(key, json.dumps(fields).encode(), "sha256").hex()

    @classmethod
    def select(cls, settings: BleSettings, peer: str, profile: Profile) -> Self:
        peer_id(peer)
        key = settings.load_key(peer)
        pin = cls._pin(settings, peer, profile, key) if key else ""
        return cls(settings, peer, profile, pin)

    def verified_key(self) -> bytes:
        key = self.settings.load_key(self.peer)
        if not key or not hmac.compare_digest(self.fingerprint, self._pin(self.settings, self.peer, self.profile, key)):
            raise BhmsError("PRECONDITION_FAILED", "operator BLE bond missing or changed", may_have_acted=False)
        return key


class BleConnector:
    """One in-process device server. Disconnects end the gateway session and fence queued work."""

    session_bound = True

    def __init__(self, radio: Any, binding: BleBinding, name: str, state: Path | None) -> None:
        from bhms.gateway.compact_bridge import gateway_policy
        from bhms.server.server import DeviceServer

        self.radio, self.binding = radio, binding
        self.timeout = binding.settings.timeout_ms / 1000
        self.lock = asyncio.Lock()
        self.session: Any = None
        self.watcher: asyncio.Task[None] | None = None
        self.started = False
        options: dict[str, Any] = {"store": None} if state is None else {
            "state_dir": state / "ble" / binding.fingerprint.removeprefix("local-ble:")}
        self.server = DeviceServer(f"ble-{name}", policy=gateway_policy(), programs=False, **options)
        p = binding.profile
        self.device = self.server.device(
            p.device_id, name=p.name, description=p.description, capabilities=p.capabilities, tags=["ble"],
            resources=[p.device_id], safety_summary="Bonded GATT. A write response acknowledges receipt only. "
                                                    "No physical stop. Check effects independently.")
        for field in p.properties:
            self._property(field)
        for action in p.actions:
            self._action(action)

    @property
    def local_observation_epoch(self) -> str | None:
        """Available synchronously before the local server can replay its startup event."""
        return self.server.observations.epoch if self.started else None

    def _current(self, session: Any) -> None:
        if session is None or self.session is not session:
            raise ConnectionError("BLE link changed")
        self.binding.verified_key()
        session.ensure_connected()

    def _property(self, field: Reading) -> None:
        async def get():
            session = self.session
            async with self.lock:
                try:
                    self._current(session)
                    payload = await asyncio.wait_for(session.read(field.uuid), self.timeout)
                    self._current(session)
                except BaseException:
                    if session is not None:
                        session.lost.set()
                    raise
                return Sample(field.decode(payload), latency_ms=field.max_sample_age_ms)

        self.device.property(get, name=field.name, description=field.description, schema=field.schema_type(),
                             evidence=field.evidence, read_effect="none" if field.passive else "transaction",
                             requires_lease=not field.passive, observable=field.passive,
                             resources=() if field.passive else self.device.resources,
                             timeout_ms=self.binding.settings.timeout_ms * 3 + 500)

    def _action(self, action: Write) -> None:
        guard = next((f for f in self.binding.profile.properties if f.name == action.require_true), None)

        async def put(ctx, value):
            session = self.session
            try:
                data = bytes([int(value)]) if action.value == "boolean" else action.value.pack(value)
            except ValueError as exc:
                raise DeviceFault("unrepresentable BLE value", code="OUT_OF_RANGE", proof="no write sent",
                                  effect="none") from exc
            sent = False
            async with self.lock:
                try:
                    self._current(session)
                    if guard:
                        raw = await asyncio.wait_for(session.read(guard.uuid), self.timeout)
                        if not guard.decode(raw):
                            raise DeviceFault(f"{guard.name} is false", code="PRECONDITION_FAILED",
                                              proof="write withheld before dispatch", effect="none")
                    if ctx.cancelled.is_set():
                        raise Canceled(effect="none", detail="stopped before GATT write")
                    self._current(session)
                    sent = True
                    async with asyncio.timeout(self.timeout):
                        await session.write(action.uuid, data)
                    return {"acknowledged": True}
                except (Canceled, DeviceFault):
                    raise
                except BaseException as exc:
                    if session is not None:
                        session.lost.set()
                    if not isinstance(exc, Exception):
                        raise
                    if sent:
                        raise DeviceLost("GATT write response unavailable") from None
                    raise DeviceFault("BLE identity or guard unavailable", code="DEVICE_UNAVAILABLE",
                                      proof="no write sent", effect="none") from None

        put.__annotations__ = {"value": action.schema_type()}
        self.device.action(put, name=action.name, description=action.description, output={"acknowledged": bool},
                           effect=action.effect, idempotency=action.idempotency, requires_lease=True,
                           completion_evidence="reported", on_lease_loss="finish",
                           preconditions=f"{guard.name} must be true at dispatch" if guard else None,
                           max_duration_ms=self.binding.settings.timeout_ms * 3 + 500)

    def admit(self, descriptions: dict[str, Any]) -> None:
        self._current(self.session)
        if self.device.device_id not in descriptions or self.device.status != "online":
            raise BhmsError("DEVICE_UNAVAILABLE", "BLE instrument unavailable during admission", may_have_acted=False)

    async def _watch(self, session: Any, transport: Transport) -> None:
        try:
            while not session.lost.is_set():
                try:
                    await asyncio.wait_for(session.lost.wait(), 2)
                except TimeoutError:
                    self._current(session)
                    self.device.report_alive()
        except (BhmsError, OSError):
            session.lost.set()
        finally:
            if self.session is session:
                self.device.report_unreachable()
                await transport.close()

    async def _drop(self) -> None:
        task, self.watcher = self.watcher, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        session, self.session = self.session, None
        if session:
            await session.close()

    async def __call__(self) -> Transport:
        from bhms.testing.memory import connect_in_process

        await self._drop()
        if not self.started:
            await self.server.start()
            self.started = True
        try:
            self.session = await self.radio.connect(self.binding)
            self.device.report_alive()
            assert self.server.rpc
            transport = await connect_in_process(self.server.rpc)
            self.watcher = asyncio.create_task(self._watch(self.session, transport), name="bhms-ble-link")
            return transport
        except Exception:
            await self._drop()
            raise OSError("BLE bond, encrypted link or approved GATT layout unavailable") from None

    async def aclose(self) -> None:
        await self._drop()
        if self.started:
            await self.server.close()
            self.started = False
