"""Read the factory iris lever and port selector through a strictly read-only BHMS device."""

import asyncio
from pathlib import Path

from bhms.server import DeviceFault, DeviceServer
from bhms.server.decorators import Schema


def result_schema(control, unit):
    text = {"type": "string", "minLength": 1}
    distance = {"type": "number", "x-bhms-unit": unit}
    ns = {"type": "integer", "minimum": 0, "x-bhms-unit": "ns"}
    fields = {
        "control": {"const": control},
        "unit": {"const": unit},
        "position": distance,
        "uncertainty": {**distance, "exclusiveMinimum": 0},
        "source": {"enum": ["hardware", "fixture"]},
        "challenge": text,
        "reader_uid": text,
        "mount_id": text,
        "calibration_id": text,
        "service_epoch": text,
        "sequence": {"type": "integer", "minimum": 1, "x-bhms-unit": "1"},
        "host_boot_id": text,
        "started_monotonic_ns": ns,
        "finished_monotonic_ns": ns,
        "sample_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
    }
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def build_server(reader, state_dir, device_id="distal-reader"):
    server = DeviceServer(
        "triact-distal-reader", state_dir=Path(state_dir), strict=True, programs=False
    )
    dev = server.device(
        device_id,
        name="Independent microscope control reader",
        identity={"serialNumber": reader.uid},
        capabilities=["triact.distal-position"],
    )

    @dev.property(schema=str, evidence="reported")
    def transport_source():
        return reader.source

    @dev.property(schema=str, evidence="reported")
    def service_epoch():
        return reader.epoch

    @dev.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output=Schema(
            {
                "oneOf": [
                    result_schema("beam_path", "mm"),
                    result_schema("iris_pct", "deg"),
                ]
            }
        ),
        max_duration_ms=5000,
    )
    async def measure(ctx, control: str, challenge: str):
        """Acquire a new, identified observation of the downstream part after the challenge."""
        try:
            return await asyncio.to_thread(reader.measure, control, challenge)
        except (ValueError, RuntimeError, OSError) as exc:
            raise DeviceFault(
                str(exc), effect="none", proof="Read-only distal observation"
            ) from exc

    return server
