"""Evaluate measured interval stacks for the four pickup screws; dimensions are mm."""

import argparse
import csv
import json
import math
from pathlib import Path
from joint_mount_chd_installed_bom import OUT

DIMS = (
    "plate_thickness",
    "counterbore_depth",
    "counterbore_diameter",
    "clear_hole_diameter",
    "head_height",
    "head_diameter",
    "shank_diameter",
    "length",
    "male_full_start_from_seat",
    "male_tip_thread_loss",
    "female_full_start",
    "female_full_end",
    "allowed_tip_depth",
    "axis_offset",
)


def evaluate(row, minimum_overlap):
    if not math.isfinite(minimum_overlap) or minimum_overlap <= 0:
        raise ValueError("set the engineer-approved minimum full-thread overlap")

    def interval(k):
        try:
            lo, hi = (float(row[k + end]) for end in ("_min", "_max"))
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError("missing measurement for " + k) from e
        if not 0 <= lo <= hi or not math.isfinite(hi):
            raise ValueError("invalid bounds for " + k)
        return lo, hi

    d = {k: interval(k) for k in DIMS}
    lo = lambda k: d[k][0]
    hi = lambda k: d[k][1]
    grip_lo = lo("plate_thickness") - hi("counterbore_depth")
    grip_hi = hi("plate_thickness") - lo("counterbore_depth")
    if (
        grip_lo <= 0
        or hi("female_full_start") >= lo("female_full_end")
        or hi("male_full_start_from_seat") + hi("male_tip_thread_loss") >= lo("length")
    ):
        raise ValueError("contradictory material or full-thread measurements")
    # Independent interval endpoints enclose all dimensions, including their shared grip.
    thread_start = max(
        hi("female_full_start"), hi("male_full_start_from_seat") - grip_lo
    )
    thread_end = min(
        lo("female_full_end"), lo("length") - hi("male_tip_thread_loss") - grip_hi
    )
    bounds = dict(
        full_thread_overlap_mm=max(0, thread_end - thread_start),
        tip_clearance_mm=lo("allowed_tip_depth") - (hi("length") - grip_lo),
        head_recess_mm=lo("counterbore_depth") - hi("head_height"),
        head_radial_mm=(lo("counterbore_diameter") - hi("head_diameter")) / 2
        - hi("axis_offset"),
        shank_radial_mm=(lo("clear_hole_diameter") - hi("shank_diameter")) / 2
        - hi("axis_offset"),
    )
    fails = [
        k
        for k, v in bounds.items()
        if (v < minimum_overlap if k == "full_thread_overlap_mm" else v <= 0)
    ]
    return dict(
        position=row["position"],
        margins=bounds,
        failed=fails,
        geometry_accepted=not fails,
    )


def check(path, minimum_overlap):
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if sorted(r["position"] for r in rows) != ["1", "2", "3", "4"]:
        raise ValueError("expected four distinct pickup screw positions 1 through 4")
    results = [evaluate(r, minimum_overlap) for r in rows]
    return dict(
        required_overlap_mm=minimum_overlap,
        geometry_accepted=all(r["geometry_accepted"] for r in results),
        positions=results,
    )


def template():
    fields = ["position"] + [k + end for k in DIMS for end in ("_min", "_max")]
    with (OUT / "pickup-measurements-template.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for i in range(1, 5):
            w.writerow(dict(position=i))


if __name__ == "__main__":
    pars = argparse.ArgumentParser(description=__doc__)
    cmd = pars.add_subparsers(dest="action", required=True)
    cmd.add_parser("template")
    inspect = cmd.add_parser("check")
    inspect.add_argument("csv", type=Path)
    inspect.add_argument("--minimum-overlap-mm", required=True, type=float)
    args = pars.parse_args()
    if args.action == "template":
        template()
    else:
        result = check(args.csv, args.minimum_overlap_mm)
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result["geometry_accepted"] else 1)
