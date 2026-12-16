"""Adjustable roller bench in mm. One machined yoke serves both supports and the moving nose."""

import argparse
import csv
from itertools import combinations
import json
from pathlib import Path

import cadquery as cq

OUT = Path(__file__).resolve().parent / "generated/motor-harness/coupon-bench"
PARTS = OUT / "parts"


def box(x, y, z, dx, dy, dz):
    return cq.Solid.makeBox(dx, dy, dz, cq.Vector(x, y, z))


def cylinder(radius, length, origin, axis=(0, 0, 1)):
    return cq.Solid.makeCylinder(radius, length, cq.Vector(*origin), cq.Vector(*axis))


def axial(r, first, last):
    return cylinder(r, last - first, (0, first, 34), (0, 1, 0))


def make_parts():
    plate = box(-90, -35, 0, 180, 70, 12)
    for sign in (-1, 1):
        for x in (30, 40, 50):
            for y in (-27, 27):
                plate = plate.cut(cylinder(2.1, 14, (sign * x, y, -1)))
        for y in (-27, 27):
            plate = plate.cut(cylinder(3.3, 14, (sign * 78, y, -1)))
    yoke = box(-8, -33, 0, 16, 66, 6)
    for y in (-21, 15):
        yoke = yoke.fuse(box(-8, y, 6, 16, 6, 34))
    for y in (-27, 27):
        yoke = yoke.cut(cylinder(2.75, 8, (0, y, -1)))
    yoke = yoke.cut(cylinder(2.5, 8, (0, 0, -1))).cut(axial(3.05, -22, 22))
    roller = axial(7, -14, 14).cut(axial(3.075, -15, 15))
    pin = axial(4.5, -24, -21).fuse(axial(3, -21, 21), axial(1.56, 21, 28))
    washer = axial(4.5, 21, 21.8).cut(axial(2.15, 20, 22))
    nut = (
        cq.Workplane("XZ", origin=(0, 25, 34))
        .polygon(6, 8.083)
        .extrude(3.2)
        .val()
        .cut(axial(1.65, 21.7, 25.1))
    )
    # Fastener solids show minor diameter at threaded engagement. Threads are called out on the drawing.
    clamp = cylinder(2.04, 16, (0, 0, -10)).fuse(cylinder(4.25, 5, (0, 0, 6)))
    return dict(
        base=plate,
        yoke=yoke.clean(),
        roller=roller,
        axle=pin,
        washer=washer,
        nut=nut,
        clamp_screw=clamp,
    )


def assembly(parts, span, diameter, travel, sample=False):
    solids = {"bed": parts["base"]}
    for label, x, z, flip in (
        ("left", -span / 2, 12, False),
        ("right", span / 2, 12, False),
        ("nose", 0, 46 + 14 + diameter + 34 - travel, True),
    ):
        for name in ("yoke", "roller", "axle", "nut", "washer"):
            shape = parts[name]
            if flip:
                shape = shape.rotate((0, 0, 0), (1, 0, 0), 180)
            solids[label + "-" + name] = shape.translate((x, 0, z))
        if not flip:
            for y in (-27, 27):
                solids[f"{label}-clamp-{y}"] = parts["clamp_screw"].translate((x, y, z))
    if sample:
        # Straight bare coupon at zero deflection. Roller contact is tangent at all three stations.
        solids["reference-coupon"] = cylinder(
            diameter / 2, 170, (-85, 0, 53 + diameter / 2), (1, 0, 0)
        )
    return solids


def intersections(solids):
    overlaps = []
    boxes = {k: v.BoundingBox() for k, v in solids.items()}
    for a, b in combinations(solids, 2):
        x, y = boxes[a], boxes[b]
        if any(
            min(getattr(x, d + "max"), getattr(y, d + "max"))
            - max(getattr(x, d + "min"), getattr(y, d + "min"))
            < 1e-6
            for d in "xyz"
        ):
            continue
        vol = solids[a].intersect(solids[b]).Volume()
        if vol > 1e-5:
            overlaps.append((a, b, vol))
    return overlaps


