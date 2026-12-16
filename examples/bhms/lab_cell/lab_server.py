"""Simulated Physical AI Lab Cell devices (microscope-1, pump-1, safety-sensor-1).

Can run over stdio (default, spawned by Gateway), unix:<path>, or ws://127.0.0.1:<port>.
Supports v0.3 blobs, streams (live PNG camera frames), challenge-response reads,
shared I2C bus serialization (bus='i2c-1'), budget-tracked actions, and hazardous action scoping.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import struct
import zlib
from pathlib import Path
from typing import Any

from bhms.runtime.authority import Policy
from bhms.server.context import Canceled
from bhms.server.decorators import Range, Schema
from bhms.server.server import DeviceServer


def make_png(width: int = 16, height: int = 16, *, rgb: tuple[int, int, int] = (32, 160, 220)) -> bytes:
    """Create a valid RGB PNG image using pure stdlib zlib + struct."""
    r, g, b = rgb
    row = b"\x00" + bytes([r, g, b]) * width
    raw = row * height
    idat = zlib.compress(raw, level=1)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


_CAPTURE_OUT = Schema({
    "type": "object",
    "additionalProperties": False,
    "required": ["blobId", "mediaType", "byteLength", "digest", "width", "height"],
    "properties": {
        "blobId": {"type": "string"},
        "mediaType": {"type": "string"},
        "byteLength": {"type": "integer", "x-bhms-unit": "By"},
        "digest": {"type": "string"},
        "width": {"type": "integer", "x-bhms-unit": "1"},
        "height": {"type": "integer", "x-bhms-unit": "1"},
    },
})

_EMIT_OUT = Schema({
    "type": "object",
    "additionalProperties": False,
    "required": ["emitted", "mediaType", "byteLength"],
    "properties": {
        "emitted": {"type": "integer", "x-bhms-unit": "1"},
        "mediaType": {"type": "string"},
        "byteLength": {"type": "integer", "x-bhms-unit": "By"},
    },
})


def build_lab_server(*, state_dir: str | None = None, memory: bool = False, gateway: bool = True,
                     token: str | None = None) -> DeviceServer:
    principals: dict[str, dict[str, Any]] = {
        "gw-uid": {"uids": [os.getuid()], "scopes": ["admin"], "gateway": bool(gateway)},
    }
    if token:
        principals["gw-token"] = {
            "tokens": ["sha256:" + hashlib.sha256(token.encode()).hexdigest()],
            "scopes": ["admin"],
            "gateway": bool(gateway),
        }
    kw: dict[str, Any] = {"policy": Policy(principals)}
    if memory:
        kw["store"] = None
    else:
        kw["state_dir"] = state_dir

    srv = DeviceServer("lab-cell-instruments", title="Lab Cell Optical & Fluidics Server", **kw)

    # ---- microscope-1 ----
    scope = srv.device(
        "microscope-1",
        name="Fluorescence Microscope",
        description="Motorized Z-stage, I2C temperature sensor, and PNG camera.",
        capabilities=["io.bhms.microscopy.v1"],
        tags=["optics", "lab", "simulator"],
        resources=["microscope-1/stage", "microscope-1/camera"],
    )
    scope.report_alive()
    state: dict[str, Any] = {
        "z_um": 120.0,
        "temp_c": 23.4,
        "level_ul": 1000.0,
        "dispensed_ul": 0.0,
        "purges": 0,
        "scope_stops": 0,
        "pump_stops": 0,
        "enclosure_closed": True,
        "interlock_ok": True,
        "bus_inflight": 0,
        "bus_max": 0,
    }

    async def _touch_bus(delay_s: float = 0.015) -> None:
        state["bus_inflight"] += 1
        state["bus_max"] = max(state["bus_max"], state["bus_inflight"])
        try:
            await asyncio.sleep(delay_s)
        finally:
            state["bus_inflight"] -= 1

    @scope.property(unit="um", evidence="simulated", bus="i2c-1")
    async def z_um(challenge: str | None = None) -> float:
        await _touch_bus(0.005)
        return state["z_um"]

    @scope.property(unit="Cel", evidence="simulated", bus="i2c-1")
    async def temperature(challenge: str | None = None) -> float:
        await _touch_bus(0.01)
        return state["temp_c"]

    @scope.property(unit="1", evidence="simulated")
    def bus_max_concurrency() -> int:
        return int(state["bus_max"])

    @scope.property(unit="1", evidence="simulated")
    def stops() -> int:
        return int(state["scope_stops"])

    @scope.action(
        effect="reversible",
        idempotency="absolute",
        requires_lease=True,
        resources=["microscope-1/stage"],
        completion_evidence="reported",
        cancel="supported",
        on_lease_loss="cancel",
        max_duration_ms=15_000,
        bus="i2c-1",
    )
    async def focus(
        ctx,
        z_um: Range(0, 5000, unit="um", step=0.1),  # noqa: F821
        duration_ms: Range(5, 10000, unit="ms", integer=True) = 25,  # noqa: F821
    ) -> {"z_um": "um"}:  # noqa: F821
        """Focus objective stage onto z_um."""
        state["bus_inflight"] += 1
        state["bus_max"] = max(state["bus_max"], state["bus_inflight"])
        try:
            if await ctx.wait_cancelled(duration_ms / 1000.0):
                raise Canceled(effect="unverified", detail="focus canceled mid-move")
            state["z_um"] = float(z_um)
            return {"z_um": state["z_um"]}
        finally:
            state["bus_inflight"] -= 1

    @scope.action(effect="none", idempotency="idempotent", max_duration_ms=5000, output=_CAPTURE_OUT)
    async def capture(
        ctx,
        exposure_ms: Range(1, 5000, unit="ms", integer=True) = 20,  # noqa: F821
        width: Range(1, 1024, unit="1", integer=True) = 16,  # noqa: F821
        height: Range(1, 1024, unit="1", integer=True) = 16,  # noqa: F821
    ) -> dict[str, Any]:
        """Capture one PNG image stored in BlobStore."""
        await asyncio.sleep(min(exposure_ms, 50) / 1000.0)
        png = make_png(int(width), int(height), rgb=(20 + (int(state["z_um"]) % 200), 180, 220))
        blob = srv.blobs.write(png, "image/png")
        return {
            "blobId": blob["blobId"],
            "mediaType": "image/png",
            "byteLength": len(png),
            "digest": blob["digest"],
            "width": int(width),
            "height": int(height),
        }

    @scope.action(effect="none", idempotency="relative", max_duration_ms=10_000, output=_EMIT_OUT)
    async def emit_frames(
        ctx,
        count: Range(1, 200, unit="1", integer=True) = 1,  # noqa: F821
        interval_ms: Range(0, 1000, unit="ms", integer=True) = 0,  # noqa: F821
        width: Range(1, 1024, unit="1", integer=True) = 16,  # noqa: F821
        height: Range(1, 1024, unit="1", integer=True) = 16,  # noqa: F821
    ) -> dict[str, Any]:
        """Push PNG frames onto stream camera_live."""
        png = make_png(int(width), int(height))
        for i in range(int(count)):
            await srv.streams.push("microscope-1", "camera_live", png, media_type="image/png",
                                   width=int(width), height=int(height), metadata={"seq_hint": i})
            if interval_ms > 0:
                await asyncio.sleep(interval_ms / 1000.0)
        return {"emitted": int(count), "mediaType": "image/png", "byteLength": len(png)}

    @scope.on_stop(evidence="reported", max_duration_ms=2000)
    async def stop_scope(ctx) -> None:
        state["scope_stops"] += 1

    # ---- pump-1 ----
    pump = srv.device(
        "pump-1",
        name="Reagent Syringe Pump",
        description="Precision microfluidic reagent dispenser with hazardous high-pressure purge.",
        capabilities=["io.bhms.fluidics.pump.v1"],
        tags=["fluidics", "lab", "simulator"],
        resources=["pump-1/plunger"],
    )
    pump.report_alive()

    @pump.property(unit="uL", evidence="simulated")
    def level_ul(challenge: str | None = None) -> float:
        return state["level_ul"]

    @pump.property(unit="uL", evidence="simulated")
    def dispensed_ul() -> float:
        return state["dispensed_ul"]

    @pump.action(
        effect="irreversible",
        idempotency="relative",
        requires_lease=True,
        resources=["pump-1/plunger"],
        completion_evidence="reported",
        cancel="supported",
        max_duration_ms=5000,
    )
    async def dispense(
        ctx,
        volume_ul: Range(1, 500, unit="uL", step=0.1),  # noqa: F821
    ) -> {"dispensed_ul": "uL", "remaining_ul": "uL"}:  # noqa: F821
        """Dispense reagent volume."""
        if await ctx.wait_cancelled(0.015):
            raise Canceled(effect="unverified", detail="dispense canceled")
        vol = float(volume_ul)
        state["dispensed_ul"] += vol
        state["level_ul"] = max(0.0, state["level_ul"] - vol)
        return {"dispensed_ul": vol, "remaining_ul": state["level_ul"]}

    @pump.action(
        effect="hazardous",
        idempotency="relative",
        requires_lease=True,
        resources=["pump-1/plunger"],
        completion_evidence="reported",
        max_duration_ms=5000,
    )
    async def purge(ctx, volume_ul: Range(10, 500, unit="uL", step=0.1) = 100.0) -> {"purged_ul": "uL"}:  # noqa: F821
        """High-pressure line purge (hazardous)."""
        await asyncio.sleep(0.01)
        state["purges"] += 1
        return {"purged_ul": float(volume_ul)}

    @pump.on_stop(evidence="reported", max_duration_ms=2000)
    async def stop_pump(ctx) -> None:
        state["pump_stops"] += 1

    # ---- safety-sensor-1 ----
    sensor = srv.device(
        "safety-sensor-1",
        name="Enclosure Safety Interlock",
        description="Read-only enclosure hatch and interlock monitor.",
        capabilities=["io.bhms.safety.sensor.v1"],
        tags=["safety", "lab", "simulator"],
        resources=["safety-sensor-1/interlock"],
    )
    sensor.report_alive()

    @sensor.property(evidence="simulated")
    def enclosure_closed(challenge: str | None = None) -> bool:
        return bool(state["enclosure_closed"])

    @sensor.property(evidence="simulated")
    def interlock_ok(challenge: str | None = None) -> bool:
        return bool(state["interlock_ok"])

    return srv


def main() -> None:
    parser = argparse.ArgumentParser(description="Lab Cell Python BHMS DeviceServer")
    parser.add_argument("url", nargs="?", default="stdio")
    parser.add_argument("--state-dir", default=os.environ.get("BHMS_STATE_DIR"))
    parser.add_argument("--memory", action="store_true")
    parser.add_argument("--gateway", action="store_true", default=True)
    parser.add_argument("--token", default=os.environ.get("BHMS_TOKEN"))
    args = parser.parse_args()
    srv = build_lab_server(state_dir=args.state_dir, memory=args.memory, gateway=args.gateway, token=args.token)
    srv.run(args.url)


if __name__ == "__main__":
    main()
