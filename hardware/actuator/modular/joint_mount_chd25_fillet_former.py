"""Export a reusable semicircular gauge for laying out a 5.5 mm jacket at R48."""

import cadquery as cq
import numpy as np
from joint_mount_chd25_fillet_fit import OUT, OD, R

FORM = R - OD / 2
INNER = 29.0


def profile(outer, height, inner=INNER):
    # Two tangent legs and a semicircle share the same external contact face.
    leg = 16.0
    return (
        cq.Workplane("XY")
        .moveTo(-outer, -leg)
        .lineTo(-outer, 0)
        .threePointArc((0, outer), (outer, 0))
        .lineTo(outer, -leg)
        .lineTo(inner, -leg)
        .lineTo(inner, 0)
        .threePointArc((0, inner), (-inner, 0))
        .lineTo(-inner, -leg)
        .close()
        .extrude(height)
    )


def build(out=OUT, radius=R, od=OD):
    form = radius - od / 2
    inner = form - (FORM - INNER)
    bolt = form - (FORM - 37)
    height = od + 3.0
    name = f"R{radius:g}-bench-former"
    flange = profile(form + 4.5, 2.5, inner)
    part = flange.union(profile(form, height, inner)).val()
    for sign in (-1, 1):
        pos = cq.Vector(sign * bolt / np.sqrt(2), bolt / np.sqrt(2), -1)
        part = part.cut(cq.Solid.makeCylinder(2.25, height + 3, pos))
    assert part.isValid() and len(part.Solids()) == 1
    for suffix in ("step", "stl"):
        cq.exporters.export(
            part,
            str(out / (name + "." + suffix)),
            tolerance=0.025,
            angularTolerance=0.08,
        )
    opened = cq.importers.importStep(str(out / (name + ".step"))).val()
    assert len(opened.Solids()) == 1 and abs(part.Volume() - opened.Volume()) < 0.001
    outer = opened.BoundingBox()
    np.testing.assert_allclose(
        [outer.xlen, outer.ylen, outer.zlen],
        [2 * (form + 4.5), form + 4.5 + 16, height],
        atol=1e-5,
    )
    # Check points just inside/outside nominal forming face and both holes.
    for deg in (15, 45, 90, 135, 165):
        v = np.array([np.cos(np.radians(deg)), np.sin(np.radians(deg))])
        for change, inside in [(-0.05, True), (0.05, False)]:
            assert opened.isInside(tuple([*(v * (form + change)), 5.25])) == inside
    for sign in (-1, 1):
        assert not opened.isInside((sign * bolt / np.sqrt(2), bolt / np.sqrt(2), 4.0))
    # Reopen the STL independently and check exact closed edge incidence.
    import struct
    from collections import Counter

    data = (out / (name + ".stl")).read_bytes()
    count = struct.unpack_from("<I", data, 80)[0]
    assert len(data) == 84 + 50 * count
    edges = Counter()
    for j in range(count):
        xyz = np.frombuffer(
            data, dtype="<f4", count=9, offset=84 + 50 * j + 12
        ).reshape(3, 3)
        for a, b in zip(xyz, np.roll(xyz, -1, axis=0), strict=True):
            edges[tuple(sorted((tuple(a), tuple(b))))] += 1
    assert min(edges.values()) == max(edges.values()) == 2
    print(count, "triangles", len(edges), "closed undirected edges")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--can", action="store_true")
    if parser.parse_args().can:
        build(OUT.parent / "can-grip-trial/motion-selected", 100, 9.5)
    else:
        build()
