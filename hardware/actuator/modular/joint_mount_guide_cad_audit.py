"""Match the installed triangulations to independently reopened assembly STEP bodies."""

from hashlib import sha256
import json
from pathlib import Path
import cadquery as cq
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "generated/post-mount/positioning/station-guide"


def run():
    file = OUT / "guided-station.step"
    solids = cq.importers.importStep(str(file)).val().Solids()
    boxes = []
    for s in solids:
        bb = s.BoundingBox()
        boxes.append(np.array([bb.xmin, bb.ymin, bb.zmin, bb.xmax, bb.ymax, bb.zmax]))
    used = set()
    results = {}
    with np.load(OUT / "station-mesh.npz") as m:
        for key in (k for k in m.files if k.endswith("_v")):
            name = key[:-2]
            v = m[key]
            f = m[name + "_f"]
            v0, v1, v2 = v[f].transpose(1, 0, 2)
            bb = np.r_[v.min(0), v.max(0)]
            distances = np.max(np.abs(np.array(boxes) - bb), axis=1)
            i = int(np.argmin(distances))
            assert i not in used and distances[i] < 0.06
            used.add(i)
            weights = np.einsum("ij,ij->i", v0, np.cross(v1, v2))
            vol = weights.sum() / 6
            center = np.average((v0 + v1 + v2) / 4, axis=0, weights=weights)
            body = solids[i]
            error = np.linalg.norm(center - np.array(body.Center().toTuple()))
            # Interior points have zero distance to a solid. Use its boundary shell.
            boundary = body.Shells()[0]
            ids = np.linspace(0, len(v) - 1, min(100, len(v)), dtype=int)
            separation = max(
                boundary.distance(cq.Vertex.makeVertex(*v[j])) for j in ids
            )
            assert (
                separation < 0.0001
                and error < 0.02
                and abs(vol / body.Volume() - 1) < 0.005
            )
            results[name] = dict(
                mesh_volume_mm3=vol,
                step_volume_mm3=body.Volume(),
                cg_error_mm=error,
                bounds_error_mm=distances[i],
                sampled_vertices=len(ids),
                surface_error_mm=separation,
            )
    assert len(used) == len(solids) == 14
    (OUT / "step-to-mesh.json").write_text(
        json.dumps(
            dict(
                step=sha256(file.read_bytes()).hexdigest(),
                mesh=sha256((OUT / "station-mesh.npz").read_bytes()).hexdigest(),
                bodies=results,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
