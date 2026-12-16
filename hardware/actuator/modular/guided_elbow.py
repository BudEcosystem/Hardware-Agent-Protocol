"""Side-loaded R45 camera guide for the TA90-A elbow; dimensions in millimetres."""

from itertools import combinations
import json
import math

import cadquery as cq
import numpy as np

from cad import (
    AL,
    STEEL,
    OUT,
    as_assembly,
    at_elbow_exit,
    clock_pin,
    disc,
    input_face,
    output_face,
)
from camera_wrist_cad import adapters, clamp_parts, elbow_probe, installed_screws
from check_fit import overlap

DEST = OUT / "guided-elbow"
V = cq.Vector
# The entry edge of each grip is 20 mm from the adjoining module face.
RADIUS = 45
GRIP = 8
EARS = ((-11, 25), (-6, 54), (26, 83), (51, 87))


def route():
    a, b, c, d = [V(x, 0, z) for x, z in ((0, 20), (0, 31), (45, 76), (56, 76))]
    mid = V(45 * (1 - math.sqrt(0.5)), 0, 31 + 45 * math.sqrt(0.5))
    return cq.Wire.assembleEdges(
        [
            cq.Edge.makeLine(a, b),
            cq.Edge.makeThreePointArc(b, mid, c),
            cq.Edge.makeLine(c, d),
        ]
    )


def rail(half_width, lo, hi):
    section = cq.Wire.makePolygon(
        [
            V(x, y, 20)
            for x, y in (
                (-half_width, lo),
                (half_width, lo),
                (half_width, hi),
                (-half_width, hi),
            )
        ],
        close=True,
    )
    return cq.Solid.sweep(section, [], route()).clean()


def lateral(r, y0, y1, x, z):
    return cq.Solid.makeCylinder(r, y1 - y0, V(x, y0, z), V(0, 1, 0))


def across(r, x0, length):
    return cq.Solid.makeCylinder(r, length, V(x0, 0, 76), V(1, 0, 0))


def parts():
    arm = cq.Solid.makeBox(40, 40, 86, V(-20, -20, 10))
    leg = cq.Solid.makeBox(66, 40, 40, V(0, -20, 56))
    body = input_face().fuse(arm, leg, at_elbow_exit(output_face(0))).clean()
    body = body.cut(
        disc(24.04, -1, 3.25), disc(9, -1, 21), across(9, 56, 23), rail(8, -7, 21)
    )
    seats = disc(5.75, 20, GRIP).fuse(across(5.75, 56 - GRIP, GRIP))
    curved = cq.Solid.sweep(cq.Wire.makeCircle(5, V(0, 0, 20), V(0, 0, 1)), [], route())
    lower = rail(7.9, -7, 0).cut(curved, seats)
    upper = rail(7.9, 0, 20).cut(curved, seats)
    items = {}
    for n, (x, z) in enumerate(EARS, 1):
        # Flush counterbored M3 socket heads, drilled and tapped along Y.
        body = body.cut(lateral(5.6, 14, 21, x, z), lateral(1.25, 3, 14, x, z))
        ear = lateral(5.5, 14, 20, x, z)
        upper = upper.fuse(ear).cut(
            lateral(1.7, 13.9, 21, x, z), lateral(2.9, 17, 21, x, z)
        )
        items[f"screw-{n}"] = (
            lateral(2.75, 17, 20, x, z)
            .fuse(lateral(1.5, 14, 17, x, z), lateral(1.2, 5, 14, x, z))
            .clean(),
            STEEL,
        )
    items.update(
        body=(body.clean(), AL), saddle=(lower.clean(), AL), cover=(upper.clean(), AL)
    )
    for name, outer, inner in [
        ("entry", disc(5.75, 20, GRIP), disc(3.75, 19, GRIP + 2)),
        ("exit", across(5.75, 56 - GRIP, GRIP), across(3.75, 55 - GRIP, GRIP + 2)),
    ]:
        for label, y in [("lower", -20), ("upper", 0)]:
            half = cq.Solid.makeBox(100, 20, 100, V(-20, y, 0))
            items[f"{name}-{label}-liner"] = (outer.cut(inner).intersect(half), 1150)
    return items


