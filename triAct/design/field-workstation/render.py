"""Render all three actual seated labels and the overview of the saved field assembly."""

import argparse, sys, math
from pathlib import Path
import bpy
from mathutils import Matrix, Vector

P = Path(__file__).resolve().parent
ap = argparse.ArgumentParser()
ap.add_argument("--out", type=Path, default=P / "review")
ap.add_argument("--view", choices=("overview", "label"), required=True)
ap.add_argument("--samples", type=int, default=16)
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
s = bpy.context.scene
s.frame_set(350)
assert s.name == "Cabled Gemko field workstation"


def save(name, w, h):
    s.render.resolution_x = w
    s.render.resolution_y = h
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = "PNG"
    s.render.filepath = str(args.out / (name + ".png"))
    bpy.ops.render.render(write_still=True)


if args.view == "overview":
    assert s.camera.name == "Field | complete cabled workstation"
    s.render.engine = "CYCLES"
    s.cycles.samples = args.samples
    s.cycles.use_denoising = True
    s.render.image_settings.color_mode = "RGB"
    save("complete-workstation", 1600, 1000)
else:
    s.camera = bpy.data.objects["Camera | Slide label"]
    for o in bpy.data.collections["Fixed slide identity station"].objects:
        if o.name.startswith(
            (
                "Reader | Edmund",
                "Reader | C3",
                "Reader | USB",
                "Reader | cross polarized",
                "Reader | camera positioning",
            )
        ):
            o.hide_render = True
    s.render.engine = "BLENDER_WORKBENCH"
    sh = s.display.shading
    sh.light = "FLAT"
    sh.color_type = "MATERIAL"
    sh.show_shadows = False
    sh.show_cavity = False
    s.render.image_settings.color_mode = "BW"
    s.display.render_aa = "5"
    s.view_settings.view_transform = "Standard"
    center = Vector((0, -14, 218))
    axis = Vector((0, -0.42, 0.9075)).normalized()
    moving = [
        o
        for o in bpy.data.objects
        if o.name.startswith(("10x •", "40x •", "4x •", "100x •"))
        or o.name == "Revolving nosepiece"
        or o.get("objective_group", "").startswith("barrel")
    ]
    original = {o: o.matrix_world.copy() for o in moving}
    assert len(original) > 45
    for name, ang in (("10x", 0.0), ("4x", 90.0), ("40x", -90.0)):
        rotation = (
            Matrix.Translation(center)
            @ Matrix.Rotation(math.radians(ang), 4, axis)
            @ Matrix.Translation(-center)
        )
        for o, m in original.items():
            o.matrix_world = rotation @ m
        bpy.context.view_layer.update()
        save("label-" + name, 2688, 1536)
