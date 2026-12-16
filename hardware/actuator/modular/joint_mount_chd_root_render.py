"""Render the full six-span CHD arm and the two native root cable witnesses."""

from pathlib import Path
import sys
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint_mount_chd_middle_render import P, build, view, render

D = P / "cable-spans/root"


def run():
    scene = build("routed-arm", D)
    view(scene, (0.015, 0.37, 0.30), (-1, -0.36, 0.42), 1.12)
    bpy.ops.wm.save_as_mainfile(filepath=str(D / "routed-arm.blend"), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(D / "routed-arm.blend"))
    scene = bpy.context.scene
    render(scene, "routed-arm", D)
    view(scene, (-0.005, 0.105, 0.225), (-0.75, -1, 0.36), 0.61)
    render(scene, "root-detail", D)
    for folder in ("tall", "refined"):
        scene = build("stand-pose", D / folder)
        view(scene, (-0.06, 0.035, 0.25), (-0.28, -1, 0.26), 0.51)
        render(scene, "stand-detail", D / folder)
        if folder == "refined":
            mast = scene.objects["stand"]
            mast.scale.z = 280 / 305
            render(scene, "stand-280", D / folder)


if __name__ == "__main__":
    run()
