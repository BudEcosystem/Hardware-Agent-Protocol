"""Strict BHMS read-only station facade, without custody-changing public actions."""

import asyncio
import json
import secrets
from bhms.server import DeviceFault, DeviceServer
from bhms.server.decorators import Range
from .collector import observe_stage, profile_digest

DEVICE = "slide-identity"


def build_server(c):
    server = DeviceServer(
        "triact-slide-identity",
        state_dir=c["audit_state_dir"] / "bhms",
        strict=True,
        programs=False,
    )
    dev = server.device(
        DEVICE,
        resources=[DEVICE],
        name="Independent slide label station",
        capabilities=["triact.slide-identity"],
        identity=dict(model=c["station_id"], serialNumber=c["camera_serial"]),
    )
    epoch = secrets.token_hex(16)

    @dev.property(schema=str, evidence="reported")
    def service_epoch():
        return epoch

    @dev.property(schema=str, evidence="reported")
    def qualification_digest():
        return profile_digest(c)

    @dev.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        max_duration_ms=25000,
        output=dict(
            slide_uid=str,
            source_slot=Range(1, 6, integer=True, unit="1"),
            challenge=str,
            station_id=str,
            camera_serial=str,
            service_epoch=str,
            valid_until_monotonic_ns=Range(0, None, integer=True, unit="ns"),
            host_boot_id=str,
            receipt_json=str,
        ),
    )
    async def observe(ctx, challenge: str):
        """Read the printed mark of the seated slide and return both original camera exposure receipts."""
        try:
            async with asyncio.timeout(24):
                receipt = await observe_stage(c, challenge=challenge)
        except Exception as exc:
            raise DeviceFault(
                str(exc),
                effect="none",
                proof="Optical observer cannot move the loader",
                hint="Inspect seating, camera freshness and the qualified label pose.",
            ) from exc
        return {
            **{
                k: receipt[k]
                for k in (
                    "slide_uid",
                    "source_slot",
                    "challenge",
                    "station_id",
                    "camera_serial",
                    "valid_until_monotonic_ns",
                    "host_boot_id",
                )
            },
            "service_epoch": epoch,
            "receipt_json": json.dumps(receipt, sort_keys=True, allow_nan=False),
        }

    return server
