"""Render the service rack on the actual inherited desk, without changing the native assembly."""

from pathlib import Path
import bpy
from mathutils import Vector

P = Path(__file__).resolve().parent
s = bpy.data.scenes["Cabled Gemko field workstation"]
bpy.context.window.scene = s
s.frame_set(350)
camera = bpy.data.cameras.new("Two card rack detail")
o = bpy.data.objects.new(camera.name, camera)
s.collection.objects.link(o)
o.location = (490, 345, 124)
o.rotation_euler = (
    (Vector((391, 224, 22)) - o.location).to_track_quat("-Z", "Y").to_euler()
)
camera.type = "ORTHO"
camera.ortho_scale = 150
camera.clip_end = 3500
s.camera = o
s.render.resolution_x = 1220
s.render.resolution_y = 810
s.render.resolution_percentage = 100
s.render.image_settings.file_format = "PNG"
s.cycles.samples = 28
s.view_settings.exposure = -0.45
s.render.filepath = str(P / "review/Compact-rack.png")
bpy.ops.render.render(write_still=True)
