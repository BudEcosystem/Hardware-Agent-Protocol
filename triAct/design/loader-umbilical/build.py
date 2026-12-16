"""Build the independently serviceable EXT lead on a copy of the frozen dry workstation."""

from pathlib import Path
import hashlib
import math
import sys
import bpy
import numpy as np
from mathutils import Vector, Matrix

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from layout import TRAY, U, N, Z, ORIGIN, PINS, xyz, route, WIRE_OD, rounded, tray_line, wago_branch

BASE = HERE.parent / "dry-workstation/review/Dry-workstation.blend"
SHA = "8516115e488be376bc8aa5d54e44b4d8d89bb9b866f492d20586c56b55689ace"
OUT = HERE / "review"
assert hashlib.sha256(BASE.read_bytes()).hexdigest() == SHA
bpy.ops.wm.open_mainfile(filepath=str(BASE))
scene = bpy.context.scene
scene.frame_set(1)
scene.name = "Dry workstation with EXT service lead"
old = [
    o
    for o in bpy.data.objects
    if o.name.startswith("EXT |")
    or o.name
    in (
        "Local controller • link receptacle",
        "Local controller • keyed plug",
        "Local controller • moulded boot",
        "Local port marking",
    )
]
assert len(old) >= 13
for o in old:
    bpy.data.objects.remove(o, do_unlink=True)

root = bpy.data.collections.new("EXT field umbilical")
scene.collection.children.link(root)


def collection(name):
    c = bpy.data.collections.new(name)
    root.children.link(c)
    return c


groups = {
    k: collection("EXT · " + k)
    for k in (
        "Hub socket",
        "Hub male plug",
        "Tray inlet",
        "Tray female plug",
        "Tray mounting kit",
        "Terminations",
        "Field cable",
    )
}


def mat(name, rgb, metal=0):
    m = bpy.data.materials.new("EXT · " + name)
    m.diffuse_color = (*rgb, 1)
    m.use_nodes = True
    bs = m.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = (*rgb, 1)
    bs.inputs["Metallic"].default_value = metal
    bs.inputs["Roughness"].default_value = 0.34
    return m


steel = mat("Nickel", (0.42, 0.46, 0.45), 0.78)
black = mat("Insulator", (0.025, 0.032, 0.030))
ringmat = mat("Coupling", (0.20, 0.25, 0.24), 0.65)
pewter = mat("Tray", (0.39, 0.43, 0.39), 0.5)
jacket = mat("Data jacket", (0.105, 0.165, 0.157))
silver = mat("Silver contacts", (0.72, 0.69, 0.52), 0.79)
wirem = [
    mat("Wire " + n, c)
    for n, c in [
        ("HK red", (0.65, 0.06, 0.04)),
        ("HRET grey", (0.27, 0.28, 0.28)),
        ("P green", (0.11, 0.38, 0.16)),
        ("N yellow", (0.66, 0.49, 0.07)),
        ("MOT orange", (0.65, 0.20, 0.05)),
        ("MRET black", (0.045, 0.055, 0.06)),
    ]
]


def add(o, g, n, m):
    for c in list(o.users_collection):
        c.objects.unlink(o)
    g.objects.link(o)
    o.name = "EXT " + n
    if m:
        o.data.materials.append(m)
    return o


def obj(g, n, v, f, m):
    mesh = bpy.data.meshes.new(n)
    mesh.from_pydata(v, [], f)
    mesh.update()
    return add(bpy.data.objects.new(n, mesh), g, n, m)


def rod(g, n, a, b, r, m, seg=40):
    a, b = Vector(a), Vector(b)
    delta = b - a
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=seg, radius=r, depth=delta.length, location=(a + b) * 0.5
    )
    o = bpy.context.object
    o.rotation_euler = delta.to_track_quat("Z", "Y").to_euler()
    return add(o, g, n, m)


def box(g, n, lo, hi, m):
    lo, hi = Vector(lo), Vector(hi)
    bpy.ops.mesh.primitive_cube_add(size=1, location=(lo + hi) * 0.5)
    o = bpy.context.object
    o.dimensions = hi - lo
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return add(o, g, n, m)


