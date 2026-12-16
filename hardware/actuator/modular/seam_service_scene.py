"""Build and reopen a zero-pose two-joint screw insertion study in Blender."""

import argparse
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Euler

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "workcell")]


def run(out, verify):
    from blender import chain, obj, scene
    from kit import Layout, transform

    layout = Layout.read(out / "guard-layout.json")
    rep = json.loads((out / "open-bench.json").read_bytes())
    assert rep["assembly"] == layout.identity and rep["passed"]
    frame = layout.frames([0, 0])[0][1]
    first = rep["stations"][0]
    direction = math.radians(first["entry_deg"])
    outward = np.array([math.cos(direction), math.sin(direction), 0])
    if verify:
        s = bpy.data.scenes["Fastener service"]
        assert s["assembly_id"] == layout.identity
        read = []
        for key, offset in (
            (1, 110 * outward + [0, 0, 18.9]),
            (25, np.array([0, 0, 18.9])),
            (49, np.zeros(3)),
        ):
            s.frame_set(key)
            view = s.view_layers[0]
            view.update()
            for row in rep["stations"]:
                shift = offset if row["station"] == 1 else np.zeros(3)
                for label, top in (("screw", 14.9), ("washer", 11.6)):
                    o = s.objects[f"Station {row['station']} {label}"].evaluated_get(
                        view.depsgraph
                    )
                    world = np.array(o.matrix_world)
                    xyz = np.array(row["axis_origin_mm"]) + frame[:3, :3] @ shift
                    np.testing.assert_allclose(world[:3, 3], xyz, rtol=0, atol=2e-5)
                    height = max(v.co.z for v in o.data.vertices)
                    assert abs(height - top) < 1e-5
            read.append(
                dict(
                    frame=key,
                    screw_origin_mm=np.array(
                        s.objects["Station 1 screw"]
                        .evaluated_get(view.depsgraph)
                        .matrix_world.translation
                    ).tolist(),
                )
            )
        (out / "blender-readback.json").write_text(json.dumps(read, indent=2) + "\n")
        return
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = scene("Fastener service")
    s["assembly_id"] = layout.identity
    s.frame_end = 49
    chain("Arm", layout, [0, 0], obj("Bench frame"))
    inlet = s.objects["Arm 02 input"]
    data = {}
    for label, m in json.loads((out / "fastener-meshes.json").read_bytes()).items():
        shape = bpy.data.meshes.new(label)
        shape.from_pydata(m["points"], [], m["faces"])
        shape.update()
        material = bpy.data.materials.new(label)
        material.diffuse_color = (
            (0.84, 0.49, 0.17, 1) if label == "screw" else (0.20, 0.42, 0.66, 1)
        )
        shape.materials.append(material)
        data[label] = shape
    for row in rep["stations"]:
        xy = 40 * np.array(
            [
                math.cos(math.radians(45 + 90 * (row["station"] - 1))),
                math.sin(math.radians(45 + 90 * (row["station"] - 1))),
                0,
            ]
        )
        carrier = obj(f"Station {row['station']} axis", inlet, transform(*xy))
        for label, shape in data.items():
            obj(f"Station {row['station']} {label}", carrier, data=shape)
        if row["station"] == 1:
            for key, offset in (
                (1, 110 * outward + [0, 0, 18.9]),
                (25, np.array([0, 0, 18.9])),
                (49, np.zeros(3)),
            ):
                carrier.location = xy + offset
                carrier.keyframe_insert(data_path="location", frame=key)
            # Exact straight segments between the three path vertices.
            action = carrier.animation_data.action
            for fc in action.layers[0].strips[0].channelbag(action.slots[0]).fcurves:
                for point in fc.keyframe_points:
                    point.interpolation = "LINEAR"
    for key, label in (
        (1, "Outside cage"),
        (25, "Aligned over receiving bore"),
        (49, "Seated"),
    ):
        s.timeline_markers.new(label, frame=key)
    s.frame_set(25)
    for a in bpy.context.screen.areas:
        if a.type == "VIEW_3D":
            v = a.spaces.active
            v.region_3d.view_location = (0, 0, 175)
            v.region_3d.view_distance = 530
            v.region_3d.view_rotation = Euler((1.18, 0, 0.65)).to_quaternion()
            v.clip_end = 10000
            v.shading.color_type = "MATERIAL"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(
        filepath=str(out / "two-joint-service.blend"), compress=True
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    run(a.out.resolve(), a.verify)
