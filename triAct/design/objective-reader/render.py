"""Render the installed inspection and an isolated, legible service detail."""

import bpy
from pathlib import Path
from mathutils import Vector, Matrix

P = Path(__file__).resolve().parent
s = bpy.context.scene
root = bpy.data.collections["Objective reader • independent barrel and detent"]


def render(s, name):
    s.render.film_transparent = False
    s.render.engine = "BLENDER_WORKBENCH"
    s.render.resolution_x = 1152
    s.render.resolution_y = 820
    s.render.resolution_percentage = 100
    s.display.render_aa = "8"
    sh = s.display.shading
    sh.light = "STUDIO"
    sh.studio_light = "paint.sl"
    sh.color_type = "MATERIAL"
    sh.show_shadows = True
    sh.show_cavity = True
    sh.cavity_type = "WORLD"
    sh.background_type = "VIEWPORT"
    sh.background_color = (0.06, 0.075, 0.085)
    s.render.image_settings.file_format = "PNG"
    s.render.filepath = str(P / "review" / name)
    bpy.ops.render.render(write_still=True)


s.camera = bpy.data.objects["Camera | Independent objective reader"]
render(s, "installed.png")
v = bpy.data.scenes.new("Barrel and readhead service")
v.collection.children.link(root)
bpy.context.window.scene = v
for o in bpy.data.objects:
    if o.name.startswith(("10x •", "40x •", "100x •", "4x •")) or o.name in (
        "Revolving nosepiece",
        "Turret bearing",
        "Turret • pulley hanger",
    ):
        v.collection.objects.link(o)
camera = s.camera.copy()
camera.data = camera.data.copy()
v.collection.objects.link(camera)
v.camera = camera
center = Vector((5, -35, 201))
camera.location = center + Vector((-56, -130, -67))
camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()
camera.data.ortho_scale = 133
render(v, "reader-detail.png")
