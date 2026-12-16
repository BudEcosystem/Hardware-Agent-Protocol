"""Render the actual assembled model through its product and fixed label cameras."""

import argparse
from pathlib import Path
import sys
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
parser = argparse.ArgumentParser()
parser.add_argument(
    "--view",
    choices=("overview", "service", "label", "workstation", "all"),
    default="all",
)
parser.add_argument("--preview", action="store_true")
args = parser.parse_args(
    sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
)
scene = bpy.context.scene
assert scene.name == "Loader-mounted slide reader"
overview = scene.camera


def save(name, w, h):
    scene.render.resolution_x = w
    scene.render.resolution_y = h
    scene.render.resolution_percentage = 35 if args.preview else 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(
        (Path("/tmp") if args.preview else OUT) / (name + ".png")
    )
    bpy.ops.render.render(write_still=True)


if args.view in ("overview", "service", "workstation", "all"):
    scene.render.engine = "CYCLES"
    scene.render.image_settings.color_mode = "RGB"
    scene.cycles.samples = 3 if args.preview else 16
    scene.cycles.use_denoising = True
    if args.view in ("workstation", "all"):
        scene.frame_set(350)
        scene.camera = overview
        save("workstation", 1500, 990)
    if args.view in ("overview", "all"):
        scene.frame_set(350)
        camera = overview.copy()
        camera.data = overview.data.copy()
        scene.collection.objects.link(camera)
        center = Vector((-130, -93, 148))
        camera.location = center + Vector((-525, -815, 470))
        camera.rotation_euler = (
            (center - camera.location).to_track_quat("-Z", "Y").to_euler()
        )
        camera.data.ortho_scale = 432
        scene.camera = camera
        save("docked-reader", 1350, 1000)
    if args.view in ("service", "all"):
        scene.frame_set(164)
        camera = overview.copy()
        camera.data = overview.data.copy()
        scene.collection.objects.link(camera)
        # Lift the complete portable frame and back off its captive screw.
        bpy.data.objects["Dock | removable frame origin"].location.z += 18
        for name in ("Dock | knurled M5 thumb knob", "Dock | captive M5 knob spindle"):
            bpy.data.objects[name].location.z += 8
        center = Vector((-173, -80, 54))
        camera.location = center + Vector((-480, -390, 285))
        camera.rotation_euler = (
            (center - camera.location).to_track_quat("-Z", "Y").to_euler()
        )
        camera.data.ortho_scale = 137
        scene.camera = camera
        save("released-register", 1100, 930)
        bpy.data.objects["Dock | removable frame origin"].location.z -= 18
        for name in ("Dock | knurled M5 thumb knob", "Dock | captive M5 knob spindle"):
            bpy.data.objects[name].location.z -= 8

if args.view in ("label", "all"):
    scene.frame_set(350)
    scene.camera = bpy.data.objects["Camera | Slide label"]
    # Hide the camera's own CAD housing and lamp envelopes as in its mounted
    # optical prescription. All other workstation solids remain in the view.
    for q in bpy.data.collections["Fixed slide identity station"].objects:
        if q.name.startswith(
            (
                "Reader | Edmund",
                "Reader | C3",
                "Reader | USB",
                "Reader | cross polarized",
                "Reader | camera positioning",
            )
        ):
            q.hide_render = True
    scene.render.engine = "BLENDER_WORKBENCH"
    shading = scene.display.shading
    shading.light = "FLAT"
    shading.color_type = "MATERIAL"
    shading.show_shadows = False
    shading.show_cavity = False
    scene.render.image_settings.color_mode = "BW"
    scene.display.render_aa = "5"
    scene.view_settings.view_transform = "Standard"
    save("acquisition-through-reader", 2688, 1536)
