"""Install the reusable foot and plate in the original six-axis Blender scene."""

import json
from pathlib import Path

import bpy
import numpy as np

post = Path(__file__).resolve().parent / "generated/post-mount"
out = post / "chd-25/foundation"
cad = json.loads((out / "cad-fit.json").read_bytes())
bpy.ops.wm.open_mainfile(filepath=str(post / "chd-25/arm.blend"))
scene = bpy.context.scene
collection = bpy.data.collections.new("Keyed foundation")
scene.collection.children.link(collection)
with np.load(post / "chd-20/foundation/installation-mesh.npz") as data:
    for name, part in cad["stationary_parts"].items():
        v = data[name + " v"] * 0.001
        f = data[name + " f"]
        # Signed tetrahedra independently register the mesh against the CAD references.
        a, b, c = v[f].transpose(1, 0, 2)
        signed = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6
        center = np.sum(signed[:, None] * (a + b + c), axis=0) / (4 * signed.sum())
        assert np.linalg.norm(1000 * center - part["center_mm"]) < 0.01
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(v.tolist(), [], f.tolist())
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        collection.objects.link(obj)
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (
            (0.21, 0.31, 0.36, 1) if name == "Support plate" else (0.45, 0.51, 0.53, 1)
        )
        mesh.materials.append(mat)
blend = out / "six-axis-on-base.blend"
scene.render.filepath = "//six-axis-on-base.png"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(blend))
bpy.ops.wm.open_mainfile(filepath=str(blend))
assert len([o for o in bpy.context.scene.objects if o.type == "MESH"]) == 313
bpy.ops.render.render(write_still=True)
