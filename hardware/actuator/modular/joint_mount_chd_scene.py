"""Render an editable two-position service view directly from the adapter STEP meshes."""

import json
from pathlib import Path

import bpy
from mathutils import Vector
import numpy as np

OUT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
bpy.ops.wm.read_factory_settings(use_empty=True)
s = bpy.context.scene
s.unit_settings.system = "METRIC"
s.unit_settings.length_unit = "MILLIMETERS"
s.frame_end = 45
with np.load(OUT / "meshes.npz") as data:
    names = [k[:-2] for k in data.files if k.endswith("_v")]
    for name in names:
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(
            (data[name + "_v"] * 0.001).tolist(), [], data[name + "_f"].tolist()
        )
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        s.collection.objects.link(obj)
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (*data[name + "_rgb"], 1)
        mat.use_nodes = True
        shader = mat.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = mat.diffuse_color
        shader.inputs["Metallic"].default_value = 0.5
        shader.inputs["Roughness"].default_value = 0.36
        mesh.materials.append(mat)
        # Keep the motor below its front-mounted stator carrier as it is removed.
        delta = (
            0.125
            if name.startswith("rotor-screw")
            else 0.095
            if name in ("rotor-adapter", "joint-key")
            else 0.065
            if name.startswith("stator-screw")
            else 0.04
            if name == "stator-carrier"
            else -0.09
            if name == "rear-plate" or name.startswith(("rear-screw", "rear-washer"))
            else -0.055
            if name.startswith("CHD")
            else 0
        )
        for frame, offset in [(1, 0), (45, delta)]:
            obj.location.z = offset
            obj.keyframe_insert(data_path="location", frame=frame)
s.timeline_markers.new("Assembled", frame=1)
s.timeline_markers.new("Assembly order", frame=45)
s.world = bpy.data.worlds.new("Studio")
s.world.use_nodes = True
s.world.node_tree.nodes.get("Background").inputs[0].default_value = (
    0.34,
    0.40,
    0.43,
    1,
)
s.world.node_tree.nodes.get("Background").inputs[1].default_value = 0.48
s.render.engine = "CYCLES"
s.cycles.samples = 12
s.cycles.use_denoising = True
s.render.resolution_x = 900
s.render.resolution_y = 840
s.render.resolution_percentage = 100
cam = bpy.data.cameras.new("Joint")
s.camera = bpy.data.objects.new("Joint", cam)
s.collection.objects.link(s.camera)
cam.type = "ORTHO"
cam.clip_start = 0.001
for f, z, span in [(1, 0.081, 0.26), (45, 0.106, 0.47)]:
    focus = Vector((0, 0, z))
    s.camera.location = focus + Vector((0.42, -0.60, 0.36))
    s.camera.rotation_euler = (
        (focus - s.camera.location).to_track_quat("-Z", "Y").to_euler()
    )
    cam.ortho_scale = span
    s.camera.keyframe_insert(data_path="location", frame=f)
    cam.keyframe_insert(data_path="ortho_scale", frame=f)
for i, pos in enumerate([(-0.38, -0.3, 0.5), (0.4, -0.16, 0.36), (0.13, 0.26, 0.31)]):
    lamp = bpy.data.lights.new(f"Lamp {i}", "AREA")
    lamp.energy = 2.6
    lamp.shape = "DISK"
    lamp.size = 0.31
    obj = bpy.data.objects.new(lamp.name, lamp)
    s.collection.objects.link(obj)
    obj.location = pos
    obj.rotation_euler = (
        (Vector((0, 0, 0.10)) - obj.location).to_track_quat("-Z", "Y").to_euler()
    )
s.frame_set(1)
bpy.context.preferences.filepaths.save_version = 0
path = OUT / "joint.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(path))
bpy.ops.wm.open_mainfile(filepath=str(path))
s = bpy.context.scene
with np.load(OUT / "meshes.npz") as data:
    err = max(
        float(
            np.max(
                np.linalg.norm(
                    np.array([v.co[:] for v in s.objects[n].data.vertices]) * 1000
                    - data[n + "_v"],
                    axis=1,
                )
            )
        )
        for n in names
    )
assert err < 0.001
(OUT / "blender-readback.json").write_text(
    json.dumps(dict(objects=len(names), maximum_vertex_error_mm=err), indent=2) + "\n"
)
for f, name in [(1, "assembled"), (45, "exploded")]:
    s.frame_set(f)
    s.render.filepath = str(OUT / (name + ".png"))
    bpy.ops.render.render(write_still=True)
