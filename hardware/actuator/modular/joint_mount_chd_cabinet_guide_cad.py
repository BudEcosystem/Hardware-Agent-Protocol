"""Reusable cheek and inner spacer profiles for the first 120-degree cabinet turn."""

from itertools import combinations
import json
import cadquery as cq
import numpy as np
from joint_mount_chd_cabinet import LANES, JACKET_MM
from joint_mount_chd_cabinet_guide import (
    DEST,
    FIRST,
    GROOVE,
    INNER,
    OUTER,
    STATIONS,
    radial,
    route,
)
from joint_mount_chd_cabinet_cad import feedthrough, installed
from joint_mount_chd_root_cable import BASE
from joint_mount_chd_root_cad import assemble
from joint_mount_chd_middle_assembly import export
from joint_mount_chd_middle_cad import nearest
from joint_mount_chd_swept_stock import stock
from joint_mount_chd_adapter import cap_thread
from joint_mount_chd_power_clamp import block
from kit import Layout


def wire(y):
    edges = []
    for e in route(y):
        a, m, b = [cq.Vector(*p) for p in e.at([0, 0.5, 1])]
        edges.append(
            cq.Edge.makeThreePointArc(a, m, b) if e.radius else cq.Edge.makeLine(a, b)
        )
    path = cq.Wire.assembleEdges(edges)
    return cq.Solid.sweep(
        cq.Wire.makeCircle(JACKET_MM / 2, edges[0].startPoint(), edges[0].tangentAt(0)),
        [],
        path,
    )


def along_y(xz, start, length, r):
    x, z = xz
    return cq.Solid.makeCylinder(r, length, cq.Vector(x, start, z), cq.Vector(0, 1, 0))


def split_guide(groove=GROOVE):
    cx = -64 - FIRST
    holes = [radial(FIRST - 8.3, t) for t in STATIONS]
    parts = {}
    for i, (a, b) in enumerate(zip((-21, *LANES), (*LANES, 21))):
        # XZ workplane has a -Y normal. The five slices split at each cable center.
        w = (
            cq.Workplane("XZ", origin=(0, b, 0))
            .moveTo(*radial(OUTER, 0))
            .threePointArc(tuple(radial(OUTER, 60)), tuple(radial(OUTER, 120)))
            .lineTo(*radial(INNER, 120))
            .threePointArc(tuple(radial(INNER, 60)), tuple(radial(INNER, 0)))
            .close()
            .extrude(b - a)
            .val()
        )
        for y in LANES:
            if a <= y <= b:
                w = w.cut(
                    cq.Solid.makeTorus(
                        FIRST, groove, cq.Vector(cx, y, 57), cq.Vector(0, 1, 0)
                    )
                )
        for pt in holes:
            w = w.cut(along_y(pt, a - 1, b - a + 2, 2.2))
        parts[f"slice-{i}"] = w.clean()
    bracket = block(-149, -25, 0, -91, -21, 25).fuse(block(-149, -58, 0, -91, -21, 4))
    for x in (-139, -101):
        bracket = bracket.cut(cq.Solid.makeCylinder(2.75, 6, cq.Vector(x, -45, -1)))
    for n, (x, z) in enumerate(holes):
        bracket = bracket.cut(along_y((x, z), -26, 6, 2.2))
        # Head bears on the bracket; opposite cheek takes washer and through nut.
        screw = (
            cap_thread(4, 0, 55, -46.8)
            .rotate((0, 0, 0), (1, 0, 0), 90)
            .translate((x, -25, z))
        )
        washer = along_y((x, z), 21, 0.8, 4.5).cut(along_y((x, z), 20.9, 1, 2.15))
        nut = (
            cq.Workplane("XY")
            .polygon(6, 7 / np.cos(np.pi / 6))
            .extrude(3.2)
            .faces(">Z")
            .workplane()
            .hole(3.3)
            .val()
        )
        nut = nut.rotate((0, 0, 0), (1, 0, 0), -90).translate((x, 21.8, z))
        parts[f"tie-{n}"] = screw
        parts[f"washer-{n}"] = washer
        parts[f"nut-{n}"] = nut
    parts["bracket"] = bracket.clean()
    return parts


