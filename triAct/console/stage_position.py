"""Agent-driven XY waypoints using two independent carriage photographs for each released leg."""

import asyncio
import hashlib
import math
import time

from .installed import current_observation
from .micrometer import JobCancelled
from triAct.stage_datum.observation import retain_stage_archive

AXES = ("AX03", "AX04")


async def stage_workspace(device):
    digest = device.conf.get("stage_travel_sha256")
    if not digest or not device.metrology:
        raise ValueError("Install both motor readers and the registered stage travel.")
    limits = None
    for name in AXES:
        ident, client = device.ports[name]
        obs = await current_observation(client, ident, "stage_travel_calibration")
        if obs.value["digest"] != digest or (
            limits is not None and obs.value != limits
        ):
            raise ValueError(
                "The stage gateway travel qualification differs from the installed instrument."
            )
        limits = obs.value
    return limits


async def position_stage(job, x_mm, y_mm, tolerance_mm):
    steps = []
    try:
        return await _position_stage(job, x_mm, y_mm, tolerance_mm, steps)
    except (ValueError, OSError) as exc:
        if any(step["pulses"] for step in steps):
            raise RuntimeError(
                f"Stage positioning stopped after {len(steps)} observed trains: {exc}"
            ) from exc
        raise


async def _position_stage(job, x_mm, y_mm, tolerance_mm, steps):
    from .field_focus import require_field_travel_park

    d = job.device
    digest = d.conf.get("stage_travel_sha256")
    if not digest or not d.metrology:
        raise ValueError(
            "Install and enroll the two stage drives, carriage reader and travel qualification."
        )
    target = (x_mm, y_mm)
    total = 0
    progress = {}
    async with d.held_motion_leases():
        limits = await stage_workspace(d)
        if not (
            limits["x_min"] <= x_mm <= limits["x_max"]
            and limits["y_min"] <= y_mm <= limits["y_max"]
        ):
            raise ValueError(
                "The requested X/Y target lies outside the qualified stage travel."
            )
        await require_field_travel_park(d)
        first = await d.metrology.measure(job, None, reserved=True)
        pose = first["stage"]
        if tolerance_mm <= pose["uncertainty_mm"] + limits["settled_drift"] * math.sqrt(
            2
        ):
            raise ValueError(
                "Requested radial tolerance must exceed the camera uncertainty and registered stationary drift."
            )
        for index in range(65):
            d.check_homing_leases()
            if job.cancel():
                raise JobCancelled("Stopped at a released stage waypoint.")

            def stale(reading):
                return (
                    time.monotonic_ns() - reading["started_monotonic_ns"]
                    > 1_000_000 * limits["max_observation_age_ms"]
                )

            if stale(pose):
                pose = (await d.metrology.measure(job, None, reserved=True))["stage"]
                if stale(pose):
                    raise RuntimeError(
                        "Carriage evidence expired before the waypoint could be verified."
                    )
            xy = (pose["x_mm"], pose["y_mm"])
            uncertainty = pose["uncertainty_mm"] + limits["settled_drift"]
            if any(
                not limits[k + "_min"] + uncertainty
                <= v
                <= limits[k + "_max"] - uncertainty
                for k, v in zip(("x", "y"), xy)
            ):
                raise ValueError(
                    "The measured stage position overlaps the qualified boundary."
                )
            error = math.dist(target, xy)
            if error + uncertainty <= tolerance_mm:
                return dict(
                    target_mm=list(target),
                    radial_tolerance_mm=tolerance_mm,
                    measured_xy_mm=list(xy),
                    error_mm=error,
                    uncertainty_mm=uncertainty,
                    pulses_issued=total,
                    steps=steps,
                    initial=first["stage"],
                    final=pose,
                    travel_sha256=digest,
                )
            if index == 64:
                break
            i = max(range(2), key=lambda k: abs(target[k] - xy[k]))
            axis = AXES[i]
            ident, client = d.ports[axis]
            key = hashlib.sha256(
                f"{d.operation_key}/stage/{index}/{axis}".encode()
            ).hexdigest()
            budget = uncertainty + (tolerance_mm - uncertainty) / math.sqrt(2)
            job.event(
                "decision",
                f"Approach the {('X', 'Y')[i]} target. Its measured offset is {target[i] - xy[i]:+.3f} mm.",
                state={},
                pod_axis=axis,
                stage_target=dict(
                    target_mm=target[i],
                    observed_mm=xy[i],
                    axis=axis,
                    source_sha256=pose["sample_sha256"],
                    travel_sha256=digest,
                ),
            )
            try:
                await require_field_travel_park(d)
                op = await d.operate(
                    client,
                    ident,
                    d.held_leases[ident],
                    "approach_stage_coordinate",
                    {"target_mm": target[i], "tolerance_mm": budget},
                    key,
                )
            except ValueError as exc:
                if steps:
                    raise RuntimeError(
                        f"Stage positioning stopped after {len(steps)} observed trains: {exc}"
                    ) from exc
                raise
            report = op.result
            if (
                report["axis"] != axis
                or report["travel_sha256"] != digest
                or report["target_mm"] != target[i]
                or report["tolerance_mm"] != budget
                or report["motor_permit"]
                or not 0 <= report["vm_off_mv"] < 1000
            ):
                raise RuntimeError(
                    "Stage gateway returned an inconsistent positioning receipt."
                )
            try:
                for k in ("before", "after"):
                    await asyncio.to_thread(
                        retain_stage_archive,
                        job.dir,
                        d.metrology.cfg["stage"]["samples"],
                        report[k],
                    )
            except (ValueError, OSError, KeyError) as exc:
                raise RuntimeError(
                    f"{axis} returned a released train but its original photographs could not be verified."
                ) from exc
            pose = report["after"]
            total += abs(report["pulses"])
            step = dict(
                operation_id=op.operation_id,
                operation_key=key,
                axis=axis,
                pulses=report["pulses"],
                mode=report.get("motion", {}).get("mode", "stationary"),
                x_mm=pose["x_mm"],
                y_mm=pose["y_mm"],
                uncertainty_mm=pose["uncertainty_mm"],
                before_sha256=report["before"]["sample_sha256"],
                after_sha256=pose["sample_sha256"],
            )
            steps.append(step)
            job.event(
                "move",
                f"{axis} released at X {pose['x_mm']:.3f} mm, Y {pose['y_mm']:.3f} mm.",
                stage_step=step,
                stage_drive=report,
                pod_axis=axis,
                state={},
            )
            if report["pulses"]:
                dimension = ("x_mm", "y_mm")[i]
                direction = 1 if target[i] > report["before"][dimension] else -1
                anchor, n, available = progress.get(
                    (axis, direction), (report["before"], 0, 0)
                )
                n += 1
                available += report["envelope"]["final_max_along_mm"]
                resolution = (
                    anchor["uncertainty_mm"]
                    + pose["uncertainty_mm"]
                    + 2 * limits["settled_drift"]
                )
                advance = (pose[dimension] - anchor[dimension]) * direction
                if advance > resolution or report["reached"]:
                    progress.pop((axis, direction), None)
                elif n >= 3 and available >= resolution + limits["backlash"]:
                    raise RuntimeError(
                        f"{axis} stopped after {n} released trains without a camera-resolved advance."
                    )
                else:
                    progress[(axis, direction)] = (anchor, n, available)
                progress.pop((axis, -direction), None)
        raise RuntimeError(
            "Stage positioning exhausted 64 bounded attempts. The latest photographed position is in the trace."
        )