def cut(o, c, op="DIFFERENCE"):
    b = o.modifiers.new("Machining", "BOOLEAN")
    b.operation = op
    b.object = c
    b.solver = "EXACT"
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.modifier_apply(modifier=b.name)
    bpy.data.objects.remove(c, do_unlink=True)
    assert len(o.data.polygons) > 0, o.name


def ring(g, n, lo, hi, inner, outer, m, sides=80):
    verts = []
    faces = []
    polygon = sides if sides <= 12 else None
    sides = 96 if polygon else sides
    for z, r in ((lo, inner), (lo, outer), (hi, outer), (hi, inner)):
        for i in range(sides):
            a = 2 * math.pi * i / sides
            rho = r
            if polygon and r == outer:
                rho = (
                    r
                    * math.cos(math.pi / polygon)
                    / math.cos(a % (2 * math.pi / polygon) - math.pi / polygon)
                )
            verts.append((rho * math.cos(a), rho * math.sin(a), z))
    for row in range(4):
        for i in range(sides):
            j = (i + 1) % sides
            u = (row + 1) % 4
            faces.append((row * sides + i, row * sides + j, u * sides + j, u * sides + i))
    return obj(g, n, verts, faces, m)


def helix(g, n, tlo, thi, outer, m, phase):
    # Explicit conjugate 0.75 mm pitch profiles; slight axial, crest and root
    # allowance keeps metal surfaces distinct. Same handedness for both sides.
    p = 0.75
    z0 = tlo + 0.23 + phase
    turns = max(0, (thi - 0.23 - z0) / p)
    steps = math.ceil(turns * 64)
    verts = []
    faces = []
    profile = (
        [(-0.199, 7.525), (-0.056, 7.93), (0.056, 7.93), (0.199, 7.525)]
        if outer
        else [(-0.15, 8.07), (-0.028, 7.64), (0.028, 7.64), (0.15, 8.07)]
    )
    for i in range(steps + 1):
        q = turns * i / steps
        a = q * 2 * math.pi
        for dz, r in profile:
            verts.append((r * math.cos(a), r * math.sin(a), z0 + q * p + dz))
    for i in range(steps):
        for k in range(4):
            j = (k + 1) % 4
            faces.append((i * 4 + k, i * 4 + j, (i + 1) * 4 + j, (i + 1) * 4 + k))
    faces.extend([(0, 3, 2, 1), tuple(range(steps * 4, steps * 4 + 4))])
    return obj(g, n, verts, faces, m)


def localrod(g, n, u, v, lo, hi, r, m, seg=48):
    return rod(g, n, (u, v, lo), (u, v, hi), r, m, seg)


def transform(g, end):
    m = Matrix(np.column_stack((U[end], Z, N[end])).tolist()).to_4x4()
    m.translation = Vector(ORIGIN[end])
    bpy.context.view_layer.update()
    for o in g.objects:
        o.matrix_world = m @ o.matrix_world


def wire(g, n, coords, r, m):
    data = bpy.data.curves.new(n, "CURVE")
    data.dimensions = "3D"
    data.resolution_u = 1
    data.bevel_depth = r
    data.bevel_resolution = 3
    data.use_fill_caps = True
    pts = data.splines.new("POLY")
    pts.points.add(len(coords) - 1)
    for p, q in zip(pts.points, coords):
        p.co = (*q, 1)
    return add(bpy.data.objects.new(n, data), g, n, m)


def perf(g, end, label, lo, hi, rad):
    o = localrod(g, end + " " + label, 0, 0, lo, hi, rad, black, 80)
    for j, (u, v) in enumerate(PINS[end]):
        cut(o, localrod(g, "cutter", u, v, lo - 0.1, hi + 0.1, 0.97, None, 32))
    # Flat key at the six-o'clock sector avoids engaging a rotated contact insert.
    cut(o, box(g, "cutter", (-1.12, -6.2, lo - 0.2), (1.12, -4.60, hi + 0.2), None))
    return o


