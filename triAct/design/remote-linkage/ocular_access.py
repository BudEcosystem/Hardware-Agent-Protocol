"""Read both viewing axes and test the user's eye approach against the installed retrofit."""

import hashlib
import json
from pathlib import Path
import sys
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from manual_access import bounds, minimum_gap, segment


def measure(frame):
    scene = bpy.context.scene
    scene.frame_set(frame)
    graph = bpy.context.evaluated_depsgraph_get()
    eyes = []
    obstacles = []
    for inst in graph.object_instances:
        obj = inst.object
        if obj.type not in ("MESH", "FONT", "CURVE") or obj.hide_render:
            continue
        matrix = inst.matrix_world.copy()
        if obj.name.startswith("Coated eye lens"):
            axis = matrix.to_3x3().col[2].normalized()
            face = matrix @ Vector((0, 0, max(v.co.z for v in obj.data.vertices)))
            eyes.append((face, axis))
        cols = [c.name for c in obj.original.users_collection]
        original_stand = any(
            c.startswith(("01 • Cast", "02 • Optics", "03 • Mechanical")) for c in cols
        )
        if original_stand and not obj.name.startswith(
            (
                "USB camera",
                "Camera",
                "C mount",
                "Sensor housing",
                "Selector grip",
                "Phototube beam selector",
            )
        ):
            continue
        if obj.name.startswith("Studio") or obj.name in (
            "Desk",
            "Ground",
            "Infinite ground",
        ):
            continue
        obstacles.append(
            dict(
                object=obj.original.evaluated_get(graph),
                matrix=matrix,
                bbox=bounds([matrix @ Vector(v) for v in obj.bound_box]),
            )
        )
    eyes.sort(key=lambda v: v[0].x)
    assert len(eyes) == 2
    ipd = ((eyes[1][0] + 15 * eyes[1][1]) - (eyes[0][0] + 15 * eyes[0][1])).length
    assert (
        abs(
            ipd
            - bpy.data.objects["Binocular • common prism bridge"]["reference_ipd_mm"]
        )
        < 1e-4
    )
    gaps = {}
    for name, (face, axis) in zip(("left", "right"), eyes):
        row = minimum_gap(obstacles, segment(face + axis * 92, face + axis * 12), 18)
        assert row.get("conservative_gap_mm", 0) > 0, (name, row)
        gaps[name] = row
    return dict(
        frame=frame,
        ipd_mm=ipd,
        axis_divergence_radians=eyes[0][1].angle(eyes[1][1]),
        retrofit_shapes=len(obstacles),
        sides=gaps,
    )


native = Path(bpy.data.filepath)
result = dict(
    native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),
    probe_radius_mm=18,
    approach_offset_mm=[12, 92],
    assessments=[measure(i) for i in (350, 431, 495, 803, 1211)],
    scope="Paired eye-axis probes against mounts, add-ons, cables, camera and the driven selector. The ocular head is at its drawn 63 mm IPD; face, nose, eyeglass, diopter and head-rest ergonomics are unmeasured.",
)
native.with_name("Ocular-access.json").write_text(json.dumps(result, indent=2) + "\n")