async def waypoint_measurement(job, waypoint):
    """Independently establish the camera's current carriage coordinates for a specimen exposure."""
    d = job.device
    if (
        not d.metrology
        or d.conf.get("stage_travel_sha256") != waypoint["travel_sha256"]
    ):
        raise ValueError(
            "The installed travel calibration differs from the selected waypoint."
        )
    ident, client = d.ports["AX03"]
    reg = (await current_observation(client, ident, "stage_travel_calibration")).value
    if reg["digest"] != waypoint["travel_sha256"]:
        raise ValueError("The stage gateway registration changed since the waypoint.")
    witness = await d.metrology.measure(job, None, reserved=True)
    pose = witness["stage"]
    xy = [pose["x_mm"], pose["y_mm"]]
    radius = pose["uncertainty_mm"] + reg["settled_drift"]
    if (
        time.monotonic_ns() - pose["started_monotonic_ns"]
        > reg["max_observation_age_ms"] * 1_000_000
        or math.dist(xy, waypoint["target_mm"]) + radius
        > waypoint["radial_tolerance_mm"]
    ):
        raise ValueError(
            "The current camera observation cannot place the carriage inside the selected waypoint."
        )
    return dict(
        xy_mm=xy,
        radius_mm=radius,
        stage=pose,
        archive=witness["archive"],
        valid_until_monotonic_ns=pose["started_monotonic_ns"]
        + reg["max_observation_age_ms"] * 1_000_000,
    )