def main():
    PARTS.mkdir(parents=True, exist_ok=True)
    parts = make_parts()
    for name in ("base", "yoke", "roller", "axle"):
        cq.exporters.export(parts[name], str(PARTS / (name + ".step")))
    setups = []
    for span in (60, 80, 100):
        for diameter, travel in ((10, 0), (12, 0), (18, 0), (10, 2.4), (18, 2.4)):
            solids = assembly(parts, span, diameter, travel)
            clashes = intersections(solids)
            assert not clashes, clashes
            setups.append(
                dict(
                    span_mm=span,
                    envelope_diameter_mm=diameter,
                    travel_mm=travel,
                    hardware_clashes=len(clashes),
                )
            )
    solids = assembly(parts, 100, 12, 0, True)
    assert not intersections(solids)
    model = cq.Assembly(name="three-point-coupon-bench")
    for name, solid in solids.items():
        model.add(
            solid,
            name=name,
            color=cq.Color("orange")
            if name == "reference-coupon"
            else cq.Color("lightgray"),
        )
    file = OUT / "coupon-bench.step"
    model.save(str(file))
    reopened = cq.importers.importStep(str(file)).solids().vals()
    assert len(reopened) == len(solids)
    assert (
        abs(
            sum(v.Volume() for v in reopened) - sum(v.Volume() for v in solids.values())
        )
        < 0.001
    )
    # 25 N centre point load on the steel roller and its axle, modeled as simply supported beams.
    # The same load on the entire bare axle gives a conservative shaft deflection allocation.
    axle_deflection = 25 * 36**3 / (48 * 200000 * (3.141592653589793 * 6**4 / 64))
    (OUT / "fixture-inspection.json").write_text(
        json.dumps(
            dict(
                reopened_solids=len(reopened),
                setups=setups,
                shaft_deflection_at_25n_mm=axle_deflection,
                neutral_bare_cable_mm=12,
                dimensions_mm=[180, 70, 12],
            ),
            indent=2,
        )
        + "\n"
    )
    with (OUT / "fixture-bom.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Item", "Qty", "Material or instrument", "Specification"])
        w.writerows(
            [
                [
                    "Drilled bed",
                    1,
                    "6061-T6",
                    "180 x 70 x 12. Twelve tapped M5x0.8 support holes and four mounting clearances.",
                ],
                [
                    "Roller yoke",
                    3,
                    "6061-T6",
                    "One symmetric machined part, invert the nose. M6x1 nose mounting thread.",
                ],
                [
                    "Contact roller",
                    3,
                    "Ground steel",
                    "OD14 x 28, plain bore 6.15. Smooth identical finish on all rollers.",
                ],
                [
                    "Shouldered axle",
                    3,
                    "Ground steel",
                    "Diameter 6 x 42 grip, integral diameter 9 x 3 head, M4x0.7 x 7 tail.",
                ],
                [
                    "Axle washer and nut",
                    3,
                    "Steel",
                    "M4 flat washer and nut. Seat against journal shoulder. Check rotation after tightening.",
                ],
                [
                    "Support clamping screws",
                    4,
                    "Steel",
                    "M5x16 socket head, two per lower yoke.",
                ],
                [
                    "Bench mounting bolts",
                    4,
                    "Site-specific",
                    "M6 clearance in plate. Length and thread depend on the stand.",
                ],
                [
                    "Vertical force stand and adapter",
                    1,
                    "Calibrated instrument",
                    "25 N mechanical study load. Fit an M6x1 male adapter to the inverted yoke. Confirm alignment, engagement, load and overload ratings.",
                ],
                [
                    "Force and optical sensors",
                    1,
                    "Calibrated measurement set",
                    "Force after tare within 0.008 N + 0.4% of reading. Optical differential displacement within 0.015 mm.",
                ],
                [
                    "Image scale and dimensional gauges",
                    1,
                    "Traceable metrology",
                    "Measure contact span, nose position, coupon radius, wall profile and support contact migration.",
                ],
            ]
        )
    print(len(reopened), len(setups), axle_deflection)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--meshes", type=Path, help="export source meshes for the Blender assembly"
    )
    args = parser.parse_args()
    if args.meshes:
        args.meshes.mkdir(parents=True, exist_ok=True)
        for name, solid in make_parts().items():
            cq.exporters.export(
                solid,
                str(args.meshes / (name + ".stl")),
                tolerance=0.02,
                angularTolerance=0.05,
            )
    else:
        main()
