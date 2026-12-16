"""Check each jacket for nonlocal self-contact over its full single-joint sweep."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from joint_mount_chd25_fillet_route import full_curve, R, OD


def run(file):
    q = np.linspace(-65, 65, 521)
    n = 48
    result = []
    for i, b, ca, cb, *spec in json.loads(file.read_bytes())["rows"]:
        points, cover, _ = full_curve(i, b, (ca, cb), q, spec, n)
        minima = []
        for path, e in zip(points, cover, strict=True):
            # Points less than a quarter-circle apart have turning <= 90 deg.
            # Compare more distant portions, allowing for sample spacing at
            # both ends and the lower bound on chord length / circular length.
            arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
            threshold = (np.pi * R / 2 - 2 * e) * np.sinc(1 / (2 * n))
            center_cap = OD + 8 + 2 * e
            hits = cKDTree(path).query_pairs(center_cap, output_type="ndarray")
            long = hits[arc[hits[:, 1]] - arc[hits[:, 0]] >= threshold]
            distance = np.linalg.norm(path[long[:, 0]] - path[long[:, 1]], axis=1).min(
                initial=center_cap
            )
            minima.append(float(distance - 2 * e - OD))
        k = np.argmin(minima)
        result.append(
            dict(
                span=i,
                branch=b,
                minimum_nonlocal_jacket_gap_lower_mm=minima[k],
                joint_deg=float(q[k]),
            )
        )
    doc = dict(
        selection_sha256=sha256(file.read_bytes()).hexdigest(),
        poses_per_span=len(q),
        lower_bound_capped_mm=8,
        nonlocal_threshold_arclength_mm=np.pi * R / 2,
        minimum_mm=min(r["minimum_nonlocal_jacket_gap_lower_mm"] for r in result),
        spans=result,
    )
    file.with_name("self-clearance.json").write_text(json.dumps(doc, indent=2) + "\n")
    print(doc["minimum_mm"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    run(p.parse_args().file)
