"""Bound nonlocal self-contact of each CAN span at quarter-degree joint increments."""

import json
import numpy as np
from scipy.spatial import cKDTree
from joint_mount_chd25_can_spans import WORK, RADIUS, path


def run():
    mounts = json.loads((WORK / "grip-replay.json").read_bytes())
    designs = json.loads((WORK / "full-span-design.json").read_bytes())["rows"]
    angles = np.linspace(-65, 65, 521)
    results = []
    for j, r in enumerate(designs):
        n = 48
        pts, _, _, _, _, cover = path(j, mounts, angles, r, n)
        low = []
        for xyz, e in zip(pts, cover):
            s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(xyz, axis=0), axis=1))]
            threshold = (np.pi * RADIUS / 2 - 2 * e) * np.sinc(1 / (2 * n))
            cap = 9.5 + 8 + 2 * e
            pairs = cKDTree(xyz).query_pairs(cap, output_type="ndarray")
            long = pairs[s[pairs[:, 1]] - s[pairs[:, 0]] >= threshold]
            closest = np.linalg.norm(xyz[long[:, 0]] - xyz[long[:, 1]], axis=1).min(
                initial=cap
            )
            low.append(float(closest - 2 * e - 9.5))
        k = int(np.argmin(low))
        results.append(
            dict(span=j + 1, min_nonlocal_lower_mm=low[k], angle_deg=float(angles[k]))
        )
    assert min(r["min_nonlocal_lower_mm"] for r in results) > 0
    (WORK / "self-clearance.json").write_text(
        json.dumps(
            dict(
                angles_per_span=len(angles),
                lower_bound_cap_mm=8,
                nonlocal_arclength_mm=np.pi * RADIUS / 2,
                spans=results,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
