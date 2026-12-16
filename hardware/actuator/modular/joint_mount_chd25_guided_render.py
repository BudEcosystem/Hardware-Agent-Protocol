"""Render the nominal focus docking pose using the assembly placements checked in STEP."""

import json
import sys
import math
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

POST = Path(__file__).resolve().parent / "generated/post-mount"
DEST = POST / "chd-25/pickup"
bpy.ops.wm.open_mainfile(filepath=str(DEST / "six-axis-with-pickup.blend"))
scene = bpy.context.scene
out = DEST / "four-knob-mission" if "--four-knob" in sys.argv else DEST
geometry = json.loads((out / "seated-focus-placement.json").read_bytes())


def meters(transform_mm):
    T = np.array(transform_mm)
    T[:3, 3] *= 0.001
    return Matrix(T.tolist())


for name, T in geometry["delta_mm"].items():
    obj = scene.objects[name]
    obj.matrix_world = meters(T) @ obj.matrix_world
guides = json.loads((DEST / "guided-approach.json").read_bytes())
with np.load(POST / "positioning/station-guide/station-mesh.npz") as data:
    for key in data.files:
        if not key.endswith("_v") or key == "socket_v":
            continue
        part = key[:-2]
        mesh = bpy.data.meshes.new(part)
        mesh.from_pydata((0.001 * data[key]).tolist(), [], data[part + "_f"].tolist())
        mesh.update()
        mat = bpy.data.materials.new("Station " + part)
        mat.diffuse_color = tuple(data[part + "_rgb"]) + (1,)
        mesh.materials.append(mat)
        for station, T in guides["world_from_station_cad_mm"].items():
            obj = bpy.data.objects.new(station + "-" + part, mesh)
            scene.collection.objects.link(obj)
            placement = meters(T)
            if part == "arbor" and station in geometry.get(
                "shaft_angles_from_station_cad_deg", {}
            ):
                origin = Matrix.Translation((0, 0, 0.236))
                roll = math.radians(
                    geometry["shaft_angles_from_station_cad_deg"][station]
                )
                placement = (
                    placement
                    @ origin
                    @ Matrix.Rotation(roll, 4, "X")
                    @ origin.inverted()
                )
            obj.matrix_world = placement
bpy.context.view_layer.update()
parts = [o for o in scene.objects if o.type == "MESH"]
assert len(parts) == geometry["solids"] == 370
points = np.array(
    [tuple(o.matrix_world @ Vector(p)) for o in parts for p in o.bound_box]
)
cam = scene.camera
view = Vector((-1.1, 1.5, 0.62)).normalized()
right = Vector((0, 0, 1)).cross(view).normalized()
up = view.cross(right).normalized()
axes = np.array([tuple(right), tuple(up), tuple(view)])
local = points @ axes.T
lo, hi = local.min(0), local.max(0)
center = Vector(axes.T @ ((lo + hi) / 2))
cam.location = center + 2.6 * view
cam.rotation_euler = (-view).to_track_quat("-Z", "Y").to_euler()
scene.render.resolution_x, scene.render.resolution_y = 940, 940
cam.data.ortho_scale = 1.09 * max((hi - lo)[:2])
scene.render.filepath = "//six-axis-seated-focus.png"
bpy.context.preferences.filepaths.save_version = 0
path = out / "six-axis-seated-focus.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(path))
bpy.ops.wm.open_mainfile(filepath=str(path))
assert len([o for o in bpy.context.scene.objects if o.type == "MESH"]) == 370
bpy.ops.render.render(write_still=True)