def installation():
    """Accessory solids are already expressed in each local mating frame."""
    foot, terminal = adapters()
    grips = {}
    for fixed, fitting in ((True, foot), (False, terminal)):
        label = "base" if fixed else "tool"
        pieces = {label + "-fitting": fitting}
        if fixed:
            pieces["fixture-pin"] = clock_pin()
        z = -18 if fixed else 18
        for name, shape in {**clamp_parts(), **installed_screws(fixed)}.items():
            pieces[label + "-" + name] = shape.translate((0, 0, z))
        pieces[label + "-lead"] = disc(3.75, -36 if fixed else 0, 36)
        grips[label] = pieces
    # Truncate each segment at its two mating planes. The assembled centerline is continuous.
    elbow_lead = elbow_probe(RADIUS).intersect(
        cq.Solid.makeBox(96, 20, 110, V(-20, -10, 0))
    )
    jackets = {
        "elbow": elbow_lead,
        "joint": disc(3.75, 0, 160),
        "link": disc(3.75, 0, 130),
    }
    return grips, jackets


def main():
    DEST.mkdir(exist_ok=True)
    pieces = parts()
    pin = at_elbow_exit(clock_pin())
    cable = elbow_probe(RADIUS)
    stock = cq.importers.importStep(str(OUT / "elbow.step")).val()
    offsets = []
    for radius in (37.5, 41.25, 42.5):
        nominal = elbow_probe(radius)
        for shift in (0, 4, 5, 5.25):
            probe = nominal.translate((-shift, 0, shift))
            offsets.append(
                dict(
                    radius_mm=radius,
                    offset_mm=shift,
                    overlap_mm3=overlap(stock, probe),
                    clearance_mm=stock.distance(probe),
                )
            )
    physical = {**pieces, "elbow-key": (pin, STEEL)}
    solids = {k: v[0] for k, v in physical.items()}
    for name, shape in solids.items():
        if not shape.isValid() or len(shape.Solids()) != 1:
            raise ValueError(f"invalid solid {name}")
        cq.exporters.export(
            shape, str(DEST / (name + ".stl")), tolerance=0.06, angularTolerance=0.12
        )
    collisions = {
        (a, b): overlap(x, y)
        for (a, x), (b, y) in combinations({**solids, "cable": cable}.items(), 2)
    }
    worst = max(collisions, key=collisions.get)
    if collisions[worst] > 1e-5:
        raise ValueError((worst, collisions[worst]))
    for name in ("body", "saddle", "cover", "entry-lower-liner", "exit-lower-liner"):
        cq.exporters.export(solids[name], str(DEST / (name + ".step")))
    as_assembly("guided-elbow", physical).export(str(DEST / "elbow.step"))
    loaded = cq.importers.importStep(str(DEST / "elbow.step")).val()
    if len(loaded.Solids()) != len(solids) or not loaded.isValid():
        raise ValueError("STEP readback failed")
    grips, jackets = installation()
    accessory_names = {}
    for label, assembly in grips.items():
        accessory_names[label] = list(assembly)
        for name, shape in assembly.items():
            cq.exporters.export(shape, str(DEST / (name + ".stl")), tolerance=0.06)
    for kind, jacket in jackets.items():
        assert jacket.isValid() and len(jacket.Solids()) == 1
        cq.exporters.export(jacket, str(DEST / (kind + "-jacket.stl")), tolerance=0.03)
    (DEST / "accessories.json").write_text(json.dumps(accessory_names, indent=2) + "\n")
    data = {}
    for name, (shape, rho) in pieces.items():
        data[name] = dict(
            mass_kg=shape.Volume() * rho * 1e-9,
            center_m=(np.array(shape.Center().toTuple()) * 0.001).tolist(),
            inertia_kgm2=(
                np.array(cq.Shape.matrixOfInertia(shape)) * rho * 1e-15
            ).tolist(),
        )
    (DEST / "inertias.json").write_text(json.dumps(data, indent=2) + "\n")
    # Check withdrawal of the top shoe with its half liners retained, screws removed.
    movable = solids["cover"].fuse(
        solids["entry-upper-liner"], solids["exit-upper-liner"]
    )
    fixed = cq.Compound.makeCompound(
        [solids[k] for k in ("body", "saddle", "entry-lower-liner", "exit-lower-liner")]
        + [cable, pin]
    )
    withdrawals = {
        str(offset): overlap(movable.translate((0, offset, 0)), fixed)
        for offset in (0, 0.1, 1, 5, 10, 15, 20, 30, 45)
    }
    if max(withdrawals.values()) > 1e-5:
        raise ValueError("guide cover fouls on removal")
    result = dict(
        cover_withdrawal_overlap_mm3=withdrawals,
        stock_trials=offsets,
        installed_solids=len(solids),
        paired_checks=len(collisions),
        worst_overlap_mm3=collisions[worst],
        inner_jacket_radius_mm=45 - 3.75,
        installed_mass_without_key_kg=sum(d["mass_kg"] for d in data.values()),
        body_cable_clearance_mm=solids["body"].distance(cable),
    )
    (DEST / "fit.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
