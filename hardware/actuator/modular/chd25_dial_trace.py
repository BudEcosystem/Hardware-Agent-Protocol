"""Reduce one clocked dial trace acquired with two opposed coplanar pulls on the gauge plate."""

import argparse
import csv
import json
from math import cos, hypot, isfinite, radians, sin
from pathlib import Path

COLUMNS = (
    "t_s",
    "shaft_deg",
    "left_N",
    "right_N",
    "left_tangent_error_deg",
    "right_tangent_error_deg",
)


def reduce_trace(samples, config):
    sign = config["direction"]
    if isinstance(sign, bool) or sign not in (-1, 1):
        raise ValueError("direction must be +1 or -1")
    for key in (
        "station",
        "instrument_left",
        "instrument_right",
        "shaft_reference",
        "tare_reference",
    ):
        if not isinstance(config[key], str) or not config[key].strip():
            raise ValueError(f"Missing {key}")
    if len(samples) < 4:
        raise ValueError("Too few samples to resolve first motion")
    tol = {
        k: float(config[k])
        for k in (
            "left_radius_mm",
            "right_radius_mm",
            "radius_error_mm",
            "gauge_error_N",
            "angle_error_deg",
            "tare_Nm",
            "tare_error_Nm",
            "motion_threshold_deg",
        )
    }
    if not all(map(isfinite, tol.values())) or any(
        v < 0 for k, v in tol.items() if k != "tare_Nm"
    ):
        raise ValueError("Invalid calibration")
    if (
        min(tol["left_radius_mm"], tol["right_radius_mm"]) <= tol["radius_error_mm"]
        or tol["motion_threshold_deg"] <= 0
    ):
        raise ValueError("Invalid radius or motion resolution")
    samples = [{k: float(r[k]) for k in COLUMNS} for r in samples]
    if not all(isfinite(v) for s in samples for v in s.values()):
        raise ValueError("Nonfinite sample")
    if any(b["t_s"] <= a["t_s"] for a, b in zip(samples, samples[1:])):
        raise ValueError("Time must increase")
    motion = [sign * (r["shaft_deg"] - samples[0]["shaft_deg"]) for r in samples]
    threshold = tol["motion_threshold_deg"]
    onset = next(
        (i for i in range(1, len(motion) - 2) if min(motion[i : i + 3]) >= threshold),
        None,
    )
    if onset is None:
        raise ValueError(
            "No sustained downstream shaft motion in the requested direction"
        )
    if min(motion[:onset]) <= -threshold:
        raise ValueError(
            "Downstream shaft moved in the opposite direction before onset"
        )
    rows = []
    for sample in samples[: onset + 1]:
        torque = lower = upper = 0.0
        radial = tangent = 0.0
        for side, k in (("left", 1), ("right", -1)):
            force = sample[side + "_N"]
            angle = sample[side + "_tangent_error_deg"]
            if force < 0 or abs(angle) + tol["angle_error_deg"] >= 90:
                raise ValueError(
                    "Expected tension and a pull within 90 degrees of its local tangent"
                )
            radius = tol[side + "_radius_mm"]
            error = tol["radius_error_mm"]
            torque += radius * force * cos(radians(angle)) / 1000
            lower += (
                (radius - error)
                * max(0, force - tol["gauge_error_N"])
                * cos(radians(abs(angle) + tol["angle_error_deg"]))
                / 1000
            )
            upper += (
                (radius + error)
                * (force + tol["gauge_error_N"])
                * cos(radians(max(0, abs(angle) - tol["angle_error_deg"])))
                / 1000
            )
            # At both eyes positive error is towards the local outward radial direction.
            radial += k * force * sin(radians(angle))
            tangent += k * force * cos(radians(angle))
        rows.append(
            (
                torque - tol["tare_Nm"],
                lower - tol["tare_Nm"] - tol["tare_error_Nm"],
                upper - tol["tare_Nm"] + tol["tare_error_Nm"],
                hypot(radial, tangent),
            )
        )
    return dict(
        station=config["station"],
        direction=sign,
        first_sustained_motion_s=samples[onset]["t_s"],
        samples_through_motion=onset + 1,
        peak_torque_along_turn_Nm=max(r[0] for r in rows),
        peak_interval_Nm=[max(r[1] for r in rows), max(r[2] for r in rows)],
        maximum_in_plane_side_force_N=max(r[3] for r in rows),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("trace", type=Path)
    p.add_argument("config", type=Path)
    args = p.parse_args()
    with args.trace.open() as f:
        print(
            json.dumps(
                reduce_trace(
                    list(csv.DictReader(f)), json.loads(args.config.read_bytes())
                ),
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
