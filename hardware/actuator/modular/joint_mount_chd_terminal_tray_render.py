"""Render the installed terminal tray looking down on the arm-side takeoffs."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint_mount_chd_middle_render import P, bpy, build, render, view

dest = P / "cable-spans/root/cabinet/guided/cabinet-terminals"
scene = build("terminal-tray", dest)
view(scene, (-0.431, 0, 0.019), (0.63, -1, 0.78), 0.239)
scene.render.film_transparent = True
bpy.ops.wm.save_as_mainfile(filepath=str(dest / "terminal-tray.blend"), compress=True)
bpy.ops.wm.open_mainfile(filepath=str(dest / "terminal-tray.blend"))
render(bpy.context.scene, "terminal-tray", dest)
