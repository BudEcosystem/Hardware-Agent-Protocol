"""Build the low-voltage cabinet module envelopes and mounting plate in millimetres."""

import json
from itertools import combinations
from pathlib import Path

import cadquery as cq
import numpy as np

OUT = Path(__file__).parent / "generated/post-mount/dynamic-loads/power/layout"


def box(x, y, z, width, depth, height):
    return cq.Solid.makeBox(width, depth, height, (x, y, z))


def hole(x, z, radius):
    return cq.Solid.makeCylinder(radius, 15, (x, -4, z), (0, 1, 0))


def build():
    OUT.mkdir(exist_ok=True, parents=True)
    plate = box(-100, -3, 0, 200, 3, 205)
    for x in (-92, 92):
        for z in (8, 197):
            plate = plate.cut(hole(x, z, 2.75))
    # Nominal TS35 rail section. Flange radii and manufactured slots are omitted.
    rail = box(-90, 0, 77.5, 180, 1, 25)
    for z, lip in [(77.5, 72.5), (101.5, 101.5)]:
        rail = rail.fuse(box(-90, 0, z, 180, 7.5, 1), box(-90, 6.5, lip, 180, 1, 6))
    for x in (-85, 85):
        plate = plate.cut(hole(x, 90, 2.25))
        rail = rail.cut(hole(x, 90, 2.25))
    shapes = {
        "mount-plate": plate.clean(),
        "mount-rail": rail.clean(),
        "UF20": box(0, 0, 0, 64, 102, 124),
        "CD5": box(0, 0, 0, 32, 102, 124),
    }
    components = [
        ("mount-plate", "mount-plate", (0, 0, 0)),
        ("mount-rail", "mount-rail", (0, 0, 0)),
        ("logic-buffer", "UF20", (-80, 7.5, 28)),
        ("brake-pair-12", "CD5", (0, 7.5, 28)),
        ("brake-pair-34", "CD5", (48, 7.5, 28)),
    ]
    scene, poses, mesh, placed = cq.Assembly(), [], {}, []
    for source, shape in shapes.items():
        vertices, faces = shape.tessellate(0.06)
        mesh[source + " vertices"] = np.array([v.toTuple() for v in vertices])
        mesh[source + " faces"] = np.array(faces)
    for name, source, position in components:
        loc = cq.Location(cq.Vector(*position))
        scene.add(shapes[source], name=name, loc=loc)
        matrix = np.eye(4)
        matrix[:3, 3] = position
        poses.append([name, source, matrix.tolist()])
        placed.append(shapes[source].moved(loc))
    overlap = max(a.intersect(b).Volume() for a, b in combinations(placed, 2))
    path = OUT / "reserve-rail.step"
    scene.export(str(path))
    solids = cq.importers.importStep(str(path)).val().Solids()
    np.testing.assert_allclose(
        sorted(s.Volume() for s in solids),
        sorted(s.Volume() for s in placed),
        rtol=1e-7,
    )
    bodies = [s.BoundingBox() for s in placed[2:]]
    gaps = [b.xmin - a.xmax for a, b in zip(bodies, bodies[1:])]
    if (
        overlap > 1e-6
        or min(gaps) < 15
        or min(b.zmin for b in bodies) < 20
        or 205 - max(b.zmax for b in bodies) < 40
    ):
        raise ValueError("module envelope or air space interference")
    np.savez_compressed(OUT / "mesh.npz", **mesh)
    (OUT / "placement.json").write_text(json.dumps(poses, indent=2) + "\n")
    report = dict(
        step_solids=len(solids),
        maximum_intersection_mm3=overlap,
        inter_module_gaps_mm=gaps,
        above_mm=205 - bodies[0].zmax,
        below_mm=bodies[0].zmin,
        minimum_side_mm=min(100 + bodies[0].xmin, 100 - bodies[-1].xmax),
        projection_from_plate_mm=bodies[0].ymax,
    )
    (OUT / "fit.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    build()
