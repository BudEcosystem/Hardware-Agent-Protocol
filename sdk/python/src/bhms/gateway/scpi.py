"""Operator-installed SCPI profiles for dedicated TCP and by-id serial instruments.

Identification selects a local description. It is neither authentication nor permission
to operate. Only the gateway's commissioning path creates a serving connector.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import ipaddress
import json
import math
import os
import re
import ssl
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from bhms.gateway.serial_discovery import CompactProfile, SerialSnapshot, _BY_ID, open_verified_line
from bhms.protocol.errors import BhmsError
from bhms.server.context import Canceled, DeviceFault, DeviceLost
from bhms.server.decorators import Range
from bhms.server.device import Device
from bhms.transport.base import Transport

_Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
_Text = Annotated[str, Field(min_length=1, max_length=256)]
_ID_FIELD = r"[A-Za-z0-9][A-Za-z0-9 ._+/-]{0,95}"
_Header = r"[A-Z][A-Z0-9]*(?::[A-Z][A-Z0-9]*)*"
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
_LIMIT = 1024


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Quantity(_Record):
    unit: str = Field(min_length=1, max_length=32)
    minimum: FiniteFloat
    maximum: FiniteFloat

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if not -9e37 < self.minimum < self.maximum < 9e37:
            raise ValueError("invalid range or includes overload sentinel")
        return self

    def as_range(self) -> Range:
        return Range(self.minimum, self.maximum, unit=self.unit)


class Reading(_Record):
    name: _Name
    description: _Text
    query: str = Field(pattern=rf"^{_Header}\?$", max_length=64)
    value: Quantity | Literal["boolean"]
    passive: bool = False
    evidence: Literal["measured", "reported", "simulated"] = "reported"

    def parse(self, reply: str) -> float | bool:
        if self.value == "boolean":
            if reply in ("0", "1"):
                return reply == "1"
        elif _NUMBER.fullmatch(reply):
            value = float(reply)
            if math.isfinite(value) and self.value.minimum <= value <= self.value.maximum:
                return value
        raise ValueError("invalid or out-of-range instrument reading")


class Command(_Record):
    name: _Name
    description: _Text
    command: str = Field(pattern=rf"^{_Header}$", max_length=64)
    value: Quantity | None = None
    require_true: _Name | None = None
    effect: Literal["reversible", "irreversible"]
    idempotency: Literal["relative", "absolute"] = "relative"


class Profile(_Record):
    manufacturer: str = Field(pattern=rf"^{_ID_FIELD}$")
    model: str = Field(pattern=rf"^{_ID_FIELD}$")
    device_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    name: str = Field(min_length=1, max_length=100)
    description: _Text
    capabilities: tuple[str, ...] = Field(min_length=1)
    properties: tuple[Reading, ...] = Field(min_length=1, max_length=64)
    actions: tuple[Command, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def unique(self) -> Self:
        names = [p.name for p in self.properties] + [a.name for a in self.actions]
        if len(set(names)) != len(names):
            raise ValueError("duplicate SCPI member name")
        flags = {p.name for p in self.properties if p.value == "boolean" and p.passive}
        if any(a.require_true and a.require_true not in flags for a in self.actions):
            raise ValueError("require_true needs a passive boolean property")
        return self

    @property
    def digest(self) -> str:
        return "sha256:" + hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def identity(raw: str) -> tuple[str, ...]:
    fields = tuple(field.strip(" ") for field in raw.split(","))
    if len(fields) != 4 or not all(re.fullmatch(_ID_FIELD, field) for field in fields):
        raise ValueError("expected manufacturer, model, serial and firmware")
    return fields


@dataclass(frozen=True)
class _TLS:
    context: ssl.SSLContext = field(repr=False)
    pin: str
    mutual: bool

    @classmethod
    def load(cls, raw: Any, base: Path) -> _TLS:
        if not isinstance(raw, dict) or set(raw) not in ({"ca_file", "spki"},
                                                         {"ca_file", "spki", "client_cert", "client_key"}):
            raise ValueError("SCPI TLS requires ca_file, spki and optionally client_cert with client_key")
        if any(not isinstance(value, str) or not value for value in raw.values()):
            raise ValueError("invalid TLS settings")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", raw["spki"]):
            raise ValueError("invalid SCPI endpoint public key pin")
        if not importlib.util.find_spec("cryptography"):
            raise ValueError("SCPI TLS pinning requires the discovery extra")
        context = ssl.create_default_context(cafile=base / Path(raw["ca_file"]).expanduser())
        if "client_cert" in raw:
            context.load_cert_chain(base / Path(raw["client_cert"]).expanduser(),
                                    base / Path(raw["client_key"]).expanduser(), password=b"")
        return cls(context, raw["spki"], "client_cert" in raw)


@dataclass(frozen=True)
class Endpoint:
    label: str
    profiles: tuple[Profile, ...]
    host: str | None = None
    port: int | None = None
    path: Path | None = None
    baud: int = 9600
    timeout_ms: int = 1000
    tls: _TLS | None = None

    @property
    def auth_mode(self) -> str:
        if self.tls:
            return "scpi-mtls" if self.tls.mutual else "scpi-tls"
        return "local-scpi"

    @property
    def assurance(self) -> str:
        return f"{self.auth_mode} endpoint {self.tls.pin}" if self.tls else "no instrument authentication"

    @property
    def address(self) -> str:
        if self.path:
            return f"{self.path} at {self.baud} baud"
        host = f"[{self.host}]" if ":" in (self.host or "") else self.host
        scheme = "tls" if self.tls else "tcp"
        return f"{scheme}://{host}:{self.port}"

    def select(self, idn: str) -> Binding | None:
        fields = identity(idn)
        for profile in self.profiles:
            if (profile.manufacturer, profile.model) == fields[:2]:
                return Binding(self, profile, ",".join(fields))
        return None

    @classmethod
    def load(cls, raw: Any, files: Any, base: Path, directory: Path,
             compact: tuple[CompactProfile, ...]) -> tuple[Endpoint, ...]:
        if not isinstance(raw, list) or not isinstance(files, list) or (raw and not files):
            raise ValueError("expected endpoint list and local scpi_profiles files")
        profiles: list[Profile] = []
        for path in files:
            if not isinstance(path, str) or not path:
                raise ValueError("expected a local SCPI profile file")
            profile = Profile.model_validate_json((base / Path(path).expanduser()).read_bytes())
            if any((p.manufacturer, p.model) == (profile.manufacturer, profile.model) for p in profiles):
                raise ValueError("ambiguous manufacturer and model")
            profiles.append(profile)
        endpoints: list[Endpoint] = []
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("expected an endpoint table")
            label = item.get("id")
            timeout = item.get("timeout_ms", 1000)
            if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,26}", label):
                raise ValueError("invalid endpoint id")
            if type(timeout) is not int or not 50 <= timeout <= 3000:
                raise ValueError("timeout_ms must be between 50 and 3000")
            fields = set(item) - {"id", "timeout_ms"}
            if fields in ({"host", "port"}, {"host", "port", "tls"}):
                host, port = item["host"], item["port"]
                if not isinstance(host, str) or "%" in host or type(port) is not int or not 1 <= port <= 65535:
                    raise ValueError("expected literal IP address and TCP port")
                ip = ipaddress.ip_address(host)
                if ip.is_multicast or ip.is_unspecified:
                    raise ValueError("expected single instrument address")
                tls = _TLS.load(item["tls"], base) if "tls" in item else None
                endpoint = cls(label, tuple(profiles), host=str(ip), port=port, timeout_ms=timeout, tls=tls)
            elif fields == {"by_id", "baud"}:
                name, baud = item["by_id"], item["baud"]
                if not isinstance(name, str) or not _BY_ID.fullmatch(name) or any(p.matches(name) for p in compact):
                    raise ValueError("invalid or already assigned by_id")
                import termios
                if type(baud) is not int or baud < 1 or not hasattr(termios, f"B{baud}"):
                    raise ValueError("unsupported baud rate")
                endpoint = cls(label, tuple(profiles), path=directory.absolute() / name, baud=baud, timeout_ms=timeout)
            else:
                raise ValueError("specify exactly host and port or by_id and baud")
            if any(e.label == label or (e.path, e.host, e.port) == (endpoint.path, endpoint.host, endpoint.port)
                   for e in endpoints):
                raise ValueError("duplicate endpoint id or address")
            endpoints.append(endpoint)
        for p in profiles:
            # Validate the generated BHMS declarations before any instrument can be contacted.
            dummy = cls("validation", (p,))
            adapter = _Adapter(Binding(dummy, p, f"{p.manufacturer},{p.model},serial,firmware"))
            adapter.declare(None).description()
        return tuple(endpoints)

    async def inspect(self) -> tuple[str, SerialSnapshot | None]:
        from bhms.drivers.instruments import SCPIDriver

        channel = _Line(self)
        driver = SCPIDriver(self.label, channel=channel)
        try:
            async with asyncio.timeout(self.timeout_ms / 1000):
                await driver.connect()
                return ",".join(identity(await driver.idn())), channel.snapshot
        finally:
            await driver.disconnect()


@dataclass(frozen=True)
class Binding:
    endpoint: Endpoint
    profile: Profile
    idn: str

    @property
    def fingerprint(self) -> str:
        fields = [self.endpoint.label, self.endpoint.address, self.endpoint.timeout_ms, self.profile.digest, self.idn]
        if self.endpoint.tls:
            fields.extend((self.endpoint.auth_mode, self.endpoint.tls.pin))
        return "local-scpi:" + hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


class _Line:
    """One request at a time. No background serial queue and no reuse after framing errors."""

    def __init__(self, endpoint: Endpoint, pending: SerialSnapshot | None = None) -> None:
        self.endpoint, self.pending = endpoint, pending
        self.snapshot: SerialSnapshot | None = None
        self.fd: int | None = None
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None

    async def open(self) -> None:
        e = self.endpoint
        if e.path is None:
            self.reader, self.writer = await asyncio.open_connection(
                e.host, e.port, limit=_LIMIT, ssl=e.tls.context if e.tls else None)
            if e.tls:
                from bhms.runtime.auth_enterprise import cert_spki_fingerprint

                tls = self.writer.get_extra_info("ssl_object")
                cert = tls.getpeercert(binary_form=True) if tls else None
                if not cert or cert_spki_fingerprint(cert) != e.tls.pin:
                    raise ssl.SSLCertVerificationError("SCPI endpoint key mismatch")
        else:
            self.snapshot = SerialSnapshot.read(e.path)
            if self.snapshot is None or (self.pending and self.snapshot != self.pending):
                raise OSError("missing or replaced SCPI serial line")
            self.fd = open_verified_line(e.path, self.snapshot, e.baud)

    async def close(self) -> None:
        if self.writer:
            self.writer.close()
            self.writer = self.reader = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    async def write(self, data: bytes) -> None:
        if self.writer:
            self.writer.write(data)
            await self.writer.drain()
        else:
            if self.fd is None or not self.endpoint.path or self.snapshot != SerialSnapshot.read(self.endpoint.path):
                raise OSError("SCPI serial line changed")
            if os.write(self.fd, data) != len(data):
                raise OSError("incomplete serial write")

    async def _read(self) -> bytes:
        if self.reader:
            return await self.reader.read(_LIMIT + 1)
        if self.fd is None:
            raise OSError("line closed")
        loop = asyncio.get_running_loop()
        readable = asyncio.Event()
        loop.add_reader(self.fd, readable.set)
        try:
            await readable.wait()
            return os.read(self.fd, _LIMIT + 1)
        finally:
            loop.remove_reader(self.fd)

    async def read_until(self, delimiter: bytes = b"\n", *, timeout_s: float = 1.0) -> bytes:
        data = bytearray()
        async with asyncio.timeout(timeout_s):
            while delimiter not in data:
                piece = await self._read()
                if not piece or len(data) + len(piece) > _LIMIT:
                    raise OSError("incomplete or excessive SCPI reply")
                data.extend(piece)
        if not re.fullmatch(rb"[\x20-\x7e]+\r?\n", data):
            raise OSError("unexpected SCPI framing")
        return bytes(data)


class _Adapter:
    def __init__(self, binding: Binding, pending: SerialSnapshot | None = None) -> None:
        from bhms.drivers.instruments import SCPIDriver

        self.binding = binding
        self.line = _Line(binding.endpoint, pending)
        self.timeout = binding.endpoint.timeout_ms / 1000
        self.driver = SCPIDriver(binding.endpoint.label, channel=self.line, timeout_s=self.timeout)
        self.lock = asyncio.Lock()
        self.identity_failure: str | None = None

    async def _identify(self) -> None:
        """Only fixed diagnostic categories may reach logs. Identity text comes from the peer."""
        self.identity_failure = "SCPI identity unavailable"
        try:
            async with asyncio.timeout(self.timeout):
                if not self.driver.connected:
                    await self.driver.connect()
                observed = ",".join(identity(await self.driver.idn()))
        except TimeoutError:
            self.identity_failure = "SCPI identity timed out"
            raise
        except ssl.SSLCertVerificationError:
            self.identity_failure = "SCPI endpoint verification failed"
            raise
        except ValueError:
            self.identity_failure = "SCPI identity malformed"
            raise
        if observed != self.binding.idn:
            self.identity_failure = "SCPI identity changed"
            raise OSError(self.identity_failure)
        self.identity_failure = None

    async def exchange(self, *, query: str | None = None, command: str | None = None,
                       guard: Reading | None = None, cancelled: asyncio.Event | None = None) -> str:
        # Keep the identity check, command and both acknowledgements indivisible.
        async with self.lock:
            dispatched = False
            try:
                await self._identify()
                if query:
                    return await self.driver.query(query)
                if command:
                    if guard and not guard.parse(await self.driver.query(guard.query)):
                        raise DeviceFault(f"{guard.name} is false", code="PRECONDITION_FAILED", effect="none",
                                          proof="the command was withheld before dispatch")
                    if cancelled is not None and cancelled.is_set():
                        raise Canceled(effect="none", detail="stop before SCPI command dispatch")
                    async with asyncio.timeout(3 * self.timeout):
                        dispatched = True
                        await self.driver.write(command)
                        done = await self.driver.query("*OPC?")
                        error = await self.driver.query("SYST:ERR?")
                        if done not in ("1", "+1") or not re.fullmatch(r'\+?0,\s*"[^"]*"', error):
                            raise OSError("SCPI completion unconfirmed")
                return ""
            except (Canceled, DeviceFault):
                raise
            except BaseException as exc:
                await self.driver.disconnect()
                self.dev.report_unreachable()
                if not isinstance(exc, Exception):
                    raise
                if command and not dispatched:
                    raise DeviceFault(self.identity_failure or "SCPI precondition check failed", code="DEVICE_UNAVAILABLE",
                                      proof="the command was withheld before dispatch", effect="none") from exc
                # No proof of non-execution after a write. The executor journals an unknown outcome.
                if dispatched:
                    raise DeviceLost("SCPI command completion could not be confirmed") from exc
                raise OSError(self.identity_failure or "SCPI exchange failed") from exc

    async def probe(self) -> bool:
        try:
            await self.exchange()
            return True
        except OSError:
            return False

    def _declare_command(self, spec: Command) -> None:
        guard = next((p for p in self.binding.profile.properties if p.name == spec.require_true), None)

        async def fixed(ctx):
            await self.exchange(command=spec.command, guard=guard, cancelled=ctx.cancelled)
            return {"acknowledged": True}

        async def numeric(ctx, value):
            await self.exchange(command=f"{spec.command} {float(value)!r}", guard=guard, cancelled=ctx.cancelled)
            return {"acknowledged": True}

        if spec.value:
            numeric.__annotations__ = {"value": spec.value.as_range()}
        self.dev.action(numeric if spec.value else fixed, name=spec.name, description=spec.description,
                        output={"acknowledged": bool}, effect=spec.effect, idempotency=spec.idempotency,
                        requires_lease=True, completion_evidence="reported", on_lease_loss="finish",
                        preconditions=f"{guard.name} must be true at dispatch" if guard else None,
                        max_duration_ms=7 * self.binding.endpoint.timeout_ms + 500)

    def declare(self, server: Any) -> Device:
        profile = self.binding.profile
        fields = identity(self.binding.idn)
        make = server.device if server else lambda device_id, **kw: Device(None, device_id, **kw)
        link = "Pinned TLS endpoint" if self.binding.endpoint.tls else "Unauthenticated dedicated link"
        self.dev = make(profile.device_id, name=profile.name, description=profile.description,
                        capabilities=profile.capabilities, tags=["scpi"], resources=[profile.device_id],
                        identity=dict(zip(("manufacturer", "model", "serialNumber", "firmwareVersion"), fields)),
                        safety_summary=f"{link}. No physical stop. Check state after link loss.")
        self.dev.liveness(self.probe, interval_s=5, timeout_s=6 * self.timeout + 1)
        for spec in profile.properties:
            async def getter(reading=spec):
                return reading.parse(await self.exchange(query=reading.query))

            self.dev.property(getter, name=spec.name, description=spec.description,
                              schema=bool if spec.value == "boolean" else spec.value.as_range(), evidence=spec.evidence,
                              read_effect="none" if spec.passive else "transaction", requires_lease=not spec.passive,
                              observable=spec.passive, resources=() if spec.passive else self.dev.resources,
                              timeout_ms=3 * self.binding.endpoint.timeout_ms + 500)
        for action in profile.actions:
            self._declare_command(action)
        return self.dev


class ScpiConnector:
    """Serve a pinned instrument via the normal device executor, policy, lease and operation journal."""

    def __init__(self, binding: Binding, name: str, state: Path | None, pending: SerialSnapshot | None = None,
                 *, restore_turn: asyncio.Lock | None = None) -> None:
        from bhms.gateway.compact_bridge import gateway_policy
        from bhms.server.server import DeviceServer

        self.restore_turn = restore_turn
        self.adapter = _Adapter(binding, pending)
        options: dict[str, Any] = {"store": None} if state is None else {
            "state_dir": state / "scpi" / binding.fingerprint.removeprefix("local-scpi:")}
        self.server = DeviceServer(f"scpi-{name}", policy=gateway_policy(), programs=False, **options)
        self.device = self.adapter.declare(self.server)
        self.started = False

    @property
    def local_observation_epoch(self) -> str | None:
        """Available synchronously before the local server can replay its startup event."""
        return self.server.observations.epoch if self.started else None

    def local_observation_age(self, device_id: str, prop: str, observation: dict[str, Any]) -> int | None:
        """The local device server timestamps the beginning of each SCPI query on the gateway clock."""
        return self.server.observations.local_age(device_id, prop, observation)

    def admit(self, descriptions: dict[str, Any]) -> None:
        line = self.adapter.line
        if (self.device.status != "online" or self.device.device_id not in descriptions
                or (line.endpoint.path and line.pending != SerialSnapshot.read(line.endpoint.path))):
            raise BhmsError("DEVICE_UNAVAILABLE", "SCPI instrument unavailable during admission", may_have_acted=False)
        line.pending = None

    async def __call__(self) -> Transport:
        from bhms.testing.memory import connect_in_process

        if not self.started:
            if self.restore_turn is not None:
                # Each local server opens its own journal synchronously before
                # its first await. Space these opens across event loop turns so
                # outstanding identity replies can run. Never serialize the I/O.
                async with self.restore_turn:
                    await asyncio.sleep(0)
                self.restore_turn = None
            await self.server.start()
            self.started = True
        elif await self.adapter.probe():
            self.device.report_alive()
        if self.device.status != "online":
            raise OSError(self.adapter.identity_failure or "SCPI instrument offline")
        assert self.server.rpc
        return await connect_in_process(self.server.rpc)

    async def aclose(self) -> None:
        try:
            if self.started:
                await self.server.close()
                self.started = False
        finally:
            await self.adapter.driver.disconnect()
