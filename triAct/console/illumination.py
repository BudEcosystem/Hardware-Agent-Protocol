"""Meter the loaded field at fixed camera exposure and control its registered lamp dial."""

import asyncio
import math
import time

import numpy as np

from triAct.camera.owner import advanced
from .camera_focus import CAMERA_FIELDS, native_photosites, timestamp
from .focus_home import compact, digest
from .stage_registration import stage_scope


def qualified_positions(config, axes):
    if not isinstance(config, dict) or set(axes) != {f"AX{i:02}" for i in range(1, 10)}:
        raise ValueError(
            "Lamp control requires the registered dry stand and its nine axes."
        )
    if (
        not isinstance(config.get("qualification_id"), str)
        or not config["qualification_id"].strip()
    ):
        raise ValueError("Supply a fitted lamp qualification.")
    if (
        type(config.get("settle_ms")) is not int
        or not 0 <= config["settle_ms"] <= 60000
    ):
        raise ValueError("Supply the measured lamp settling time, in milliseconds.")
    lo, hi = config.get("min_pct"), config.get("max_pct")
    if any(type(n) not in (float, int) for n in (lo, hi)) or not 0 <= lo < hi <= 100:
        raise ValueError(
            "Supply the qualified minimum and maximum lamp dial percentages."
        )
    result = {}
    for label, position in axes["AX06"].get("settings", {}).items():
        level = float(label)
        if not math.isfinite(level) or not 0 <= level <= 100 or level in result:
            raise ValueError(
                "Register distinct numeric brightness settings from 0 through 100."
            )
        result[level] = position
    result = {v: result[v] for v in sorted(result) if lo <= v <= hi}
    if lo not in result or hi not in result:
        raise ValueError(
            "Register spindle positions for both ends of the qualified lamp interval."
        )
    pulses = list(result.values())
    if not (
        pulses == sorted(set(pulses)) or pulses == sorted(set(pulses), reverse=True)
    ):
        raise ValueError(
            "The registered lamp positions must follow one direction along the dial."
        )
    return result


def target_range(target, tolerance):
    if any(type(n) not in (int, float) for n in (target, tolerance)) or not (
        0 < tolerance < target < 1 - tolerance
    ):
        raise ValueError(
            "Supply a median target and tolerance strictly inside the normalized sensor range."
        )


def meter(path, meta):
    region, span, box = native_photosites(path, meta)
    if meta["fourcc"] == "YYYY":
        phases = [region]
        cells = region
    else:
        phases = [region[y::2, x::2] for y in (0, 1) for x in (0, 1)]
        cells = np.mean(phases, axis=0)
    return dict(
        median_fraction=float(np.median(cells) / span),
        p10_fraction=float(np.percentile(cells, 10) / span),
        p90_fraction=float(np.percentile(cells, 90) / span),
        peak_channel_clip=max(float(np.mean(p >= 0.995 * span)) for p in phases),
        raw_roi_xywh=box,
    )


def dial_fraction(positions, pulse):
    """Interpolate the dial markings. Only the measured camera level is optical evidence."""
    by_pulse = sorted((p, level) for level, p in positions.items())
    return float(np.interp(pulse, *zip(*by_pulse)))


def next_position(levels, spindle, samples, target, tolerance):
    """Bracket the desired field in signed microsteps, including between registered marks."""
    start, stop = next(iter(levels.values())), list(levels.values())[-1]
    sign = 1 if stop > start else -1
    here = sign * spindle["absolute_pulses"]
    live = sorted([sign * spindle["lower"], sign * spindle["upper"]])
    lower, upper = max(sign * start, live[0]), min(sign * stop, live[1])
    under, over = None, None
    linear_samples = []
    last_value = None
    for sample in sorted(samples, key=lambda s: sign * s["spindle"]["absolute_pulses"]):
        coordinate = sign * sample["spindle"]["absolute_pulses"]
        value = sample["median_fraction"]
        if last_value is not None and last_value - value > tolerance:
            return None, "The observed field got darker at a higher lamp setting."
        last_value = value
        if sample["peak_channel_clip"] <= 0.01:
            linear_samples.append((coordinate, value))
        if sample["peak_channel_clip"] > 0.01 and value < target - tolerance:
            return None, "The field median is low while a sensor channel is clipping."
        if sample["peak_channel_clip"] > 0.01 or value > target + tolerance:
            if over is None:
                over = (coordinate, value)
            upper = min(upper, coordinate - 1)
        else:
            under = (coordinate, value)
            lower = max(lower, coordinate + 1)
    if lower > upper:
        return None, "No motor pulse remains inside the observed brightness bracket."
    pair = None
    if under and over:
        pair = (under, over)
    elif len(linear_samples) >= 2:
        pair = linear_samples[-2:] if under else linear_samples[:2]
    if pair and pair[1][1] - pair[0][1] > tolerance:
        (p1, y1), (p2, y2) = pair
        prediction = p1 + (target - y1) * (p2 - p1) / (y2 - y1)
        # Bracketed secants must still shrink the interval if the lamp is nonlinear.
        margin = (upper - lower) // 5 if under and over else 0
        candidate = max(lower + margin, min(round(prediction), upper - margin))
    else:
        middle = (lower + upper) / 2
        marks = [sign * p for p in levels.values() if lower <= sign * p <= upper]
        candidate = (
            min(marks, key=lambda p: abs(p - middle)) if marks else round(middle)
        )
    limit = spindle["max_move"]
    candidate = max(here - limit, min(candidate, here + limit))
    if not lower <= candidate <= upper or candidate == here:
        return (
            None,
            "The remaining brightness bracket exceeds the commissioned move limit.",
        )
    return sign * candidate, None


