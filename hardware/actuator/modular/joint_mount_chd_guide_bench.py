"""As-installed guide compliance from opposed radial force sweeps at the land."""

import argparse
import csv
import json
from itertools import product
from math import inf, isfinite
from pathlib import Path

COLUMNS = (
    "installation",
    "azimuth_deg",
    "branch",
    "nominal_n",
    "measured_n",
    "journal_minus_arbor_mm",
    "liner_minus_arbor_mm",
)
LOADS = (5, 10, 15, 20)


def schedule():
    for installation, angle, branch in product(
        (1, 2), range(0, 360, 45), ("up", "down")
    ):
        for force in LOADS if branch == "up" else reversed(LOADS):
            yield (installation, angle, branch, force)


def compliance(points, dx, df):
    """All nonnegative slopes admitting a shared intercept through the error boxes."""
    low, high = 0.0, inf
    for (f1, x1), (f2, x2) in product(points, repeat=2):
        # Lowest admissible intercept at observation 1 <= highest at 2.
        span = f1 - f2 + 2 * df
        difference = x1 - x2 - 2 * dx
        if span > 0:
            low = max(low, difference / span)
        elif span < 0:
            high = min(high, difference / span)
        elif difference > 0:
            return None
    if high < low or not isfinite(high):
        return None
    return [low, high]


def reduce_sweep(rows, dx, df):
    if not (isfinite(dx) and isfinite(df) and dx > 0 and 0 < df < 2.5):
        raise ValueError(
            "supply positive bounded errors and force error below half a load step"
        )
    expected = set(schedule())
    groups = {}
    for row in rows:
        key = (
            int(row["installation"]),
            int(row["azimuth_deg"]),
            row["branch"],
            int(row["nominal_n"]),
        )
        if key not in expected:
            raise ValueError(f"unexpected or repeated reading {key}")
        expected.remove(key)
        force, journal, liner = (float(row[k]) for k in COLUMNS[4:])
        if (
            not all(map(isfinite, (force, journal, liner)))
            or abs(force - key[-1]) > 0.5
        ):
            raise ValueError(
                f"invalid reading or force outside the acquisition window at {key}"
            )
        groups.setdefault(key[:2], []).append((force, journal, liner))
    if expected:
        raise ValueError(f"missing {len(expected)} readings")

    results = []
    for (installation, angle), obs in sorted(groups.items()):
        results.append(
            dict(
                installation=installation,
                azimuth_deg=angle,
                journal_to_arbor_mm_n=compliance([(f, j) for f, j, _ in obs], dx, df),
                liner_to_arbor_mm_n=compliance(
                    [(f, liner) for f, _, liner in obs], dx, df
                ),
                journal_to_liner_mm_n=compliance(
                    [(f, journal - liner) for f, journal, liner in obs], 2 * dx, df
                ),
            )
        )
    fits = [r["journal_to_arbor_mm_n"] for r in results]
    valid = all(v is not None for v in fits)
    worst = max(v[1] for v in fits) if valid else None
    return dict(
        fits=results,
        minimum_tested_direction_stiffness_lower_bound_n_mm=(
            1 / worst if worst else None
        ),
        tested_radial_slopes_meet_150_n_mm=bool(valid and worst <= 1 / 150),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    template = command.add_parser("template")
    template.add_argument("path", type=Path)
    readout = command.add_parser("reduce")
    readout.add_argument("path", type=Path)
    readout.add_argument("--differential-error-mm", type=float, required=True)
    readout.add_argument("--force-error-n", type=float, required=True)
    readout.add_argument(
        "--tensor",
        action="store_true",
        help="also bound the reciprocal linear compliance in any in-plane direction",
    )
    args = parser.parse_args()
    if args.command == "template":
        with args.path.open("x", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(COLUMNS)
            writer.writerows((*key, "", "", "") for key in schedule())
    else:
        with args.path.open(newline="") as file:
            result = reduce_sweep(
                csv.DictReader(file), args.differential_error_mm, args.force_error_n
            )
        if args.tensor:
            from joint_mount_chd_guide_tensor import fit_tensors

            result["tensor_by_installation"] = fit_tensors(result)
        print(json.dumps(result, indent=2))
