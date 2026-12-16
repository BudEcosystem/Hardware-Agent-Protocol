"""Render the machined CHD angle target on the existing installed-joint scene."""

import json
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

CHD = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
OUT = CHD / "metrology"
bpy.ops.wm.open_mainfile(filepath=str(CHD / "foundation/root-installation.blend"))
scene = bpy.context.scene
scene.frame_set(1)
for obj in scene.objects:
    obj.animation_data_clear()
scene.timeline_markers.clear()
scene.frame_end = 1
scene.camera.data.animation_data_clear()
data = np.load(OUT / "fixture-mesh.npz")
names = [k[:-2] for k in data if k.endswith(" v")]
for name in names:
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        (data[name + " v"] * 0.001).tolist(), [], data[name + " f"].tolist()
    )
    mesh.update()
    obj = bpy.data.objects.new("Metrology " + name, mesh)
    scene.collection.objects.link(obj)
    color = (
        (0.13, 0.44, 0.49)
        if name == "Cross plate"
        else (0.6, 0.32, 0.09) if "clevis" in name else (0.42, 0.44, 0.46)
    )
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (*color, 1)
    shader.inputs["Metallic"].default_value = 0.52
    mesh.materials.append(mat)
cam = scene.camera
center = Vector((0, 0, 0.075))
cam.location = center + Vector((0.30, -0.47, 0.32))
cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
cam.data.ortho_scale = 0.38
(
    scene.render.resolution_x,
    scene.render.resolution_y,
    scene.render.resolution_percentage,
) = (1050, 840, 100)
scene.render.filepath = str(OUT / "fixture.png")
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "fixture.blend"))
bpy.ops.wm.open_mainfile(filepath=str(OUT / "fixture.blend"))
scene = bpy.context.scene
worst = 0
for name in names:
    obj = scene.objects["Metrology " + name]
    xyz = np.array([(obj.matrix_world @ v.co)[:] for v in obj.data.vertices]) * 1000
    worst = max(worst, float(np.linalg.norm(xyz - data[name + " v"], axis=1).max()))
assert worst < 0.001 and len(names) == 13
(OUT / "blender-readback.json").write_text(
    json.dumps(dict(added_objects=len(names), max_vertex_error_mm=worst), indent=2)
    + "\n"
)
bpy.ops.render.render(write_still=True)
