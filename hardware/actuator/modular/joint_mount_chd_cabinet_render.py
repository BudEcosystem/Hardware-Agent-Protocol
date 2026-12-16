"""Render the supported cabinet approach from the native assembly mesh."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint_mount_chd_middle_render import P, bpy, build, render, view


def run():
    directory = P / "cable-spans/root/cabinet/guided"
    scene = build("installed-arm", directory)
    view(scene, (-0.02, 0.32, 0.25), (-1, -0.55, 0.57), 1.40)
    project = directory / "installed-arm.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(project), compress=True)
    bpy.ops.wm.open_mainfile(filepath=str(project))
    scene = bpy.context.scene
    render(scene, "installed-arm", directory)
    view(scene, (-0.17, 0, 0.06), (-0.32, -1, 0.42), 0.46)
    render(scene, "cabinet-detail", directory)


if __name__ == "__main__":
    run()
