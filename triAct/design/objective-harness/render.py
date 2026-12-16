"""Render the full native operator view, desk plan, and open-lid harness detail."""

import argparse
import sys
from pathlib import Path

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--out", type=Path, default=HERE / "review")
parser.add_argument("--plan-only", action="store_true")
args = parser.parse_args(
    sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
)
scene = bpy.context.scene
scene.frame_set(350)
scene.render.engine = "CYCLES"
scene.cycles.samples = 16
scene.cycles.use_denoising = True
scene.render.threads_mode = "FIXED"
scene.render.threads = 8
scene.render.image_settings.file_format = "PNG"
scene.render.resolution_percentage = 100


def render(name, cam, width, height):
    scene.camera = cam
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.filepath = str(args.out / (name + ".png"))
    bpy.ops.render.render(write_still=True)


def lens(name, origin, direction, width):
    data = bpy.data.cameras.new(name)
    data.type = "ORTHO"
    data.ortho_scale = width
    data.clip_end = 3000
    cam = bpy.data.objects.new(name, data)
    scene.collection.objects.link(cam)
    cam.location = origin
    cam.rotation_euler = Vector(direction).to_track_quat("-Z", "Y").to_euler()
    return cam


plan = lens("Harness | overhead", (-88.825, 40.075, 1000), [0, 0, -1], 1080)
plan.rotation_euler = (0, 0, 0)
render("desk-plan", plan, 1620, 845)

if not args.plan_only:
    render(
        "operator-overview", bpy.data.objects["Cover | operator overview"], 1600, 960
    )
    for ob in bpy.data.objects:
        if (
            ob.get("or1_part", "") in ("lid", "lid fix", "lid marks")
            or ob.name == "OR1 | acquisition lid"
        ):
            ob.hide_render = True
    camera = lens("Harness | inspection", (150, -347, 460), (-25, 331, -275), 318)
    render("fork-harness-detail", camera, 1500, 850)
