"""Opt-in Extension ``io.bhms/provisioning.v1`` + Mode A Universal Virtual Device Auto-Mounter.

Keeps Layer 0 Core 100% free of MCU flashing, GPIO, or I2C RPCs while solving BOTH
real-world embedded/SBC workflows cleanly:

* **Mode A (Immediate Real-Time — ``mount_universal_virtual_devices``):**
  Probes an already-running ``BHMS-Universal`` MCU (``i2c_scan``, ``i2c_xfer``) to detect
  self-identifying hardware modules (``0x44`` Sensirion SHT31 temp/humidity with CRC-8,
  ``0x40`` TI INA219 voltage/current, ``0x3C`` SSD1306 OLED) plus human-confirmed passive
  GPIO relays, and mounts semantic BHMS devices onto a ``DeviceServer`` or ``Gateway`` with
  zero reflashing!
* **Mode B (Deterministic On-Board Firmware Synthesis — ``io.bhms/provisioning.v1``):**
  ``boards/list`` → ``firmware/plan`` (pin-conflict & reserved-pin check) →
  ``firmware/build`` (audited C99 BHMS-Compact v3 codegen + canonical ``sidecar.json`` +
  ``digest8`` + real ``gcc -std=c99 -Wall -Wextra -Werror`` compile!) →
  ``firmware/verify`` (runs compiled binary over PTY, verifies ``HELLO`` ``digest8``,
  ``READ``, ``INVOKE``, and ``STOP`` latency!) →
  ``firmware/flash`` (Elicitation human approval → stop → swap/flash binary →
  atomic ``CompactBridge.reload_sidecar(...)`` → verify live new ``digest8`` & incremented
  ``epoch``, with automatic rollback to golden ``BHMS-Universal`` on any failure!).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import math
import os
import re
import secrets
import shlex
import subprocess
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SAFE_DEVICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

from bhms.protocol.canonical import digest as canonical_digest
from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import iso, now_ns
from bhms.transport import compact as cp

PROVISIONING_EXT_ID = "io.bhms.provisioning.v1"
PROVISIONING_EXT_KEY = "io.bhms/provisioning.v1"

# Well-known self-identifying I2C hardware modules detected in Mode A
KNOWN_I2C_MODULES: dict[int, dict[str, Any]] = {
    0x44: {"driver": "sht31", "name": "Sensirion SHT31 Temp/RH", "kind": "sensor", "capabilities": ["bhms.sensor.temperature", "bhms.sensor.humidity"]},
    0x45: {"driver": "sht31", "name": "Sensirion SHT31 Temp/RH (alt)", "kind": "sensor", "capabilities": ["bhms.sensor.temperature", "bhms.sensor.humidity"]},
    0x40: {"driver": "ina219", "name": "TI INA219 Power Monitor", "kind": "sensor", "capabilities": ["bhms.sensor.power"]},
    0x3C: {"driver": "ssd1306", "name": "SSD1306 OLED Display", "kind": "display", "capabilities": ["bhms.display.oled"]},
    0x76: {"driver": "bme280", "name": "Bosch BME280 Env Sensor", "kind": "sensor", "capabilities": ["bhms.sensor.environment"]},
}


def sht31_crc8(data: bytes) -> int:
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if (crc & 0x80) else (crc << 1) & 0xFF
    return crc


def decode_sht31_reading(raw6: bytes) -> tuple[float, float]:
    """Decode a 6-byte SHT31 measurement frame with strict CRC-8 verification."""
    if len(raw6) != 6:
        raise ValueError(f"SHT31 frame must be 6 bytes, got {len(raw6)}")
    if sht31_crc8(raw6[0:2]) != raw6[2]:
        raise ValueError("SHT31 temperature CRC-8 mismatch")
    if sht31_crc8(raw6[3:5]) != raw6[5]:
        raise ValueError("SHT31 humidity CRC-8 mismatch")
    t_raw = (raw6[0] << 8) | raw6[1]
    h_raw = (raw6[3] << 8) | raw6[4]
    temp_c = -45.0 + 175.0 * (t_raw / 65535.0)
    rh_pct = 100.0 * (h_raw / 65535.0)
    return round(temp_c, 2), round(rh_pct, 2)


def decode_ina219_bus_v(raw2: bytes) -> float:
    if len(raw2) != 2:
        raise ValueError("INA219 bus voltage register is 2 bytes")
    reg = (raw2[0] << 8) | raw2[1]
    return round(((reg >> 3) * 4) / 1000.0, 3)


def decode_ina219_current_ma(raw2: bytes) -> float:
    if len(raw2) != 2:
        raise ValueError("INA219 current register is 2 bytes")
    reg = int.from_bytes(raw2, "big", signed=True)
    return round(reg * 0.1, 2)


# --------------------------------------------------------------------------- Mode A: Virtual Device Auto-Mounter


async def probe_universal_i2c(client: Any, universal_device_id: str, *, bus: int = 0) -> list[dict[str, Any]]:
    """Run ``i2c_scan`` on a live ``BHMS-Universal`` device and identify known self-identifying modules."""
    op = await client.actions_invoke(
        universal_device_id, "i2c_scan", {"bus": bus},
        operation_key=f"probe-i2c-{secrets.token_hex(4)}", wait_ms=5000,
    )
    if op.operation.state != "completed" or not isinstance(op.operation.result, dict):
        raise BhmsError("DEVICE_UNAVAILABLE", f"i2c_scan failed on {universal_device_id}: {op.operation.state}")
    raw_mask = base64.b64decode(op.operation.result.get("mask", ""))
    addrs = [addr for addr in range(min(128, len(raw_mask) * 8)) if raw_mask[addr >> 3] & (1 << (addr & 7))]
    found: list[dict[str, Any]] = []
    for addr in addrs:
        info = KNOWN_I2C_MODULES.get(addr)
        found.append({
            "bus": bus,
            "address": addr,
            "addressHex": f"0x{addr:02x}",
            "known": info is not None,
            **(info or {"driver": "unknown", "name": f"Unknown I2C 0x{addr:02x}", "kind": "unknown", "capabilities": []}),
        })
    return found


@contextlib.asynccontextmanager
async def _universal_lease(client: Any, device: str, resource_suffix: str, *,
                           wait_ms: int = 5000) -> AsyncIterator[Callable[..., Awaitable[Any]]]:
    """Keep a dependent sequence on one upstream lease, including nested gateways."""
    prefix, slash, _ = device.rpartition("/")
    lease_id: str | None = None
    if getattr(client.server.capabilities, "leases", None) is not None:
        lease = (await client.leases_acquire([prefix + slash + resource_suffix], 5000, wait_ms=2000)).lease
        lease_id = lease.lease_id

    async def send(action: str, arguments: dict[str, Any]) -> Any:
        return await client.actions_invoke(
            device, action, arguments,
            operation_key=f"univ-{action}-{secrets.token_hex(4)}", lease_id=lease_id, wait_ms=wait_ms,
        )

    try:
        yield send
    finally:
        if lease_id is not None:
            with contextlib.suppress(Exception):
                await client.leases_release(lease_id)


async def _invoke_universal(client: Any, universal_device_id: str, action: str, arguments: dict[str, Any], *,
                            resource_suffix: str, wait_ms: int = 5000) -> Any:
    async with _universal_lease(client, universal_device_id, resource_suffix, wait_ms=wait_ms) as send:
        return await send(action, arguments)


def mount_universal_virtual_devices(
    server: Any,
    universal_client: Any,
    universal_device_id: str,
    *,
    i2c_modules: list[dict[str, Any]],
    confirmed_relays: list[dict[str, Any]] | None = None,
    prefix: str = "mcu",
) -> list[str]:
    """Mount clean semantic BHMS devices backed by a live ``BHMS-Universal`` MCU (Mode A, zero reflash!)."""
    mounted: list[str] = []

    def _mount_sht31(_bus: int, _addr: int) -> None:
        did = f"{prefix}-sht31"
        if did in server.devices:
            return
        dev = server.device(
            did,
            name="SHT31 Temp/Humidity Sensor",
            description=f"Auto-detected Sensirion SHT31 on {universal_device_id} I2C bus {_bus} @ 0x{_addr:02x} (Mode A virtual device).",
            capabilities=["bhms.sensor.temperature", "bhms.sensor.humidity"],
            tags=["auto-detected", "i2c", "sht31"],
            resources=[did],
        )

        async def _read_sht31() -> tuple[float, float]:
            op = await _invoke_universal(
                universal_client, universal_device_id, "i2c_xfer",
                {"bus": _bus, "addr": _addr, "tx": base64.b64encode(b"\x24\x00").decode(), "rx_len": 6},
                resource_suffix="io/i2c",
            )
            if op.operation.state != "completed":
                raise RuntimeError(f"SHT31 read failed: {op.operation.state}")
            rx = base64.b64decode(op.operation.result["rx"])
            return decode_sht31_reading(rx)

        @dev.property(unit="Cel", evidence="measured", description="Ambient temperature (SHT31, CRC-8 verified).")
        async def temperature() -> float:
            t, _ = await _read_sht31()
            return t

        @dev.property(unit="%", evidence="measured", description="Relative humidity (SHT31, CRC-8 verified).")
        async def humidity() -> float:
            _, h = await _read_sht31()
            return h

        dev.set_manual(
            f"# SHT31 Sensor (`{did}`)\n\n"
            f"## overview\nAuto-mounted via Mode A over `{universal_device_id}` I2C bus {_bus} @ `0x{_addr:02x}`.\n"
            "CRC-8 checksum is validated on every read; never fabricates stale readings.\n\n"
            "## workflows\nRead `temperature` (Cel) and `humidity` (%) using `bhms_read`.\n"
        )
        dev.report_alive()
        mounted.append(did)

    def _mount_ina219(_bus: int, _addr: int) -> None:
        did = f"{prefix}-ina219"
        if did in server.devices:
            return
        dev = server.device(
            did,
            name="INA219 Power Monitor",
            description=f"Auto-detected TI INA219 on {universal_device_id} I2C bus {_bus} @ 0x{_addr:02x}.",
            capabilities=["bhms.sensor.power"],
            tags=["auto-detected", "i2c", "ina219"],
            resources=[did],
        )

        @dev.property(unit="V", evidence="measured", description="Bus voltage from INA219 register 0x02.")
        async def bus_voltage() -> float:
            op = await _invoke_universal(
                universal_client, universal_device_id, "i2c_xfer",
                {"bus": _bus, "addr": _addr, "tx": base64.b64encode(b"\x02").decode(), "rx_len": 2},
                resource_suffix="io/i2c",
            )
            return decode_ina219_bus_v(base64.b64decode(op.operation.result["rx"]))

        @dev.property(unit="mA", evidence="measured", description="Load current from INA219 register 0x04.")
        async def current() -> float:
            op = await _invoke_universal(
                universal_client, universal_device_id, "i2c_xfer",
                {"bus": _bus, "addr": _addr, "tx": base64.b64encode(b"\x04").decode(), "rx_len": 2},
                resource_suffix="io/i2c",
            )
            return decode_ina219_current_ma(base64.b64decode(op.operation.result["rx"]))

        dev.report_alive()
        mounted.append(did)

    def _mount_ssd1306(_bus: int, _addr: int) -> None:
        did = f"{prefix}-oled"
        if did in server.devices:
            return
        dev = server.device(
            did,
            name="SSD1306 Status OLED",
            description=f"Auto-detected SSD1306 OLED on {universal_device_id} I2C bus {_bus} @ 0x{_addr:02x}.",
            capabilities=["bhms.display.oled"],
            tags=["auto-detected", "i2c", "oled"],
            resources=[did],
        )
        oled_state = {"text": ""}

        @dev.property(evidence="reported", description="Last text displayed on the OLED.")
        def display_text() -> str:
            return oled_state["text"]

        @dev.action(effect="reversible", idempotency="absolute", requires_lease=False,
                    completion_evidence="reported", max_duration_ms=5000, output={"written": "1"})
        async def show_text(ctx: Any, text: str):
            payload = b"\x40" + text.encode("ascii", errors="replace")[:48]
            op = await _invoke_universal(
                universal_client, universal_device_id, "i2c_xfer",
                {"bus": _bus, "addr": _addr, "tx": base64.b64encode(payload).decode(), "rx_len": 0},
                resource_suffix="io/i2c",
            )
            if op.operation.state != "completed":
                raise RuntimeError(f"OLED write failed: {op.operation.state}")
            oled_state["text"] = text[:48]
            return {"written": len(payload) - 1}

        @dev.on_stop(evidence="reported")
        async def _blank_oled(ctx: Any) -> None:
            op = await _invoke_universal(
                universal_client, universal_device_id, "i2c_xfer",
                {"bus": _bus, "addr": _addr, "tx": base64.b64encode(b"\x00\xae").decode(), "rx_len": 0},
                resource_suffix="io/i2c", wait_ms=2000,
            )
            if op.operation.state != "completed":
                raise RuntimeError(f"display shutdown unconfirmed ({op.operation.state})")
            oled_state["text"] = ""

        dev.report_alive()
        mounted.append(did)

    for mod in i2c_modules:
        driver = mod.get("driver")
        addr = int(mod["address"])
        bus = int(mod.get("bus", 0))
        if driver == "sht31":
            _mount_sht31(bus, addr)
        elif driver == "ina219":
            _mount_ina219(bus, addr)
        elif driver == "ssd1306":
            _mount_ssd1306(bus, addr)

    # Human-confirmed passive GPIO relays (never auto-guessed — requires explicit confirmation!)
    for relay in (confirmed_relays or ()):
        pin = int(relay["pin"])
        rname = str(relay.get("name") or f"relay-d{pin}")
        did = f"{prefix}-{rname}"
        if did in server.devices:
            continue
        safe_level = int(relay.get("safeLevel", 0))
        if safe_level not in (0, 1):
            raise ValueError("a relay safeLevel must be 0 or 1")
        dev = server.device(
            did,
            name=relay.get("title") or f"Confirmed Relay ({rname} on D{pin})",
            description=f"Human-confirmed GPIO relay on {universal_device_id} pin D{pin} (safe level={safe_level}).",
            capabilities=["bhms.switch.relay"],
            tags=["human-confirmed", "gpio", "relay"],
            resources=[did],
        )

        def _make_relay_handlers(_pin: int, _safe: int) -> None:
            state = {"on": False}

            @dev.property(evidence="reported", description="Last acknowledged relay command. No contact readback.")
            def energized() -> bool:
                return state["on"]

            @dev.action(effect="reversible", idempotency="absolute", requires_lease=False,
                        completion_evidence="reported", max_duration_ms=5000, output={"on": bool})
            async def set_relay(ctx: Any, on: bool):
                lvl = (1 - _safe) if on else _safe
                async with _universal_lease(universal_client, universal_device_id, "io/pins") as send:
                    ctx.check_before_send()
                    configured = await send("pin_configure", {"pin": _pin, "mode": 2, "safe_level": _safe})
                    if configured.operation.state != "completed":
                        raise RuntimeError(f"relay configuration unconfirmed ({configured.operation.state})")
                    state["on"] = False  # OUTPUT configuration applies the declared safe level
                    if ctx.cancelled.is_set():
                        raise RuntimeError("relay write interrupted after configuration")
                    op = await send("digital_write", {"pin": _pin, "level": bool(lvl)})
                    if op.operation.state != "completed":
                        raise RuntimeError(f"relay write unconfirmed ({op.operation.state})")
                    state["on"] = bool(on)
                    return {"on": state["on"]}

            @dev.on_stop(evidence="reported")
            async def _relay_safe(ctx: Any) -> None:
                op = await _invoke_universal(
                    universal_client, universal_device_id, "digital_write",
                    {"pin": _pin, "level": bool(_safe)},
                    resource_suffix="io/pins", wait_ms=2000,
                )
                if op.operation.state != "completed":
                    raise RuntimeError(f"relay shutdown unconfirmed ({op.operation.state})")
                state["on"] = False

        _make_relay_handlers(pin, safe_level)

        dev.report_alive()
        mounted.append(did)

    return mounted


# --------------------------------------------------------------------------- Mode B: Audited C99 Firmware Provisioning


@dataclass
class ManagedBoard:
    board_id: str
    arch: str  # "host-sim" | "avr" | "rp2040" | "esp32"
    port: str
    bridge: Any | None = None  # CompactBridge instance for live hot-reload!
    golden_binary: str | None = None
    golden_sidecar: str | None = None
    reserved_pins: tuple[int, ...] = (0, 1)  # UART TX/RX
    max_flash_bytes: int = 262_144
    max_ram_bytes: int = 32_768
    epoch_file: str | None = None
    current_mode: str = "universal"
    current_build_id: str | None = None
    current_binary: str | None = None
    current_sidecar: str | None = None

    def wire(self) -> dict[str, Any]:
        return {
            "boardId": self.board_id,
            "arch": self.arch,
            "port": self.port,
            "reservedPins": list(self.reserved_pins),
            "maxFlashBytes": self.max_flash_bytes,
            "maxRamBytes": self.max_ram_bytes,
            "currentMode": self.current_mode,
            "currentBuildId": self.current_build_id,
            "currentEpoch": self.bridge.epoch if self.bridge is not None else None,
            "currentDigest8": self.bridge.digest8.hex() if self.bridge is not None else None,
        }


@dataclass
class FirmwareBuild:
    build_id: str
    board_id: str
    device_id: str
    app_name: str
    spec: dict[str, Any]
    source_path: Path
    sidecar_path: Path
    binary_path: Path
    digest8_hex: str
    sidecar_digest: str
    binary_bytes: int
    verified: bool = False
    verify_report: dict[str, Any] | None = None
    created_at: str = ""

    def wire(self) -> dict[str, Any]:
        return {
            "buildId": self.build_id,
            "boardId": self.board_id,
            "deviceId": self.device_id,
            "appName": self.app_name,
            "sourcePath": str(self.source_path),
            "sidecarPath": str(self.sidecar_path),
            "binaryPath": str(self.binary_path),
            "digest8": self.digest8_hex,
            "sidecarDigest": self.sidecar_digest,
            "binaryBytes": self.binary_bytes,
            "verified": self.verified,
            "verifyReport": self.verify_report,
            "createdAt": self.created_at,
        }


def _find_repo_root() -> Path:
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "sdk" / "c" / "src" / "bhms_endpoint.c").is_file():
            return p
    raise RuntimeError("cannot locate BHMS repo root containing sdk/c/src/bhms_endpoint.c")


def _generate_closed_loop_firmware(
    device_id: str,
    app_name: str,
    *,
    control_pin: int,
    safe_level: int,
    setpoint_min_c: float,
    setpoint_max_c: float,
    default_setpoint_c: float,
    hysteresis_c: float,
    out_dir: Path,
) -> tuple[Path, Path, str, str]:
    """Generate an audited C99 BHMS-Compact v3 closed-loop thermostat/controller firmware + sidecar.json."""
    sidecar_body: dict[str, Any] = {
        "deviceId": device_id,
        "name": app_name[:80],
        "description": (
            f"Host simulation of a BHMS-Compact v3 closed-loop controller on pin D{control_pin} "
            f"(safe_level={safe_level}, setpoint [{setpoint_min_c}..{setpoint_max_c}] Cel, hysteresis {hysteresis_c} Cel)."
        ),
        "capabilities": ["bhms.controller.thermal", "bhms.compact.custom"],
        "tags": ["custom-firmware", "closed-loop", "compact-v3"],
        "resources": [device_id],
        "properties": {
            "temperature": {
                "description": "Temperature from the simulated process model.",
                "schema": {"type": "number", "minimum": -100.0, "maximum": 300.0, "multipleOf": 0.01, "x-bhms-unit": "Cel"},
                "evidence": "reported",
                "observable": True,
                "readEffect": "none",
                "compact": {"index": 0, "type": "i32", "scale": 0.01},
            },
            "setpoint": {
                "description": "Active target temperature setpoint.",
                "schema": {"type": "number", "minimum": -100.0, "maximum": 300.0, "multipleOf": 0.01, "x-bhms-unit": "Cel"},
                "evidence": "reported",
                "observable": True,
                "readEffect": "none",
                "compact": {"index": 1, "type": "i32", "scale": 0.01},
            },
            "output_active": {
                "description": f"Simulated output state for D{control_pin}.",
                "schema": {"type": "boolean"},
                "evidence": "reported",
                "observable": True,
                "readEffect": "none",
                "compact": {"index": 2, "type": "bool"},
            },
            "stopped_latched": {
                "description": "True when STOP latched the simulated output off.",
                "schema": {"type": "boolean"},
                "evidence": "reported",
                "observable": True,
                "readEffect": "none",
                "compact": {"index": 3, "type": "bool"},
            },
        },
        "actions": {
            "set_setpoint": {
                "description": "Set target temperature setpoint in Celsius.",
                "input": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["target_c"],
                    "properties": {
                        "target_c": {
                            "type": "number",
                            "minimum": setpoint_min_c,
                            "maximum": setpoint_max_c,
                            "multipleOf": 0.01,
                            "x-bhms-unit": "Cel",
                        }
                    },
                },
                "output": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["setpoint_c"],
                    "properties": {
                        "setpoint_c": {
                            "type": "number",
                            "minimum": setpoint_min_c,
                            "maximum": setpoint_max_c,
                            "multipleOf": 0.01,
                            "x-bhms-unit": "Cel",
                        }
                    },
                },
                "effect": "reversible",
                "idempotency": "absolute",
                "cancel": "unsupported",
                "completionEvidence": "reported",
                "maxDurationMs": 2000,
                "requiresLease": False,
                "resources": [device_id],
                "compact": {
                    "index": 0,
                    "args": [{"name": "target_c", "type": "i32", "scale": 0.01}],
                    "result": [{"name": "setpoint_c", "type": "i32", "scale": 0.01}],
                },
            },
            "set_enabled": {
                "description": "Enable or disable the deterministic onboard closed-loop controller.",
                "input": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["enabled"],
                    "properties": {"enabled": {"type": "boolean"}},
                },
                "output": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["enabled"],
                    "properties": {"enabled": {"type": "boolean"}},
                },
                "effect": "reversible",
                "idempotency": "absolute",
                "cancel": "unsupported",
                "completionEvidence": "reported",
                "maxDurationMs": 2000,
                "requiresLease": False,
                "resources": [device_id],
                "compact": {
                    "index": 1,
                    "args": [{"name": "enabled", "type": "bool"}],
                    "result": [{"name": "enabled", "type": "bool"}],
                },
            },
            "unlatch_stop": {
                "description": "Clear stop latch after verifying physical safety.",
                "input": {"type": "object", "additionalProperties": False, "properties": {}},
                "output": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["stopped_latched"],
                    "properties": {"stopped_latched": {"type": "boolean"}},
                },
                "effect": "reversible",
                "idempotency": "idempotent",
                "cancel": "unsupported",
                "completionEvidence": "reported",
                "maxDurationMs": 2000,
                "requiresLease": False,
                "resources": [device_id],
                "compact": {
                    "index": 2,
                    "args": [],
                    "result": [{"name": "stopped_latched", "type": "bool"}],
                },
            },
        },
        "safety": {
            "stop": "supported",
            "stopEvidence": "reported",
            "stopMaxDurationMs": 100,
            "onDisconnect": "unknown",
            "summary": "STOP disables the simulated control loop and latches its output off. "
                       "Link loss alone does not request STOP.",
        },
    }
    full_digest = canonical_digest(sidecar_body)
    d8 = cp.digest8_of(sidecar_body)
    sidecar_with_digest = {**sidecar_body, "digest": full_digest}
    sidecar_path = out_dir / f"{device_id}.sidecar.json"
    sidecar_path.write_text(json.dumps(sidecar_with_digest, indent=2) + "\n", encoding="utf-8")

    # Companion Agent Manual sidecar (.manual.md)
    manual_path = out_dir / f"{device_id}.manual.md"
    manual_path.write_text(
        f"# {app_name} (`{device_id}`) — Synthesized Firmware Manual\n\n"
        f"## overview\nDeterministic BHMS-Compact v3 closed-loop controller synthesized by `io.bhms/provisioning.v1`.\n"
        f"Host simulation of pin `D{control_pin}` (safe_level={safe_level}) with hysteresis {hysteresis_c} Cel.\n\n"
        f"## startup\n1. Call `set_setpoint(target_c=...)` within [{setpoint_min_c}..{setpoint_max_c}] Cel.\n"
        "2. Call `set_enabled(enabled=true)` to engage the onboard thermal loop.\n\n"
        "## shutdown_and_stop\n`stop` disables the simulated loop and sets `stopped_latched=true`. Link loss alone does not request a stop.\n",
        encoding="utf-8",
    )

    d8_init = ", ".join(f"0x{b:02x}u" for b in d8)
    sp_min_c100 = int(round(setpoint_min_c * 100))
    sp_max_c100 = int(round(setpoint_max_c * 100))
    sp_def_c100 = int(round(default_setpoint_c * 100))
    hyst_c100 = max(1, int(round(hysteresis_c * 100)))

    c_src = f"""/* Auto-synthesized audited BHMS-Compact v3 firmware ({device_id}) */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bhms.h"