def build_end(end):
    h = end == "Hub"
    panel = groups["Hub socket" if h else "Tray inlet"]
    plug = groups["Hub male plug" if h else "Tray female plug"]

    def pr(n, a, b, ri, ro, ma=steel, sides=80):
        return ring(panel, end + " " + n, a, b, ri, ro, ma, sides)

    def cr(n, a, b, ri, ro, ma=steel, sides=80):
        return ring(plug, end + " " + n, a, b, ri, ro, ma, sides)

    # Panel wall sits at axial zero; M18 mount actually has double flats.
    depth = 8.6 if h else 6.5
    inner = 8.045 if h else 4.7
    base = pr("M18 barrel", -depth, 0, inner, 8.94)
    for x in (-1, 1):
        lo, hi = (8.46, 10) if x > 0 else (-10, -8.46)
        cut(base, box(panel, "flat cutter", (lo, -11, -12), (hi, 11, 2), None))
    cut(base, localrod(panel, "notch cutter", 0, -10.30, -depth - 0.1, 0.1, 2.10, None))
    pr("Ø20 front flange", 0, 1.5, inner if h else 5.80, 10.0)
    # Nut is internal to the enclosure or bracket, never a cable retention part.
    wall = 2.6 if h else 2.0
    pr("panel locknut", -wall - 3, -wall, 8.99, 11.35, steel, 6)
    if h:
        pr("rear insulator support", -10.70, -5.8, 0.01, 7.45, black)
        perf(panel, end, "socket insert", -5.75, 1.80, 5.65)
        cr("captive M16 sleeve", -4.7, 1.7, 6.9, 7.53)
        helix(plug, end + " male M16 thread", -4.7, 1.5, True, steel, 0)
        helix(panel, end + " female M16 thread", -4.7, 1.5, False, steel, 0.375)
        cr("polarizing shroud", -3.4, 2.7, 5.77, 6.37)
        box(plug, end + " key", (-0.92, -5.95, -2.6), (0.92, -4.72, 2.70), black)
        cr("pin support", 2.70, 5.50, 0.01, 6.65, black)
        zpin = (-2.25, 2.73)
        zsocket = (-5.70, 1.78)
        rear = -10.70
        cup_end = -16.20
        core = plug
        contact = panel
        grip0 = 1.72
        tip = 57.3
    else:
        pr("polarizing shroud", 1.47, 9.50, 5.80, 6.83)
        pr("outer M16 land", 1.50, 6.97, 6.82, 7.53)
        helix(panel, end + " male M16 thread", 1.70, 6.95, True, steel, 0)
        helix(plug, end + " female M16 thread", 1.70, 6.95, False, steel, 0.375)
        pr("pin support", -6.5, 0.90, 0.01, 5.76, black)
        box(panel, end + " key", (-0.92, -6.0, 0.88), (0.92, -4.72, 8.55), black)
        perf(plug, end, "socket insert", 1.18, 10.20, 5.65)
        cr("captive M16 sleeve", 1.70, 10.40, 8.05, 9.25)
        zpin = (0.88, 8.36)
        zsocket = (1.20, 10.18)
        core = panel
        contact = plug
        rear = -6.50
        cup_end = -8.70
        grip0 = 10.4
        tip = 59.7
    for j, (u, v) in enumerate(PINS[end], 1):
        n = f"{end} pin {j:02d}"
        o = localrod(core, n, u, v, *zpin, 0.69, silver, 32)
        o["pin"] = j
        sleeve = ring(contact, f"{end} socket {j:02d}", *zsocket, 0.725, 0.92, silver, 36)
        sleeve.location = (u, v, 0)
        sleeve["pin"] = j
        cup = ring(panel, f"{end} solder cup {j:02d}", cup_end, rear, 0.60, 0.90, silver, 32)
        cup.location = (u, v, 0)
        cup["pin"] = j
    # Grip OD/overall lengths from the four manufacturer side-view drawings.
    cr("rotating grip", grip0, 25.0, 6.7, 9.25, ringmat)
    for i in range(20):
        t = grip0 + 0.65 + i * 0.73
        if t < 24.5:
            cr("grip groove " + str(i), t, t + 0.29, 9.22, 9.28, steel)
    cr("stationary backshell", 15.0, tip - 9.0, 0.01, 6.67, black)
    cr("rear gland body", 28.0, tip - 8.0, 6.68, 8.25, steel)
    cr("compression cone", tip - 8.0, tip - 4.7, 3.76, 7.70, ringmat)
    cr("gland nut", tip - 4.7, tip, 3.76, 8.15, steel, 12)
    cr("cable seal", tip - 1.40, tip, 3.64, 4.26, black)
    for o in panel.objects:
        o["end"] = end
        o["family"] = "panel"
    for o in plug.objects:
        o["end"] = end
        o["family"] = "plug"
    transform(panel, end)
    transform(plug, end)


