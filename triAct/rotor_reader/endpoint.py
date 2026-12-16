"""A read-only BHMS surface for a single enrolled motor-shaft transducer."""

import asyncio
from pathlib import Path
from bhms.server import DeviceFault, DeviceServer
from bhms.server.decorators import OneOf, Range, Schema
from .reader import WitnessError

DEVICE = "rotor-phase"
UINT = Range(0, None, integer=True, unit="1")
DEG = Range(0, 360, unit="degree")
TIME = Range(0, None, integer=True, unit="ns")
BOUNDS = {
    "type": "object",
    "additionalProperties": False,
    "required": ["rotor_angle_deg", "error_deg", "span_deg"],
    "properties": {
        k: {"type": "number", "minimum": 0, "x-bhms-unit": "degree"}
        for k in ("rotor_angle_deg", "error_deg", "span_deg")
    },
}
RESULT = {
    **{
        k: str
        for k in (
            "schema",
            "axis",
            "pod_uid",
            "reader_uid",
            "head_uid",
            "mount_id",
            "calibration_id",
            "calibration_digest",
            "reader_boot",
            "challenge",
            "host_boot_id",
            "service_epoch",
        )
    },
    "evidence": OneOf("fixture", "physical"),
    "sequence": UINT,
    "issued_monotonic_ns": TIME,
    "received_monotonic_ns": TIME,
    "valid_until_monotonic_ns": TIME,
    "phase_index": Range(0, 31, integer=True, unit="1"),
    "mechanical_bin": Range(0, 159, integer=True, unit="1"),
    "rotor_angle_deg": DEG,
    "error_deg": DEG,
    "die_bounds": Schema(
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["bottom", "top"],
            "properties": {"bottom": BOUNDS, "top": BOUNDS},
        }
    ),
    "samples": Schema(
        {
            "type": "array",
            "minItems": 6,
            "maxItems": 6,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["die", "raw", "status", "at_us"],
                "properties": {
                    "die": {"enum": ["bottom", "top"], "type": "string"},
                    "raw": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 4095,
                        "x-bhms-unit": "1",
                    },
                    "status": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 255,
                        "x-bhms-unit": "1",
                    },
                    "at_us": {"type": "integer", "minimum": 0, "x-bhms-unit": "us"},
                },
            },
        }
    ),
}


def build_server(reader, state_dir):
    c = reader.calibration
    c.check()
    server = DeviceServer(
        "triact-rotor-reader",
        state_dir=Path(state_dir) / c.head_uid / c.digest,
        strict=True,
        programs=False,
    )
    device = server.device(
        DEVICE,
        name="Absolute motor rotor phase",
        capabilities=["triact.rotor-phase-read"],
        identity={"model": "AS5200L/24AA02E48", "serialNumber": c.head_uid},
    )

    @device.property(schema=str, evidence="reported")
    def service_epoch():
        return reader.service_epoch

    @device.property(schema=str, evidence="reported")
    def head_uid():
        return c.head_uid

    @device.property(schema=str, evidence="reported")
    def calibration_digest():
        return c.digest

    @device.property(schema=str, evidence="reported")
    def evidence_class():
        return c.evidence

    @device.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output=RESULT,
        max_duration_ms=450,
    )
    async def observe_rotor_phase(ctx, challenge: str):
        """Acquire fresh independent die observations and identify one motor-shaft phase bin."""
        try:
            return await asyncio.to_thread(reader.observe, challenge)
        except (WitnessError, OSError, ValueError) as e:
            raise DeviceFault(
                str(e), effect="none", proof="Read-only rotor acquisition"
            ) from e

    return server
