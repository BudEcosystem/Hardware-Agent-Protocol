"""Photograph a registered field during handback while both stage motors stay inhibited."""

import argparse
import json
from pathlib import Path
import time

import numpy as np

from triAct.camera.owner import advanced
from .camera_focus import CAMERA_FIELDS, native_region, timestamp
from .stage_registration import (
    XY,
    MAX_CLOSURE,
    MAX_RESIDUAL,
    _anchor_region,
    _check_archive,
    _marker,
    image_shift,
    stage_scope,
    validate_stage_landmark,
)


def passive_location(directory, source_directory, model, frames, *, observed_at=None):
    """Measure a registered image translation after loss of a motor reference."""
    if len(frames) != 2:
        raise ValueError(
            "Acquire two independent stationary photographs of the marked slide."
        )
    archive = _check_archive(model, frames, scope_field="passive_scope")
    scope = frames[0]["passive_scope"]
    profile = scope.get("landmark")
    if not profile:
        raise ValueError("The registered slide needs a unique permanent field mark.")
    validate_stage_landmark(profile)
    signature = model["signature"]
    age = (time.time() if observed_at is None else observed_at) - timestamp(
        frames[-1]["sensor"]["pull_utc"]
    )
    if (
        frames[1]["passive_scope"] != scope
        or scope["custody"] != archive["custody"]
        or scope["custody"]["stage"] != model["slide"]
        or any(
            scope[k] != signature[k] for k in ("fingerprint", "objective", "evidence")
        )
        or not 0 <= age <= 120
        or timestamp(model["samples"][-1]["pull_utc"])
        >= timestamp(frames[0]["sensor"]["request_utc"])
        or any(
            scope["spindles"][k] != v
            for k, v in signature["stationary_spindles"].items()
        )
        or any(
            any(
                scope["spindles"][k][s] != signature["stage_spindles"][k][s]
                for s in ("uid", "boot")
            )
            for k in XY
        )
    ):
        raise ValueError(
            "Optics, stage identity, custody or observation time differs from the registered slide."
        )
    if any(
        len({f["sensor"][k] for f in frames}) != 2 for k in ("frame_id", "operation_id")
    ):
        raise ValueError("Two independent camera acquisitions are required.")
    anchor = model["samples"][-1]
    original = _anchor_region(source_directory, anchor, signature)
    stride = 1 if signature["camera"]["fourcc"] == "YYYY" else 2
    corners = _marker(original, stride, profile)
    observed = []
    last_stamp = archive["last_stamp"]
    last_time = timestamp(model["samples"][-1]["pull_utc"])
    seat_keys = ("uid", "boot", "objective", "service_epoch", "seat_epoch")
    seat = frames[0]["objective_identity"]["before"]
    for f in frames:
        m = f["sensor"]
        stamp = (m["sequence"], m["device_timestamp_us"])
        barrier = (m["barrier_sequence"], m["barrier_device_timestamp_us"])
        if (
            {k: m[k] for k in CAMERA_FIELDS} != signature["camera"]
            or not advanced(last_stamp, barrier)
            or not advanced(barrier, stamp)
            or any(
                f["objective_identity"][when][k] != seat[k]
                for when in ("before", "after")
                for k in seat_keys
            )
            or not last_time <= timestamp(m["request_utc"]) <= timestamp(m["pull_utc"])
        ):
            raise ValueError("Camera settings or acquisition clocks changed.")
        last_stamp, last_time = stamp, timestamp(m["pull_utc"])
        before, after = (f["witnesses"][side] for side in ("before", "after"))
        if (
            not before["observed_unix_ns"] / 1e9
            <= timestamp(m["request_utc"])
            <= last_time
            <= after["observed_unix_ns"] / 1e9
        ):
            raise ValueError(
                "The stage observations do not bracket the camera exposure."
            )
        for axis in XY:
            prior, later = (w["spindles"][axis] for w in (before, after))
            coordinates = scope["spindles"][axis]
            for w in (prior, later):
                if (
                    w["motor_permit"]
                    or not 0 <= w["vm_mv"] < 1000
                    or any(
                        w[k] != coordinates[k]
                        for k in ("uid", "boot", "encoder_edges", "reference_valid")
                    )
                    or (
                        "clutch_epoch" in coordinates
                        and (
                            w.get("clutch_epoch") != coordinates["clutch_epoch"]
                            or w.get("clutch_state") != "engaged"
                        )
                    )
                ):
                    raise ValueError(
                        "The stage motor or engaged clutch changed across the exposure."
                    )
            if "clutch_epoch" in coordinates and (
                not prior.get("gateway_epoch")
                or prior["gateway_epoch"] != later.get("gateway_epoch")
                or later["gateway_sequence"] <= prior["gateway_sequence"]
            ):
                raise ValueError(
                    "Fresh stage gateway observations are required around each exposure."
                )
        current = native_region(directory / f["raw_frame"], m)[0]
        marker = _marker(current, stride, profile)
        bg = image_shift(
            original,
            current,
            stride,
            exclude_before=corners / stride,
            exclude_after=marker / stride,
        )
        delta = np.asarray(bg["shift_xy_px"])
        error = float(np.linalg.norm(marker - corners - delta, axis=1).max())
        if error > MAX_RESIDUAL:
            raise ValueError(
                "The decoded mark and surrounding texture disagree about the field displacement."
            )
        observed.append(
            dict(
                frame_id=m["frame_id"],
                operation_id=m["operation_id"],
                sha256=m["sha256"],
                raw_frame=f["raw_frame"],
                corners_px=marker.tolist(),
                corner_error_px=error,
                witnesses=f["witnesses"],
                **bg,
            )
        )
    offsets = np.asarray([m["shift_xy_px"] for m in observed])
    spread = float(np.linalg.norm(offsets[1] - offsets[0]))
    if spread > MAX_CLOSURE:
        raise ValueError("The field shifted between the two stationary photographs.")
    return dict(
        status="located",
        landmark=profile,
        slide=model["slide"],
        evidence=scope["evidence"],
        original_frame_id=anchor["frame_id"],
        original_sha256=anchor["sha256"],
        original_raw_frame=anchor["raw_frame"],
        original_corners_px=corners.tolist(),
        passive_scope=scope,
        field_offset_xy_px=offsets.mean(axis=0).tolist(),
        repeat_difference_px=spread,
        stage={k: scope["spindles"][k] for k in XY},
        samples=observed,
    )


