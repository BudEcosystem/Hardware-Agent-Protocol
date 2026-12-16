"""TA90-A camera head. All geometry is expressed in the terminal flange frame, in mm."""

from itertools import combinations
import json
import math

import cadquery as cq
import numpy as np

from cad import AL, OUT, STEEL, as_assembly, disc
from check_fit import overlap
from guided_elbow import installation

DEST = OUT / "camera-head"
V = cq.Vector
REAR = 128.0
FRONT = REAR + 54
SENSOR = FRONT - 17.526
PORT = np.array([-1.27, 6.7])
FEET = ((-27, 0), (27, 0), (0, -27))
MOUNTS = ((-10, FRONT - 15), (10, FRONT - 15), (0, FRONT - 38.7))


def box(x0, y0, z0, x1, y1, z1):
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, V(x0, y0, z0))


def lateral(radius, y, length, x, z):
    return cq.Solid.makeCylinder(radius, length, V(x, y, z), V(0, 1, 0))


def bracket(ribs, window=False):
    # Mounting shoe and camera rail are machined as one part.
    shoe = box(-33, -33, 10, 33, 6, 16).cut(box(-20, -14, 9, 20, 7, 17))
    rail = box(-15, -20, 16, 15, -14.5, FRONT - 12)
    shape = shoe.fuse(rail)
    if ribs:
        for x in (-15, 12):
            shape = shape.fuse(box(x, -32, 16, x + 3, -20, REAR - 4))
    if window:
        slot = lateral(7, -22, 9, 0, 37).fuse(
            lateral(7, -22, 9, 0, REAR - 17), box(-7, -22, 37, 7, -13, REAR - 17)
        )
        shape = shape.cut(slot)
    for x, y in FEET:
        shape = shape.cut(disc(2.2, 9, 8, (x, y)))
    for x, z in MOUNTS:
        shape = shape.cut(lateral(1.65, -21, 8, x, z))
    return shape.clean()


def tail():
    # Tangential S bend with both endpoint tangents parallel to +Z.
    d = np.linalg.norm(PORT)
    direction = PORT / d
    radius = 45.0
    angle = math.acos(1 - d / (2 * radius))
    dz = 2 * radius * math.sin(angle)

    def point(u, z):
        return V(*(direction * u), 36 + z)

    a = point(0, 0)
    b = point(d / 2, dz / 2)
    c = point(d, dz)
    mid = radius * (1 - math.cos(angle / 2))
    h = radius * math.sin(angle / 2)
    wire = cq.Wire.assembleEdges(
        [
            cq.Edge.makeThreePointArc(a, point(mid, h), b),
            cq.Edge.makeThreePointArc(b, point(d - mid, dz - h), c),
            cq.Edge.makeLine(c, V(*PORT, REAR - 49)),
        ]
    )
    outer = cq.Wire.makeCircle(3.75, a, V(0, 0, 1))
    return cq.Solid.sweep(outer, [], wire), wire.Length()


def new_parts():
    camera = box(-14.5, -14.5, REAR, 14.5, 14.5, FRONT - 12).fuse(
        disc(27.87 / 2, FRONT - 12, 12)
    )
    # The optical opening is kept empty. Actual C-mount thread flank and glass are omitted.
    camera = camera.cut(disc(12, FRONT - 11, 12))
    for x, z in MOUNTS:
        camera = camera.cut(lateral(1.25, -14.5, 3, x, z))
    camera = camera.fuse(disc(6.5, REAR - 6.3, 6.3, (7.9, -6.2))).clean()
    # Max exterior envelope allocated to the mated field plug; mating tongue inside the jack is omitted.
    x, y = PORT
    plug = box(x - 7, y - 6.5, REAR - 49, x + 7, y + 13.5, REAR)
    cable, length = tail()
    pieces = {
        "bracket": (bracket(True, True), AL),
        "camera-envelope": (camera, 0.090 / (camera.Volume() * 1e-9)),
        "field-plug-envelope": (plug, 0.025 / (plug.Volume() * 1e-9)),
        "tail": (cable, length * 0.067e-3 / (cable.Volume() * 1e-9)),
    }
    for i, (x, y) in enumerate(FEET, 1):
        screw = disc(3.5, 16, 4, (x, y)).fuse(
            disc(2, 10, 6, (x, y)), disc(1.55, 4, 6, (x, y))
        )
        pieces[f"foot-screw-{i}"] = (screw.clean(), STEEL)
    for i, (x, z) in enumerate(MOUNTS, 1):
        screw = lateral(2.75, -23, 3, x, z).fuse(
            lateral(1.5, -20, 5.5, x, z), lateral(1.2, -14.5, 2.5, x, z)
        )
        pieces[f"camera-screw-{i}"] = (screw.clean(), STEEL)
    return pieces


