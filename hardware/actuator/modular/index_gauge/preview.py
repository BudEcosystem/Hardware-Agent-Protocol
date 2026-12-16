"""Render a review view from the saved native bench assembly."""

from pathlib import Path
import bpy
from mathutils import Vector

here = Path(__file__).resolve().parent
s = bpy.data.scenes["Industrial rotary indexing bench"]
bpy.context.window.scene = s
s.frame_set(s.timeline_markers["A index"].frame)
camera = bpy.data.cameras.new("Review orthographic")
view = bpy.data.objects.new("Review camera", camera)
s.collection.objects.link(view)
target = Vector((54, 10, 72))
view.location = target + Vector((355, -590, 355))
view.rotation_euler = (target - view.location).to_track_quat("-Z", "Y").to_euler()
camera.type = "ORTHO"
camera.ortho_scale = 475
camera.clip_end = 2000
s.camera = view
s.render.engine = "BLENDER_WORKBENCH"
sh = s.display.shading
sh.light = "STUDIO"
sh.color_type = "OBJECT"
sh.show_shadows = True
sh.show_cavity = True
sh.cavity_type = "WORLD"
sh.cavity_ridge_factor = 1.0
sh.background_type = "WORLD"
if not s.world:
    s.world = bpy.data.worlds.new("Review background")
s.world.color = (0.85, 0.89, 0.9)
s.render.resolution_x = 1000
s.render.resolution_y = 740
s.render.resolution_percentage = 100
s.render.image_settings.file_format = "PNG"
s.render.filepath = str(here / "cad/bench-preview.png")
bpy.ops.render.render(write_still=True, scene=s.name)