build_end("Hub")
build_end("Tray")
# Inside the panel, reconnect the corrected solder face to the existing hub loom.
term = groups["Terminations"]
for i, (u, v) in enumerate(PINS["Hub"]):
    a = xyz("Hub", u, v, -14.1)
    b = xyz("Hub", u * 0.28, v * 0.28, -20.78)
    wire(term, f"J24 breakout {i+1}", [a, xyz("Hub", u, v, -17.25), b], 0.5, wirem[i])
# A 2 mm bent-metal bracket carries the real loader socket outboard of the open
# chassis. Two through-bolts take the load into the stationary tray, not the lift.
mount = groups["Tray mounting kit"]
x = TRAY[0]
y = TRAY[1]
front = box(mount, "tray 2 mm inlet plate", (x, y - 19, 2), (x + 2, y + 19, 32), pewter)
# Ø18 double-D opening with bottom R2 polarization feature per binder.
cutshape = rod(mount, "panel bore", (x - 0.2, y, 16), (x + 2.2, y, 16), 9.05, None, 96)
for s in (-1, 1):
    l, h = (8.55, 11) if s > 0 else (-11, -8.55)
    cut(cutshape, box(mount, "flat holding face", (x - 0.5, y + l, 1), (x + 2.6, y + h, 31), None))
cut(cutshape, rod(mount, "polar nib", (x - 0.4, y, 5.70), (x + 2.4, y, 5.70), 1.96, None, 56))
cut(front, cutshape)
# Horizontal flange sits flush to the underside of the deck.
flange = box(mount, "mounting flange", (x, y - 19, 30), (-335.5, y + 19, 32), pewter)
cut(front, flange, "UNION")
# Add the manufacturer's R2 bottom clocking nib to the derived hub rear plate.
bulkhead = bpy.data.objects["04 | Fixed rear bulkhead"]
cut(
    bulkhead,
    rod(mount, "hub clocking nib", (358, 52.61, 112.7), (358, 55.19, 112.7), 1.96, None, 60),
    "UNION",
)
deck = bpy.data.objects["Service deck"]
# Radius the local cable passage at the deck's front lip; do not squeeze the two settled tails.
cut(deck, box(mount, "HK lead edge relief", (-322.3, -18.1, 31.7), (-317.9, -16.5, 38.0), None))
for yy in (y - 12, y + 12):
    a = (-339.8, yy, 28.0)
    b = (-339.8, yy, 37.0)
    cut(front, rod(mount, "drill", a, b, 1.65, None))
    cut(deck, rod(mount, "drill", a, b, 1.65, None))
    rod(mount, "M3 shank", (-339.8, yy, 26.0), (-339.8, yy, 36.2), 1.48, steel)
    cap = rod(mount, "M3 socket head", (-339.8, yy, 36), (-339.8, yy, 39.0), 2.75, steel)
    cut(
        cap,
        rod(
            mount,
            "2.5 AF drive",
            (-339.8, yy, 37.4),
            (-339.8, yy, 39.2),
            2.5 / math.sqrt(3),
            None,
            6,
        ),
    )
    nut = rod(mount, "M3 nut", (-339.8, yy, 27.6), (-339.8, yy, 30.0), 3.12, steel, 6)
    cut(nut, rod(mount, "clear bore", (-339.8, yy, 27), (-339.8, yy, 31.0), 1.51, None))
