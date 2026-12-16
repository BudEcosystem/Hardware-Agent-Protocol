"""Render the cable on the assembled workstation from the rear service side."""

from pathlib import Path
import bpy
from mathutils import Vector

here = Path(__file__).resolve().parent
scene = bpy.context.scene
assert scene.name == "Docked reader and microscope service lead"
cam = scene.camera.copy()
cam.data = scene.camera.data.copy()
scene.collection.objects.link(cam)
target = Vector((230, 81, 88))
cam.location = target + Vector((132, 550, 330))
cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
cam.data.type = "ORTHO"
cam.data.ortho_scale = 360.0
scene.camera = cam
scene.render.engine = "CYCLES"
scene.cycles.samples = 16
scene.cycles.use_denoising = True
scene.render.resolution_x = 1280
scene.render.resolution_y = 840
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = str(here / "review/stand-cable.png")
bpy.ops.render.render(write_still=True)