def inertia(pieces):
    rows = []
    for shape, rho in pieces.values():
        rows.append(
            (
                shape.Volume() * rho * 1e-9,
                np.array(shape.Center().toTuple()) * 0.001,
                np.array(cq.Shape.matrixOfInertia(shape)) * rho * 1e-15,
            )
        )
    mass = sum(m for m, _, _ in rows)
    center = sum(m * c for m, c, _ in rows) / mass
    tensor = np.zeros((3, 3))
    for m, c, t in rows:
        r = c - center
        tensor += t + m * (r @ r * np.eye(3) - np.outer(r, r))
    return dict(mass_kg=mass, center_m=center.tolist(), inertia_kgm2=tensor.tolist())


def main():
    DEST.mkdir(exist_ok=True)
    items = new_parts()
    grips, _ = installation()
    carrier = {}
    for name, shape in grips["tool"].items():
        if name == "tool-lead":
            rho = 0.067 / (math.pi * 0.00375**2)
        elif "liner" in name:
            rho = 1150
        elif "closure" in name or "mount" in name:
            rho = STEEL
        else:
            rho = AL
        carrier[name] = (shape, rho)
    full = {**carrier, **items}
    for name, (shape, _) in full.items():
        if len(shape.Solids()) != 1 or not shape.isValid():
            raise ValueError(name)
    checks = [
        (a, b, overlap(v[0], w[0])) for (a, v), (b, w) in combinations(full.items(), 2)
    ]
    largest = max(checks, key=lambda row: row[2])
    if largest[-1] > 1e-5:
        raise ValueError(largest)
    cq.exporters.export(bracket(True), str(DEST / "solid-rib-comparison.step"))
    cq.exporters.export(bracket(False), str(DEST / "unribbed-comparison.step"))
    as_assembly("camera-head", full).export(str(DEST / "camera-head.step"))
    for name, (shape, _) in items.items():
        cq.exporters.export(shape, str(DEST / (name + ".stl")), tolerance=0.035)
    cq.exporters.export(items["bracket"][0], str(DEST / "bracket.step"))
    restored = cq.importers.importStep(str(DEST / "camera-head.step")).val()
    assert restored.isValid() and len(restored.Solids()) == len(full)
    # The broad collision box for each group includes clearance around modeled components.
    envelopes = {}
    for name, names in {
        "foot": ["bracket", *[f"foot-screw-{i}" for i in range(1, 4)]],
        "imager": ["camera-envelope", *[f"camera-screw-{i}" for i in range(1, 4)]],
        "plug": ["field-plug-envelope"],
        "tail": ["tail"],
    }.items():
        bb = cq.Compound.makeCompound([items[k][0] for k in names]).BoundingBox()
        envelopes[name] = [[bb.xmin, bb.ymin, bb.zmin], [bb.xmax, bb.ymax, bb.zmax]]
    report = dict(
        properties=inertia(full),
        sensor_z_mm=SENSOR,
        c_front_z_mm=FRONT,
        new_parts=list(items),
        bounds_mm=envelopes,
        solids=len(full),
        pair_checks=len(checks),
        largest_overlap_mm3=largest[-1],
        part_mass_kg={k: inertia({k: v})["mass_kg"] for k, v in full.items()},
        plug_to_spare_io_mm=disc(6.5, REAR - 6.3, 6.3, (7.9, -6.2)).distance(
            items["field-plug-envelope"][0]
        ),
        tail_length_mm=tail()[1],
        inner_tail_radius_mm=41.25,
    )
    # Unbolt the camera and withdraw it axially, leaving the landed plug and bracket in place.
    remaining = cq.Compound.makeCompound(
        [
            s
            for k, (s, _) in full.items()
            if k != "camera-envelope" and not k.startswith("camera-screw")
        ]
    )
    report["withdrawal_overlap_mm3"] = {
        str(z): overlap(items["camera-envelope"][0].translate((0, 0, z)), remaining)
        for z in (0, 1, 3, 6.3, 10, 15, 25)
    }
    assert max(report["withdrawal_overlap_mm3"].values()) < 1e-5
    (DEST / "head.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report["properties"], report["plug_to_spare_io_mm"])


if __name__ == "__main__":
    main()
