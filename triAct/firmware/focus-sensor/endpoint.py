"""BHMS observation surface with no focus-motion or hard-permit actions."""

import asyncio
from pathlib import Path
from bhms.server import DeviceFault, DeviceServer
from bhms.server.decorators import OneOf, Range, Schema
from .witness import WitnessError

DEVICE = "focus-home"
TIME = Range(0, None, integer=True, unit="ns")
COUNT = Range(0, None, integer=True, unit="1")
RESULT = {
    "uid": str,
    "boot": str,
    "reader_epoch": str,
    "challenge": str,
    "host_boot_id": str,
    "sequence": COUNT,
    "issued_monotonic_ns": TIME,
    "received_monotonic_ns": TIME,
    "valid_until_monotonic_ns": TIME,
    "device_start_us": Range(0, None, integer=True, unit="us"),
    "device_end_us": Range(0, None, integer=True, unit="us"),
    "health": str,
    "state": OneOf("invalid", "uncalibrated", "blocked", "clear", "edge"),
    "normalized_shadow": Range(0, 1, unit="1", nullable=True),
    "contrast_counts": Range(-4095, 4095, unit="1"),
    "sample_phases": Schema(
        {
            "type": "array",
            "minItems": 3,
            "maxItems": 3,
            "items": {
                "type": "array",
                "minItems": 4,
                "maxItems": 4,
                "items": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 4095,
                    "x-bhms-unit": "1",
                },
            },
        }
    ),
    "scope_id": str,
    "mount_id": str,
    "calibration_id": str,
}


def build_server(reader, state_dir):
    if not reader.calibration:
        raise WitnessError(
            "Commissioned, identified hardware is required to serve observations"
        )
    server = DeviceServer(
        "triact-focus-sensor",
        state_dir=Path(state_dir) / reader.uid / reader.calibration.revision,
        strict=True,
        programs=False,
    )
    device = server.device(
        DEVICE,
        name="Independent in-travel focus reference",
        capabilities=["triact.focus-witness"],
        identity={"model": "RP2040 / TCST2202", "serialNumber": reader.uid},
        description="Separate USB observation of the focus-stage flag. The two endpoint hard trips remain independent.",
    )

    @device.property(schema=str, evidence="reported")
    def sensor_uid():
        return reader.uid

    @device.property(schema=str, evidence="reported")
    def transport_source():
        return reader.transport_source

    @device.property(schema=str, evidence="reported")
    def service_epoch():
        return reader.reader_epoch

    @device.property(schema=str, evidence="reported", validity_ms=1)
    def last_health():
        return reader.last_health

    async def acquire(ctx, challenge, park=False):
        try:
            result = await asyncio.to_thread(reader.sample, challenge, park=park)
        except (WitnessError, ValueError, OSError) as exc:
            await ctx.publish("last_health", reader.last_health)
            raise DeviceFault(
                str(exc),
                proof="Sensor-only transaction",
                effect="none",
                hint="Restore the optical reader session and reacquire a current witness.",
            ) from exc
        await ctx.publish("last_health", result["health"])
        return result

    @device.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output=RESULT,
        max_duration_ms=500,
    )
    async def observe(ctx, challenge: str):
        """Acquire new LED-off/on/off conversions after accepting this caller's unique nonce."""
        return await acquire(ctx, challenge)

    @device.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output={
            **RESULT,
            "park_state": OneOf("inside", "outside", "invalid"),
            "contact_phases": Schema(
                {
                    "type": "array",
                    "minItems": 3,
                    "maxItems": 3,
                    "items": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 255,
                        "x-bhms-unit": "1",
                    },
                }
            ),
        },
        max_duration_ms=500,
    )
    async def observe_park(ctx, challenge: str):
        """Interrogate the separate SPDT park switch and the optical flag on the same clock."""
        return await acquire(ctx, challenge, True)

    return server
