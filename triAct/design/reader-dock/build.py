"""Install a removable optical frame on the existing right upright of the left loader."""

from pathlib import Path
import hashlib
import math
import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
BASE = HERE.parent / "dry-workstation/review/Dry-workstation.blend"
EXPECTED = "8516115e488be376bc8aa5d54e44b4d8d89bb9b866f492d20586c56b55689ace"
assert hashlib.sha256(BASE.read_bytes()).hexdigest() == EXPECTED
bpy.ops.wm.open_mainfile(filepath=str(BASE))
scene = bpy.context.scene
scene.name = "Loader-mounted slide reader"
scene.frame_set(350)
station = bpy.data.collections["Fixed slide identity station"]
retained = [
    ob for ob in station.objects if ob.name.startswith("Reader |") and ob.type == "MESH"
]
old = {"Reader | removable bench foot", "Reader | fixed mast", "Reader | cantilever"}
for ob in retained:
    if ob.name in old:
        bpy.data.objects.remove(ob, do_unlink=True)
fixed = bpy.data.collections.new("Reader dock • fixed receiver")
portable = bpy.data.collections.new("Reader dock • removable frame")
scene.collection.children.link(fixed)
scene.collection.children.link(portable)
root = bpy.data.objects.new("Dock | removable frame origin", None)
portable.objects.link(root)
for ob in station.objects:
    if ob.name.startswith("Reader |") or ob.name == "Camera | Slide label":
        assert ob.parent is None, ob.name
        ob.parent = root


def mat(name, color, metal):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    m.use_nodes = True
    bs = m.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = (*color, 1)
    bs.inputs["Metallic"].default_value = metal
    bs.inputs["Roughness"].default_value = 0.34
    return m


alloy = mat("Dock | satin anodized aluminium", (0.24, 0.34, 0.36), 0.65)
graphite = mat("Dock | black machined datum", (0.055, 0.07, 0.076), 0.63)
nickel = mat("Dock | ground steel", (0.42, 0.46, 0.47), 0.86)
teal = mat("Dock | thumb control", (0.11, 0.34, 0.32), 0.35)


def keep(q, n, group, m):
    for c in list(q.users_collection):
        c.objects.unlink(q)
    group.objects.link(q)
    q.name = "Dock | " + n
    if group == portable:
        q.parent = root
    q.data.materials.append(m)
    return q


def box(n, lo, hi, g=fixed, m=alloy):
    a, b = Vector(lo), Vector(hi)
    bpy.ops.mesh.primitive_cube_add(size=1, location=(a + b) / 2)
    o = bpy.context.object
    o.dimensions = b - a
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return keep(o, n, g, m)


def cylinder(n, a, b, r, g=fixed, m=nickel, r2=None, sides=48):
    a, b = Vector(a), Vector(b)
    bpy.ops.mesh.primitive_cone_add(
        vertices=sides,
        radius1=r,
        radius2=r if r2 is None else r2,
        depth=(b - a).length,
        location=(a + b) / 2,
    )
    o = bpy.context.object
    o.rotation_euler = (b - a).to_track_quat("Z", "Y").to_euler()
    return keep(o, n, g, m)


def boolean(o, bit, op):
    bpy.context.view_layer.objects.active = o
    mod = o.modifiers.new("Machined solid", "BOOLEAN")
    mod.operation = op
    mod.solver = "EXACT"
    mod.object = bit
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(bit, do_unlink=True)


def cut(o, bit):
    boolean(o, bit, "DIFFERENCE")


def union(o, bit):
    boolean(o, bit, "UNION")


def vertical(n, x, y, lo, hi, r, g=fixed, m=nickel, **kwargs):
    return cylinder(n, (x, y, lo), (x, y, hi), r, g, m, **kwargs)


def drilled(o, x, y, z0, z1, r):
    cut(o, vertical("bore", x, y, z0, z1, r))


# Two clamp halves seat on the original cast foot. The left half carries
# the locating shelf; the upper stage and transfer structures are untouched.
shoe = box("fixed shoe and saddle", (-160, -94, 24), (-140.65, -52, 49))
union(shoe, box("shelf stock", (-213, -106, 25.5), (-151, -41, 32)))
cap = box("split clamp cheek", (-139.35, -94, 24), (-119, -52, 49))
cut(
    shoe,
    box(
        "clear upper saddle for portable plate and rail",
        (-216, -94.1, 32),
        (-154.8, -51.9, 55),
    ),
)
for half in (shoe, cap):
    cut(half, box("post pocket", (-154, -84.72, 20), (-126, -61.50, 55)))
    cut(
        half,
        box("front datum-strip relief", (-143.45, -85.60, 31.5), (-136.55, -84.5, 55)),
    )
for y in (-90, -56):
    cut(cap, cylinder("M4 clearance", (-140.0, y, 40), (-118, y, 40), 2.25))
    cut(shoe, cylinder("M4 tap drill", (-155, y, 40), (-140, y, 40), 1.65))
    cylinder("M4 permanent clamp screw", (-152.0, y, 40), (-119, y, 40), 1.98)
    cylinder("M4 clamp head", (-119, y, 40), (-115, y, 40), 3.5)