async def photograph_passive_location(job, model, registration_directory):
    """Reserve all motion and bracket both acquisitions with passive position witnesses."""
    frames = []
    async with job.device.held_homing_leases(include_camera=True):
        await job.guard()
        initial = await stage_scope(job, passive_xy=True)
        if not initial.get("landmark") or initial["landmark"] != model.get(
            "specimen_anchor", {}
        ).get("landmark"):
            raise ValueError(
                "The registered landmark is unavailable in the current field setup."
            )

        def witness():
            result = {"observed_unix_ns": time.time_ns(), "spindles": {}}
            for axis in XY:
                state = job.state["spindles"][axis]
                result["spindles"][axis] = {
                    k: state[k]
                    for k in (
                        "uid",
                        "boot",
                        "encoder_edges",
                        "reference_valid",
                        "vm_mv",
                        "motor_permit",
                        "clutch_state",
                        "clutch_epoch",
                        "gateway_sequence",
                        "gateway_epoch",
                    )
                    if k in state
                }
            return result

        before = witness()
        for i in (1, 2):
            # The camera endpoint's key must be independent for each exposure.
            frame = await job.capture(
                f"Photograph the marked field with the stage parked, exposure {i}.",
                key=f"{job.device.operation_key}-passive-{i}",
            )
            await job.guard()
            after = await stage_scope(job, passive_xy=True)
            if initial != after:
                raise ValueError(
                    "Stage, optics or glass changed during the camera-only location check."
                )
            latest = witness()
            frames.append(
                dict(
                    frame,
                    passive_scope=after,
                    witnesses={"before": before, "after": latest},
                )
            )
            before = latest
        return passive_location(job.dir, registration_directory, model, frames)


def replay(directory, key, registration_directory=None):
    """Recompute a field measurement with the original camera and clutch evidence."""

    def events(folder):
        return [
            json.loads(row)
            for row in (folder / "events.jsonl").read_bytes().splitlines()
        ]

    trace = events(directory)
    (record,) = (
        e for e in trace if e.get("command_key") == key and "passive_location" in e
    )
    saved = record["passive_location"]
    source = registration_directory or directory.parent / saved["registration_run"]
    if source.name != saved["registration_run"]:
        raise ValueError("Select the original stage registration run.")
    (model,) = (
        e["stage_registration"]
        for e in events(source)
        if e.get("command_key") == saved["registration_key"]
        and "stage_registration" in e
    )
    matches = [e for e in trace if e.get("command_key") == key]
    if any(e["kind"] == "move" for e in matches):
        raise ValueError(
            "Unexpected axis motion associated with a camera-only measurement."
        )
    frames = []
    for sample in saved["samples"]:
        (f,) = (
            e
            for e in matches
            if e["kind"] == "frame" and e.get("frame_id") == sample["frame_id"]
        )
        scope = saved["passive_scope"]
        if (
            sample["sha256"] != f["sensor"]["sha256"]
            or sample["raw_frame"] != f["raw_frame"]
            or f["objective_identity"]["barrel_id"]
            != model["specimen_anchor"]["lens"]["barrel_id"]
        ):
            raise ValueError(
                "The recorded optical exposure differs from the measurement."
            )
        for axis in XY:
            s = f["state"]["spindles"][axis]
            if (
                s["motor_permit"]
                or not 0 <= s["vm_mv"] < 1000
                or any(s[k] != v for k, v in scope["spindles"][axis].items())
            ):
                raise ValueError("The source photograph has a different spindle pose.")
        frames.append(dict(f, passive_scope=scope, witnesses=sample["witnesses"]))
    result = passive_location(
        directory, source, model, frames, observed_at=timestamp(record["at"])
    )
    if result != {
        k: v
        for k, v in saved.items()
        if k not in ("registration_run", "registration_key")
    }:
        raise ValueError("Reanalysis disagrees with the saved measurement.")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("command_key")
    parser.add_argument("--registration-directory", type=Path)
    args = parser.parse_args()
    result = replay(args.run_directory, args.command_key, args.registration_directory)
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "status",
                    "field_offset_xy_px",
                    "repeat_difference_px",
                    "stage",
                )
            },
            indent=2,
        )
    )
