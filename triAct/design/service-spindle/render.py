"""Render the same registered Blender geometry with the casing removed and the service layers lifted."""

from pathlib import Path
import re
import sys
import bpy
from mathutils import Vector

scratch = Path(sys.argv[sys.argv.index("--") + 1])
scratch.mkdir(exist_ok=True, parents=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 20
scene.cycles.use_denoising = True
scene.render.threads_mode = "FIXED"
scene.render.threads = 8
scene.render.film_transparent = True
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA"
scene.view_settings.view_transform = "AgX"
if scene.world is None:
    scene.world = bpy.data.worlds.new("Service studio")
scene.world.use_nodes = True
background = scene.world.node_tree.nodes.get("Background")
background.inputs[0].default_value = (0.70, 0.76, 0.78, 1)
background.inputs[1].default_value = 0.70
base_objects = list(scene.objects)
for o in base_objects:
    o.hide_render = True


def light(name, place, size, power):
    spec = bpy.data.lights.new(name, "AREA")
    spec.shape = "DISK"
    spec.size = size
    spec.energy = power
    obj = bpy.data.objects.new(name, spec)
    scene.collection.objects.link(obj)
    obj.location = place
    obj.rotation_euler = (
        (Vector((0, 0, 42)) - obj.location).to_track_quat("-Z", "Y").to_euler()
    )


for row in [
    ("Key", (-52, -69, 110), 61, 34000),
    ("Fill", (54, -18, 63), 42, 14000),
    ("Rim", (-12, 56, 105), 47, 25000),
    ("Low", (15, -22, 6), 29, 4200),
]:
    light(*row)
cam = bpy.data.cameras.new("Service study")
cam.type = "ORTHO"
cam.clip_end = 500
camera = bpy.data.objects.new(cam.name, cam)
scene.collection.objects.link(camera)
scene.camera = camera
board = bpy.data.collections["Integrated controller • board and leads"]
pcb = set(o.name for o in board.all_objects)


def draw(name, aim, direction, scale, w, h):
    camera.location = Vector(aim) + Vector(direction)
    camera.rotation_euler = (
        (Vector(aim) - camera.location).to_track_quat("-Z", "Y").to_euler()
    )
    cam.ortho_scale = scale
    scene.render.resolution_x = w
    scene.render.resolution_y = h
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(scratch / (name + ".png"))
    bpy.ops.render.render(write_still=True)


for o in base_objects:
    n = o.name
    # Cutaway of transmission. Upper hardware and frame removed to expose the shaft, fork and wheel.
    if n.startswith(
        (
            "Service |",
            "Selected winding / variable shaft",
            "Cartridge | Removable thumb cap",
            "Cartridge | M1.2 retaining screw",
            "Spindle | 01",
            "Spindle | 02",
            "Spindle | 03",
            "Spindle | 04",
            "Spindle | 10",
            "Spindle | lower transverse",
            "Spindle | upper transverse",
            "Spindle | lower idler",
            "Spindle | upper idler",
            "Spindle | locating",
            "Sensor • code strip",
        )
    ):
        o.hide_render = False
draw("working", (-0.5, 0, 31), (-68, -112, 72), 61, 970, 870)
for o in base_objects:
    n = o.name
    dz = 0
    visible = False
    if n.startswith(
        (
            "Service |",
            "Spindle |",
            "Selected winding /",
            "Terminal ",
            "Sensor • code strip",
            "Cartridge | M1.2 retaining screw",
            "Cartridge | Removable thumb cap",
            "Motor mounting /",
        )
    ):
        visible = True
    if n.startswith(("Spindle | 05", "Handwheel •")):
        visible = True
        dz = 39
    elif n.startswith(("Spindle | Wheel load", "Spindle | Wheel M2")):
        dz = 45
    elif n.startswith(
        (
            "Spindle | 07",
            "Spindle | 09",
            "Spindle | upper plate",
            "Spindle | floating",
            "Spindle | Upper bridge M1.4",
        )
    ):
        dz = 26
    elif n.startswith("Spindle | PCB clamp spacer"):
        dz = 19
    elif n in pcb and (
        re.match(r"^(U|R|C|Q|D|L)\d+ \|", n)
        or n.startswith("Integrated PCB |")
        or n.endswith(" | land")
    ):
        visible = True
        dz = 13
    elif n == "Cartridge | Seat with four-way lead comb":
        visible = True
    o.hide_render = not visible
    if visible and dz:
        o.location.z += dz
draw("layers", (1.2, 0, 53.7), (-58, -151, 66), 92, 870, 1090)
