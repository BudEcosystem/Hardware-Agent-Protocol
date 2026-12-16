"""Place the gauge in the existing Blender station and verify its CAD mesh readback."""

import json
from pathlib import Path
import bpy
from mathutils import Vector
import numpy as np

post = Path(__file__).resolve().parent / "generated/post-mount"
dest = post / "chd-20/bearing-loads/guide-calibration"
bpy.ops.wm.open_mainfile(
    filepath=str(post / "positioning/station-guide/guided-station.blend")
)
scene = bpy.context.scene
scene.frame_set(1)
for obj in scene.objects:
    obj.animation_data_clear()
scene.camera.data.animation_data_clear()
bpy.data.objects.remove(bpy.data.objects["socket"], do_unlink=True)
scene.timeline_markers.clear()
scene.frame_end = 1
with np.load(dest / "mandrel-mesh.npz") as meshes:
    for name, color in (
        ("mandrel", (0.36, 0.55, 0.58)),
        ("near-fork", (0.33, 0.47, 0.66)),
        ("far-fork", (0.33, 0.47, 0.66)),
        ("near-pin", (0.78, 0.50, 0.20)),
        ("far-pin", (0.78, 0.50, 0.20)),
    ):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(
            (meshes[name + "_v"] / 1000).tolist(), [], meshes[name + "_f"].tolist()
        )
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        material = bpy.data.materials.new(name)
        material.diffuse_color = (*color, 1)
        material.use_nodes = True
        bs = material.node_tree.nodes.get("Principled BSDF")
        bs.inputs["Base Color"].default_value = material.diffuse_color
        bs.inputs["Metallic"].default_value = 0.65
        bs.inputs["Roughness"].default_value = 0.32
        mesh.materials.append(material)
focus = Vector((-0.025, 0, 0.231))
cam = scene.camera
cam.location = focus + Vector((-0.28, -0.75, 0.40)).normalized() * 0.5
cam.rotation_euler = (focus - cam.location).to_track_quat("-Z", "Y").to_euler()
cam.data.ortho_scale = 0.150
scene.render.resolution_x, scene.render.resolution_y = 1200, 760
scene.render.resolution_percentage = 100
scene.render.filepath = str(dest / "gauge-station.png")
scene.cycles.samples = 18
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(dest / "gauge-station.blend"))
bpy.ops.wm.open_mainfile(filepath=str(dest / "gauge-station.blend"))
with np.load(dest / "mandrel-mesh.npz") as meshes:
    errors = []
    for name in ("mandrel", "near-fork", "far-fork", "near-pin", "far-pin"):
        obj = bpy.data.objects[name]
        xyz = (
            np.array([list(obj.matrix_world @ v.co) for v in obj.data.vertices]) * 1000
        )
        errors.append(float(abs(xyz - meshes[name + "_v"]).max()))
objects = sum(obj.type == "MESH" for obj in bpy.context.scene.objects)
assert max(errors) < 0.0001 and objects == 18
(dest / "blender-readback.json").write_text(
    json.dumps(dict(meshes=objects, max_coordinate_error_mm=max(errors)), indent=2)
    + "\n"
)
bpy.ops.render.render(write_still=True)
