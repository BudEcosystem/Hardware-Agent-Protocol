"""Measure a marked glass reference under continuous cassette, barrel and camera custody."""

import asyncio
from hashlib import sha256
import math

from triAct.camera.owner import advanced
from triAct.loader.identity.codes import payload
from .camera_focus import CAMERA_FIELDS
from .field_optics import BARREL_FIELDS
from .stage_registration import stage_scope


def standards(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Register at least one marked calibration slide.")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
            "slide_uid",
            "certificate",
            "division_um",
            "division_uncertainty_um",
        }:
            raise ValueError(
                "Each gauge needs its physical UID, scale certificate, division and standard uncertainty."
            )
        uid = row["slide_uid"]
        payload(uid)
        if (
            uid in seen
            or not isinstance(row["certificate"], str)
            or not row["certificate"].strip()
        ):
            raise ValueError(
                "Use a unique observed slide UID and its scale certificate."
            )
        seen.add(uid)
        values = [row["division_um"], row["division_uncertainty_um"]]
        if (
            not all(type(x) in (int, float) and math.isfinite(x) for x in values)
            or not 0 < values[1] < values[0]
        ):
            raise ValueError(
                "Supply a positive certified division and smaller positive standard uncertainty in micrometres."
            )
    return {row["slide_uid"]: row for row in rows}


def match_glass(label, custody):
    slot = label["source_slot"]
    if (
        type(slot) is not int
        or not 1 <= slot <= 6
        or len(custody["slots"]) != 6
        or custody["slots"][slot - 1]
        or custody["stage"] != label["slot_alias"]
        or custody["revision"] != label["loader_revision"]
        or any(
            custody[k] != label[k]
            for k in (
                "controller_boot",
                "custody_epoch",
                "cassette_id",
                "registration_id",
            )
        )
    ):
        raise ValueError(
            "The marked slide observation belongs to a different custody revision. Read the seated glass again."
        )


async def measure_gauge(job, key, identity_key, label):
    from . import gauge_vision

    d = job.device
    cfg = standards(d.conf.get("gauge_standards"))
    if not label or label["slide_uid"] not in cfg:
        raise ValueError(
            "Choose a completed optical read of a registered ruled gauge in this session."
        )
    standard = cfg[label["slide_uid"]]
    qualification = d.conf["slide_identity"]["digest"]
    if label["qualification_digest"] != qualification:
        raise ValueError("The marked-slide station registration has changed.")
    receipt = dict(
        standard=standard,
        identity_key=identity_key,
        label=dict(
            slide_uid=label["slide_uid"],
            source_slot=label["source_slot"],
            slot_alias=label["slot_alias"],
            qualification_digest=qualification,
            source_images=label["source_images"],
        ),
        samples=[],
    )
    prefix = sha256(f"{job.dir.name}:{key}".encode()).hexdigest()[:32]
    async with d.held_homing_leases(include_camera=True):

        async def snapshot():
            await job.guard()
            scope = await stage_scope(job)
            match_glass(label, scope["custody"])
            barrel = job.state["objective_reader"]
            if barrel.get("status") != "seated":
                raise ValueError(
                    "Seat the registered dry objective before measuring the reference."
                )
            return scope, {k: barrel[k] for k in BARREL_FIELDS}

        scope, barrel = await snapshot()
        receipt.update(
            evidence=scope["evidence"],
            fingerprint=scope["fingerprint"],
            custody=scope["custody"],
            objective=scope["objective"],
            barrel=barrel,
        )
        stamp = signature = None
        operations = set()
        try:
            for i in range(3):
                if await snapshot() != (scope, barrel):
                    raise RuntimeError(
                        "Slide, barrel or spindle state changed between gauge exposures."
                    )
                frame = await job.capture(
                    f"Acquire gauge exposure {i + 1} of 3 on the seated glass.",
                    stage_reference=True,
                    key=f"gauge-{prefix}-{i}",
                )
                meta = frame["sensor"]
                current = {k: meta[k] for k in CAMERA_FIELDS}
                now = (meta["sequence"], meta["device_timestamp_us"])
                barrier = (
                    meta["barrier_sequence"],
                    meta["barrier_device_timestamp_us"],
                )
                if (
                    frame["stage_reference"] != scope
                    or await snapshot() != (scope, barrel)
                    or (signature is not None and signature != current)
                    or not current["stream_epoch"]
                    or not meta["operation_id"]
                    or meta["operation_id"] in operations
                    or not advanced(stamp, barrier)
                    or not advanced(barrier, now)
                ):
                    raise RuntimeError(
                        "A gauge exposure changed the baseline, camera settings or capture sequence."
                    )
                stamp, signature = now, current
                operations.add(meta["operation_id"])
                view = await asyncio.to_thread(
                    gauge_vision.observe, job.dir / frame["raw_frame"], meta
                )
                sample = dict(
                    frame=frame["frame"],
                    raw_frame=frame["raw_frame"],
                    sequence=meta["sequence"],
                    device_timestamp_us=meta["device_timestamp_us"],
                    frame_id=meta["frame_id"],
                    sha256=meta["sha256"],
                    operation_id=meta["operation_id"],
                    observation=view,
                )
                receipt["samples"].append(sample)
                job.event(
                    "observation",
                    f"Inspect the ruling and ring pair on exposure {i + 1}.",
                    gauge_sample=sample,
                )
            fit = await asyncio.to_thread(
                gauge_vision.measure,
                [s["observation"] for s in receipt["samples"]],
                division_um=standard["division_um"],
                division_uncertainty_um=standard["division_uncertainty_um"],
            )
            if await snapshot() != (scope, barrel):
                raise RuntimeError(
                    "The registered field changed before gauge assessment finished."
                )
            receipt.update(
                status="confirmed" if fit["accepted"] else "inconclusive",
                assessment=fit,
                camera=signature,
            )
            return receipt
        except BaseException as exc:
            job.event(
                "status",
                "Gauge measurement interrupted.",
                gauge_interruption=dict(
                    detail=str(exc),
                    accepted_exposures=len(receipt["samples"]),
                    slide_uid=label["slide_uid"],
                ),
            )
            raise
