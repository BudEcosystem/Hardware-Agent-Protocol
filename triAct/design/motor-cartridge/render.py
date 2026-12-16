"""Render saved geometry with the stationary casing removed for service visibility."""

import argparse
from pathlib import Path
import sys

import bpy
from mathutils import Vector

p = argparse.ArgumentParser()
p.add_argument("--out", type=Path, required=True)
p.add_argument("--detail", action="store_true")
args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
scene = bpy.context.scene
groups = (
    "Cartridge |",
    "Selected winding /",
    "Terminal ",
    "Motor mounting /",
    "Floor mounting /",
    "Read head ",
    "Clutch • fixed drive dog",
    "Gear • 45T driven idler",
    "17T pinion,",
    "Sensor • encoder wheel",
    "Sensor • code strip",
)
for o in scene.objects:
    o.hide_render = not o.name.startswith(groups)
    if args.detail and (
        o.name.startswith(("Read head ", "Sensor •", "Motor mounting /", "Floor mounting /"))
        or o.name
        in ("Cartridge | Seat with four-way lead comb", "Cartridge | Reflective head carrier")
    ):
        o.hide_render = True
cam = bpy.data.cameras.new("Cartridge service view")
obj = bpy.data.objects.new("Cartridge service view", cam)
scene.collection.objects.link(obj)
obj.location = (55, -112, 88)
target = Vector((-0.3, 0, 32))
if args.detail:
    target = Vector((-5.5, 0, 33.3))
    obj.location = (41, -112, 85)
obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()
cam.type = "ORTHO"
cam.ortho_scale = 62
if args.detail:
    cam.ortho_scale = 44
scene.camera = obj
scene.render.engine = "BLENDER_WORKBENCH"
sh = scene.display.shading
sh.light = "STUDIO"
sh.studio_light = "paint.sl"
sh.color_type = "MATERIAL"
sh.show_shadows = True
sh.show_cavity = True
sh.cavity_type = "WORLD"
sh.cavity_ridge_factor = 1.05
sh.cavity_valley_factor = 1.28
sh.show_specular_highlight = True
scene.display.render_aa = "16"
scene.render.resolution_x = 1400
scene.render.resolution_y = 1000
scene.render.resolution_percentage = 100
scene.render.film_transparent = True
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
scene.render.filepath = str(args.out.resolve())
bpy.ops.render.render(write_still=True)
