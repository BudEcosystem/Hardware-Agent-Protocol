"""Photograph the physical routing and its two terminations from the installed native geometry."""

from pathlib import Path
import sys

import bpy
from mathutils import Vector

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import build

build.pose(0)
build.height(0)
scene = bpy.data.scenes.new("AX07 transmission detail")
for obj in list(bpy.data.collections[build.COL].all_objects) + [
    bpy.data.objects[n]
    for n in (
        "Aperture lever tip",
        "Aperture iris lever",
        "Abbe condenser",
        "Condenser carrier",
        "Condenser top lens",
        "Rear strap pad • iris",
    )
]:
    scene.collection.objects.link(obj)
bpy.context.window.scene = scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 20
scene.cycles.use_denoising = True
scene.render.resolution_x = 960
scene.render.resolution_y = 720
scene.render.resolution_percentage = 100
scene.render.image_settings.color_mode = "RGB"
scene.world = bpy.data.worlds.new("Neutral iris field")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (0.83, 0.88, 0.90, 1)
bg.inputs[1].default_value = 0.7


def photograph(name, target, position, scale):
    point = Vector(target)
    cam = bpy.data.cameras.new(name)
    cam.type = "ORTHO"
    cam.ortho_scale = scale
    camera = bpy.data.objects.new(name, cam)
    scene.collection.objects.link(camera)
    camera.location = position
    camera.rotation_euler = (
        (point - camera.location).to_track_quat("-Z", "Y").to_euler()
    )
    scene.camera = camera
    lights = []
    for j, (offset, size, power) in enumerate(
        [
            ((-60, -45, 65), 65, 53000),
            ((48, 32, 48), 52, 41000),
            ((-10, 55, -20), 46, 24000),
        ]
    ):
        data = bpy.data.lights.new(f"{name} area {j}", "AREA")
        data.size = size
        data.energy = power
        data.shape = "DISK"
        light = bpy.data.objects.new(data.name, data)
        scene.collection.objects.link(light)
        light.location = point + Vector(offset)
        light.rotation_euler = (
            (point - light.location).to_track_quat("-Z", "Y").to_euler()
        )
        lights.append(light)
    scene.render.filepath = str(P / "review" / f"{name}.png")
    bpy.ops.render.render(write_still=True)
    for obj in lights + [camera]:
        bpy.data.objects.remove(obj, do_unlink=True)


photograph("Rear crank and guide", (-47, 77, 139), (-125, 43, 180), 76)
photograph("Condenser aperture drive", (15, -31, 111), (88, -48, 88), 68)
