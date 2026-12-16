import sys, json
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from route import NAMES

P = Path(__file__).resolve().parent
s = Path(sys.argv[1])
records = json.loads((s / "routes.json").read_text())
paths = {}
pairs = {}
for i, n in enumerate(NAMES, 1):
    r = records[n]
    p = np.load(s / f"route-{i}.npy")
    assert r["min_radius_mm"] > 15 and r["min_solid_gap_mm"] > 0
    # Preserve the full centre line; the actual dress mesh may decimate it
    # with separate chord error charged in the final machine check.
    for k, q in paths.items():
        d = (
            cKDTree(q).query(p)[0].min()
            - 3
            - max(
                np.linalg.norm(np.diff(p, axis=0), axis=1).max(),
                np.linalg.norm(np.diff(q, axis=0), axis=1).max(),
            )
        )
        assert d > 0, (n, k, d)
        pairs[k + f" / AX{i:02d}"] = float(d)
    paths[f"AX{i:02d}"] = p
np.savez_compressed(P / "cad/branches.npz", **paths)
(P / "review/branches.json").write_text(
    json.dumps(
        {"source_frame": 350, "stations": records, "continuous_pair_lower_mm": pairs},
        indent=2,
        ensure_ascii=False,
    )
    + "\n"
)
