"""Put the registered STEP-derived rotation assembly into a native pod sibling."""

import argparse, hashlib, json, math, sys
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector

P = Path(__file__).resolve().parent
D = P.parent
ap = argparse.ArgumentParser()
ap.add_argument(
    "--source", type=Path, default=D / "service-gears/review/gear-cartridge.blend"
)
ap.add_argument("--out", type=Path, default=P / "review/Service-cartridge.blend")
ap.add_argument("--solids", type=Path, required=True)
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
bpy.ops.wm.open_mainfile(filepath=str(args.source.resolve()))
s = bpy.context.scene
s.collection["Spindle donor SHA256"] = sha(args.source)
s.collection["Spindle donor"] = args.source.name
removed = []
for o in list(s.objects):
    if o.name.startswith(
        (
            "Output bearing •",
            "Output • headed",
            "Output • positive drive",
            "Output • flange",
            "Output • handwheel key",
            "Cradle • upper bearing",
            "Cradle • bearing seat",
            "Cradle • front register",
            "Handwheel • broached hub",
            "Handwheel • undercut rim",
            "Handwheel • 72 finger flutes",
            "Handwheel • dished face",
            "Handwheel • diamond cut edge",
            "Handwheel • fine face trace",
            "Cartridge | Reflective head carrier",
            "Read head 1 |",
            "Read head 2 |",
            "Cartridge | Machined D shaft",
            "Cartridge | Selector fork and tongue",
            "Cartridge | One-piece sliding dog collar",
            "Sensor • encoder wheel",
        )
    ):
        removed.append(o.name)
        bpy.data.objects.remove(o, do_unlink=True)
s.collection["Spindle replaced"] = json.dumps(removed)
for name, y in [("Handwheel • wordmark", 4.45), ("Handwheel • designation", -4.45)]:
    o = bpy.data.objects.get(name)
    if o:
        o.location.y = y
floor = bpy.data.objects["Cartridge | Seat with four-way lead comb"]


def cut(x, y, z0, z1, r0, r1, reason):
    bpy.ops.mesh.primitive_cone_add(
        vertices=128,
        radius1=r0,
        radius2=r1,
        depth=z1 - z0,
        location=(x, y, (z0 + z1) / 2),
    )
    tool = bpy.context.object
    mod = floor.modifiers.new(reason, "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.solver = "EXACT"
    mod.object = tool
    bpy.context.view_layer.objects.active = floor
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(tool, do_unlink=True)


cut(0, 0, 19.00, 21.36, 9.000, 9.000, "Ream locating pilot")
board_source = D.parent / "electronics/pod-internal/review/Integrated-pod.blend"
s.collection["Active PCB donor SHA256"] = sha(board_source)
jack = "Cable port • recessed insulator"
bpy.data.objects.remove(bpy.data.objects[jack], do_unlink=True)
with bpy.data.libraries.load(str(board_source.resolve()), link=False) as (source, dest):
    dest.collections = ["Integrated controller • board and leads"]
    dest.objects = [jack]
s.collection.children.link(dest.collections[0])
s.collection.objects.link(dest.objects[0])
for i, (x, y) in enumerate([(4.6044, -14.1707), (9.9700, -11.0729), (-4.0, 17.0)]):
    if i < 2:
        cut(
            x,
            y,
            21.3501,
            40.0,
            1.78,
            1.78,
            "Replace bonded readhead boss with a precision service tower",
        )
    cut(x, y, 19.3, 21.37, 1.09, 1.09, "2.18 fixing clearance")
    cut(x, y, 19.54, 20.57, 1.98, 0.95, "90 degree underside countersink")
col = bpy.data.collections.new("Service spindle and bridges")
s.collection.children.link(col)
colors = {
    "steel": (0.47, 0.50, 0.54, 0.85),
    "al": (0.55, 0.58, 0.57, 0.70),
    "bronze": (0.57, 0.30, 0.12, 0.77),
    "shield": (0.20, 0.23, 0.25, 0.78),
    "black": (0.053, 0.079, 0.086, 0.6),
}
mats = {}
for k, c in colors.items():
    m = bpy.data.materials.new("Service spindle / " + k)
    m.use_nodes = True
    bs = m.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = (*c[:3], 1)
    bs.inputs["Metallic"].default_value = c[3]
    bs.inputs["Roughness"].default_value = 0.34
    m.diffuse_color = (*c[:3], 1)
    mats[k] = m
pack = np.load(args.solids / "parts.npz")
rec = json.loads((args.solids / "parts.json").read_text())
for key, row in rec.items():
    verts = pack[key + "v"].tolist()
    faces = pack[key + "f"].tolist()
    m = bpy.data.meshes.new(row["name"])
    m.from_pydata(verts, [], faces)
    m.update()
    o = bpy.data.objects.new("Spindle | " + row["name"], m)
    col.objects.link(o)
    m.materials.append(mats[row["color"]])
    o["mechanism"] = row["group"]
s.collection["Spindle data SHA256"] = sha(P / "review/cad-check.json")
s.render.threads_mode = "FIXED"
s.render.threads = 6
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(args.out.resolve()), compress=True)
