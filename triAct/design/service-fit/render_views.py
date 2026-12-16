"""Two neutral technical photographs of the released mesh. The second separates the service layers."""

import re, sys
from pathlib import Path
import bpy
from mathutils import Vector

out = Path(sys.argv[sys.argv.index("--") + 1])
out.mkdir(exist_ok=True, parents=True)
scene = bpy.context.scene
existing = list(scene.objects)
scene.render.engine = "CYCLES"
scene.cycles.samples = 24
scene.cycles.use_denoising = True
scene.render.film_transparent = True
scene.render.threads_mode = "FIXED"
scene.render.threads = 8
scene.render.image_settings.color_mode = "RGBA"
scene.world = scene.world or bpy.data.worlds.new("Service studio")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (0.7, 0.75, 0.75, 1)
bg.inputs[1].default_value = 0.53
for i, (p, size, energy) in enumerate(
    [
        ((-55, -65, 105), 52, 42000),
        ((52, -12, 65), 30, 13000),
        ((3, 50, 75), 42, 27000),
        ((20, -15, 8), 28, 3800),
    ]
):
    light = bpy.data.lights.new("Studio " + str(i), "AREA")
    light.shape = "DISK"
    light.size = size
    light.energy = energy
    obj = bpy.data.objects.new(light.name, light)
    scene.collection.objects.link(obj)
    obj.location = p
    obj.rotation_euler = (
        (Vector((0, 0, 40)) - obj.location).to_track_quat("-Z", "Y").to_euler()
    )
cam = bpy.data.cameras.new("Technical camera")
cam.type = "ORTHO"
cam.clip_end = 500
camera = bpy.data.objects.new(cam.name, cam)
scene.collection.objects.link(camera)
scene.camera = camera


def render(name, aim, delta, scale, w, h):
    camera.location = Vector(aim) + Vector(delta)
    camera.rotation_euler = (
        (Vector(aim) - camera.location).to_track_quat("-Z", "Y").to_euler()
    )
    cam.ortho_scale = scale
    scene.render.resolution_x = w
    scene.render.resolution_y = h
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(out / (name + ".png"))
    bpy.ops.render.render(write_still=True)


for o in existing:
    o.hide_render = True
# A single complete drive train. Remove stationary support hardware, and lift the collar +4.50 for inspection.
for o in existing:
    n = o.name
    if n.startswith(
        (
            "Service |",
            "Spindle | 01",
            "Spindle | 02",
            "Spindle | upper idler",
            "Spindle | lower idler",
            "Spindle | upper transverse",
            "Spindle | lower transverse",
        )
    ):
        o.hide_render = False
        if n.startswith("Spindle | 02"):
            o.location.z += 4.50
render("coupling", (-3.0, 0, 30.0), (-65, -102, 80), 47, 1050, 990)
for o in existing:
    if o.name.startswith("Spindle | 02"):
        o.location.z -= 4.50
    o.hide_render = True
board = set(
    o.name
    for o in bpy.data.collections["Integrated controller • board and leads"].all_objects
)
for o in existing:
    n = o.name
    lift = 0
    if n.startswith(
        (
            "Service |",
            "Spindle |",
            "Selected winding /",
            "Terminal ",
            "Sensor • code strip",
            "Cartridge | Removable thumb cap",
            "Cartridge | M1.2 retaining screw",
            "Cartridge | Seat with four-way lead comb",
            "Motor mounting /",
        )
    ):
        o.hide_render = False
    if n.startswith(("Spindle | 05", "Handwheel •")):
        o.hide_render = False
        lift = 34
    elif n.startswith(("Spindle | Wheel load", "Spindle | Wheel M2")):
        lift = 39
    elif n.startswith(
        (
            "Spindle | 07",
            "Spindle | 09",
            "Spindle | upper plate",
            "Spindle | floating",
            "Spindle | Upper bridge M1.4",
        )
    ):
        lift = 22
    elif n.startswith("Spindle | PCB clamp spacer"):
        lift = 15
    elif n in board and (
        re.match(r"^(U|R|C|Q|D|L)\d+ \|", n)
        or n.startswith("Integrated PCB |")
        or n.endswith(" | land")
    ):
        o.hide_render = False
        lift = 10
    if not o.hide_render:
        o.location.z += lift
render("stack", (1, 0, 51), (-64, -155, 68), 89, 900, 1060)
