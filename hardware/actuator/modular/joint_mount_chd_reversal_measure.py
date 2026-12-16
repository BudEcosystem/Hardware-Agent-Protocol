"""Bound output reversal width and torsional compliance from a restrained joint sweep."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from scipy.optimize import linprog

# Angles in arcminutes in the fit avoid a scale disparity with the torque column.
COUNT_ARCMIN = 360 * 60 / 65536


def interval_fit(rows):
    a, b = [], []
    for row in rows:
        count = int(row["reported_count"])
        direction = int(row["approach_sign"])
        angle = float(row["reference_deg"])
        torque = float(row["external_torque_nm"])
        angle_u = float(row["reference_uncertainty_arcmin"]) + COUNT_ARCMIN / 2
        torque_u = float(row["torque_uncertainty_nm"])
        if (
            not 0 <= count < 65536
            or direction not in (-1, 1)
            or not np.isfinite([angle, torque, torque_u, angle_u]).all()
            or torque_u < 0
            or angle_u < COUNT_ARCMIN / 2
        ):
            raise ValueError("invalid angular observation or uncertainty")
        # Wrap the small local difference, including across the encoder's zero.
        offset = ((angle * 60 - count * COUNT_ARCMIN + 10800) % 21600) - 10800
        # Output minus reported angle = datum + compliance*T - direction*width/2.
        # Nonnegative compliance allows torque uncertainty to enter linearly.
        a.extend(
            (
                [1, torque - torque_u, -direction / 2],
                [-1, -torque - torque_u, direction / 2],
            )
        )
        b.extend((offset + angle_u, -offset + angle_u))
    return dict(
        A_ub=a, b_ub=b, bounds=[(None, None), (0, None), (0, None)], method="highs"
    )


def analyze(path):
    with path.open(newline="") as file:
        rows = list(csv.DictReader(file))
    for field in (
        "joint_serial",
        "fixture_id",
        "reference_instrument",
        "torque_instrument",
        "thermal_condition",
    ):
        if len({r[field] for r in rows}) != 1 or not rows[0][field].strip():
            raise ValueError(f"mixed or missing {field}")
    if {r["split"] for r in rows} != {"fit", "check"}:
        raise ValueError("separate fit and check sweeps required")
    runs = [{r["run_id"] for r in rows if r["split"] == s} for s in ("fit", "check")]
    if runs[0] & runs[1] or "" in runs[0] | runs[1]:
        raise ValueError("a measurement run cannot be reused as its own holdout")
    coverage = {}
    temperatures = []
    for row in rows:
        target, temperature = float(row["target_deg"]), float(row["temperature_c"])
        if not np.all(np.isfinite([target, temperature])):
            raise ValueError("invalid target angle or temperature")
        temperatures.append(temperature)
        key = (row["split"], target)
        branches = coverage.setdefault(key, set())
        torque, uncertainty = (
            float(row["external_torque_nm"]),
            float(row["torque_uncertainty_nm"]),
        )
        if abs(torque) > uncertainty:
            branches.add((int(row["approach_sign"]), int(np.sign(torque))))
    crossed = {(a, b) for a in (-1, 1) for b in (-1, 1)}
    if any(branches != crossed for branches in coverage.values()):
        raise ValueError(
            "each target needs both torque directions on both approach branches"
        )
    train = [r for r in rows if r["split"] == "fit"]
    problem = interval_fit(train)
    audit = dict(
        input_sha256=sha256(path.read_bytes()).hexdigest(),
        joint_serial=rows[0]["joint_serial"],
        thermal_condition=rows[0]["thermal_condition"],
        temperature_range_c=[min(temperatures), max(temperatures)],
        fitted_rows=len(train),
        check_rows=len(rows) - len(train),
    )
    for i, name in enumerate(
        ("datum_arcmin", "compliance_arcmin_per_nm", "reversal_width_arcmin")
    ):
        unit = np.eye(3)[i]
        lo, hi = [linprog(sign * unit, **problem) for sign in (1, -1)]
        if not lo.success or not hi.success:
            raise ValueError(
                "fit observations are inconsistent or leave an unbounded parameter"
            )
        audit[name] = [float(lo.fun), float(-hi.fun)]
    consistent = linprog([0, 0, 0], **interval_fit(rows))
    if not consistent.success and consistent.status != 2:
        raise ValueError(f"holdout feasibility solver failed ({consistent.status})")
    audit["holdout_consistent"] = bool(consistent.success)
    low, high = audit["compliance_arcmin_per_nm"]
    per_rad = 10800 / np.pi
    audit["torsional_stiffness_nm_rad"] = [
        per_rad / high if high else None,
        per_rad / low if low else None,
    ]
    return audit


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("observations", type=Path)
    args = p.parse_args()
    result = analyze(args.observations)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["holdout_consistent"] else 1)
