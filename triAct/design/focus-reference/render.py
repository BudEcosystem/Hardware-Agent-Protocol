"""Render the neutral installed mechanical reference attachment and its in-travel datum."""

import argparse
from pathlib import Path
import sys
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from verify import capture, SCENE, P  # noqa:E402

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True, type=Path)
ap.add_argument("--detail", action="store_true")
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
orig = bpy.data.scenes[SCENE]
bpy.context.window.scene = orig
parts = capture(orig)
view = bpy.data.scenes.new("Fit study")
bpy.context.window.scene = view
shift = -3.0 if args.detail else 0.0
for p in parts:
    if not p["family"] and p["name"] not in (
        "Fixed focus gearbox",
        "Mechanical stage • monolithic plate",
    ):
        continue
    if args.detail and not p["family"]:
        continue
    name = p["name"]
    v = p["v"].copy()
    if p["family"] == "moving" or p["stage"]:
        v[:, 2] += shift
    if name.startswith(P) and p["family"] == "plunger" and args.detail:
        # At the home point both independent limit plungers are released.
        low = v[:, 1].min()
        v[abs(v[:, 1] - low) < 0.00001, 1] = 7.05
    q = bpy.data.meshes.new(name)
    q.from_pydata(v.tolist(), [], p["f"].tolist())
    q.update()
    ob = bpy.data.objects.new(name, q)
    view.collection.objects.link(ob)
    if p["family"]:
        mat = bpy.data.objects[name].data.materials[0]
        ob.color = mat.diffuse_color
        if "twin cams" in name:
            ob.color = (0.95, 0.62, 0.24, 1)
        if "TCST" in name:
            ob.color = (0.14, 0.35, 0.40, 1)
        if "opaque" in name:
            ob.color = (0.86, 0.85, 0.78, 1)
    else:
        ob.color = (0.24, 0.25, 0.25, 1)
target = Vector((4, 35, 112))
direction = Vector((140, -170, 80))
scale = 210
if args.detail:
    target = Vector((45, 1.5, 116))
    direction = Vector((65, -142, 38))
    scale = 73
cam = bpy.data.cameras.new("Service view")
obj = bpy.data.objects.new("Service view", cam)
view.collection.objects.link(obj)
obj.location = target + direction
obj.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
cam.type = "ORTHO"
cam.ortho_scale = scale
view.camera = obj
view.render.engine = "BLENDER_WORKBENCH"
sh = view.display.shading
sh.light = "STUDIO"
sh.studio_light = "paint.sl"
sh.color_type = "OBJECT"
sh.show_shadows = True
sh.show_cavity = True
sh.cavity_type = "WORLD"
sh.cavity_ridge_factor = 0.65
sh.cavity_valley_factor = 1.12
view.display.render_aa = "16"
view.render.resolution_x = 1200
view.render.resolution_y = 920
view.render.resolution_percentage = 100
view.render.film_transparent = True
view.render.image_settings.file_format = "PNG"
view.render.image_settings.color_mode = "RGBA"
view.render.filepath = str(args.out.resolve())
bpy.ops.render.render(write_still=True)
