"""Differential angle target and opposed load clevises on the installed CHD joint."""

import csv
import json
from hashlib import sha256
from itertools import combinations
from pathlib import Path

import cadquery as cq
import numpy as np

from cad import disc, input_face, ring
from joint_mount import centers, screw

CHD = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
OUT = CHD / "metrology"
ROOT = CHD / "foundation/root-installation.step"


def box(x, y, z, dx, dy, dz):
    return cq.Solid.makeBox(dx, dy, dz, cq.Vector(x, y, z))


def plate():
    # Leave the existing female pilot, key seats and all four seam holes intact.
    body = input_face()
    for sign in (-1, 1):
        arm = box(40, -12, 0, 60, 24, 10).fuse(disc(12, 0, 10, (100, 0)))
        target = box(-8, 40, 0, 16, 47, 10)
        tip = arm.cut(disc(3.10, -1, 12, (100, 0))).fuse(target)
        body = body.fuse(tip if sign == 1 else tip.rotate((0, 0, 0), (0, 0, 1), 180))
    return body.clean()


def clevis():
    # The force input thread runs along Y through the web at plate mid-height.
    body = box(-9, -9, -9, 18, 41, 24.4).cut(box(-10, -10, -0.5, 20, 25, 11))
    thread = cq.Solid.makeCylinder(2.5, 12, cq.Vector(0, 32, 5), cq.Vector(0, -1, 0))
    return body.cut(disc(3.05, 10.5, 6), disc(2.10, -10, 10), thread).clean()


def shoulder():
    head = disc(5, 15.5, 4.5).cut(
        cq.Workplane("XY")
        .workplane(offset=17)
        .polygon(6, 3 / np.cos(np.pi / 6))
        .extrude(4)
        .val()
    )
    return head.fuse(disc(3, -0.5, 16), disc(2.05, -10, 9.5)).clean()


def volume(a, b):
    return sum(s.Volume() for s in a.intersect(b).Solids())


