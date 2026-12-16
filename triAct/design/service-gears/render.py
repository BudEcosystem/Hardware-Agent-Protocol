"""Render the saved transmission in working phasing, and its pinion from the access side."""

from pathlib import Path
import bpy
from mathutils import Vector

R = Path(__file__).resolve().parent / "review"
scene = bpy.context.scene
for obj in scene.objects:
    obj.hide_render = not obj.name.startswith("Service |")
scene.render.engine = "CYCLES"
scene.cycles.samples = 24
scene.cycles.use_denoising = True
if scene.world is None:
    scene.world = bpy.data.worlds.new("Service gear studio")
scene.world.color = (0.33, 0.36, 0.38)
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
bg.inputs[0].default_value = (0.64, 0.71, 0.72, 1)
bg.inputs[1].default_value = 0.85


def light(n, loc, size, power):
    data = bpy.data.lights.new("Gear | " + n, "AREA")
    data.energy = power
    data.shape = "DISK"
    data.size = size
    ob = bpy.data.objects.new(data.name, data)
    scene.collection.objects.link(ob)
    ob.location = loc
    ob.rotation_euler = (
        (Vector((-8, 0, 26)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    )


for n, loc, power, size in [
    ("key", (-28, -35, 70), 7500, 29),
    ("fill", (18, 25, 60), 4800, 21),
    ("rim", (12, -18, 0), 6000, 27),
    ("lower", (-39, 17, 8), 4400, 26),
]:
    light(n, loc, size, power)
cam = bpy.data.cameras.new("Gear inspection")
cam.type = "ORTHO"
cam.clip_end = 300
o = bpy.data.objects.new(cam.name, cam)
scene.collection.objects.link(o)
scene.camera = o
for name, loc, aim, scale, w, h in [
    ("gear-pair", (-26, -36, 60), (-4, 0, 27), 35.0, 1280, 850),
    ("pinion-clamp", (-42, 20, 7), (-15.5, 0, 25.2), 12.2, 1040, 780),
]:
    if name == "pinion-clamp":
        bpy.data.objects[
            "Service | 45T bronze idler with fixed dogs"
        ].hide_render = True
    cam.ortho_scale = scale
    o.location = loc
    o.rotation_euler = (Vector(aim) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x = w
    scene.render.resolution_y = h
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(R / (name + ".png"))
    bpy.ops.render.render(write_still=True)
