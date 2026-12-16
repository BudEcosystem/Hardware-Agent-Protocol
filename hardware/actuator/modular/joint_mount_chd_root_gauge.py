"""Three-channel dressing gauge and solid fit checks for the 50.4 mm cable bends."""

import json
import math
import cadquery as cq
import numpy as np
from joint_mount_chd_root_cable import DEFAULT_RADIUS as R, DEST, JACKET_MM

END = 95.0
HALF_WIDTH = 18.0
LANES = (-10.0, 0.0, 10.0)
MARKS = (38, 45, 65, 76, 80)


def point(rad, angle):
    t = math.radians(angle)
    return R - rad * math.cos(t), rad * math.sin(t)


def sector(x, width, r0, r1, start, end):
    mid = (start + end) / 2
    return (
        cq.Workplane("YZ", origin=(x, 0, 0))
        .moveTo(*point(r1, start))
        .threePointArc(point(r1, mid), point(r1, end))
        .lineTo(*point(r0, end))
        .threePointArc(point(r0, mid), point(r0, start))
        .close()
        .extrude(width)
        .val()
    )


def cable(x, bend, jacket_radius):
    def tip(angle):
        t = math.radians(angle)
        return cq.Vector(x, bend * (1 - math.cos(t)), bend * math.sin(t))

    edge = cq.Edge.makeThreePointArc(tip(0), tip(END / 2), tip(END))
    return cq.Solid.sweep(
        cq.Wire.makeCircle(jacket_radius, edge.startPoint(), edge.tangentAt(0)),
        [],
        edge,
    )


def run():
    gauge = sector(-HALF_WIDTH, 2 * HALF_WIDTH, R - 10, R, 0, END)
    for x in LANES:
        groove = cq.Solid.makeTorus(
            R, JACKET_MM / 2 + 0.20, cq.Vector(x, R, 0), cq.Vector(1, 0, 0)
        )
        gauge = gauge.cut(groove)
    for angle in MARKS:
        for x in (-HALF_WIDTH, HALF_WIDTH - 2.5):
            gauge = gauge.cut(
                sector(x, 2.5, R - 2.5, R + 0.5, angle - 0.45, angle + 0.45)
            )
    step = DEST / "three-channel-bend-gauge.step"
    cq.exporters.export(gauge, str(step))
    actual = cq.importers.importStep(str(step)).val()
    assert len(actual.Solids()) == 1 and actual.isValid()
    rows = {}
    for x in LANES:
        nominal = cable(x, R, JACKET_MM / 2)
        rows[str(x)] = dict(
            clearance_mm=actual.distance(nominal),
            overlap_mm3=actual.intersect(nominal).Volume(),
        )
    assert all(
        abs(v["clearance_mm"] - 0.2) < 1e-5 and v["overlap_mm3"] < 1e-7
        for v in rows.values()
    )
    oversized = cable(0, R, JACKET_MM / 2 + 0.5)
    overlap = actual.intersect(oversized).Volume()
    assert overlap > 1
    # Lay one plane end cheek on the print bed. Center the STL in XY, Z up.
    oriented = actual.rotate((0, 0, 0), (0, 1, 0), 90)
    b = oriented.BoundingBox()
    oriented = oriented.translate(
        (-(b.xmax + b.xmin) / 2, -(b.ymax + b.ymin) / 2, -b.zmin)
    )
    stl = DEST / "three-channel-bend-gauge.stl"
    oriented.exportStl(str(stl), tolerance=0.025, angularTolerance=0.07)
    import trimesh

    mesh = trimesh.load_mesh(stl)
    assert mesh.is_watertight and mesh.is_winding_consistent and mesh.body_count == 1
    assert (
        np.isclose(mesh.volume, gauge.Volume(), rtol=0.002)
        and abs(mesh.bounds[0, 2]) < 1e-5
    )
    vector = DEST / "bend-gauge.svg"
    cq.exporters.export(
        actual,
        str(vector),
        opt={
            "projectionDir": (1, -0.75, 0.75),
            "showHidden": False,
            "width": 760,
            "height": 480,
        },
    )
    report = dict(
        centerline_radius_mm=R,
        channel_pitch_mm=10,
        channels=LANES,
        nominal_jacket_mm=JACKET_MM,
        groove_radius_mm=JACKET_MM / 2 + 0.20,
        arc_deg=END,
        notches_deg=MARKS,
        stock_depth_mm=10,
        nominal_samples=rows,
        oversized_jacket_mm=JACKET_MM + 1,
        oversize_interference_mm3=overlap,
        step_volume_mm3=gauge.Volume(),
        stl_volume_mm3=mesh.volume,
        stl_extents_mm=mesh.extents.tolist(),
        triangle_count=len(mesh.faces),
    )
    (DEST / "gauge-readback.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
