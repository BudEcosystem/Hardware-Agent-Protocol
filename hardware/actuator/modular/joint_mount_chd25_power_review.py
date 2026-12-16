"""Bound curve-to-curve jacket clearance at the recorded HMS joint readbacks."""

import csv
from hashlib import sha256
import json
from itertools import combinations
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from joint_mount_chd25_power_spans import (
    DEST,
    LAYOUT,
    MISSION,
    OD,
    RADIUS,
    coefficients,
    curves,
    geometry,
    solve,
)
from joint_mount_chd_middle_pair import segment_distance


def review(folder):
    rows = list(csv.DictReader((folder / "span-schedule.csv").open()))
    checks = json.loads((folder / "mission-cable-clearance.json").read_bytes())[
        "checks"
    ]
    missions = json.loads((folder / "length-study.json").read_bytes())[
        "source_missions"
    ]
    original = []
    for name, digest in sorted(missions.items()):
        data = (MISSION / name / "mission.json").read_bytes()
        assert sha256(data).hexdigest() == digest
        original.extend(
            (name, m["id"], m["settled_deg"]) for m in json.loads(data)["moves"]
        )
    assert original == [(r["case"], r["operation"], r["pose_deg"]) for r in checks]
    q = np.array([r["pose_deg"] for r in checks])
    frames = np.array([LAYOUT.frames(p)[0][::2] for p in q])
    samples = {}
    error = {}
    n = 64
    for r in rows:
        i, branch = int(r["span"]), int(r["branch"])
        key = f"P{branch} J{i}-J{i + 1}"
        g = geometry(
            i,
            int(r["source_clock"]),
            int(r["target_clock"]),
            branch,
            q[:, i - 1],
            float(r.get("exit_deg", 90)),
            (float(r.get("source_yaw_deg", 0)), float(r.get("target_yaw_deg", 0))),
        )
        h = solve(g, float(r["free_length_mm"]))
        pts = curves(g, h, np.linspace(0, 1, n + 1))
        samples[key] = (
            pts @ frames[:, i - 1, :3, :3].transpose(0, 2, 1)
            + frames[:, i - 1, None, :3, 3]
        )
        # Linear interpolation error <= max(|p''|)/(8 n²) on a cubic.
        # Its vector second derivative is affine, so the end norms suffice.
        _, _, a, b = coefficients(g, np.array([0.0, 1.0]))
        error[key] = np.maximum(
            RADIUS * (1 - np.cos(g[5] / (2 * n))),
            np.linalg.norm(a + h[:, None, None] * b, axis=2).max(1) / (8 * n * n),
        )
    observations = []
    for t, r in enumerate(checks):
        data = {}
        for key, xyz in samples.items():
            pts = xyz[t]
            mids = (pts[:-1] + pts[1:]) / 2
            data[key] = (
                pts,
                cKDTree(mids),
                np.linalg.norm(np.diff(pts, axis=0), axis=1).max() / 2,
                pts.min(0),
                pts.max(0),
            )
        lower = float("inf")
        upper = float("inf")
        limiting = None
        contacts = 0
        unresolved = 0
        for a, b in combinations(data, 2):
            x, tx, rx, lx, hx = data[a]
            y, ty, ry, ly, hy = data[b]
            e = error[a][t] + error[b][t]
            box = np.linalg.norm(np.maximum(0, np.maximum(lx - hy, ly - hx))) - OD - e
            if box > 0 and box > upper:
                continue
            # The candidate threshold is an upper bound from actual sampled
            # curve points. Any closer segments must have midpoints in range.
            nearest = min(np.linalg.norm(x[0] - y[0]), np.linalg.norm(x[-1] - y[-1]))
            rough = ty.query(x)[0].min() + ry
            cap = min(nearest, rough, max(OD + e + 0.5, upper + OD + e))
            hits = tx.sparse_distance_matrix(
                ty, cap + rx + ry + 1e-8, output_type="coo_matrix"
            )
            ii, jj = hits.row, hits.col
            d = segment_distance(x[ii], x[ii + 1], y[jj], y[jj + 1]).min(
                initial=float("inf")
            )
            # Omitted pairs have chord distance > cap; the approximation in
            # both directions (curve to chord and chord to curve) costs e.
            lo = min(d, cap) - e - OD
            hi = d + e - OD
            lower = min(lower, lo)
            if hi < upper:
                upper = hi
                limiting = [a, b]
            contacts += int(hi < 0)
            unresolved += int(lo <= 0 <= hi)
        observations.append(
            dict(
                case=r["case"],
                operation=r["operation"],
                label=r["label"],
                min_gap_lower_mm=lower,
                min_gap_upper_mm=upper,
                pair=limiting,
                proven_overlaps=contacts,
                unresolved_pairs=unresolved,
            )
        )
    out = dict(
        poses=len(q),
        pairs_per_pose=len(rows) * (len(rows) - 1) // 2,
        poses_with_jacket_overlap=sum(r["proven_overlaps"] > 0 for r in observations),
        poses_proven_clear=sum(int(r["min_gap_lower_mm"] > 0) for r in observations),
        minimum_gap_lower_mm=min(r["min_gap_lower_mm"] for r in observations),
        worst=min(observations, key=lambda r: r["min_gap_upper_mm"]),
        observations=observations,
    )
    (folder / "segment-review.json").write_text(json.dumps(out, indent=2) + "\n")
    print(
        folder,
        out["poses_with_jacket_overlap"],
        out["poses_proven_clear"],
        out["worst"],
        flush=True,
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=DEST)
    review(parser.parse_args().folder)
