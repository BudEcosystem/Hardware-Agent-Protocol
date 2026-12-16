"""Frame the native arm and its registered cabinet tray in an editable Blender scene."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from mathutils import Vector
from joint_mount_chd_middle_render import P, build, bpy, view, render

dest = P / "cable-spans/root/cabinet/guided/roboflex-25469"
scene = build("installed-arm", dest)
corners = np.array(
    [
        tuple(o.matrix_world @ Vector(v))
        for o in scene.objects
        if o.type == "MESH"
        for v in o.bound_box
    ]
)
center = (corners.min(0) + corners.max(0)) / 2
offset = (-0.68, -1, 0.54)
view(scene, center, offset, 1.0)
basis = np.array(scene.camera.rotation_euler.to_matrix())
projected = (corners - center) @ basis
low, high = projected.min(0), projected.max(0)
target = center + basis @ np.r_[((low + high) / 2)[:2], 0.0]
aspect = scene.render.resolution_x / scene.render.resolution_y
view(scene, target, offset, 1.08 * max(high[0] - low[0], (high[1] - low[1]) * aspect))
bpy.ops.wm.save_as_mainfile(filepath=str(dest / "installed-arm.blend"), compress=True)
bpy.ops.wm.open_mainfile(filepath=str(dest / "installed-arm.blend"))
scene = bpy.context.scene
render(scene, "installed-arm", dest)
view(scene, (-0.335, 0, 0.036), (-0.65, -1, 0.60), 0.48)
render(scene, "cabinet-detail", dest)