async def adjust_field(job, key, target, tolerance):
    """Keep the loader, nine spindles and camera reserved until the last field observation."""
    target_range(target, tolerance)
    d = job.device
    cfg = d.conf.get("illumination")
    levels = qualified_positions(cfg, d.axes)
    receipt = dict(
        status="inconclusive",
        qualification_id=cfg["qualification_id"],
        target_fraction=target,
        tolerance_fraction=tolerance,
        samples=[],
        moves=[],
    )
    # Command keys are unique within a run. Each separate physical effect needs its own BHMS key.
    prefix = digest(job.dir.name + ":" + key)
    async with d.held_homing_leases(include_camera=True):
        await job.guard()
        expected = await stage_scope(job)
        receipt.update(
            evidence=expected["evidence"],
            slide=expected["custody"]["stage"],
            objective=expected["objective"],
            fingerprint=expected["fingerprint"],
        )
        initial = expected["spindles"]["AX06"]["absolute_pulses"]
        if not min(levels.values()) <= initial <= max(levels.values()):
            raise ValueError("The lamp spindle is outside the qualified interval.")
        level = dial_fraction(levels, initial)
        camera, last_stamp = None, None
        accepted = None
        while True:
            # The native camera flush occurs after this wait and a complete pose check.
            await asyncio.sleep(cfg["settle_ms"] / 1000)
            await job.guard()
            if await stage_scope(job) != expected:
                raise RuntimeError(
                    "Slide custody, lamp, or stationary optics changed during metering."
                )
            index = len(receipt["samples"])
            start = time.time()
            frame = await job.capture(
                f"Meter the field with the lamp dial at {level:g}%.",
                key=f"lamp-frame-{prefix}-{index}",
                stage_reference=True,
            )
            meta = frame["sensor"]
            stamp = (meta["sequence"], meta["device_timestamp_us"])
            barrier = (meta["barrier_sequence"], meta["barrier_device_timestamp_us"])
            signature = {k: meta[k] for k in CAMERA_FIELDS}
            if (
                frame["stage_reference"] != expected
                or not meta["stream_epoch"]
                or not meta["operation_id"]
                or any(
                    x["operation_id"] == meta["operation_id"]
                    for x in receipt["samples"]
                )
                or (camera is not None and signature != camera)
                or stamp == (None, None)
                or not advanced(last_stamp, barrier)
                or not advanced(barrier, stamp)
                or not start - 0.25
                <= timestamp(meta["request_utc"])
                <= timestamp(meta["pull_utc"])
                <= time.time() + 0.25
            ):
                raise RuntimeError(
                    "Camera stream, acquisition timing, fixed exposure, gain or optical pose changed."
                )
            camera, last_stamp = signature, stamp
            observation = await asyncio.to_thread(
                meter, job.dir / frame["raw_frame"], meta
            )
            sample = dict(
                **observation,
                brightness_pct=level,
                spindle=expected["spindles"]["AX06"],
                frame=frame["frame"],
                raw_frame=frame["raw_frame"],
                sha256=meta["sha256"],
                frame_id=meta["frame_id"],
                operation_id=meta["operation_id"],
            )
            receipt["samples"].append(sample)
            job.event(
                "status",
                f"Field median {observation['median_fraction']:.1%} of sensor range.",
                illumination_sample=sample,
            )
            in_band = (
                abs(observation["median_fraction"] - target) <= tolerance
                and observation["peak_channel_clip"] <= 0.01
            )
            if accepted is not None:
                stable = abs(observation["median_fraction"] - accepted) <= tolerance
                if in_band and stable:
                    receipt["status"] = "confirmed"
                else:
                    receipt["detail"] = (
                        "The second independent exposure did not confirm a stable in-band field."
                    )
                break
            if in_band:
                accepted = observation["median_fraction"]
                continue
            spindle = job.state["spindles"]["AX06"]
            following, detail = next_position(
                levels, spindle, receipt["samples"], target, tolerance
            )
            if detail:
                receipt["detail"] = detail
                break
            # Re-read after pixel analysis before dispatch. A manual move invalidates its original reference.
            await job.guard()
            if await stage_scope(job) != expected:
                raise RuntimeError(
                    "The field or spindle moved before the lamp adjustment."
                )
            motion = await d.move(
                "AX06", target=following, key=f"lamp-move-{prefix}-{index}"
            )
            await job.guard()
            after = compact(job.state["spindles"]["AX06"])
            if (
                after["absolute_pulses"] != following
                or after["encoder_edges"] != motion["result"]["encoder_edges"]
            ):
                raise RuntimeError(
                    "The lamp receipt disagrees with its settled spindle reading."
                )
            expected["spindles"]["AX06"] = after
            receipt["moves"].append(motion)
            following_level = dial_fraction(levels, following)
            job.event(
                "move",
                f"Turn the lamp from {level:g}% to {following_level:g}% using the measured field.",
                axis="AX06",
                operation=motion,
            )
            level = following_level
        await job.guard()
        if await stage_scope(job) != expected:
            raise RuntimeError(
                "The final illumination exposure no longer matches the settled stand."
            )
        receipt.update(camera=camera, final_brightness_pct=level)
    return receipt
