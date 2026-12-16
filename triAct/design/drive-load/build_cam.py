"""Apply a shallower external OR1 shoulder to any compatible saved workstation in memory."""

import hashlib
import json
import math
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

HERE = Path(__file__).resolve().parent
READER = HERE.parent / "objective-reader"
PHASE = {"4x": 270, "10x": 0, "40x": 90}


def new_radius(angle, radius):
    a = abs(angle)
    if not 8 < a < 22:
        return radius
    nominal = 41.25 if a <= 19 else 41.25 - (a - 19) * 3.2 / 3
    if abs(nominal - radius) > 0.025:
        return radius
    return min(radius, 41.25 - (a - 8) * 3.2 / 14)


def apply_to_scene():
    axis = Vector((0, -0.42, 0.9075)).normalized()
    tangent = Vector((1, 0, 0))
    basis = Matrix((tangent, axis.cross(tangent), axis)).transposed().to_4x4()
    basis.translation = (0, -14, 218)
    results = {}
    for name, phase in PHASE.items():
        obj = bpy.data.objects[name + " | registered lower cam"]
        to_turret = basis.inverted() @ obj.matrix_world
        to_mesh = to_turret.inverted()
        removed = []
        for vertex in obj.data.vertices:
            local = to_turret @ vertex.co
            angle = (
                math.degrees(math.atan2(local.x, -local.y)) - phase + 180
            ) % 360 - 180
            r = math.hypot(local.x, local.y)
            new = new_radius(angle, r)
            if r - new <= 1e-5:
                continue
            local.x *= new / r
            local.y *= new / r
            vertex.co = to_mesh @ local
            removed.append(r - new)
        obj.data.update()
        if len(removed) < 545 or max(removed) < 2.5:
            raise ValueError(f"Expected original keyed cam on {name}")
        results[name] = {
            "changed_vertices": len(removed),
            "maximum_radial_cut_mm": max(removed),
        }
    bpy.context.view_layer.update()
    return results


def write_cut():
    template = (READER / "cut/4x-cam-mm.dxf").read_text().splitlines()
    for name in PHASE:
        assert (READER / f"cut/{name}-cam-mm.dxf").read_text().splitlines() == template
    pairs = list(zip(template[::2], template[1::2]))
    assert pairs.count(("0", "LWPOLYLINE")) == 1 and pairs.count(("0", "CIRCLE")) == 2
    i = pairs.index(("70", "1")) + 1
    points = []
    original_points = []
    while pairs[i][0] == "10" and pairs[i + 1][0] == "20":
        x, y = float(pairs[i][1]), float(pairs[i + 1][1])
        original_points.append(Vector((x, y)))
        r = math.hypot(x, y)
        nr = new_radius(math.degrees(math.atan2(x, -y)), r)
        x, y = x * nr / r, y * nr / r
        pairs[i : i + 2] = [("10", f"{x:.6f}"), ("20", f"{y:.6f}")]
        points.append(Vector((x, y)))
        i += 2
    assert len(points) == 1602
    holes = []
    for i, rec in enumerate(pairs):
        if rec == ("0", "CIRCLE"):
            x, y, r = (float(pairs[i + j][1]) for j in (2, 3, 4))
            cen = Vector((x, y))

            def boundary_gap(boundary):
                distances = []
                for a, b in zip(boundary, boundary[1:] + boundary[:1]):
                    d = b - a
                    t = max(0, min(1, (cen - a).dot(d) / d.length_squared))
                    distances.append((a + t * d - cen).length)
                return min(distances)

            gap = boundary_gap(points)
            old = boundary_gap(original_points)
            assert abs(gap - old) < 0.0001 and gap > 1.27
            holes.append(
                {
                    "center_mm": [x, y],
                    "radius_mm": r,
                    "hole_to_outside_ligament_mm": gap - r,
                    "head_radius_1p27_edge_margin_mm": gap - 1.27,
                    "donor_head_edge_margin_mm": old - 1.27,
                }
            )
    assert len(holes) == 2
    # Set DXF units to millimetres for CAM programs reading the header.
    pairs = [
        ("0", "SECTION"),
        ("2", "HEADER"),
        ("9", "$INSUNITS"),
        ("70", "4"),
        ("0", "ENDSEC"),
    ] + pairs
    path = HERE / "review/registered-cam-mm.dxf"
    path.write_text("".join(f"{a}\n{b}\n" for a, b in pairs))
    return {
        "dxf_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "holes": holes,
        "closed_outline_vertices": len(points),
        "thickness_mm": 0.8,
        "quantity": 3,
    }


def main():
    donor = Path(bpy.data.filepath)
    if donor.name != "Harnessed-workstation.blend":
        raise ValueError("Use the released harnessed workstation for this derivative")
    report = {
        "donor": donor.name,
        "donor_sha256": hashlib.sha256(donor.read_bytes()).hexdigest(),
        "profile": apply_to_scene(),
        "metal_part": write_cut(),
    }
    native = HERE / "review/Relieved-workstation.blend"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(native), compress=True)
    report["native_sha256"] = hashlib.sha256(native.read_bytes()).hexdigest()
    (HERE / "review/cam-build.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
