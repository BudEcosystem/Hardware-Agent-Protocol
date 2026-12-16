"""Render and reopen the native parked arm over the registered cabinet and stand."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint_mount_chd_middle_render import P, bpy, build, render, view


def run():
    name = sys.argv[-1] if "--" in sys.argv else "dim-settled-park"
    if name not in ("dim-settled-park", "dim-selected-park"):
        raise ValueError("unknown park installation")
    dest = P / "cable-spans/root/cabinet/guided" / name
    sc = build("parked-arm", dest)
    # Use the actual mesh extents for framing in this measured parked pose.
    import numpy as np
    from mathutils import Vector

    nodes = np.array(
        [
            tuple(o.matrix_world @ Vector(v))
            for o in sc.objects
            if o.type == "MESH"
            for v in o.bound_box
        ]
    )
    center = (nodes.min(axis=0) + nodes.max(axis=0)) / 2
    view(sc, center, (-0.65, -1.0, 0.52), 1.0)
    basis = sc.camera.rotation_euler.to_matrix()
    xy = (nodes - center) @ np.array(basis)
    xy_min, xy_max = xy.min(axis=0), xy.max(axis=0)
    mid = (xy_min + xy_max) / 2
    target = center + np.array(basis) @ np.array([mid[0], mid[1], 0])
    aspect = sc.render.resolution_x / sc.render.resolution_y
    width = 1.08 * max(xy_max[0] - xy_min[0], (xy_max[1] - xy_min[1]) * aspect)
    view(sc, target, (-0.65, -1, 0.52), width)
    path = dest / "parked-arm.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(path))
    render(bpy.context.scene, "parked-arm", dest)


if __name__ == "__main__":
    run()
