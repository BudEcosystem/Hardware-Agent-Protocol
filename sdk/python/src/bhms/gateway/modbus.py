"""Statically assigned Modbus TCP units backed by the normal BHMS server and journal."""
from __future__ import annotations

import ipaddress
import tomllib
from pathlib import Path
from typing import Any

from bhms.drivers.modbus_tcp import ModbusLink, ModbusProfile, Register, attach_modbus_tcp
from bhms.protocol.errors import BhmsError
from bhms.server.server import DeviceServer
from bhms.transport.base import Transport


def _profile(path: Path, unit: int) -> ModbusProfile:
    """Read only register declarations. The gateway config assigns the network endpoint."""
    with path.open("rb") as f:
        raw = tomllib.load(f)
    capabilities = raw.pop("capabilities", [])
    if not isinstance(capabilities, list) or not all(isinstance(c, str) for c in capabilities):
        raise ValueError("capabilities must be an array of strings")
    rows = raw.pop("registers", None)
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise ValueError("expected one or more [[registers]] in the Modbus profile")
    registers = tuple(Register(**{"unit": None, **r}) for r in rows)
    return ModbusProfile(**raw, slave=unit, capabilities=tuple(capabilities), registers=registers)


class ModbusConnector:
    """One server per configured unit. The persistent journal is independent of the TCP socket."""

    def __init__(self, name: str, state_dir: Path, profile: ModbusProfile, host: str, port: int, *,
                 interval_ms: int, reply_ms: int, reconcile: bool) -> None:
        from bhms.gateway.compact_bridge import gateway_policy

        self.modbus_endpoint = (host, port, profile.slave)

        def build_session() -> tuple[DeviceServer, ModbusLink]:
            server = DeviceServer(f"modbus-{name}", policy=gateway_policy(), programs=False,
                                  state_dir=state_dir / "modbus" / name, liveness_interval_s=interval_ms / 1000)
            link = attach_modbus_tcp(server, profile, host, port, timeout_s=reply_ms / 1000,
                                     reconcile_setpoints=reconcile)
            server.devices[profile.device_id].description()  # validate offline before serving
            return server, link

        self._build_session = build_session
        self.server, self.link = build_session()
        self.started = False
        self._closed = False

    @property
    def local_observation_epoch(self) -> str | None:
        return self.server.observations.epoch if self.started else None

    def local_observation_age(self, device_id: str, prop: str, observation: dict[str, Any]) -> int | None:
        return self.server.observations.local_age(device_id, prop, observation)

    async def __call__(self) -> Transport:
        from bhms.testing.memory import connect_in_process

        if self._closed:
            # A reused GatewayConfig needs a fresh observation epoch and TCP link.
            self.server, self.link = self._build_session()
            self._closed = False
        if not self.started:
            await self.server.start()
            self.started = True
        return await connect_in_process(self.server.rpc)

    async def aclose(self) -> None:
        try:
            if self.started:
                await self.server.close()
        finally:
            self.started = False
            self._closed = True
            await self.link.close()


def upstream_from_config(entry: dict[str, Any], base: Path, state_dir: Path):
    from bhms.gateway.config import NAME, ConfigError, UpstreamConfig

    common = {"name", "timeout_ms", "queue_size", "max_inflight", "health_interval_ms", "health_timeout_ms", "read_only"}
    extra = set(entry) - common - {"type", "host", "port", "unit_id", "profile", "reply_timeout_ms", "reconcile_setpoints"}
    name = entry.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ConfigError("invalid or missing Modbus upstream name")
    if extra:
        raise ConfigError(f"Modbus upstream {name}: unknown key(s) {sorted(extra)}")
    try:
        if not isinstance(entry.get("host"), str):
            raise ValueError("host must be the assigned IP address")
        ip = ipaddress.ip_address(entry["host"])
        if ip.is_unspecified or ip.is_multicast or str(ip) == "255.255.255.255":
            raise ValueError("expected one assigned host")
        unit = entry["unit_id"]
        reply = entry.get("reply_timeout_ms", 1000)
        if type(reply) is not int or not 1 <= reply <= 3000:
            raise ValueError("reply_timeout_ms must be an integer from 1 through 3000")
        for k in common - {"name", "read_only"}:
            if k in entry and (type(entry[k]) is not int or entry[k] < 1):
                raise ValueError(f"{k} must be a positive integer")
        profile = _profile(base / entry["profile"], unit)
        connector = ModbusConnector(name, state_dir, profile, str(ip), entry.get("port", 502),
                                    interval_ms=entry.get("health_interval_ms", 2000), reply_ms=reply,
                                    reconcile=entry.get("reconcile_setpoints", False))
        return UpstreamConfig(connector=connector, **{k: entry[k] for k in common if k in entry})
    except (KeyError, TypeError, ValueError, OSError, BhmsError) as exc:
        raise ConfigError(f"Modbus upstream {name}: invalid configuration or profile ({exc})") from exc
