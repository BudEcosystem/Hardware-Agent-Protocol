"""Compose strict part replacements in a sibling of the released complete cartridge."""

import hashlib, json, sys
from pathlib import Path
import bpy
import numpy as np

P = Path(__file__).resolve().parent


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


base = P.parent / "service-spindle/review/Service-cartridge.blend"
assert sha(base) == "50bb8a45c2a70e66048ae2fddd86248274cac23493f1d91a2b93dea49a7ac6b4"
scratch = Path(sys.argv[sys.argv.index("--") + 1])
bpy.ops.wm.open_mainfile(filepath=str(base))
scene = bpy.context.scene
parts = json.loads((P / "review/cad.json").read_text())["part_map"]
meshes = np.load(scratch / "solids.npz")
for name, row in parts.items():
    obj = bpy.data.objects["Spindle | " + name]
    if row["changed"]:
        old = obj.data
        mat = list(old.materials)
        m = bpy.data.meshes.new(name + " / revised")
        i = str(row["key"])
        m.from_pydata(meshes[i + "v"].tolist(), [], meshes[i + "f"].tolist())
        m.update()
        for color in mat:
            m.materials.append(color)
        obj.data = m
        if not old.users:
            bpy.data.meshes.remove(old)
    elif row["delta_z"]:
        obj.location.z += row["delta_z"]
cups = P.parent / "review/TriAct.blend"
with bpy.data.libraries.load(str(cups), link=False) as (available, new):
    new.collections = ["Cup.Small", "Cup.Coarse"]
for c in new.collections:
    c.use_fake_user = True
scene.collection["Fit source SHA256"] = sha(base)
scene.collection["Alternate cups source SHA256"] = sha(cups)
scene.collection["Fit CAD SHA256"] = sha(P / "review/cad.json")
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(
    filepath=str(P / "review/Low-play-cartridge.blend"), compress=True
)
