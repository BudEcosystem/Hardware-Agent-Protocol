"""Rigid pull-out and tool clearance. Use re-opened donor mesh interchange emitted by native.py."""

import hashlib
import json
from pathlib import Path
import sys
import numpy as np
import fcl
from clearance import obj
from geometry import P, world


def main(cache):
    with np.load(cache) as d:
        hosts = [
            (n, d["v" + str(i)], d["f" + str(i)])
            for i, n in enumerate(d["names"].tolist())
        ]
    items = []
    for n, v, f in hosts:
        items.append((n, obj(v, f), v.min(0), v.max(0)))
    rows = json.loads((P / "cad/parts.json").read_text())
    models = []
    with np.load(P / "cad/parts.npz") as d:
        for i, r in enumerate(rows):
            if r["group"] == "rocker" or "Reference bezel" in r["name"]:
                continue
            v = world(d["v" + str(i)])
            f = d["f" + str(i)]
            dz = (
                0.30
                if "clamp swivel pad" in r["name"] or "M3 padded jaw screw" in r["name"]
                else -0.20
            )
            v[:, 2] += dz
            models.append((r["name"], obj(v, f), v.min(0), v.max(0)))
    minima = {}
    touches = []
    step = 0.25
    for dist in np.arange(0, 32.01, step):
        dx = np.array([0, -dist, 0])
        for n, m, lo, hi in models:
            m.setTranslation(dx)
            for hn, h, hl, hh in items:
                gap = np.linalg.norm(
                    np.maximum(0, np.maximum(hl - hi - dx, lo + dx - hh))
                )
                if gap > 1.6:
                    continue
                d = fcl.distance(m, h, fcl.DistanceRequest(), fcl.DistanceResult())
                key = n + " / " + hn
                minima[key] = min(d, minima.get(key, 1e6))
                if d < 0.001:
                    touches.append([round(dist, 3), key])
    vals = [v for v in minima.values()]
    out = dict(
        native_sha256=hashlib.sha256(
            (P / "review/Lamp-rocker-workstation.blend").read_bytes()
        ).hexdigest(),
        release_screw_mm=0.50,
        lower_assembly_mm=0.20,
        extraction_world_y_mm=-32,
        poses=129,
        step_mm=step,
        conservative_translation_between_samples_mm=step / 2,
        minimum_pair_samples_mm=minima,
        smallest_or_cull_threshold_mm=min(vals + [1.6]),
        continuous_clearance_lower_mm=min(vals + [1.6]) - step / 2,
        intersections=touches,
    )
    print(json.dumps(out, indent=2))
    (P / "review/service.json").write_text(json.dumps(out, indent=2) + "\n")
    assert not touches and out["continuous_clearance_lower_mm"] > 0.02


if __name__ == "__main__":
    main(Path(sys.argv[1]))
