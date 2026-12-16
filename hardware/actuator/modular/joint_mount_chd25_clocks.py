"""Compare interior elbow clocks of the six-axis arm at fixed payload and indexed faces."""

import csv
from itertools import product
import json

import mujoco
import numpy as np
from scipy.stats import qmc

from joint_mount_chd25_mcp import bearing_bounds
from joint_mount_chd25_layout import OUT, Fitted25, REVISION
from kit import LIMIT_DEG
from twin import CLEARANCE_M, Twin


def samples(exponent, seed):
    inside = (
        2 * qmc.Sobol(6, scramble=True, seed=seed).random_base2(exponent) - 1
    ) * LIMIT_DEG
    return np.vstack(
        (np.zeros(6), list(product((-LIMIT_DEG, LIMIT_DEG), repeat=6)), inside)
    )


def install(base, clock):
    modules = list(base.modules)
    for i, c in zip((3, 5, 7), clock, strict=True):
        assert modules[i][0] == "elbow"
        modules[i] = ("elbow", c)
    return Fitted25(
        modules, base.payload_kg, base.payload_offset_mm, joint_mount=REVISION
    )


def assess(layout, poses):
    twin = Twin(layout)
    m = twin.model
    d = mujoco.MjData(m)
    pos = np.empty((3, 6))
    rot = np.empty_like(pos)
    counts = dict(clear=0, holding=0, usable=0, within_bearing_and_usable=0)
    reach = 0.0
    peak = 0.0
    peak_pose = None
    home = None
    pose = None
    for i, q in enumerate(poses):
        d.qpos[:] = np.radians(q)
        mujoco.mj_forward(m, d)
        gap = twin.clearance(d)
        pt = twin.load_point(d)
        mujoco.mj_jac(m, d, pos, rot, pt, m.body("flange").id)
        tau = float((abs(d.qfrc_bias) + 10 * np.linalg.norm(pos, axis=0)).max())
        # Normalize translation by 1 m. Rank detects degeneracy only. The
        # smallest singular value is not a calibrated engineering tolerance.
        sigma = np.linalg.svd(np.vstack((pos, rot)), compute_uv=False)[-1]
        if i == 0 and not np.any(q):
            home = dict(
                clear=bool(gap >= CLEARANCE_M), holding_nm=tau, rank6=bool(sigma > 1e-7)
            )
        if gap < CLEARANCE_M:
            continue
        counts["clear"] += 1
        if tau > peak:
            peak = tau
            peak_pose = q.tolist()
        if tau > 63:
            continue
        counts["holding"] += 1
        if sigma <= 1e-7:
            continue
        counts["usable"] += 1
        moments, forces = bearing_bounds(twin, d)
        counts["within_bearing_and_usable"] += int(
            moments.max() <= 100 and forces.max() <= 1000
        )
        radius = float(np.linalg.norm(pt[:2]) * 1000)
        if radius > reach:
            reach = radius
            pose = q.tolist()
    return dict(
        **counts,
        total=len(poses),
        peak_clear_nm=peak,
        peak_pose_deg=peak_pose,
        reach_mm=reach,
        reach_pose_deg=pose,
        home=home,
    )


def run():
    base = Fitted25.read(OUT / "six-axis.json")
    dev = samples(8, 714)
    val = samples(10, 60225)[65:]
    scores = []
    for clock in product(range(4), repeat=3):
        row = assess(install(base, clock), dev)
        scores.append(dict(clocks=list(clock), **row))
    # A load-safe home can be a kinematic singularity for a six-axis arm.
    valid = [r for r in scores if r["home"]["clear"] and r["home"]["holding_nm"] <= 63]
    winner = max(valid, key=lambda r: (r["usable"], r["reach_mm"]))
    selected = install(base, winner["clocks"])
    reference = next(
        r for r in scores if r["clocks"] == [base.modules[i][1] for i in (3, 5, 7)]
    )
    # Re-score the same development set after the fixture-limited reach trial.
    # Use a second independent set of interior poses for the revised decision.
    qualified = max(
        valid, key=lambda r: (r["within_bearing_and_usable"], r["reach_mm"])
    )
    new_holdout = samples(10, 17047)[65:]
    combined = dict(
        clocks=qualified["clocks"],
        development_count=qualified["within_bearing_and_usable"],
        holdout_seed=17047,
        reference=assess(base, new_holdout),
        shaft_selection=assess(selected, new_holdout),
        chosen=assess(install(base, qualified["clocks"]), new_holdout),
    )
    results = dict(
        development=scores,
        selection=winner,
        baseline=reference,
        selected_assembly=selected.identity,
        validation=dict(baseline=assess(base, val), selected=assess(selected, val)),
        validation_seed=60225,
        combined_selection=combined,
    )
    (OUT / "clock-study.json").write_text(json.dumps(results, indent=2) + "\n")
    (OUT / "selected-clocks.json").write_text(
        json.dumps(selected.to_spec(), indent=2) + "\n"
    )
    with (OUT / "clock-comparison.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "interior clocks (quarter turns)",
                "clear",
                "within reserve",
                "usable",
                "including bearing envelope",
                "sampled",
                "largest horizontal reach mm",
                "peak clear shaft Nm",
            ]
        )
        for r in sorted(scores, key=lambda r: -r["usable"]):
            w.writerow(
                [
                    str(r["clocks"]),
                    r["clear"],
                    r["holding"],
                    r["usable"],
                    r["within_bearing_and_usable"],
                    r["total"],
                    r["reach_mm"],
                    r["peak_clear_nm"],
                ]
            )


if __name__ == "__main__":
    run()
