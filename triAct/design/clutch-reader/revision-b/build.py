"""Patch only the one shared shop fork; even the separate bench/scrub instances retain their animation."""

from pathlib import Path
import hashlib
import numpy as np
import bpy

P = Path(__file__).resolve().parent
A = P.parent


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


base = A / "review/Clutch-reader.blend"
assert sha(base) == "2b69572eade843ad2f82ac0b06a00f0939673e28d6009ce5ff9ec80b899861f9"
bpy.ops.wm.open_mainfile(filepath=str(base))
mesh = np.load(P / "cad/fork.npz")
objects = [o for o in bpy.data.objects if o.get("pickup_part") == "CR01"]
assert len(objects) == 2 and len({o.data for o in objects}) == 1
old = objects[0].data
m = bpy.data.meshes.new("CR01B | match-ground jaws and optical vane")
m.from_pydata(mesh["nominalv"].tolist(), [], mesh["nominalf"].tolist())
m.update()
for mat in old.materials:
    m.materials.append(mat)
for o in objects:
    o.data = m
    o["pickup_revision"] = "CR01B"
    o["pair_ground_jaw_offset_mm"] = 0.010
bpy.data.meshes.remove(old)
for s in bpy.data.scenes:
    s["clutch_reader_fork_revision"] = "CR01B"
    s["clutch_reader_assembly_source_sha256"] = sha(base)
scene = bpy.data.scenes["Clutch pickup | bench detail"]
bpy.context.window.scene = scene
scene.frame_set(1)
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(
    filepath=str(P / "review/Clutch-reader-B.blend"), compress=True
)
