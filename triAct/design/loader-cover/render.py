"""Produce operator and service-deck views with every physical object installed."""
from pathlib import Path
import bpy
P=Path(__file__).resolve().parent;s=bpy.context.scene;s.frame_set(350)
s.render.engine="CYCLES";s.cycles.samples=18;s.cycles.use_denoising=True
s.render.threads_mode="FIXED";s.render.threads=8
s.render.image_settings.file_format="PNG";s.render.resolution_percentage=100
for name,view,w,h in (("operator-overview","Cover | operator overview",1720,1032),
                      ("service-deck","Cover | service deck detail",1080,765)):
    s.camera=bpy.data.objects[view];s.render.resolution_x=w;s.render.resolution_y=h
    s.render.filepath=str(P/"review"/(name+".png"));bpy.ops.render.render(write_still=True)
