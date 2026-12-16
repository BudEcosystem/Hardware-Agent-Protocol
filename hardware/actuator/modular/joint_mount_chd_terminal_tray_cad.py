"""Cabinet tray and arm-side terminations in the existing joint-base coordinate frame."""

import argparse
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

import cadquery as cq
import ezdxf
import numpy as np
from joint_mount_chd_terminal_tray import (
    BREAKOUT_X,
    COLLAR,
    CORE_OD,
    DEST,
    FACE_Z,
    LANES,
    PIN,
    PITCH,
    PLATE_Z,
    PORT_OFFSET,
    PORT_X,
    RAIL_X,
    center_y,
    core_path,
    outer_route,
)

V = cq.Vector
FAR_X = PORT_X - (42.9 - PORT_OFFSET)
PIN_R = 0.9  # Conservative round gauge, allowing for the uncrimped wall thickness.
COLLAR_R = 1.8
TRAY_HOLES = [(x, y, 2.75) for x in (-511, -351) for y in (-46, 46)]
RAIL_HOLES = [(RAIL_X, y, 2.25) for y in (-39, 39)]


def box(x, y, z, dx, dy, dz):
    return cq.Solid.makeBox(dx, dy, dz, V(x, y, z))


def cylinder(x, y, z, radius, height):
    return cq.Solid.makeCylinder(radius, height, V(x, y, z))


def plate():
    holes = TRAY_HOLES + RAIL_HOLES
    outline = cq.Workplane("XY").center(-431, 0).rect(178, 108)
    for x, y, r in holes:
        outline = outline.moveTo(x + 431, y).circle(r)
    solid = outline.extrude(2)
    face = solid.faces(">Z").val()
    path = DEST / "tray-blank.dxf"
    cq.exporters.exportDXF(cq.Compound.makeCompound(face.Wires()), str(path))
    entities = list(ezdxf.readfile(path).modelspace())
    circles = sorted(
        (e.dxf.center.x, e.dxf.center.y, e.dxf.radius)
        for e in entities
        if e.dxftype() == "CIRCLE"
    )
    lines = [e for e in entities if e.dxftype() == "LINE"]
    assert len(lines) == 4 and np.allclose(
        sorted(circles, key=lambda v: (round(v[0], 3), v[1])), sorted(holes)
    )
    assert sorted(round((e.dxf.end - e.dxf.start).magnitude, 3) for e in lines) == [
        108,
        108,
        178,
        178,
    ]
    return solid.val().translate((0, 0, PLATE_Z - 2))


def rail(length=90, holes=RAIL_HOLES):
    # NS 35 x 7.5 candidate profile in the XZ plane, 1 mm nominal sheet.
    outline = [
        (-17.5, 7.5),
        (-12.5, 7.5),
        (-12.5, 1),
        (12.5, 1),
        (12.5, 7.5),
        (17.5, 7.5),
        (17.5, 6.5),
        (13.5, 6.5),
        (13.5, 0),
        (-13.5, 0),
        (-13.5, 6.5),
        (-17.5, 6.5),
    ]
    bar = (
        cq.Workplane("XZ", origin=(RAIL_X, length / 2, PLATE_Z))
        .polyline(outline)
        .close()
        .extrude(length)
        .val()
    )
    for x, y, r in holes:
        bar = bar.cut(cylinder(x, y, PLATE_Z - 1, r, 4))
    return bar


def envelope(y, width):
    """Simplified catalog envelope with rail keep-out. Local mating detail is omitted."""
    z = FACE_Z - 35.25
    s = box(PORT_X + PORT_OFFSET - 48.6, y, z, 48.6, width, 35.25)
    return s.cut(box(RAIL_X - 17.6, y - 1, z - 1, 35.2, width + 2, 7.02))


def block(y):
    s = envelope(y - 2.75, PITCH)
    for x in (PORT_X, FAR_X):
        s = s.cut(cylinder(x, y, FACE_Z - PIN - 1, 1.95, PIN + 2))
    return s


def core(i):
    path = core_path(i)
    edges = []
    for j, e in enumerate(path):
        a, m, b = map(lambda p: V(*p), e.at([0, 0.5, 1]))
        if j == len(path) - 1:
            b = b + V(0, 0, COLLAR)
        edges.append(
            cq.Edge.makeThreePointArc(a, m, b) if e.radius else cq.Edge.makeLine(a, b)
        )
    return cq.Solid.sweep(
        cq.Wire.makeCircle(CORE_OD / 2, edges[0].startPoint(), edges[0].tangentAt(0)),
        [],
        cq.Wire.assembleEdges(edges),
    )


