"""Fit the SC1 reference spindle to the donor stage and animate its tangent follower."""

from math import radians
from pathlib import Path
import sys

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cam_profile import CLOSED_HEIGHT, OPEN, support

scene = bpy.context.scene
parts = bpy.data.objects
follower = parts["Slide retainer flexure"]
shaft = parts["Clip servo • shaft angle"]
# Preserve the donor timings, including its intervening stage clearance moves.
angles = []
for frame in range(1, 313):
    scene.frame_set(frame)
    angles.append(OPEN * max(0, min(1, -follower.location.y / 1.4)))
solid = parts["Clip servo • eccentric cam"]
material = solid.data.materials[0]
for name in (
    "Clip servo • eccentric cam",
    "Clip servo • vertical spindle",
    "Clip servo • orientation mark",
):
    bpy.data.objects.remove(parts[name], do_unlink=True)
shaft.driver_remove("rotation_euler", 2)
follower.animation_data_clear()

with np.load(HERE / "review/cam-mesh.npz", allow_pickle=False) as archive:
    mesh = bpy.data.meshes.new("SC1 integral tangent cam and spindle")
    mesh.from_pydata(archive["vertices"].tolist(), [], archive["faces"].tolist())
    mesh.update()
part = bpy.data.objects.new("SC1 | one-piece cam and spindle", mesh)
shaft.users_collection[0].objects.link(part)
part.parent = shaft
part.data.materials.append(material)
part["upper_interface"] = (
    "D-gauge assumes a surveyed drive socket and axial restraint. Existing drive case represents exterior dimensions."
)
bpy.context.view_layer.update()
base = part.matrix_local.copy()
assert abs(base.translation.length) < 0.00001
for frame, angle in enumerate(angles, 1):
    shaft.rotation_euler.z = radians(angle)
    shaft.keyframe_insert("rotation_euler", index=2, frame=frame)
    follower.location.y = CLOSED_HEIGHT - support(angle)
    follower.keyframe_insert("location", index=1, frame=frame)
for owner in (shaft, follower):
    for curve in owner.animation_data.action.fcurves:
        for key in curve.keyframe_points:
            key.interpolation = "LINEAR"
scene.frame_set(13)
scene["stage_cam_study"] = (
    "SC1 two-flat cam. Native donor stage, same clip motor location, shell and follower springs."
)
scene["stage_cam_limits"] = (
    "Sampled rigid geometry. Loads, impact, coast and fit inside real gearbox require measurement."
)
# Frame the interface on opening the engineering copy. Preserve the marketing cameras.
from mathutils import Vector

for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            v = area.spaces.active
            v.region_3d.view_location = (45, -54, 161)
            v.region_3d.view_distance = 34
            v.region_3d.view_rotation = Vector((-0.45, 0.85, 0.38)).to_track_quat(
                "Z", "Y"
            )
            v.region_3d.view_perspective = "ORTHO"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(
    filepath=str(HERE / "review/Stage-cam.blend"), compress=True
)
