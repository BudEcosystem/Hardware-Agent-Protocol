"""Replace the two original tooth bodies, their separate fixed dogs/sleeve, and example clamp."""

import argparse
from hashlib import sha256
from pathlib import Path
import sys
import bpy

HERE = Path(__file__).resolve().parent
R = HERE / "review"
p = argparse.ArgumentParser()
p.add_argument(
    "--source",
    type=Path,
    default=HERE.parent / "motor-cartridge/review/PM15S-cartridge.blend",
)
p.add_argument("--out", type=Path, default=R / "gear-cartridge.blend")
args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
bpy.ops.wm.open_mainfile(filepath=str(args.source.resolve()))
col = bpy.data.collections.new("Service | metal gear pair")
bpy.context.scene.collection.children.link(col)
col["parent_sha256"] = sha256(args.source.read_bytes()).hexdigest()
old = [
    "17T pinion, shaft fit coupon",
    "Gear • 45T driven idler",
    "Clutch • free-running gear sleeve",
    "Cartridge | Split pinion hub",
    "Cartridge | Pinion pinch screw",
    *(
        o.name
        for o in bpy.data.objects
        if o.name.startswith("Clutch • fixed drive dog")
    ),
]
assert len(old) == 8
for n in old:
    bpy.data.objects.remove(bpy.data.objects[n], do_unlink=True)


def material(name, rgb, metal):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*rgb, 1)
    m.use_nodes = True
    b = m.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = m.diffuse_color
    b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = 0.31
    return m


for file, name, dx, mat in [
    (
        "17T-pinion",
        "Service | 17T steel split pinion",
        -15.5,
        material("Gear | PH stainless steel", (0.34, 0.38, 0.40), 0.83),
    ),
    (
        "45T-idler",
        "Service | 45T bronze idler with fixed dogs",
        0.0,
        material("Gear | bearing bronze", (0.52, 0.28, 0.105), 0.78),
    ),
    (
        "DIN84-M1.2x4",
        "Service | DIN84 M1.2 x 4",
        -15.5,
        material("Gear | slotted stainless fastener", (0.53, 0.53, 0.55), 0.87),
    ),
]:
    bpy.ops.wm.stl_import(
        filepath=str(R / (file + ".stl")), global_scale=1, forward_axis="Y", up_axis="Z"
    )
    o = bpy.context.selected_objects[0]
    for c in list(o.users_collection):
        c.objects.unlink(o)
    col.objects.link(o)
    o.name = name
    o.location.x += dx
    o.data.materials.append(mat)
    o["step_sha256"] = sha256((R / (file + ".step")).read_bytes()).hexdigest()
    o["service_gear_file"] = file
    for f in o.data.polygons:
        f.use_smooth = False
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(args.out.resolve()), compress=True)
