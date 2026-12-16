"""Append only the independently certified objective assembly to a docked/cabled source."""

import argparse, hashlib, sys, json
from pathlib import Path
import bpy
import numpy as np

P = Path(__file__).resolve().parent
D = P.parent
SHA = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
ap = argparse.ArgumentParser()
ap.add_argument("source", type=Path)
ap.add_argument("--output", type=Path, default=P / "review/Field-workstation.blend")
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
kit = D / "objective-reader/review/Objective-reader.blend"
assert (
    SHA(kit)
    == json.loads((D / "objective-reader/review/optical-sweep.json").read_text())[
        "blend_sha256"
    ]
)
bpy.ops.wm.open_mainfile(filepath=str(args.source.resolve()))
s = bpy.context.scene
s.frame_set(350)
bpy.context.preferences.filepaths.save_version = 0
group = "Objective reader • independent barrel and detent"
assert not bpy.data.collections.get(group)
hanger = bpy.data.objects["Turret • pulley hanger"]
assert bpy.data.collections.get("Reader dock • fixed receiver")
assert any(o.name.startswith("Stand lead | ") for o in bpy.data.objects), "missing HD44"
assert bpy.data.collections.get("EXT field umbilical"), "missing EXT"
receipt = json.loads((D / "loader-umbilical/review/merge.json").read_text())
assert SHA(args.source) == receipt["output_sha256"], (
    "cabled source does not match released merge"
)
with bpy.data.libraries.load(str(kit), link=False) as (avail, out):
    out.collections = [group]
    out.objects = ["Turret • pulley hanger", "Camera | Independent objective reader"]
newgroup = out.collections[0]
drilled, cam = out.objects
assert np.allclose(np.array(hanger.matrix_basis), np.array(drilled.matrix_basis)), (
    hanger.name,
    drilled.name,
    hanger.matrix_basis,
    drilled.matrix_basis,
)
s.collection.children.link(newgroup)
s.collection.objects.link(cam)
# Only substitute the relieved resident hanger geometry; preserve its datablock users,
# object identity, hierarchy, pose and every existing moving/registration control.
hanger.data = drilled.data
bpy.data.objects.remove(drilled, do_unlink=True)
s.collection["Combined cabled source"] = SHA(args.source)
s.collection["Objective-reader source"] = SHA(kit)
s.collection["Combined cabled file"] = args.source.name
s.name = "Cabled Gemko field workstation"
# Source camera selection may be a cable service detail. Give the user the complete scene first.
views = [o for o in s.objects if o.type == "CAMERA"]
print("CAMERAS", [(o.name, o.data.type, o.data.ortho_scale) for o in views], flush=True)
wide = [c for c in views if c.data.type == "ORTHO" and c.data.ortho_scale > 650]
if wide:
    preferred = [c for c in wide if "workstation" in c.name.lower()]
    s.camera = (preferred or wide)[0]
assert s.camera
from mathutils import Vector
from importlib.util import module_from_spec, spec_from_file_location

helper = spec_from_file_location(
    "field_mesh_inventory", D / "dry-workstation/verify.py"
)
dry = module_from_spec(helper)
helper.loader.exec_module(dry)
basecam = s.camera
widecam = basecam.copy()
widecam.data = basecam.data.copy()
widecam.name = "Field | complete cabled workstation"
s.collection.objects.link(widecam)
bpy.context.view_layer.update()
inverse = np.array(widecam.matrix_world.inverted())
lo = np.full(2, np.inf)
hi = np.full(2, -np.inf)
for part in dry.gathered():
    uv = part["v"] @ inverse[:2, :3].T + inverse[:2, 3]
    lo = np.minimum(lo, uv.min(0))
    hi = np.maximum(hi, uv.max(0))
mid = (lo + hi) / 2
aspect = 1.60
widecam.location += widecam.matrix_world.to_3x3() @ Vector((mid[0], mid[1], 0))
widecam.data.ortho_scale = float(max(hi[0] - lo[0], (hi[1] - lo[1]) * aspect) * 1.09)
s.camera = widecam
s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage = (
    1600,
    1000,
    100,
)
s.collection["complete_camera_relative_margin"] = 0.09
bpy.ops.wm.save_as_mainfile(filepath=str(args.output.resolve()), compress=True)
