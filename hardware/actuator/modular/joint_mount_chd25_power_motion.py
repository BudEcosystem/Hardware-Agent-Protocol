"""Measure inter-jacket clearance at every recorded microscope arm stop."""

import csv
import json
from itertools import combinations

import numpy as np
from scipy.spatial import cKDTree

from joint_mount_chd25_power_spans import (
    DEST,
    LAYOUT,
    MISSION,
    OD,
    RADIUS,
    control_directions,
    curves,
    geometry,
    solve,
)


def main(folder=DEST):
    poses = []
    for path in sorted(MISSION.glob("*/mission.json")):
        mission = json.loads(path.read_bytes())
        for m in mission["moves"]:
            poses.append((path.parent.name, m["id"], m["label"], m["settled_deg"]))
    inputs = np.asarray([LAYOUT.frames(q)[0][::2] for *_, q in poses])
    qs = np.array([q for *_, q in poses])
    rows = list(csv.DictReader((folder / "span-schedule.csv").open()))
    points = {}
    cover = {}
    for row in rows:
        i = int(row["span"])
        branch = int(row["branch"])
        g = geometry(
            i,
            int(row["source_clock"]),
            int(row["target_clock"]),
            branch,
            qs[:, i - 1],
            float(row.get("exit_deg", 90)),
            (float(row.get("source_yaw_deg", 0)), float(row.get("target_yaw_deg", 0))),
        )
        h = solve(g, float(row["free_length_mm"]))
        pts = curves(g, h, np.linspace(0, 1, 81))
        # Every arc or cubic parameter interval stays within this distance of
        # its nearest parameter endpoint (speed is bounded by 3*max control edge).
        u, v = control_directions(g)
        interior = np.linalg.norm(
            (g[-1] + h[:, None] * v) - (g[-2] + h[:, None] * u), axis=1
        )
        cover[i, branch] = np.maximum(RADIUS * g[5], 3 * np.maximum(h, interior)) / (
            2 * 80
        )
        points[i, branch] = (
            pts @ inputs[:, i - 1, :3, :3].transpose(0, 2, 1)
            + inputs[:, i - 1, None, :3, 3]
        )
    records = []
    for j, (case, op, label, q) in enumerate(poses):
        trees = {k: cKDTree(pts[j]) for k, pts in points.items()}
        boxes = {k: (pts[j].min(0), pts[j].max(0)) for k, pts in points.items()}
        closest = float("inf")
        worst = None
        lower = float("inf")
        overlaps = 0
        for a, b in combinations(points, 2):
            lo1, hi1 = boxes[a]
            lo2, hi2 = boxes[b]
            box = np.linalg.norm(np.maximum(0, np.maximum(lo1 - hi2, lo2 - hi1)))
            allowance = cover[a][j] + cover[b][j]
            if box - OD - allowance > min(closest, 5) and box - OD - allowance > lower:
                continue
            distance = trees[a].query(points[b][j])[0].min() - OD
            lower = min(lower, distance - allowance)
            if distance < closest:
                worst = [list(a), list(b)]
                closest = distance
            overlaps += int(distance < 0)
        records.append(
            dict(
                case=case,
                operation=op,
                label=label,
                pose_deg=q,
                pair=worst,
                minimum_sample_gap_mm=closest,
                conservative_lower_mm=lower,
                colliding_pairs=overlaps,
            )
        )
    worst = min(records, key=lambda r: r["minimum_sample_gap_mm"])
    report = dict(
        poses=len(poses),
        pairs_per_pose=len(points) * (len(points) - 1) // 2,
        poses_with_interference=sum(r["colliding_pairs"] > 0 for r in records),
        worst=worst,
        minimum_lower_bound_mm=min(r["conservative_lower_mm"] for r in records),
        checks=records,
    )
    (folder / "mission-cable-clearance.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print({k: v for k, v in report.items() if k != "checks"})


if __name__ == "__main__":
    from pathlib import Path
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=DEST)
    main(parser.parse_args().folder)
