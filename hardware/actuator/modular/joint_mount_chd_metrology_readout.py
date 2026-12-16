"""Convert calibrated two-head readings and opposed tension readings into joint observations."""

import argparse
import csv
import json
from hashlib import sha256
from math import atan, cos, degrees, hypot, isfinite, radians, sin
from pathlib import Path

from joint_mount_chd_reversal_measure import analyze

OUT = Path(__file__).resolve().parent / "generated/post-mount/chd-20/metrology"
META = [
    "joint_serial",
    "fixture_id",
    "reference_instrument",
    "torque_instrument",
    "thermal_condition",
    "temperature_c",
    "target_deg",
    "run_id",
    "split",
    "approach_sign",
    "reported_count",
]


def readout(row, limits):
    def number(name):
        v = float(row[name])
        if not isfinite(v):
            raise ValueError(f"nonfinite {name}")
        return v

    settings = [
        "head_error_mm",
        "tare_error_mm",
        "span_error_mm",
        "datum_error_arcmin",
        "stator_error_arcmin",
        "plate_allowance_arcmin",
        "radius_error_mm",
        "line_error_deg",
        "force_error_n",
        "head_force_difference_n",
        "max_net_pull_n",
        "max_travel_deg",
    ]
    if any(not isfinite(limits[k]) or limits[k] < 0 for k in settings):
        raise ValueError("invalid metrology limits")
    span, radius = number("probe_span_mm"), number("load_radius_mm")
    ds, dr = limits["span_error_mm"], limits["radius_error_mm"]
    if span <= ds or radius <= dr or not 0 < limits["max_travel_deg"] <= 0.5:
        raise ValueError("invalid baseline, lever or travel envelope")
    dx = (number("minus_read_mm") - number("minus_tare_mm")) - (
        number("plus_read_mm") - number("plus_tare_mm")
    )
    ex = 2 * (limits["head_error_mm"] + limits["tare_error_mm"])
    local = degrees(atan(dx / span))
    ends = [
        degrees(atan(x / s)) for x in (dx - ex, dx + ex) for s in (span - ds, span + ds)
    ]
    if max(map(abs, ends)) > limits["max_travel_deg"]:
        raise ValueError("reindex required, outside calibrated local target travel")
    head_error = max(abs(local - e) for e in ends) * 60
    reference = (
        number("external_datum_deg") + local - number("stator_motion_arcmin") / 60
    )
    angle_u = head_error + sum(
        limits[k]
        for k in ("datum_error_arcmin", "stator_error_arcmin", "plate_allowance_arcmin")
    )
    sign = number("load_direction")
    pulls = [number(k) for k in ("plus_force_n", "minus_force_n")]
    ef = limits["force_error_n"]
    if sign not in (-1, 0, 1) or min(pulls) < 0 or (sign == 0 and max(pulls) > 0):
        raise ValueError("invalid tension pair or load sign")
    if abs(pulls[0] - pulls[1]) + 2 * ef > limits["max_net_pull_n"]:
        raise ValueError("excessive net pull")
    # Load lines run along opposing local Y axes of the independently indexed frame.
    # Cosine extrema include orthogonality if the uncertainty interval crosses it.
    directions = [number(k) for k in ("plus_line_offset_deg", "minus_line_offset_deg")]
    torque = torque_u = 0.0
    for force, direction in zip(pulls, directions):
        delta = local - direction
        e = (
            max(abs(local - a) for a in ends)
            + limits["line_error_deg"]
            + limits["plate_allowance_arcmin"] / 60
        )
        if abs(delta) + e > 5:
            raise ValueError("load line outside the aligned pull envelope")
        cmin = cos(radians(abs(delta) + e))
        cmax = cos(radians(max(abs(delta) - e, 0)))
        nominal = radius * force * cos(radians(delta)) / 1000
        lo = (radius - dr) * max(force - ef, 0) * cmin / 1000
        hi = (radius + dr) * (force + ef) * cmax / 1000
        torque += nominal
        torque_u += max(hi - nominal, nominal - lo)
    net_bound = (
        hypot(
            pulls[0] - pulls[1],
            2
            * (max(pulls) + ef)
            * sin(
                radians(
                    (abs(directions[0] - directions[1]) + 2 * limits["line_error_deg"])
                    / 2
                )
            ),
        )
        + 2 * ef
    )
    if net_bound > limits["max_net_pull_n"]:
        raise ValueError("load line mismatch exceeds net pull limit")
    # At both probes the force is aligned to X at known world Y = +/- span/2.
    torque_u += (span + ds) * limits["head_force_difference_n"] / 2000
    return {
        **{k: row[k] for k in META},
        "reference_deg": reference,
        "external_torque_nm": sign * torque,
        "reference_uncertainty_arcmin": angle_u,
        "torque_uncertainty_nm": torque_u,
    }


def write_csv(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def convert(raw, calibration, dest):
    limits = json.loads(calibration.read_text())
    with raw.open(newline="") as f:
        rows = [readout(r, limits) for r in csv.DictReader(f)]
    if not rows:
        raise ValueError("empty measurement sweep")
    write_csv(dest, rows)
    result = analyze(dest)
    result["raw_sha256"] = sha256(raw.read_bytes()).hexdigest()
    result["calibration_sha256"] = sha256(calibration.read_bytes()).hexdigest()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("raw", "calibration", "dest"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    result = convert(args.raw, args.calibration, args.dest)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["holdout_consistent"] else 1)
