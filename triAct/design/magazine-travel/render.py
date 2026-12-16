"""Draw the registered, loaded cassette in service position from the saved installed meshes."""

import argparse
from pathlib import Path
import sys
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from index_check import entities
from travel import SCENE

ap = argparse.ArgumentParser()
ap.add_argument("--out", type=Path, required=True)
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
source = bpy.data.scenes[SCENE]
bpy.context.window.scene = source
parts = entities(source)
view = bpy.data.scenes.new("Cassette registration service view")
bpy.context.window.scene = view
palette = {
    "case": (0.88, 0.83, 0.70),
    "comb": (0.97, 0.29, 0.065),
    "metal": (0.35, 0.41, 0.45),
    "glass": (0.40, 0.70, 0.73),
    "ink": (0.045, 0.07, 0.08),
    "pad": (0.77, 0.83, 0.83),
    "lift": (0.17, 0.22, 0.24),
    "marker": (0.93, 0.47, 0.10),
}
for p in parts:
    name = p["name"]
    if not p["moving"] or name.startswith("Lift • ") and name != "Lift • receiver carriage":
        continue
    color = (
        "case"
        if "printable shell" in name
        else (
            "comb"
            if p["gate"]
            else (
                "lift"
                if name == "Lift • receiver carriage"
                else (
                    "glass"
                    if ("slide" in name.lower() or "Coverslip" in name)
                    else (
                        "ink"
                        if "target" in name.lower() or "scan bars" in name
                        else (
                            "pad"
                            if "Frosted label" in name
                            else "marker" if "Slot index" in name else "metal"
                        )
                    )
                )
            )
        )
    )
    if name.startswith("Neighbour") and "Coverslip" in name:
        color = "glass"
    v = p["v"] + [80, 144, -127]
    floor = name.startswith(("Register |", "Lift •"))
    if not floor:
        v = v + [0, 0, 12]
    if name.startswith("Register | M2x6 screw"):
        v = v + [0, 0, 19]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(v.tolist(), [], p["f"].tolist())
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    view.collection.objects.link(obj)
    obj.color = (*palette[color], 1)
cam = bpy.data.cameras.new("Service camera")
obj = bpy.data.objects.new("Service camera", cam)
view.collection.objects.link(obj)
target = Vector((1, 0, 31))
obj.location = target + Vector((-124, 112, 67))
obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()
cam.type = "ORTHO"
cam.ortho_scale = 130
view.camera = obj
view.render.engine = "BLENDER_WORKBENCH"
sh = view.display.shading
sh.light = "STUDIO"
sh.studio_light = "paint.sl"
sh.color_type = "OBJECT"
sh.show_shadows = True
sh.show_cavity = True
sh.cavity_type = "WORLD"
sh.cavity_ridge_factor = 0.75
sh.cavity_valley_factor = 1.2
sh.background_type = "VIEWPORT"
sh.background_color = (0.035, 0.05, 0.06)
view.display.render_aa = "16"
view.render.resolution_x = 1200
view.render.resolution_y = 960
view.render.resolution_percentage = 100
view.render.image_settings.file_format = "PNG"
view.render.image_settings.color_mode = "RGB"
view.render.filepath = str(args.out.resolve())
bpy.ops.render.render(write_still=True)
