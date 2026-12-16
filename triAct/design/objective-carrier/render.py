"""Render the full installed arrangement, closed control box and open service view."""
from pathlib import Path
import bpy
P=Path(__file__).resolve().parent;s=bpy.context.scene;s.frame_set(350)
s.render.engine='CYCLES';s.cycles.samples=16;s.cycles.use_denoising=True
s.render.threads_mode='FIXED';s.render.threads=8
s.render.resolution_percentage=100;s.render.image_settings.file_format='PNG'
for n,cam,w,h in [('operator','Cover | operator overview',1600,960),('carrier','OR1 | case and host',1150,810),('open','OR1 | service view',1150,810)]:
    if n=='open':
        for k in ('lid','lid marks','lid fix'):
            for o in bpy.data.collections['OR1 • '+k].objects:o.hide_render=True
    s.camera=bpy.data.objects[cam];s.render.resolution_x=w;s.render.resolution_y=h
    s.render.filepath=str(P/'review'/(n+'.png'));bpy.ops.render.render(write_still=True)
