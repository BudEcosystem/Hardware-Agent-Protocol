"""BHMS read-only absolute stage reader. No motor, reset or datum commands."""

import asyncio
from pathlib import Path
from bhms.server import DeviceFault, DeviceServer
from bhms.server.decorators import Schema


def result_schema():
    text = {"type": "string", "minLength": 1}
    digest = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
    ns = {"type": "integer", "minimum": 0, "x-bhms-unit": "ns"}
    value = {"type": "number", "x-bhms-unit": "mm"}
    natural = {"type": "integer", "minimum": 1, "x-bhms-unit": "1"}
    photo = {
        "file": {"enum": ["first.jpg", "second.jpg"]},
        "sha256": digest,
        "width": natural,
        "height": natural,
    }
    fields = {
        k: text
        for k in (
            "challenge",
            "reader_uid",
            "mount_id",
            "service_epoch",
            "host_boot_id",
        )
    }
    fields.update(
        calibration_id=digest,
        sequence=natural,
        source={"enum": ["hardware", "fixture"]},
        started_monotonic_ns=ns,
        finished_monotonic_ns=ns,
        x_mm=value,
        y_mm=value,
        uncertainty_mm={**value, "exclusiveMinimum": 0},
        sample_sha256=digest,
        exposures={
            "type": "array",
            "minItems": 2,
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": photo,
                "required": list(photo),
                "additionalProperties": False,
            },
        },
    )
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def build_server(reader, state_dir, device_id="stage-datum"):
    server = DeviceServer(
        "triact-stage-datum", state_dir=Path(state_dir), strict=True, programs=False
    )
    device = server.device(
        device_id,
        name="Absolute mechanical stage observer",
        identity={"serialNumber": reader.uid},
        capabilities=["triact.stage-datum"],
    )

    @device.property(schema=str, evidence="reported")
    def transport_source():
        return reader.source

    @device.property(schema=str, evidence="reported")
    def service_epoch():
        return reader.epoch

    @device.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output=Schema(result_schema()),
        max_duration_ms=8000,
    )
    async def measure(ctx, challenge: str):
        try:
            return await asyncio.to_thread(reader.measure, challenge)
        except (ValueError, RuntimeError, OSError) as exc:
            raise DeviceFault(
                str(exc), effect="none", proof="Read-only stage camera acquisition"
            ) from exc

    return server