def run():
    DEST.mkdir(exist_ok=True, parents=True)
    guide = split_guide()
    fixed = installed(feedthrough())
    wires = [wire(y) for y in LANES]
    # The closed nominal jacket has 0.25 mm radial room within each mating half.
    assembly = cq.Assembly(name="Cabinet first-bend guide")
    for name, v in guide.items():
        assembly.add(v, name=name)
    assembly.export(str(DEST / "bend-support.step"))
    for label, key in [
        ("end-cheek", "slice-0"),
        ("spacer", "slice-1"),
        ("bracket", "bracket"),
    ]:
        shape = guide[key]
        cq.exporters.export(shape, str(DEST / (label + ".step")))
        oriented = shape.rotate((0, 0, 0), (1, 0, 0), 90) if key != "bracket" else shape
        b = oriented.BoundingBox()
        oriented.translate(
            (-(b.xmax + b.xmin) / 2, -(b.ymax + b.ymin) / 2, -b.zmin)
        ).exportStl(
            str(DEST / (label + "-fit.stl")), tolerance=0.03, angularTolerance=0.08
        )
    overlaps = {
        a + "/" + b: w
        for (a, x), (b, y) in combinations(guide.items(), 2)
        if (w := x.intersect(y).Volume()) > 1e-5
    }
    layout = Layout.read(BASE / "layout.json")
    arm, moving = assemble(list(stock()), layout, [62, 36, 18, 0])
    foundation = BASE / "chd-20/foundation"
    support = [
        (name, cq.importers.importStep(str(foundation / (name + ".step"))).val())
        for name in ("scalloped-foot", "support-plate")
    ]
    # Intended contact of the guide entry face with the clamp is checked separately.
    body = cq.Compound.makeCompound(list(guide.values()))
    shape_gaps = [nearest(w, list(guide.items())) for w in wires]
    overlap_arm = {}
    for key, part in guide.items():
        near = nearest(part, arm)
        for name, vol in near["intersections"]:
            if vol > 1e-5:
                overlap_arm[key + "/" + name] = vol
    report = dict(
        guide_solids=len(guide),
        assembly_pairs=len(guide) * (len(guide) - 1) // 2,
        overlaps=overlaps,
        arm_overlap=overlap_arm,
        closest_guide_to_feeds=shape_gaps,
        foundation=nearest(body, support),
        moving_cable_mm=min(body.distance(v) for v in moving.values()),
        guide_to_grip=nearest(
            body, [(n, w) for n, w in arm if n.startswith("clamp-0-")]
        ),
        minimum_plastic_z_mm=min(
            v.BoundingBox().zmin for k, v in guide.items() if k.startswith("slice")
        ),
        stock_material_mm3={
            k: guide[k].Volume() for k in ("slice-0", "slice-1", "bracket")
        },
        rear_feeds_mm=[
            nearest(
                w, [(n, v) for n, v in arm if not n.startswith("clamp-0-")] + support
            )["gap_mm"]
            for w in wires
        ],
    )
    (DEST / "support-check.json").write_text(json.dumps(report, indent=2) + "\n")
    if overlaps or overlap_arm:
        raise ValueError((overlaps, overlap_arm))
    assert min(v["gap_mm"] for v in shape_gaps) > 0.24
    cables = {
        **moving,
        **{f"feed-{i + 1}": w for i, w in enumerate(wires)},
        "feedthrough": cq.Compound.makeCompound(list(fixed.values())),
        "bend-support": body,
    }
    export("installed-arm", arm + support, cables, directory=DEST)


if __name__ == "__main__":
    run()
