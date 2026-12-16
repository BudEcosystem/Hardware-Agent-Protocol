"""Import the station's CAD meshes and render seated and service poses from the editable scene."""

from pathlib import Path
import json
import bpy
import numpy as np
from mathutils import Vector

OUT = Path(__file__).resolve().parent / "generated/post-mount/positioning/station-guide"
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.length_unit = "MILLIMETERS"
pieces = {}
with np.load(OUT / "station-mesh.npz") as arrays:
    for key in arrays.files:
        if not key.endswith("_v"):
            continue
        name = key[:-2]
        xyz = arrays[key]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata((xyz / 1000).tolist(), [], arrays[name + "_f"].tolist())
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (*arrays[name + "_rgb"], 1)
        mat.use_nodes = True
        bs = mat.node_tree.nodes.get("Principled BSDF")
        bs.inputs["Base Color"].default_value = mat.diffuse_color
        bs.inputs["Metallic"].default_value = 0.59
        bs.inputs["Roughness"].default_value = 0.37
        mesh.materials.append(mat)
        pieces[name] = obj
for n, obj in pieces.items():
    for frame, mm in [
        (1, 0),
        (25, -25 if n == "socket" else 0),
        (
            50,
            -82
            if n == "socket"
            else -37
            if n == "liner"
            else -32
            if n.startswith("screw-")
            else -12
            if n == "yoke"
            else 0,
        ),
    ]:
        obj.location.x = mm / 1000
        obj.keyframe_insert(data_path="location", frame=frame)
scene.timeline_markers.new("Seated", frame=1)
scene.timeline_markers.new("Withdrawn", frame=25)
scene.timeline_markers.new("Service arrangement", frame=50)
scene.frame_end = 50

scene.world = bpy.data.worlds.new("Studio")
scene.world.use_nodes = True
scene.world.node_tree.nodes["Background"].inputs[0].default_value = (
    0.86,
    0.90,
    0.91,
    1,
)
scene.world.node_tree.nodes["Background"].inputs[1].default_value = 0.55
scene.render.engine = "CYCLES"
scene.cycles.samples = 12
scene.cycles.use_denoising = True
scene.render.resolution_x = 1050
scene.render.resolution_y = 720
scene.render.resolution_percentage = 100
cam = bpy.data.cameras.new("Station detail")
camera = bpy.data.objects.new("Station detail", cam)
scene.collection.objects.link(camera)
scene.camera = camera
cam.type = "ORTHO"
cam.clip_start = 0.0001


def set_view(frame, x_center, span):
    scene.frame_set(frame)
    focus = Vector((x_center, 0, 0.226))
    camera.location = focus + Vector((-0.38, -0.80, 0.49)).normalized() * 0.50
    camera.rotation_euler = (
        (focus - camera.location).to_track_quat("-Z", "Y").to_euler()
    )
    cam.ortho_scale = span
    camera.keyframe_insert(data_path="location", frame=frame)
    cam.keyframe_insert(data_path="ortho_scale", frame=frame)


for frame, x, span in [(1, -0.012, 0.205), (25, -0.023, 0.215), (50, -0.049, 0.255)]:
    set_view(frame, x, span)
for i, v in enumerate([(-0.18, -0.24, 0.32), (0.21, -0.12, 0.21), (0.08, 0.12, 0.12)]):
    light = bpy.data.lights.new("Softbox", "AREA")
    light.energy = 1.4
    light.shape = "DISK"
    light.size = 0.17
    obj = bpy.data.objects.new("Studio lamp", light)
    scene.collection.objects.link(obj)
    centre = Vector((-0.020, 0, 0.23))
    obj.location = centre + Vector(v)
    obj.rotation_euler = (centre - obj.location).to_track_quat("-Z", "Y").to_euler()
scene.frame_set(1)
bpy.context.preferences.filepaths.save_version = 0
file = OUT / "guided-station.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(file))
bpy.ops.wm.open_mainfile(filepath=str(file))
scene = bpy.context.scene
with np.load(OUT / "station-mesh.npz") as data:
    err = max(
        float(
            np.linalg.norm(
                np.array([v.co[:] for v in scene.objects[n].data.vertices]) * 1000
                - data[n + "_v"],
                axis=1,
            ).max()
        )
        for n in pieces
    )
assert err < 0.001
(OUT / "blender-readback.json").write_text(
    json.dumps(dict(meshes=len(pieces), maximum_vertex_error_mm=err), indent=2) + "\n"
)
for frame, name in [(1, "seated"), (50, "service")]:
    scene.frame_set(frame)
    scene.render.filepath = str(OUT / (name + ".png"))
    bpy.ops.render.render(write_still=True)