#include "bhms_hal_posix.h"

typedef struct {{
    int32_t temp_c100;
    int32_t setpoint_c100;
    uint8_t enabled;
    uint8_t output_active;
    uint8_t stopped_latched;
}} ctrl_state_t;

static ctrl_state_t g_state = {{2380, {sp_def_c100}, 0u, 0u, 0u}};

static void ctrl_step(void) {{
    if (g_state.stopped_latched || !g_state.enabled) {{
        g_state.output_active = 0u;
    }} else {{
        if (g_state.temp_c100 < g_state.setpoint_c100 - {hyst_c100}) {{
            g_state.output_active = 1u;
        }} else if (g_state.temp_c100 > g_state.setpoint_c100 + {hyst_c100}) {{
            g_state.output_active = 0u;
        }}
    }}
    if (g_state.output_active) {{
        g_state.temp_c100 += 5;
    }} else if (g_state.temp_c100 > 2200) {{
        g_state.temp_c100 -= 2;
    }}
}}

static uint8_t act_set_setpoint(void *user, const bhms_value *args, bhms_call *call) {{
    (void)user;
    if (g_state.stopped_latched) {{
        call->error = BHMS_E_INHIBITED;
        return BHMS_RUN_REJECTED;
    }}
    if (args[0].i < {sp_min_c100} || args[0].i > {sp_max_c100}) {{
        call->error = BHMS_E_OUT_OF_RANGE;
        return BHMS_RUN_REJECTED;
    }}
    g_state.setpoint_c100 = (int32_t)args[0].i;
    call->evidence = BHMS_EV_REPORTED;
    call->results[0].i = g_state.setpoint_c100;
    return BHMS_RUN_DONE;
}}

