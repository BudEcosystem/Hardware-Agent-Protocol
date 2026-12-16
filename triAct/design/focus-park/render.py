"""Render the independent contact at the centre of its measured mechanical island."""

import importlib.util
from pathlib import Path
import bpy
from mathutils import Vector
import numpy as np

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "refcheck", HERE.parent / "focus-reference/verify.py"
)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
scene = bpy.data.scenes[v.SCENE]
bpy.context.window.scene = scene
parts = v.capture(scene)
view = bpy.data.scenes.new("Park switch section")
bpy.context.window.scene = view
for p in parts:
    n = p["name"]
    if not p["family"]:
        continue
    raw = p["v"].copy()
    pk = n.startswith("PK |")
    if p["family"] == "moving":
        raw[:, 2] -= 2.85
    if n == "PK | park plunger":
        face = raw[:, 1].max()
        raw[np.abs(raw[:, 1] - face) < 1e-4, 1] = -7.6
    m = bpy.data.meshes.new(n)
    m.from_pydata(raw.tolist(), [], p["f"].tolist())
    m.update()
    o = bpy.data.objects.new("Mesh " + n, m)
    view.collection.objects.link(o)
    if pk:
        rgb = (
            (0.91, 0.42, 0.12)
            if "D2F" in n
            else ((0.14, 0.55, 0.45) if "plunger" in n else (0.64, 0.65, 0.64))
        )
    elif "clamp and twin" in n:
        rgb = (0.64, 0.61, 0.48)
    elif "gearbox right" in n:
        rgb = (0.28, 0.36, 0.34)
    elif "TCST" in n or "D2F" in n:
        rgb = (0.12, 0.15, 0.16)
    else:
        rgb = (0.43, 0.45, 0.44)
    o.color = (*rgb, 1)
c = bpy.data.cameras.new("Park assembly detail")
camera = bpy.data.objects.new("Camera", c)
view.collection.objects.link(camera)
target = Vector((41.0, -3.5, 115.0))
camera.location = target + Vector((-82, -115, 41))
camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
c.type = "ORTHO"
c.ortho_scale = 59
c.clip_end = 1500
view.camera = camera
view.render.engine = "BLENDER_WORKBENCH"
view.display.shading.color_type = "OBJECT"
view.display.shading.show_cavity = True
view.display.shading.cavity_type = "WORLD"
view.display.shading.show_shadows = True
view.render.resolution_x = 950
view.render.resolution_y = 760
view.render.resolution_percentage = 100
view.render.film_transparent = True
view.render.filepath = str(HERE / "review/detail.png")
bpy.ops.render.render(write_still=True)