# New VH circuit wires rise around the open front edge of the tray. The old
# single jacket cannot contain six correctly sized VH crimps, so replace the
# schematic pigtail on this derivative. Keep the two J3 branches in place.
bpy.data.objects.remove(bpy.data.objects["Field 1 EXT panel pigtail"], do_unlink=True)
for j, net in enumerate(("HK12", "HRET")):
    old = bpy.data.objects["AX09 | " + net + " original J1 continuation"]
    start = np.array(old.data.splines[0].points[0].co[:3])
    bpy.data.objects.remove(old, do_unlink=True)
    xp = -322.0 + 3.96 * j
    outer = -369.0 - 7 * j
    high = 75.25
    xw, yw, zw = start
    head = [start]
    rise = 0
    if j:
        # A shallow rising fan clears the existing seven-way J2 bundle at Y=144.
        radius = 16.0
        theta = math.radians(30)
        head.append([xw, yw + 2.6, zw])
        head.extend(
            [xw, yw + 2.6 + radius * math.sin(q), zw + radius * (1 - math.cos(q))]
            for q in np.linspace(0, theta, 50)[1:]
        )
        rise = math.tan(theta)
    rear = 170.0 + 9 * j
    zrear = head[-1][2] + (rear - head[-1][1]) * rise
    path = rounded(
        [
            head[-1],
            [xw, rear, zrear],
            [outer, rear, zrear],
            [outer, 95.0, high],
            [outer, -44.0 - 6 * j, high],
            [xp, -44.0 - 6 * j, high],
            [xp, -2.0, high],
        ],
        14.0,
    )
    path = np.vstack([*head[:-1], path])
    quarter = [
        (xp, -2.0 + 14.0 * math.sin(q), high - 14.0 * (1 - math.cos(q)))
        for q in np.linspace(0, math.pi / 2, 60)[1:]
    ]
    path = np.vstack([path, quarter, [[xp, 12.0, 60.25]]])
    w = wire(term, "WAGO to VH " + str(j + 1), path, 1.245, wirem[j])
    w["pin"] = j + 1
for i, (u, v) in enumerate(PINS["Tray"]):
    cup = xyz("Tray", u, v, -7.8)
    points = tray_line(i + 1)
    radius = 0.572 if i < 2 else 1.245
    wire(term, "Tray strip " + str(i + 1), [cup, xyz("Tray", u, v, -9.65)], 0.34, wirem[i])
    w = wire(term, "tray line " + str(i + 1), points, radius, wirem[i])
    w["pin"] = i + 1
# Replace tight mock-up bends in four retained routes without moving either purchased terminal.
for j, net in enumerate(("HK12", "HRET")):
    for suffix, destination, title in [
        (" incoming EXT", "inlet", "WAGO incoming"),
        (" to J3", "J3", "WAGO PH branch"),
    ]:
        bpy.data.objects.remove(bpy.data.objects["AX09 | " + net + suffix], do_unlink=True)
        points = wago_branch(j + 1, destination)
        w = wire(term, title + " " + str(j + 1), points, 0.572, wirem[j])
        w["pin"] = j + 1
    # A protected feedthrough allows a bend into each 24 AWG underside lane.
    xw = -328.6
    yb = 161.0 if j else 146.8
    cut(
        deck,
        box(
            mount,
            "feedthrough relief",
            (xw - 1.0, yb - 5.0, 31.8),
            (xw + 1.0, yb + 1.1, 36.3),
            None,
        ),
    )
field = groups["Field cable"]
o = wire(field, "LAPP 0031322 · jacket", route(step=1.0), WIRE_OD / 2, jacket)
o["article"] = "0031322"
scene.collection["field_lead_baseline"] = SHA
scene.collection["field_lead_routes"] = "Paired MOT conductors; six terminal nets"


# A sibling overview and a connector detail camera retain every baseline camera.
def camera(name, position, target, scale):
    c = scene.camera.copy()
    c.data = scene.camera.data.copy()
    c.name = name
    c.data.type = "ORTHO"
    c.data.ortho_scale = scale
    c.data.clip_end = 5000
    scene.collection.objects.link(c)
    c.location = position
    c.rotation_euler = (Vector(target) - c.location).to_track_quat("-Z", "Y").to_euler()
    return c


scene.camera = camera("EXT | Overview", (15, 930, 710), (-50, 49, 66), 1120)
camera("EXT | Tray interface", (-460, -135, 110), (-337, 15, 20), 175)
camera("EXT | Hub interface", (515, 445, 240), (350, 69, 120), 160)
scene.frame_set(350)
bpy.context.view_layer.update()
OUT.mkdir(exist_ok=True)
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "Loader-umbilical.blend"), compress=True)
