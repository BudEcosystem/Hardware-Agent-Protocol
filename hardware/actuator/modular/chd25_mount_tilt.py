"""Compute static shaft holding over the recorded pose set for all base yaw angles up to a chosen tilt."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
DEFAULT = (
    HERE
    if (HERE / "pose-loads.npz").is_file()
    else HERE / "generated/post-mount/chd-25/output-retention"
)


def envelope(data, tilt_deg, force_n, axial_nm):
    if not all(np.isfinite([tilt_deg, force_n, axial_nm])) or not (
        0 <= tilt_deg <= 90 and min(force_n, axial_nm) >= 0
    ):
        raise ValueError(
            "Supply a tilt from 0 to 90 degrees and nonnegative load magnitudes."
        )
    p = data["first_moment_derivative_kg_m"]
    horizontal, vertical = np.linalg.norm(p[:, :, :2], axis=2), abs(p[:, :, 2])
    # At each axis and pose, rotate towards either sign of its first-moment derivative.
    theta = np.minimum(np.deg2rad(tilt_deg), np.arctan2(horizontal, vertical))
    gravity = 9.81 * (vertical * np.cos(theta) + horizontal * np.sin(theta))
    return (
        gravity
        + force_n * np.linalg.norm(data["tool_translation_jacobian_m"], axis=2)
        + axial_nm * abs(data["axial_couple_gain"])
    )


def assess(data, angle, force, couple):
    load = envelope(data, angle, force, couple)
    return dict(
        tilt_cone_deg=angle,
        force_radius_N=force,
        axial_couple_limit_Nm=couple,
        axis_peak_Nm=load.max(axis=0).tolist(),
        axis_limiting_pose_index=load.argmax(axis=0).tolist(),
    )


def publish(folder):
    data = dict(np.load(folder / "pose-loads.npz", allow_pickle=False))
    table = list(csv.DictReader((folder / "axis-holding.csv").open()))
    bound = 63.0
    scenarios = []
    for couple in (0.0, 0.25, 1.0):
        for tilt, mount in ((0, "upright"), (90, "any")):
            r = [
                float(row["holding_Nm"])
                for row in table
                if row["mount"] == mount
                and float(row["axial_couple_limit_Nm"]) == couple
            ]
            np.testing.assert_allclose(
                envelope(data, tilt, 10, couple).max(0), r, rtol=1e-12, atol=1e-10
            )
        lo, hi = 0.0, 90.0
        assert (
            envelope(data, lo, 10, couple).max()
            < bound
            < envelope(data, hi, 10, couple).max()
        )
        for _ in range(26):
            mid = (lo + hi) / 2
            if envelope(data, mid, 10, couple).max() <= bound:
                lo = mid
            else:
                hi = mid
        record = assess(data, hi, 10, couple)
        record.update(
            above_threshold_tilt_deg=hi, below_threshold_tilt_deg=lo, threshold_Nm=bound
        )
        scenarios.append(record)
    (folder / "mount-tilt.json").write_text(json.dumps(scenarios, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, default=DEFAULT)
    p.add_argument(
        "--tilt",
        type=float,
        default=0,
        help="maximum base inclination from upright, any azimuth",
    )
    p.add_argument(
        "--force", type=float, default=10, help="tool force magnitude limit, N"
    )
    p.add_argument(
        "--couple", type=float, default=0, help="tool-axis torque magnitude limit, N m"
    )
    p.add_argument(
        "--publish",
        action="store_true",
        help="write and check the three reference tilt crossings",
    )
    args = p.parse_args()
    if args.publish:
        publish(args.folder)
    else:
        with np.load(args.folder / "pose-loads.npz", allow_pickle=False) as data:
            print(
                json.dumps(assess(data, args.tilt, args.force, args.couple), indent=2)
            )
