"""Render the fixed reader's physical viewpoint from the reopened complete native in flat material light."""

import bpy, sys
from pathlib import Path

P = Path(__file__).resolve().parent
s = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = s
s.frame_set(350)
s.camera = bpy.data.objects["XY datum | Readout"]
s.render.engine = "BLENDER_WORKBENCH"
s.display.shading.light = "FLAT"
s.display.shading.color_type = "MATERIAL"
s.display.shading.show_shadows = False
s.display.shading.show_cavity = False
s.display.shading.background_type = "WORLD"
s.render.resolution_x = 1600
s.render.resolution_y = 1200
s.render.resolution_percentage = 100
s.view_settings.view_transform = "Standard"
s.render.filepath = str(P / "review/Installed-view.png")
s.render.image_settings.file_format = "PNG"
bpy.ops.render.render(write_still=True)
if "--positions" in sys.argv:
    from tempfile import gettempdir

    dest = Path(gettempdir()) / "triact-stage-datum-views"
    dest.mkdir(exist_ok=True)
    moving = bpy.data.objects["XY datum | Two-axis carriage reading position"]
    for x, y in [(-9, -7), (-9, 7), (9, -7), (9, 7), (0, 0)]:
        moving.location = (x, y, 0)
        s.render.filepath = str(dest / f"{x}_{y}.png")
        bpy.ops.render.render(write_still=True)
