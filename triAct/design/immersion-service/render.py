"""Render three reproducible views from the exact fitted assembly; transforms are millimetres."""

from pathlib import Path
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
s = bpy.context.scene
sh = s.display.shading
s.render.engine = "BLENDER_WORKBENCH"
sh.light = "STUDIO"
sh.studio_light = "paint.sl"
sh.color_type = "MATERIAL"
sh.show_shadows = True
sh.show_cavity = True
sh.cavity_type = "WORLD"
sh.cavity_ridge_factor = 0.85
sh.cavity_valley_factor = 1.2
sh.background_type = "VIEWPORT"
sh.background_color = (0.81, 0.84, 0.82)
s.display.render_aa = "16"
s.render.resolution_x = 1330
s.render.resolution_y = 880
s.render.resolution_percentage = 100
s.render.film_transparent = False
s.render.image_settings.file_format = "PNG"
for q in list(bpy.data.objects):
    if q.name.startswith(("Studio", "Ground")):
        q.hide_render = True
cam = bpy.data.cameras.new("Service review camera")
ob = bpy.data.objects.new("Service review camera", cam)
s.collection.objects.link(ob)
s.camera = ob


def render(name, look, vec, size):
    target = Vector(look)
    direction = Vector(vec)
    ob.location = target + direction
    ob.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    cam.type = "ORTHO"
    cam.ortho_scale = size
    cam.clip_end = 2200
    s.render.filepath = str((OUT / name).resolve())
    bpy.ops.render.render(write_still=True)


s.frame_set(s.timeline_markers["Blot lens"].frame + 22)
render("installed.png", (12, -74, 139), (460, -900, 470), 848)
render("service-gap.png", (2, -52, 153), (100, -167, 63), 96)
# The figures are independent inspection views. The two lidded cartridges are
# deliberately opened in this view to show physically separate web paths.
for c in list(s.collection.children):
    if c.name != "Detachable immersion service":
        c.hide_render = True
for q in bpy.data.collections["Detachable immersion service"].objects:
    if q.get("service_group") in ("gauge", "ocular") or "transparent lid" in q.name:
        q.hide_render = True
render("cassette-detail.png", (0, -208, 158), (119, -106, 170), 235)