def run():
    OUT.mkdir(exist_ok=True)

    def part(name, shape):
        path = OUT / (name + ".step")
        cq.exporters.export(shape, str(path))
        check = cq.importers.importStep(str(path)).val()
        assert len(check.Solids()) == 1 and check.isValid()
        assert abs(check.Volume() / shape.Volume() - 1) < 1e-7
        return check

    spider = part("cross-plate", plate())
    fork = part("load-clevis", clevis())
    pin = shoulder()
    root = cq.importers.importStep(str(ROOT)).val()
    # Check the unchanged installation once as a compound against each added body.
    local = {"Cross plate": spider}
    for i, (x, y, _) in enumerate(centers(4, 40, 45), 1):
        local[f"Seam screw {i}"] = screw(6, 20, 11.6, 11.6).translate((x, y, 0))
        local[f"Seam washer {i}"] = ring(6, 3.2, 10, 1.6).translate((x, y, 0))
    poses = []
    for direction in (-1, 1):
        pieces = local.copy()
        for side in (-1, 1):
            installed = (
                fork if direction * side > 0 else fork.rotate((0, 0, 0), (0, 0, 1), 180)
            )
            pieces[f"Load clevis {side}"] = installed.translate((side * 100, 0, 0))
            pieces[f"Shoulder screw {side}"] = pin.translate((side * 100, 0, 0))
        placed = {name: s.translate((0, 0, 160)) for name, s in pieces.items()}
        for a, b in combinations(placed, 2):
            assert volume(placed[a], placed[b]) < 1e-4, (a, b)
        for name, s in placed.items():
            assert volume(s, root) < 1e-4, name
        poses.append(
            dict(
                torque_sign=direction,
                pairs_checked=len(placed) * (len(placed) + 1) // 2,
            )
        )
    # A positive-rise error really must be detected by the same solids.
    misfit = volume(spider.translate((1, 0, 160)), root)
    assert misfit > 1
    assembly = cq.Assembly(name="CHD reversible torsion bench")
    assembly.add(root, name="Mounted CHD joint")
    mesh = {}
    for name, s in placed.items():
        assembly.add(s, name=name)
        vertices, faces = s.tessellate(0.04, 0.12)
        mesh[name + " v"] = np.array([v.toTuple() for v in vertices])
        mesh[name + " f"] = faces
    np.savez_compressed(OUT / "fixture-mesh.npz", **mesh)
    assembly.export(str(OUT / "fixture.step"))
    loaded = cq.importers.importStep(str(OUT / "fixture.step")).val()
    assert len(loaded.Solids()) == len(root.Solids()) + len(placed)
    prints = {}
    for name, s in (("cross-plate", spider), ("load-clevis", fork)):
        bb = s.BoundingBox()
        fit = s.translate(
            (-(bb.xmin + bb.xmax) / 2, -(bb.ymin + bb.ymax) / 2, -bb.zmin)
        )
        file = OUT / (name + "-fit.stl")
        cq.exporters.export(fit, str(file), tolerance=0.025, angularTolerance=0.12)
        raw = file.read_bytes()
        tri = np.frombuffer(
            raw,
            offset=84,
            dtype=np.dtype(
                [("normal", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")]
            ),
        )["v"].astype(float)
        vertices, idx = np.unique(tri.reshape(-1, 3), axis=0, return_inverse=True)
        faces = idx.reshape(-1, 3)
        edges = np.concatenate([faces[:, [i, (i + 1) % 3]] for i in range(3)])
        counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)[1]
        vol = np.einsum("ij,ij->", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])) / 6
        assert (
            counts.min() == counts.max() == 2
            and abs(vertices[:, 2].min()) < 1e-8
            and abs(vol / s.Volume() - 1) < 0.002
        )
        prints[name] = dict(
            triangles=len(tri),
            dims_mm=np.ptp(vertices, axis=0).tolist(),
            volume_mm3=vol,
        )
    data = dict(
        reopened_solids=len(loaded.Solids()),
        root_solids=len(root.Solids()),
        poses=poses,
        offset_1mm_interference_mm3=misfit,
        prints=prints,
        source_sha256={
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in (
                ROOT,
                OUT / "cross-plate.step",
                OUT / "load-clevis.step",
                OUT / "fixture.step",
            )
        },
    )
    (OUT / "fit.json").write_text(json.dumps(data, indent=2) + "\n")
    write_bom()
    print(data, flush=True)


def write_bom():
    rows = [
        (
            "Mounted CHD joint",
            1,
            "Joint, scalloped foot and anchored support plate per foundation installation BOM",
        ),
        (
            "Cross plate",
            1,
            "6061-T6, 10 mm. Common TA90-A input on the driven face; opposed 100 mm load stations and 80 mm read stations",
        ),
        (
            "Load clevis",
            2,
            "Machined steel. 11 mm fork gap, axial M6 x 1 input, M5 x 0.8 lower cheek",
        ),
        (
            "Shoulder screw",
            2,
            "ISO 7379-6-M5-16, steel. Verify seating, retention and usable thread after machining",
        ),
        ("Output seam screw", 4, "M6 x 20 socket head, matching output adapter"),
        ("Output seam washer", 4, "6.4 mm ID, 12 mm OD, 1.6 mm thickness"),
        (
            "Tension instruments and swivel terminals",
            2,
            "Independent calibrated tensile channels, at least 40 N each, M6 x 1 male terminal; straight tangential pull at Z165",
        ),
        (
            "Load reaction frame and adjusters",
            1,
            "Restrained bench equipment; allow signed loading by reversing both clevises, calibrate actual force angles and lines",
        ),
        (
            "Displacement heads with independent stands",
            2,
            "Parallel X metrology at Y +/-80, Z165; record bounded absolute error, baseline drift and sensing force",
        ),
        (
            "Independent angular index and rigid master",
            1,
            "Provide traceable common angular datum and calibrated counterface at every target; verify both signed external loads with a locked reference",
        ),
        (
            "Stationary angular reference",
            1,
            "Monitor relative stator orientation against the metrology reference under load; record serial, calibration and uncertainty",
        ),
    ]
    with (OUT / "bom.csv").open("w") as f:
        w = csv.writer(f)
        w.writerow(["Item", "Quantity", "Specification"])
        w.writerows(rows)


if __name__ == "__main__":
    run()
