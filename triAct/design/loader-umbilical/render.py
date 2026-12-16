"""Render the actual saved field lead and its two panel interfaces."""

from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
scene = bpy.context.scene
assert Path(bpy.data.filepath).resolve() == HERE / "review/Loader-umbilical.blend"
scene.render.engine = "CYCLES"
scene.cycles.samples = 8
scene.cycles.use_denoising = True
scene.frame_set(350)
scene.render.image_settings.color_mode = "RGB"
scene.render.image_settings.file_format = "JPEG"
scene.render.image_settings.quality = 90
for name, filename, width, height in (
    ("Overview", "field-lead", 1152, 780),
    ("Tray interface", "loader-inlet", 960, 650),
    ("Hub interface", "hub-socket", 900, 600),
):
    scene.camera = bpy.data.objects["EXT | " + name]
    if name == "Overview":
        scene.camera.data.ortho_scale = 1200
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(HERE / "review" / (filename + ".jpg"))
    bpy.ops.render.render(write_still=True)
