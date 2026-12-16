"""Add the five fitted pickup solids to the mounted six-axis Blender scene."""

from pathlib import Path
import bpy
import numpy as np

base = Path(__file__).resolve().parent / "generated/post-mount/chd-25"
out = base / "pickup"
bpy.ops.wm.open_mainfile(filepath=str(base / "foundation/six-axis-on-base.blend"))
scene = bpy.context.scene
with np.load(out / "pickup-mesh.npz") as src:
    meshes = {}
    for key in src.files:
        if not key.endswith(" v"):
            continue
        n = key[:-2]
        mesh = bpy.data.meshes.new(n)
        mesh.from_pydata((src[key] * 0.001).tolist(), [], src[n + " f"].tolist())
        mesh.update()
        ob = bpy.data.objects.new(n, mesh)
        scene.collection.objects.link(ob)
        mat = bpy.data.materials.new(n)
        mat.diffuse_color = (
            (0.45, 0.49, 0.50, 1) if n == "Terminal socket" else (0.17, 0.16, 0.14, 1)
        )
        ob.data.materials.append(mat)
        meshes[n] = ob
scene.camera.data.ortho_scale *= 1.13
scene.render.filepath = "//six-axis-with-pickup.png"
bpy.context.preferences.filepaths.save_version = 0
scene_file = out / "six-axis-with-pickup.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(scene_file))
bpy.ops.wm.open_mainfile(filepath=str(scene_file))
scene = bpy.context.scene
assert len([o for o in scene.objects if o.type == "MESH"]) == 318
bpy.ops.render.render(write_still=True)
