"""Render an assembled top/rear layout and its lift-out shoe in context."""
import sys
from pathlib import Path
import bpy

s=bpy.context.scene
out=Path(__file__).resolve().parent/"review"
s.frame_set(350)
s.render.engine="CYCLES";s.cycles.samples=12;s.cycles.use_denoising=True
s.render.threads_mode="FIXED";s.render.threads=5
s.render.image_settings.file_format="PNG"
s.render.resolution_percentage=100
for name, camera, w, h in (
    ("overview","Guide | overhead comparison",1500,925),
    ("lift-out-detail","Guide | rear saddle detail",960,650),
):
    s.camera=bpy.data.objects[camera]
    s.render.resolution_x=w;s.render.resolution_y=h
    s.render.filepath=str(out/(name+".png"));bpy.ops.render.render(write_still=True)
