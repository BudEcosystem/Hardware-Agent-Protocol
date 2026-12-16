"""Blind cross-axis challenge to a fitted station guide response."""

import argparse
import csv
import json
from itertools import product
from pathlib import Path

import numpy as np

from joint_mount_chd_guide_tensor import matrix

COLUMNS = (
    "installation",
    "azimuth_deg",
    "nominal_n",
    "measured_n",
    "journal_radial_minus_arbor_mm",
    "journal_cross_minus_arbor_mm",
)


def schedule():
    return product((1, 2), np.arange(22.5, 360, 45), (7, 17))


def evaluate(rows, fits, dx, df):
    if not (np.isfinite([dx, df]).all() and dx > 0 and 0 < df < 2.5):
        raise ValueError("invalid calibrated uncertainty")
    expected = set(schedule())
    groups = {}
    for row in rows:
        i, az, nom = (
            int(row["installation"]),
            float(row["azimuth_deg"]),
            int(row["nominal_n"]),
        )
        key = i, az, nom
        values = np.array([float(row[k]) for k in COLUMNS[3:]])
        if (
            key not in expected
            or not np.isfinite(values).all()
            or abs(values[0] - nom) > 0.5
        ):
            raise ValueError(f"unexpected measurement at {key}")
        expected.remove(key)
        groups.setdefault((i, az), {})[nom] = values
    if expected:
        raise ValueError("incomplete holdout")

    results = []
    for (i, az), pair in sorted(groups.items()):
        tensor = fits[str(i)]
        if not tensor["resolved"]:
            raise ValueError("holdouts require a resolved training fit")
        a = np.radians(az)
        u = np.array([np.cos(a), np.sin(a)])
        proj = np.array([u, [-u[1], u[0]]])
        response = proj @ matrix(tensor["nominal_yz_mm_n"]) @ u
        force, *travel = pair[17] - pair[7]
        lo, hi = force - 2 * df, force + 2 * df
        for slope, displacement in zip(response, travel, strict=True):
            if abs(slope) < 1e-14:
                if abs(displacement) > 2 * dx:
                    lo, hi = 1, 0
                    break
            else:
                bounds = sorted(
                    ((displacement - 2 * dx) / slope, (displacement + 2 * dx) / slope)
                )
                lo, hi = max(lo, bounds[0]), min(hi, bounds[1])
        results.append(
            dict(
                installation=i,
                azimuth_deg=az,
                matched=bool(lo <= hi),
                indicated_force_change_n=force,
                observed_change_mm=travel,
                nominal_predicted_change_mm=(force * response).tolist(),
                compatible_force_change_n=[lo, hi] if lo <= hi else None,
            )
        )
    return dict(nominal_matches_all=all(r["matched"] for r in results), checks=results)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="command", required=True)
    template = commands.add_parser("template")
    template.add_argument("path", type=Path)
    check = commands.add_parser("check")
    check.add_argument("path", type=Path)
    check.add_argument("training_json", type=Path)
    check.add_argument("--differential-error-mm", type=float, required=True)
    check.add_argument("--force-error-n", type=float, required=True)
    a = p.parse_args()
    if a.command == "template":
        with a.path.open("x", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(COLUMNS)
            writer.writerows((*key, "", "", "") for key in schedule())
    else:
        fits = json.loads(a.training_json.read_text())["tensor_by_installation"]
        with a.path.open(newline="") as f:
            report = evaluate(
                csv.DictReader(f), fits, a.differential_error_mm, a.force_error_n
            )
        print(json.dumps(report, indent=2))
        raise SystemExit(0 if report["nominal_matches_all"] else 1)