# Three machined pads define the seating plane. Ground round / diamond pins
# remove translation and yaw while allowing the mating pitch to vary.
for i, (x, y) in enumerate(((-207, -100), (-160, -94), (-197, -47)), 1):
    union(shoe, vertical("raised seat " + str(i), x, y, 31.8, 36, 3.1))
pin_x = -189
for i, y in enumerate((-99, -48), 1):
    drilled(shoe, pin_x, y, 25.3, 32.5, 2)
    post = vertical(
        "round locating pin" if i == 1 else "diamond locating pin",
        pin_x,
        y,
        26,
        41.4,
        1.9995,
    )
    tip = vertical("tapered entry", pin_x, y, 41.38, 42.4, 1.9995, r2=1.57)
    union(post, tip)
    if i == 2:
        for sign in (-1, 1):
            y0 = y + 1.80 if sign > 0 else y - 4
            y1 = y + 4 if sign > 0 else y - 1.80
            cut(post, box("diamond relief", (pin_x - 4, y0, 32), (pin_x + 4, y1, 43)))
plate = box(
    "removable locating plate", (-213, -106, 36), (-155, -41, 45), portable, graphite
)
for y in (-99, -48):
    drilled(plate, pin_x, y, 35, 46, 2.00325)
    cut(plate, vertical("lead-in", pin_x, y, 35.95, 36.55, 2.61, r2=2.00325))
screw_x, screw_y = -200, -73
drilled(shoe, screw_x, screw_y, 25, 33, 2.1)
drilled(plate, screw_x, screw_y, 35, 46, 2.1)
drilled(plate, screw_x, screw_y, 35, 42, 2.85)
# A two-turn tapped top retainer and reduced captive neck let the eight-mm
# working thread fully clear the bottom shoe before the frame is lifted.
knob = vertical(
    "captive M5 knob spindle", screw_x, screw_y, 25, 32, 2.48, portable, nickel
)
union(knob, vertical("neck", screw_x, screw_y, 31.9, 45.5, 1.85, portable, nickel))
union(
    knob, vertical("knob bearing boss", screw_x, screw_y, 45, 48, 4.5, portable, nickel)
)
head = vertical(
    "knurled M5 thumb knob", screw_x, screw_y, 48, 57.5, 10, portable, teal, sides=60
)
for i in range(18):
    a = i * 2 * math.pi / 18
    cut(
        head,
        vertical(
            "knurl",
            screw_x + 10.05 * math.cos(a),
            screw_y + 10.05 * math.sin(a),
            47.8,
            58,
            0.58,
        ),
    )


# Actual hollow 25 x 25 x 2.0 stock. Butt joints take continuous corner welds.
def tube_y(n, ya, yb, zc):
    o = box(n, (-182.5, ya, zc - 12.5), (-157.5, yb, zc + 12.5), portable)
    cut(o, box("tube ID", (-180.5, ya - 1, zc - 10.5), (-159.5, yb + 1, zc + 10.5)))
    return o


bottom = tube_y("lower square tube", -203.5, -43, 57.5)
upright = box(
    "vertical square tube", (-182.5, -203.5, 70), (-157.5, -178.5, 261.5), portable
)
cut(upright, box("tube ID", (-180.5, -201.5, 69), (-159.5, -180.5, 262.5)))
upper = tube_y("upper square tube", -203.5, -150, 274)
# Machined head block and steel cross-pin secure the existing camera stub.
# A matching cross-bore is supplied in the transferred stub on this sibling.
p0 = Vector((-162, -142, 274))
stem = bpy.data.objects["Reader | camera positioning stem"]
d = (stem.rotation_euler.to_matrix() @ Vector((0, 0, 1))).normalized()
top = box(
    "head block and bored socket",
    (-182.5, -150, 261.5),
    (-149, -137.6, 286.5),
    portable,
)
union(top, cylinder("socket blank", p0 - 1.4 * d, p0 + 10 * d, 8.4, portable))
cut(top, cylinder("10.5 stem bore", p0 - 0.10 * d, p0 + 25 * d, 5.25))
a = p0 + 5 * d
axis = d.cross(Vector((0, 0, 1))).normalized()
for q in (stem, top):
    cut(q, cylinder("cross pin reamer", a - 35 * axis, a + 35 * axis, 1.51))
cylinder("captured steel cross pin", a - 8.0 * axis, a + 8.0 * axis, 1.5, portable)
scene.collection["reader_dock_source_sha256"] = EXPECTED
scene.camera = bpy.data.objects["Dry workstation overview"]
scene.render.filepath = "//"
OUT.mkdir(exist_ok=True)
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "Reader-dock.blend"), compress=True)
print("Dock mounted to original R4 bridge", flush=True)