def native_check(filename, bar):
    digest = sha256(filename.read_bytes()).hexdigest()
    if digest != "40192b2fbaa80814d6f7a094a8983acdbd7ed8295374746d39fb7180e578592f":
        raise ValueError("unexpected supplier drawing revision")
    s = (
        cq.importers.importStep(str(filename))
        .val()
        .rotate((0, 0, 0), (0, 0, 1), 90)
        .translate((PORT_X + PORT_OFFSET, -2.75, FACE_Z - 35.25))
    )
    checks = dict(sha256=digest, rail_intersection_mm3=s.intersect(bar).Volume())
    for name, x in (("arm", PORT_X), ("panel", FAR_X)):
        probe = cylinder(x, 0, FACE_Z - 2, PIN_R, 2.1)
        checks[name + "_mouth_overlap_mm3"] = s.intersect(probe).Volume()
        checks[name + "_offset_mouth_overlap_mm3"] = s.intersect(
            probe.translate((3.4 if name == "arm" else -3.4, 0, 0))
        ).Volume()
        checks[name + "_full_pin_envelope_overlap_mm3"] = s.intersect(
            cylinder(x, 0, FACE_Z - PIN, PIN_R, PIN)
        ).Volume()
        assert (
            checks[name + "_mouth_overlap_mm3"] < 1e-6
            and checks[name + "_offset_mouth_overlap_mm3"] > 0.01
        ), checks
    overlap = s.intersect(bar)
    checks["rail_overlap_local_extents_mm"] = [
        [v.BoundingBox().xlen, v.BoundingBox().ylen, v.BoundingBox().zlen]
        for v in overlap.Solids()
    ]
    return checks


def run(supplier):
    DEST.mkdir(parents=True, exist_ok=True)
    a = cq.Assembly(name="terminal-tray")
    grouped = {}

    def add(name, shape, color, group):
        a.add(shape, name=name, color=cq.Color(*color))
        grouped.setdefault(group, []).append(shape)

    steel = (0.45, 0.55, 0.61)
    base = plate()
    bar = rail()
    add("mounting-plate", base, steel, "structure")
    add("DIN-rail", bar, (0.68, 0.7, 0.72), "feedthrough")
    color = (0.32, 0.35, 0.36)
    wires = [core(i) for i in range(8)]
    for i, shape in enumerate(wires):
        y = center_y(i)
        add(f"PT-2_5-envelope-{i + 1}", block(y), color, "feedthrough")
        add(
            f"core-{i + 1}",
            shape,
            (0.73, 0.1, 0.14) if i % 2 == 0 else (0.06, 0.15, 0.3),
            "feed-1" if i % 2 == 0 else "feed-4",
        )
        add(
            f"insulated-collar-{i + 1}",
            cylinder(PORT_X, y, FACE_Z, COLLAR_R, COLLAR),
            (0.85, 0.16, 0.07),
            "feed-3",
        )
        add(
            f"crimp-envelope-{i + 1}",
            cylinder(PORT_X, y, FACE_Z - PIN, PIN_R, PIN),
            steel,
            "structure",
        )
    left = center_y(0) - 2.75
    right = left + 8 * PITCH
    # Service volumes are kept outside the eight separate potentials.
    add(
        "end-cover-envelope",
        envelope(left - 2.2, 2.2),
        (0.66, 0.66, 0.65),
        "feedthrough",
    )
    for label, y in (("left", left - 2.2 - 5.15), ("right", right)):
        add(
            "end-stop-envelope-" + label,
            envelope(y, 5.15),
            (0.57, 0.43, 0.17),
            "bend-support",
        )
    for j, y in enumerate(LANES):
        inner = outer_route(y)[-1].at(1)
        jacket = cq.Solid.makeCylinder(
            3.15, inner[0] - BREAKOUT_X, V(BREAKOUT_X, y, inner[2]), V(1, 0, 0)
        )
        add(f"jacket-J{j + 1}", jacket, (0.16, 0.18, 0.19), "feedthrough")
    a.save(str(DEST / "terminal-tray.step"))
    mesh = {}
    for group, shapes in grouped.items():
        verts, faces = cq.Compound.makeCompound(shapes).tessellate(0.08, 0.12)
        mesh[group + " vertices"] = np.array([v.toTuple() for v in verts])
        mesh[group + " faces"] = np.array(faces)
    np.savez_compressed(DEST / "terminal-tray-mesh.npz", **mesh)
    wire_gap = min(wires[i].distance(wires[j]) for i, j in combinations(range(8), 2))
    assert (
        wire_gap > 0.29
        and len(
            cq.importers.importStep(str(DEST / "terminal-tray.step")).solids().vals()
        )
        == 41
    )
    # Release button positions read from drawing 00482976/03. Sweep a 4 mm
    # shaft directly above the near release with all eight arm-side wires fitted.
    tool_x = PORT_X - (10.7 - PORT_OFFSET)
    shaft = cylinder(tool_x, center_y(3), FACE_Z + 0.01, 2, 70)
    handle = cylinder(tool_x, center_y(3), FACE_Z + 70, 11, 65)
    collar = cylinder(PORT_X, center_y(3), FACE_Z, COLLAR_R, COLLAR)
    clearance = min(s.distance(o) for s in [shaft, handle] for o in [collar, *wires])
    assert clearance > 1.29
    report = dict(
        arm_side_release_shaft_clearance_mm=clearance,
        handle_above_terminal_mm=70,
        required_clear_height_to_handle_end_mm=135,
        assembled_solids=41,
        minimum_adjacent_insulated_core_clearance_mm=wire_gap,
        collar_to_collar_mm=PITCH - 2 * COLLAR_R,
        plate_holes_xy_radius_mm=TRAY_HOLES + RAIL_HOLES,
        native_block=native_check(supplier, bar),
    )
    (DEST / "cad-check.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("supplier_step", type=Path)
    run(parser.parse_args().supplier_step)