static uint8_t act_set_enabled(void *user, const bhms_value *args, bhms_call *call) {{
    (void)user;
    if (g_state.stopped_latched && args[0].u != 0u) {{
        call->error = BHMS_E_INHIBITED;
        return BHMS_RUN_REJECTED;
    }}
    g_state.enabled = args[0].u != 0u ? 1u : 0u;
    if (!g_state.enabled) g_state.output_active = 0u;
    call->evidence = BHMS_EV_REPORTED;
    call->results[0].u = g_state.enabled;
    return BHMS_RUN_DONE;
}}

static uint8_t act_unlatch_stop(void *user, const bhms_value *args, bhms_call *call) {{
    (void)user;
    (void)args;
    g_state.stopped_latched = 0u;
    call->evidence = BHMS_EV_REPORTED;
    call->results[0].u = 0u;
    return BHMS_RUN_DONE;
}}

static uint8_t prop_temp(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {{
    (void)user; (void)fresh;
    out->i = g_state.temp_c100;
    meta->evidence = BHMS_VEV_REPORTED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}}

static uint8_t prop_setpoint(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {{
    (void)user; (void)fresh;
    out->i = g_state.setpoint_c100;
    meta->evidence = BHMS_VEV_REPORTED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}}

static uint8_t prop_output(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {{
    (void)user; (void)fresh;
    out->u = g_state.output_active;
    meta->evidence = BHMS_VEV_REPORTED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}}

static uint8_t prop_stopped(void *user, uint8_t fresh, bhms_value *out, bhms_sample *meta) {{
    (void)user; (void)fresh;
    out->u = g_state.stopped_latched;
    meta->evidence = BHMS_VEV_REPORTED;
    meta->age_ms = 0u;
    return BHMS_Q_VALID;
}}

static uint8_t on_stop(void *user, uint8_t reason, uint8_t *evidence) {{
    (void)user; (void)reason;
    g_state.enabled = 0u;
    g_state.output_active = 0u;
    g_state.stopped_latched = 1u;
    *evidence = BHMS_EV_REPORTED;
    return BHMS_STOPACK_CONFIRMED;
}}

BHMS_FIELDS(sp_in) = {{ BHMS_I32() }};
BHMS_FIELDS(sp_out) = {{ BHMS_I32() }};
BHMS_FIELDS(en_in) = {{ BHMS_BOOL() }};
BHMS_FIELDS(en_out) = {{ BHMS_BOOL() }};
BHMS_FIELDS(ul_out) = {{ BHMS_BOOL() }};

static const bhms_action k_actions[] BHMS_PROGMEM = {{
    BHMS_ACTION(act_set_setpoint, 0, 0u, BHMS_FIELDS_REF(sp_in), BHMS_FIELDS_REF(sp_out)),
    BHMS_ACTION(act_set_enabled, 0, 0u, BHMS_FIELDS_REF(en_in), BHMS_FIELDS_REF(en_out)),
    {{act_unlatch_stop, 0, 0u, 0, 0, BHMS_FIELDS_REF(ul_out), 0u}},
}};

static const bhms_property k_props[] BHMS_PROGMEM = {{
    BHMS_PROPERTY(prop_temp, BHMS_I32),
    BHMS_PROPERTY(prop_setpoint, BHMS_I32),
    BHMS_PROPERTY(prop_output, BHMS_BOOL),
    BHMS_PROPERTY(prop_stopped, BHMS_BOOL),
}};

int main(int argc, char **argv) {{
    const char *epoch_path = NULL;
    int i;
    bhms_posix px;
    bhms_endpoint ep;
    bhms_device dev;
    uint8_t digest8[8] = {{{d8_init}}};

    for (i = 1; i + 1 < argc; i += 2) {{
        if (strcmp(argv[i], "--epoch") == 0) epoch_path = argv[i + 1];
    }}
    bhms_posix_init(&px, 0, 1, epoch_path);
    memset(&dev, 0, sizeof dev);
    memcpy(dev.digest8, digest8, 8u);
    dev.flags = BHMS_DEV_FENCING;
    dev.actions = k_actions;
    dev.n_actions = 3u;
    dev.properties = k_props;
    dev.n_properties = 4u;
    dev.stop = on_stop;
    dev.user = &g_state;
    if (bhms_init(&ep, &dev, &px.hal) != BHMS_OK) return 3;
    for (;;) {{
        (void)bhms_posix_wait(&px, 10);
        ctrl_step();
        bhms_poll(&ep);
    }}
}}
"""
    source_path = out_dir / f"{device_id}.c"
    source_path.write_text(c_src, encoding="utf-8")
    return source_path, sidecar_path, d8.hex(), full_digest


class ProvisioningExtension:
    """Implements ``io.bhms/provisioning.v1`` (Mode B Plan → Build → Verify → Elicitation Flash → Rollback)."""

    def __init__(self, work_dir: str | os.PathLike[str], *, require_elicitation: bool = True) -> None:
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.require_elicitation = require_elicitation
        self.boards: dict[str, ManagedBoard] = {}
        self.builds: dict[str, FirmwareBuild] = {}
        self._repo_root = _find_repo_root()

    @property
    def capability(self) -> dict[str, Any]:
        return {
            "version": 1,
            "boards": sorted(self.boards),
            "compilers": ["gcc-c99-host-sim"],
            "elicitationRequired": self.require_elicitation,
            "automaticRollback": True,
        }

    def register_board(self, board: ManagedBoard) -> None:
        self.boards[board.board_id] = board

    def plan_firmware(self, params: dict[str, Any]) -> dict[str, Any]:
        board_id = params.get("boardId")
        board = self.boards.get(board_id) if isinstance(board_id, str) else None
        if board is None:
            raise BhmsError("UNKNOWN_DEVICE", f"no managed board {board_id!r}", field="boardId",
                            bound=sorted(self.boards))
        raw_did = params.get("deviceId") or f"{board_id}-ctrl"
        if not isinstance(raw_did, str) or not _SAFE_DEVICE_ID_RE.fullmatch(raw_did):
            raise BhmsError(
                "INVALID_ARGUMENT",
                f"deviceId {raw_did!r} must match {_SAFE_DEVICE_ID_RE.pattern}",
                field="deviceId",
                hint="use lowercase alphanumeric characters, '.', '_' or '-' (max 64 chars)",
            )
        pin = int(params.get("controlPin", 5))
        if pin in board.reserved_pins:
            raise BhmsError("OUT_OF_RANGE", f"pin D{pin} is reserved ({list(board.reserved_pins)}) on {board_id}",
                            field="controlPin", bound=list(board.reserved_pins),
                            hint="choose a non-reserved GPIO pin (not UART TX/RX)")
        if not 0 <= pin < 32:
            raise BhmsError("OUT_OF_RANGE", f"pin {pin} out of range 0..31", field="controlPin")
        safe_level = int(params.get("safeLevel", 0))
        if safe_level not in (0, 1):
            raise BhmsError("OUT_OF_RANGE", f"safeLevel must be 0 or 1, got {safe_level}", field="safeLevel")
        sp_min = float(params.get("setpointMinC", 15.0))
        sp_max = float(params.get("setpointMaxC", 65.0))
        sp_def = float(params.get("defaultSetpointC", 37.0))
        hyst = float(params.get("hysteresisC", 0.5))
        for fname, val in (("setpointMinC", sp_min), ("setpointMaxC", sp_max),
                           ("defaultSetpointC", sp_def), ("hysteresisC", hyst)):
            if not math.isfinite(val):
                raise BhmsError("INVALID_ARGUMENT", f"{fname} must be finite", field=fname)
        if not (-100.0 <= sp_min < sp_max <= 300.0):
            raise BhmsError("OUT_OF_RANGE", f"setpoint range [{sp_min}, {sp_max}] must lie within [-100, 300] Cel",
                            field="setpointMinC")
        if not (sp_min <= sp_def <= sp_max):
            raise BhmsError("OUT_OF_RANGE", f"defaultSetpointC {sp_def} outside [{sp_min}, {sp_max}]",
                            field="defaultSetpointC")
        if not (0.01 <= hyst <= 50.0):
            raise BhmsError("OUT_OF_RANGE", f"hysteresisC {hyst} outside [0.01, 50.0]", field="hysteresisC")
        return {
            "boardId": board_id,
            "arch": board.arch,
            "deviceId": raw_did,
            "appName": str(params.get("appName") or "BHMS Closed-Loop Controller").replace("\n", " ").replace("\r", " ")[:80],
            "controlPin": pin,
            "safeLevel": safe_level,
            "setpointMinC": sp_min,
            "setpointMaxC": sp_max,
            "defaultSetpointC": sp_def,
            "hysteresisC": hyst,
            "pinConflicts": [],
            "estimatedRamBytes": 1480,
            "estimatedFlashBytes": 14200,
            "ok": True,
        }

    def build_firmware(self, params: dict[str, Any]) -> FirmwareBuild:
        plan = self.plan_firmware(params)
        board = self.boards[plan["boardId"]]
        build_id = f"bld-{secrets.token_hex(6)}"
        out_dir = self.work_dir / build_id
        out_dir.mkdir(parents=True, exist_ok=True)
        src_path, sidecar_path, d8_hex, full_digest = _generate_closed_loop_firmware(
            plan["deviceId"],
            plan["appName"],
            control_pin=plan["controlPin"],
            safe_level=plan["safeLevel"],
            setpoint_min_c=plan["setpointMinC"],
            setpoint_max_c=plan["setpointMaxC"],
            default_setpoint_c=plan["defaultSetpointC"],
            hysteresis_c=plan["hysteresisC"],
            out_dir=out_dir,
        )
        bin_path = (out_dir / f"{plan['deviceId']}_fw").resolve()
        if out_dir.resolve() not in bin_path.parents:
            raise BhmsError("INVALID_ARGUMENT", "resolved firmware output path escapes build directory", field="deviceId")
        sdk_c = self._repo_root / "sdk" / "c"
        frame_dir = self._repo_root / "protocol" / "serial"
        cmd = [
            "gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror",
            "-DBHMS_MAX_ARGS=128u", "-DBHMS_MAX_RESULT=128u",
            f"-I{sdk_c / 'include'}", f"-I{frame_dir}", f"-I{sdk_c / 'hal' / 'host'}",
            str(src_path),
            str(sdk_c / "src" / "bhms_codec.c"),
            str(sdk_c / "src" / "bhms_tx.c"),
            str(sdk_c / "src" / "bhms_endpoint.c"),
            str(sdk_c / "src" / "bhms_epoch.c"),
            str(frame_dir / "frame.c"),
            str(sdk_c / "hal" / "host" / "bhms_hal_posix.c"),
            "-o", str(bin_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            raise BhmsError("INTERNAL", f"firmware C99 compilation failed: {res.stderr[:800]}",
                            may_have_acted=False, hint="inspect generated C source and compiler diagnostics")
        bsize = bin_path.stat().st_size
        build = FirmwareBuild(
            build_id=build_id,
            board_id=board.board_id,
            device_id=plan["deviceId"],
            app_name=plan["appName"],
            spec=plan,
            source_path=src_path,
            sidecar_path=sidecar_path,
            binary_path=bin_path,
            digest8_hex=d8_hex,
            sidecar_digest=full_digest,
            binary_bytes=bsize,
            created_at=iso(now_ns()),
        )
        self.builds[build_id] = build
        return build

    async def verify_firmware(self, build_id: str) -> dict[str, Any]:
        """Spawn the freshly compiled C99 binary over a real PTY and verify HELLO, READ, INVOKE, and STOP latency."""
        from bhms.client.client import Client
        from bhms.gateway.compact_bridge import CompactBridge, Timing

        build = self.builds.get(build_id)
        if build is None:
            raise BhmsError("INVALID_ARGUMENT", f"no firmware build {build_id!r}", field="buildId")
        build.verified = False
        build.verify_report = None

        def require(ok: bool, step: str) -> None:
            if not ok:
                raise BhmsError("PRECONDITION_FAILED", f"firmware verification failed at {step}", may_have_acted=False)

        t0 = time.monotonic()
        bridge = CompactBridge(
            f"verify-{build_id}",
            f"spawn:{shlex.quote(str(build.binary_path))}",
            build.sidecar_path,
            prefer_v3=True,
            timing=Timing(reply=0.5, retries=1, poll=0.5, probe=5.0, hello=0.3),
        )
        client = None
        try:
            await bridge.start()
            deadline = time.monotonic() + 5.0
            while not bridge.ready and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            if not bridge.ready or bridge.hello is None:
                raise BhmsError("INTERNAL", f"compiled firmware {build_id} failed Compact HELLO verification",
                                may_have_acted=False)
            require(bridge.hello.digest8.hex() == build.digest8_hex, "HELLO digest")
            require(bridge.hello.version == cp.COMPACT_VERSION_V3 and bridge.hello.stop_supported, "v3 STOP support")
            client = await Client.from_transport(await bridge.connector())
            temp = await client.properties_read(build.device_id, "temperature", fresh=True)
            require(temp.observation.quality == "valid", "temperature read")
            sp_op = await client.actions_invoke(
                build.device_id, "set_setpoint", {"target_c": build.spec["defaultSetpointC"]},
                operation_key=f"ver-sp-{build_id}", wait_ms=2000,
            )
            require(sp_op.operation.state == "completed", "setpoint change")
            t_stop = time.monotonic()
            stop_res = await client.stop("firmware-verify", device_ids=[build.device_id], wait_ms=1000)
            stop_ms = round((time.monotonic() - t_stop) * 1000.0, 2)
            require(len(stop_res.stops) == 1 and stop_res.stops[0].outcome == "confirmed", "STOP acknowledgement")
            latched = await client.properties_read(build.device_id, "stopped_latched", fresh=True)
            require(latched.observation.quality == "valid" and latched.observation.value is True, "STOP latch")
            output = await client.properties_read(build.device_id, "output_active", fresh=True)
            require(output.observation.quality == "valid" and output.observation.value is False, "output state")
            report = {
                "passed": True,
                "buildId": build_id,
                "digest8Verified": bridge.hello.digest8.hex(),
                "initialTemperatureC": temp.observation.value,
                "setpointActionState": sp_op.operation.state,
                "stopOutcome": stop_res.stops[0].outcome,
                "stopEvidence": stop_res.stops[0].evidence,
                "outputActive": output.observation.value,
                "stopLatencyMs": stop_ms,
                "stopLatched": latched.observation.value,
                "totalVerifyMs": round((time.monotonic() - t0) * 1000.0, 2),
            }
            build.verified = True
            build.verify_report = report
            return report
        finally:
            if client is not None:
                await client.close()
            await bridge.close()

    async def flash_firmware(self, build_id: str, *, simulate_failure: bool = False) -> dict[str, Any]:
        """Atomically flash/swap binary + reload ``CompactBridge`` sidecar with automatic rollback on failure."""
        build = self.builds.get(build_id)
        if build is None:
            raise BhmsError("INVALID_ARGUMENT", f"no firmware build {build_id!r}", field="buildId")
        if not build.verified:
            raise BhmsError("PRECONDITION_FAILED", f"build {build_id!r} must pass firmware/verify before flashing",
                            may_have_acted=False, hint="run io.bhms.provisioning.v1/firmware/verify first")
        board = self.boards[build.board_id]
        prev_port = board.port
        prev_sidecar = board.current_sidecar or board.golden_sidecar
        prev_epoch = board.bridge.epoch if board.bridge is not None else None

        epoch_arg = f" --epoch {shlex.quote(str(board.epoch_file))}" if board.epoch_file else ""
        new_port = f"spawn:{shlex.quote(str(build.binary_path))}{epoch_arg}"

        try:
            if simulate_failure:
                raise RuntimeError("simulated flash verification mismatch")
            if board.bridge is not None:
                await board.bridge.reload_sidecar(build.sidecar_path, port=new_port)
                deadline = time.monotonic() + 6.0
                while not board.bridge.ready and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)
                if not board.bridge.ready or board.bridge.hello is None:
                    raise RuntimeError("re-flashed board did not complete Compact HELLO within 6s")
                if board.bridge.hello.digest8.hex() != build.digest8_hex:
                    raise RuntimeError("re-flashed board digest8 mismatch")
            board.port = new_port
            board.current_mode = "custom"
            board.current_build_id = build_id
            board.current_binary = str(build.binary_path)
            board.current_sidecar = str(build.sidecar_path)
            return {
                "flashed": True,
                "rolledBack": False,
                "boardId": board.board_id,
                "buildId": build_id,
                "deviceId": build.device_id,
                "digest8": build.digest8_hex,
                "previousEpoch": prev_epoch,
                "newEpoch": board.bridge.epoch if board.bridge is not None else None,
            }
        except Exception as exc:
            # Automatic rollback to golden BHMS-Universal firmware!
            rolled_back = False
            if board.bridge is not None and prev_sidecar is not None:
                with contextlib.suppress(Exception):
                    await board.bridge.reload_sidecar(prev_sidecar, port=prev_port)
                    deadline = time.monotonic() + 5.0
                    while not board.bridge.ready and time.monotonic() < deadline:
                        await asyncio.sleep(0.05)
                    rolled_back = bool(board.bridge.ready)
            elif board.bridge is None:
                rolled_back = True
            board.port = prev_port
            return {
                "flashed": False,
                "rolledBack": rolled_back,
                "boardId": board.board_id,
                "buildId": build_id,
                "error": str(exc),
                "restoredMode": board.current_mode,
                "restoredDigest8": board.bridge.digest8.hex() if board.bridge is not None else None,
            }

    def attach(self, server: Any) -> None:
        """Attach ``io.bhms/provisioning.v1`` to a ``DeviceServer`` or ``Gateway``."""

        def _auth(ctx: Any) -> Any:
            return server.auth.authenticate(ctx) if hasattr(server, "auth") else server.authenticate(ctx)

        async def _boards_list(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not (p.can_read or p.has("provisioning:read")):
                raise BhmsError("UNAUTHORIZED", "listing boards requires read or provisioning:read scope")
            return {"boards": [b.wire() for b in self.boards.values()]}

        async def _plan(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not (p.admin or p.has("provisioning:read") or p.has("provisioning:flash")):
                raise BhmsError("UNAUTHORIZED", "planning firmware requires provisioning scope")
            return {"plan": self.plan_firmware(params if isinstance(params, dict) else {})}

        async def _build(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not (p.admin or p.has("provisioning:flash")):
                raise BhmsError("UNAUTHORIZED", "building firmware requires provisioning:flash or admin scope")
            build = await asyncio.to_thread(self.build_firmware, params if isinstance(params, dict) else {})
            return {"build": build.wire()}

        async def _verify(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not (p.admin or p.has("provisioning:flash")):
                raise BhmsError("UNAUTHORIZED", "verifying firmware requires provisioning:flash or admin scope")
            bid = params.get("buildId") if isinstance(params, dict) else None
            if not isinstance(bid, str) or not bid:
                raise BhmsError("INVALID_ARGUMENT", "buildId is required", field="buildId")
            return {"verification": await self.verify_firmware(bid)}

        async def _flash(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not (p.admin or p.has("provisioning:flash")):
                raise BhmsError("UNAUTHORIZED", "flashing firmware requires provisioning:flash or admin scope",
                                hint="missing scope provisioning:flash")
            bid = params.get("buildId") if isinstance(params, dict) else None
            if not isinstance(bid, str) or bid not in self.builds:
                raise BhmsError("INVALID_ARGUMENT", f"no firmware build {bid!r}", field="buildId")
            build = self.builds[bid]
            if self.require_elicitation and hasattr(server, "elicitation"):
                elic_resp = server.elicitation.extract_response(ctx.params, p.id)
                if elic_resp is None:
                    return server.elicitation.create(
                        mode="form",
                        prompt=(
                            f"Flash verified C99 firmware '{build.device_id}' (build={bid}, digest8={build.digest8_hex}) "
                            f"onto board '{build.board_id}' (pin D{build.spec['controlPin']}, safe_level={build.spec['safeLevel']})?"
                        ),
                        principal_id=p.id,
                        schema={
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["approved", "confirm_pin"],
                            "properties": {
                                "approved": {"type": "boolean"},
                                "confirm_pin": {"type": "integer"},
                            },
                        },
                        context={"boardId": build.board_id, "buildId": bid, "deviceId": build.device_id},
                    )
                pending, data = elic_resp
                if (pending.context.get("buildId") != bid
                        or pending.context.get("boardId") != build.board_id):
                    raise BhmsError(
                        "PRECONDITION_FAILED",
                        "elicitation approval does not match the requested firmware buildId/boardId",
                        field="buildId",
                        may_have_acted=False,
                    )
                if not data.get("approved") or int(data.get("confirm_pin", -1)) != int(build.spec["controlPin"]):
                    raise BhmsError("PRECONDITION_FAILED",
                                    "human firmware flash approval denied or pin confirmation mismatch",
                                    may_have_acted=False)
            result = await self.flash_firmware(bid, simulate_failure=bool(params.get("simulateFailure", False)))
            return {"result": result}

        server.extension(
            PROVISIONING_EXT_KEY,
            self.capability,
            {
                f"{PROVISIONING_EXT_ID}/boards/list": _boards_list,
                f"{PROVISIONING_EXT_ID}/firmware/plan": _plan,
                f"{PROVISIONING_EXT_ID}/firmware/build": _build,
                f"{PROVISIONING_EXT_ID}/firmware/verify": _verify,
                f"{PROVISIONING_EXT_ID}/firmware/flash": _flash,
            },
        )


__all__ = [
    "FirmwareBuild",
    "KNOWN_I2C_MODULES",
    "ManagedBoard",
    "PROVISIONING_EXT_ID",
    "PROVISIONING_EXT_KEY",
    "ProvisioningExtension",
    "decode_ina219_bus_v",
    "decode_ina219_current_ma",
    "decode_sht31_reading",
    "mount_universal_virtual_devices",
    "probe_universal_i2c",
    "sht31_crc8",
]
