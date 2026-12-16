"""Compare every named structural solid in a rebuilt STEP with its released counterpart."""

import argparse
import json
from pathlib import Path
import cadquery as cq
import numpy as np
from scipy.spatial import cKDTree


def leaves(path):
    result = {}
    for shape, label, where, _ in cq.Assembly.load(str(path)):
        name = label.rsplit("/", 1)[-1]
        if name in result:
            raise ValueError(f"Duplicate STEP name {name}")
        result[name] = shape.moved(where)
    return result


def compare(rebuilt, reference):
    a, b = leaves(rebuilt), leaves(reference)
    if not a or not a.keys() <= b.keys():
        raise ValueError(f"Missing structural leaves {a.keys()-b.keys()}")
    structural = {
        n for n in b if (n[:2].isdigit() and n[2:3] == "-") or n.startswith("seam-")
    }
    if structural != a.keys():
        raise ValueError(f"Structural leaf set differs: {structural ^ a.keys()}")
    max_center = max_volume = max_vertex = 0
    for n, s in a.items():
        ref = b[n]
        volume = abs(s.Volume() - ref.Volume())
        center = (s.Center() - ref.Center()).Length
        u, v = [
            np.array([t.Center().toTuple() for t in o.Vertices()]) for o in (s, ref)
        ]
        if len(u) != len(v) or len(s.Faces()) != len(ref.Faces()):
            raise ValueError(f"Topology differs for {n}")
        vertex = max(cKDTree(u).query(v)[0].max(), cKDTree(v).query(u)[0].max())
        if volume > 1e-3 or max(center, vertex) > 1e-5:
            raise ValueError(
                f"{n}: volume difference {volume} mm³, center {center} mm, vertex {vertex} mm"
            )
        max_center = max(max_center, center)
        max_volume = max(max_volume, volume)
        max_vertex = max(max_vertex, vertex)
    return dict(
        structure_solids=len(a),
        reference_solids=len(b),
        max_center_mm=max_center,
        max_vertex_mm=max_vertex,
        max_volume_mm3=max_volume,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("rebuilt", type=Path)
    p.add_argument("reference", type=Path)
    a = p.parse_args()
    print(json.dumps(compare(a.rebuilt, a.reference), indent=2))
