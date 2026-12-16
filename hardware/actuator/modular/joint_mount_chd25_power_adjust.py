"""Adjust free lengths at fixed clamp clocks using witnessed inter-branch collisions."""

import csv
import json
from functools import lru_cache
import numpy as np
from scipy.spatial import cKDTree
from joint_mount_chd25_power_motion import curves
from joint_mount_chd25_power_spans import (
    DEST,
    LAYOUT,
    MIN_RADIUS,
    OD,
    geometry,
    solve,
    minimum_radius,
    geometry_length,
)


def run():
    from shutil import copyfile
    from joint_mount_chd25_power_motion import main as replay

    archive = DEST / "clocked"
    archive.mkdir(exist_ok=True)
    rows = list(csv.DictReader((DEST / "span-schedule.csv").open()))
    if any("clocked_length_mm" in row for row in rows):
        rows = list(csv.DictReader((archive / "span-schedule.csv").open()))
    else:
        for n in (
            "span-schedule.csv",
            "mission-cable-clearance.json",
            "segment-review.json",
            "length-study.json",
        ):
            copyfile(DEST / n, archive / n)
    prior = json.loads((archive / "mission-cable-clearance.json").read_bytes())
    q = np.array([r["pose_deg"] for r in prior["checks"]])
    # Farthest-point sampling includes travel between the parked and seated poses.
    idx = [np.argmax(np.linalg.norm(q, axis=1))]
    for _ in range(10):
        distance = np.linalg.norm(q[:, None] - q[idx], axis=2).min(1)
        idx.append(int(np.argmax(distance)))
    idx.append(int(np.argmin([r["minimum_sample_gap_mm"] for r in prior["checks"]])))
    poses = q[idx]
    frames = np.array([LAYOUT.frames(p)[0][::2] for p in poses])

    @lru_cache(None)
    def path(k, delta):
        r = rows[k]
        i = int(r["span"])
        b = int(r["branch"])
        length = float(r["free_length_mm"]) + delta
        g = geometry(
            i, int(r["source_clock"]), int(r["target_clock"]), b, poses[:, i - 1]
        )
        pts = curves(g, solve(g, length), np.linspace(0, 1, 65))
        world = (
            pts @ frames[:, i - 1, :3, :3].transpose(0, 2, 1)
            + frames[:, i - 1, None, :3, 3]
        )
        return [(v, cKDTree(v), v.min(0), v.max(0)) for v in world]

    @lru_cache(None)
    def pair(k, d, j, e):
        score = 0.0
        for (x, _, a, b), (_, tree, c, f) in zip(path(k, d), path(j, e), strict=True):
            box = np.linalg.norm(np.maximum(0, np.maximum(a - f, c - b)))
            if box < OD + 3:
                gap = tree.query(x)[0].min() - OD
                score += max(0, 3 - gap) ** 2
        return score

    offsets = np.zeros(len(rows), dtype=int)
    values = (0, 15, 30, 55, 80, 120, 170, 230, 300)

    def evaluate(k, delta):
        return sum(
            pair(k, delta, j, int(e)) if k < j else pair(j, int(e), k, delta)
            for j, e in enumerate(offsets)
            if k != j
        )

    for epoch in range(8):
        changed = False
        costs = [evaluate(k, int(d)) for k, d in enumerate(offsets)]
        for k in np.argsort(costs)[::-1]:
            if max(costs) < 1e-8:
                break
            best = min((evaluate(k, d), d) for d in values)[1]
            changed |= best != offsets[k]
            offsets[k] = best
        if not changed:
            break
    new = []
    for k, row in enumerate(rows):
        i = int(row["span"])
        b = int(row["branch"])
        length = float(row["free_length_mm"]) + int(offsets[k])
        angles = np.r_[np.linspace(-65, 65, 261), q[:, i - 1]]
        g = geometry(i, int(row["source_clock"]), int(row["target_clock"]), b, angles)
        h = solve(g, length)
        radius = minimum_radius(g, h, 301)
        residual = abs(geometry_length(g, h, 64) - length)
        assert min(radius) >= MIN_RADIUS and max(residual) < 0.003
        new.append(
            dict(
                row,
                clocked_length_mm=float(row["free_length_mm"]),
                free_length_mm=length,
                minimum_middle_radius_mm=min(radius),
                limiting_joint_deg=angles[np.argmin(radius)],
                max_length_residual_mm=max(residual),
            )
        )
    with (DEST / "span-schedule.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(new[0]))
        w.writeheader()
        w.writerows(new)
    replay()
    final = json.loads((DEST / "mission-cable-clearance.json").read_bytes())
    info = json.loads((archive / "length-study.json").read_bytes())
    info.update(
        clocked_total_interclamp_mm=info["total_interclamp_mm"],
        total_interclamp_mm=sum(r["free_length_mm"] for r in new),
        min_middle_radius_mm=min(r["minimum_middle_radius_mm"] for r in new),
        max_length_residual_mm=max(r["max_length_residual_mm"] for r in new),
        length_adjustment_mm=offsets.tolist(),
        adjustment_pose_indices=[int(i) for i in idx],
        clocked_poses_with_interference=prior["poses_with_interference"],
        adjusted_poses_with_interference=final["poses_with_interference"],
    )
    (DEST / "length-study.json").write_text(json.dumps(info, indent=2) + "\n")
    print(info, flush=True)


if __name__ == "__main__":
    run()
