"""Render both camera stand positions on the same rejected wrist pose."""

import json
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector

P = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
)
D = P / "cable-spans/motion"


def run():
    bpy.ops.wm.open_mainfile(filepath=str(P / "installed-arm.blend"))
    bpy.context.preferences.filepaths.save_version = 0
    scene = bpy.context.scene
    for obj in list(scene.objects):
        if obj.type == "MESH":
            bpy.data.objects.remove(obj, do_unlink=True)
    palette = dict(
        arm=(0.44, 0.59, 0.61), jacket=(1, 0.22, 0.018), stand=(0.22, 0.18, 0.58)
    )
    report = json.loads((D / "camera-stand-witness.json").read_bytes())
    with np.load(D / "stand-witness-mesh.npz") as mesh:
        for name, color in palette.items():
            data = bpy.data.meshes.new(name)
            data.from_pydata(
                (mesh[name + " vertices"] * 0.001).tolist(),
                [],
                mesh[name + " faces"].tolist(),
            )
            data.update()
            obj = bpy.data.objects.new(name, data)
            scene.collection.objects.link(obj)
            material = bpy.data.materials.new(name + " inspection")
            material.diffuse_color = (*color, 1)
            material.use_nodes = True
            mat = material.node_tree.nodes.get("Principled BSDF")
            mat.inputs["Base Color"].default_value = material.diffuse_color
            data.materials.append(material)
    mast = scene.objects["stand"]
    mast.scale.z = 1
    mast.keyframe_insert(data_path="scale", frame=1)
    mast.scale.z = report["lowered_height_mm"] / report["stand_height_mm"]
    mast.keyframe_insert(data_path="scale", frame=2)
    scene.frame_start, scene.frame_end = 1, 2
    scene.timeline_markers.clear()
    for i, name in enumerate(("250 mm obstruction", "198 mm clearance"), 1):
        scene.timeline_markers.new(name, frame=i)
    point = Vector((-0.005, 0.545, 0.265))
    offset = Vector((-0.90, -0.28, 0.38))
    scene.camera.location = point + offset
    scene.camera.rotation_euler = (-offset).to_track_quat("-Z", "Y").to_euler()
    scene.camera.data.ortho_scale = 0.40
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 840
    scene.render.resolution_percentage = 100
    scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(
        filepath=str(D / "camera-stand-witness.blend"), compress=True
    )
    bpy.ops.wm.open_mainfile(filepath=str(D / "camera-stand-witness.blend"))
    scene = bpy.context.scene
    for i, name in enumerate(("tall-stand", "lowered-stand"), 1):
        scene.frame_set(i)
        scene.render.filepath = str(D / (name + ".png"))
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    run()
