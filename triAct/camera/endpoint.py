"""Physical camera's BHMS device description and local client."""

import asyncio
import hashlib
import threading

from bhms.client import Client
from bhms.server import Canceled, DeviceFault, DeviceServer
from bhms.server.decorators import OneOf, Range

from .owner import CameraError, ExposureCanceled

DEVICE = "camera-1"
COUNT = Range(0, None, unit="1", integer=True)
OPTIONAL_SEQ = Range(0, 0xFFFFFFFF, unit="1", integer=True, nullable=True)
OPTIONAL_US = Range(0, None, unit="us", integer=True, nullable=True)


def build_server(owner):
    if owner.connection != "streaming":
        raise CameraError("Open and identify the camera before advertising its endpoint")
    # Namespace durable keys by camera identity and capture directory.
    identity_hash = hashlib.sha256(
        (owner.camera_id + "\0" + owner.expected_serial).encode()
    ).hexdigest()
    server = DeviceServer(
        "triact-toupcam",
        state_dir=owner.output / ".bhms" / identity_hash,
        strict=True,
        programs=False,
    )
    dev = server.device(
        DEVICE,
        resources=[DEVICE],
        name="Trinocular raw camera",
        capabilities=["triact.raw-camera"],
        identity={
            "manufacturer": "ToupTek",
            "model": owner.identity["model"],
            "serialNumber": owner.expected_serial,
            "firmwareVersion": owner.identity["firmware"],
        },
        description="Single selected ToupCam USB device. Raw files reside on the acquisition host.",
    )

    @dev.property(schema=str, evidence="reported")
    def camera_id():
        """Opaque SDK ID of the selected physical camera."""
        return owner.camera_id

    @dev.property(
        schema=OneOf("streaming", "disconnected", "closed"), evidence="reported", validity_ms=1
    )
    def connection():
        """Handle state, updated by SDK disconnect/error events and acquisition failures."""
        return owner.connection

    @dev.property(schema=str, evidence="reported")
    def last_frame_id():
        """Last successfully published frame this process, empty until its first capture."""
        return owner.last_frame_id

    duration = Range(1, 0xFFFFFFFF, unit="us", integer=True)
    exposure_range = Range(
        owner.exposure_limits["min_us"], owner.exposure_limits["max_us"], unit="us", integer=True
    )

    @dev.property(
        schema={k: duration for k in ("min_us", "max_us", "default_us")}, evidence="reported"
    )
    def exposure_limits():
        """Selected camera range and endpoint's fixed requested exposure, in microseconds."""
        if owner.connection != "streaming":
            raise CameraError("Exposure limits unavailable while the camera is disconnected")
        return dict(owner.exposure_limits)

    result = {
        "frame_id": str,
        "raw": str,
        "metadata": str,
        "sha256": str,
        "width": COUNT,
        "height": COUNT,
        "valid_bits": COUNT,
        "sequence": OPTIONAL_SEQ,
        "device_timestamp_us": OPTIONAL_US,
        "exposure_us": Range(0, None, unit="us", integer=True),
        "exposure_source": OneOf("frame_info", "configured_readback"),
        "stream_epoch": str,
        "serial": str,
        "fourcc": str,
    }

    @dev.action(
        effect="none",
        resources=[DEVICE],
        idempotency="relative",
        completion_evidence="reported",
        output=result,
        max_duration_ms=int(owner.timeout_s * 1000) + 5000,
    )
    async def capture(ctx):
        """Flush pending images and retain one newly identified raw sensor frame plus provenance."""
        try:
            frame = await asyncio.to_thread(owner.capture, ctx.operation_id)
        except CameraError as exc:
            await ctx.publish("connection", owner.connection)
            raise DeviceFault(
                str(exc),
                proof="No new frame artifact was published",
                effect="none",
                hint="Inspect camera identity and ownership; use a new key for a new acquisition.",
            ) from exc
        await ctx.publish("connection", owner.connection)
        await ctx.publish("last_frame_id", frame["frame_id"])
        return frame

    @dev.action(
        effect="reversible",
        resources=[DEVICE],
        idempotency="relative",
        cancel="supported",
        completion_evidence="reported",
        output={
            **result,
            **{
                k: duration
                for k in (
                    "requested_exposure_us",
                    "configured_exposure_us",
                    "default_exposure_us",
                    "restored_exposure_us",
                )
            },
        },
        max_duration_ms=int(3000 * owner.timeout_s) + 5000,
    )
    async def capture_at_exposure(ctx, exposure_us: exposure_range):
        """Capture at a manual exposure and witness the fixed exposure restored before publication."""
        stopping = threading.Event()
        worker = asyncio.create_task(
            asyncio.to_thread(
                owner.capture_at_exposure, ctx.operation_id, exposure_us, stopping.is_set
            )
        )
        canceled = asyncio.create_task(ctx.cancelled.wait())
        try:
            done, _ = await asyncio.wait((worker, canceled), return_when=asyncio.FIRST_COMPLETED)
            if canceled in done:
                stopping.set()
            frame = await asyncio.shield(worker)
        except ExposureCanceled as exc:
            raise Canceled(effect="unverified", detail=str(exc)) from exc
        except CameraError as exc:
            await ctx.publish("connection", owner.connection)
            raise DeviceFault(
                str(exc),
                partial="Trial configuration may have been applied; no frame published",
                hint="Inspect camera state; a retired handle is reconfigured on the next capture.",
            ) from exc
        except asyncio.CancelledError:
            stopping.set()
            # A task cancellation cannot interrupt a vendor call in the worker. Keep
            # the interlocked owner and let restoration finish before releasing resources.
            await asyncio.gather(asyncio.shield(worker), return_exceptions=True)
            raise
        finally:
            stopping.set()
            canceled.cancel()
            await asyncio.gather(canceled, return_exceptions=True)
        await ctx.publish("connection", owner.connection)
        await ctx.publish("last_frame_id", frame["frame_id"])
        return frame

    return server


async def snap(target, key, token=None, *, exposure_us=None):
    action = "capture" if exposure_us is None else "capture_at_exposure"
    arguments = {} if exposure_us is None else {"exposure_us": exposure_us}
    async with await Client.connect(target, token=token, strict=True) as client:
        op = (
            await client.actions_invoke(DEVICE, action, arguments, operation_key=key, wait_ms=5000)
        ).operation
        while not op.settled:
            op = (await client.operations_wait(op.operation_id, 5000)).operation
        if op.state != "completed":
            raise CameraError(f"Capture {op.operation_id} {op.state}: {op.error}")
        return {"operation_id": op.operation_id, **op.result}
