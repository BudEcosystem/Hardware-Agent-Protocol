"""Append a separate editable objective reader to the released dry workstation."""

import bpy, sys, math, json, hashlib
from pathlib import Path
from mathutils import Vector, Matrix

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
sys.path.insert(0, str(P.parent / "motor-fit"))
import importlib.util

spec = importlib.util.spec_from_file_location(
    "meshkit", P.parent / "motor-fit/build.py"
)
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)
from layout import *

Z = Vector((0, 0, 1))
I = Matrix.Identity(4)
axis = Vector((0, -0.42, 0.9075)).normalized()
center = Vector((0, -14, 218))
t = Vector((1, 0, 0))
d = axis.cross(t)
FRAME = Matrix((t, d, axis)).transposed().to_4x4()
FRAME.translation = center
src = P.parent / "dry-workstation/review/Dry-workstation.blend"
bpy.ops.wm.open_mainfile(filepath=str(src))
installed = bpy.context.scene
tool = bpy.data.scenes.new("Reader fabrication")
bpy.context.window.scene = tool
bpy.context.preferences.filepaths.save_version = 0
new = {}
prints = {}
colors = {
    "body": (0.11, 0.16, 0.19),
    "key": (0.77, 0.29, 0.085),
    "inox": (0.63, 0.67, 0.7),
    "optic": (0.045, 0.053, 0.063),
    "board": (0.07, 0.35, 0.30),
    "bronze": (0.65, 0.44, 0.20),
}


def reg(o, group, hue):
    new[o.name] = group
    kit.color(o, "OR / " + hue, colors[hue])
    o["objective_group"] = group
    return o


def box(n, xa, xb, ya, yb, za, zb):
    return kit.extrusion(n, [(xa, ya), (xb, ya), (xb, yb), (xa, yb)], za, zb)


def bake(o, m):
    o.data.transform(m)
    o.data.update()
    return o


def rz(a):
    return Matrix.Rotation(math.radians(a), 4, "Z")


def T(x, y, z):
    return Matrix.Translation((x, y, z))


def rod(n, a, b, r, sides=64):
    v = Vector(b) - Vector(a)
    return bake(
        kit.cyl(n, 0, 0, r, 0, v.length, sides),
        Matrix.Translation(a) @ v.to_track_quat("Z", "Y").to_matrix().to_4x4(),
    )


def union(o, x):
    return kit.boolean(o, x, "UNION")


def sub(o, x):
    return kit.boolean(o, x, "DIFFERENCE")


def poly(n, p, lo, hi):
    return kit.extrusion(n, p, lo, hi)


def flat(n, o):
    prints[n] = o


def dxf(n, paths, circles):
    rows = ["0", "SECTION", "2", "ENTITIES"]
    for pts in paths:
        rows += ["0", "LWPOLYLINE", "8", "CUT", "90", str(len(pts)), "70", "1"]
        for x, y in pts:
            rows += ["10", f"{x:.6f}", "20", f"{y:.6f}"]
    for x, y, r in circles:
        rows += ["0", "CIRCLE", "8", "CUT", "10", str(x), "20", str(y), "40", str(r)]
    rows += ["0", "ENDSEC", "0", "EOF"]
    (P / "cut" / n).write_text("\n".join(rows) + "\n")


dxf(
    "paired-field-stop-mm.dxf",
    [
        [(-1.35, -1.10), (1.35, -1.10), (1.35, 1.10), (-1.35, 1.10)],
        [(-0.15, -0.50), (0.15, -0.50), (0.15, 0.50), (-0.15, 0.50)],
    ],
    [],
)
dxf(
    "identity-field-stop-mm.dxf",
    [
        [(-1.35, -1.24), (1.35, -1.24), (1.35, 1.24), (-1.35, 1.24)],
        [(-0.15, -0.50), (0.15, -0.50), (0.15, 0.50), (-0.15, 0.50)],
    ],
    [],
)
# The housing fits over the specimen end of the unthreaded objective.
for lens in IDS:
    if lens == "100x":
        continue
    a = PHASE[lens]
    rot = rz(a)
    group = "barrel " + lens
    native = bpy.data.objects[lens + " • grip"]
    axle = FRAME.inverted() @ native.matrix_world
    body = bake(
        kit.cyl(lens + " | fluted witness collar", 0, 0, 10.6, 2.55, 9.15, 184), axle
    )
    # The native four samples per flute are copied with a radial assembly allowance.
    bore = [
        (
            (8.85 * (1 - 0.038 * (1 + math.cos(46 * i * math.tau / 184)) / 2) + 0.095)
            * math.cos(i * math.tau / 184),
            (8.85 * (1 - 0.038 * (1 + math.cos(46 * i * math.tau / 184)) / 2) + 0.095)
            * math.sin(i * math.tau / 184),
        )
        for i in range(184)
    ]
    # Shoulder projection below grip. Positive teeth remain on the whole keyed land.
    foot = bake(
        poly(
            "vane tongue",
            [(-9.05, -35.25), (9.05, -35.25), (9.05, -28.15), (-9.05, -28.15)],
            -17.59,
            -15.25,
        ),
        rot,
    )
    union(body, foot)
    st1 = rot @ Vector((0, -30.0, -12.5))
    st2 = rot @ Vector((0, -33.4, -16.15))
    union(body, rod("inclined web", st1, st2, 3.15))
    sub(body, bake(poly("46 flank bore", bore, -0.6, 13.5), axle))
    # Axially retained with brass tipped M2 threaded into a thick cheek.
    guide = rot @ Vector((1, 0, 0))
    target = axle @ Vector((0, 0, 5.0))
    union(body, rod("screw cheek", target + guide * 9.05, target + guide * 13.15, 2.7))
    sub(body, rod("M2 tap drill", target + guide * 8.3, target + guide * 14, 0.8))
    reg(
        rod(
            lens + " | brass-tipped M2 retention",
            target + guide * 8.85,
            target + guide * 13.05,
            0.96,
        ),
        group,
        "bronze",
    )
    # Each steel vane screws to its own barrel. Identical datum aperture and one ID.
    outline_xy = [xy(i * 0.25, 39.56) for i in range(-160, 161)] + [
        xy(i * 0.25, 33.45 + 4.0 * max(0.0, 1.0 - (abs(i * 0.25) / 12.0) ** 2))
        for i in range(160, -161, -1)
    ]
    sheet = poly(lens + " | encoded 0.8mm steel vane", outline_xy, -18.4, -17.6)
    holes = [aperture(BEAMS[OPEN[lens]]), aperture(BEAMS[3])]
    for h in holes:
        sub(sheet, poly("optical window", h, -19, -17))
    circles = []
    for u in (-7.50, 7.50):
        circles.append((u, -34.64, 0.78))
        sub(sheet, kit.cyl("M1.4 clearance", u, -34.64, 0.78, -19, -17))
        pos = rot @ Vector((u, -34.64, 0))
        sub(body, kit.cyl("M1.4 tap", pos.x, pos.y, 0.55, -18, -15))
        reg(
            kit.cyl(
                lens + " | countersunk M1.4 shank", pos.x, pos.y, 0.67, -18.36, -15.51
            ),
            group,
            "inox",
        )
    bake(sheet, rot)
    reg(sheet, group, "key")
    # A separate lower cam clears the SMD fork arms throughout rotation.
    camxy = [xy(i * 0.1, cam(i * 0.1)) for i in range(-400, 401)] + [
        xy(i * 0.1, 33.45 + 4.0 * max(0.0, 1.0 - (abs(i * 0.1) / 12.0) ** 2))
        for i in range(400, -401, -1)
    ]
    track = poly(lens + " | registered lower cam", camxy, -23.20, -22.40)
    for u, yy, r in circles:
        sub(track, kit.cyl("cam through hole", u, yy, r, -24, -22))
        pt = rot @ Vector((u, yy, 0))
        spacer = kit.cyl(lens + " | stand-off", pt.x, pt.y, 1.26, -22.4, -18.40)
        sub(spacer, kit.cyl("M1.4 bore", pt.x, pt.y, 0.75, -23, -18))
        reg(spacer, group, "inox")
        reg(
            kit.cyl(lens + " | screw bearing head", pt.x, pt.y, 1.27, -24.1, -23.2),
            group,
            "inox",
        )
        reg(
            kit.cyl(lens + " | cam retaining screw", pt.x, pt.y, 0.67, -23.20, -18.36),
            group,
            "inox",
        )
    bake(track, rot)
    reg(track, group, "inox")
    dxf(lens + "-cam-mm.dxf", [camxy], circles)
    dxf(lens + "-cam-transfer-mm.dxf", [camxy], [])
    stock = bpy.data.objects[lens + " • objective barrel"]
    blank = stock.copy()
    blank.data = stock.data.copy()
    tool.collection.objects.link(blank)
    blank.data.transform(
        FRAME.inverted()
        @ stock.matrix_world
        @ Matrix.Diagonal((1.013, 1.013, 1.0, 1.0))
    )
    blank.matrix_world = I
    sub(body, blank)
    stripe = bpy.data.objects[lens + " • magnification code"]
    edge = stripe.copy()
    edge.data = stripe.data.copy()
    tool.collection.objects.link(edge)
    edge.data.transform(
        FRAME.inverted()
        @ stripe.matrix_world
        @ Matrix.Diagonal((1.019, 1.019, 1.0, 1.0))
    )
    edge.matrix_world = I
    sub(body, edge)
    sub(body, box("turret face relief", -58, 58, -58, 58, -4.36, 8))
    # Radial rear-casting relief is a turned cone, conservative in every clocking.
    n = 256
    levels = [(-14.0, 40.0), (-11.0, 33.3), (-8.0, 28.7), (-4.0, 24.6), (2.0, 27.0)]
    vs = [
        (r * math.cos(i * math.tau / n), r * math.sin(i * math.tau / n), z)
        for z, r in levels
        for i in range(n)
    ]
    fs = [
        tuple(reversed(range(n))),
        tuple(range((len(levels) - 1) * n, len(levels) * n)),
    ]
    fs += [
        (j * n + i, j * n + (i + 1) % n, (j + 1) * n + (i + 1) % n, (j + 1) * n + i)
        for j in range(len(levels) - 1)
        for i in range(n)
    ]
    envelope = kit.mesh("turning envelope", vs, fs)
    sub(
        body,
        kit.boolean(
            box("casting clearance", -55, 55, -55, 55, -13.99, 1.9),
            envelope,
            "DIFFERENCE",
        ),
    )
    reg(body, group, "body")
    flat("collar-" + lens, body)
    dxf(lens + "-vane-mm.dxf", [outline_xy] + holes, circles)
    dxf(lens + "-vane-transfer-mm.dxf", [outline_xy] + holes, [])


# Fixed circular package orientation: emitter and detector face one another axially.
def fork(n, angle, r0, plane):
    f = box(n, -2, 2, -r0 - 3.0, -r0 + 1.0, plane - 2.55, plane + 2.55)
    sub(
        f,
        box(
            "2mm light path",
            -2.05,
            2.05,
            -r0 - 1.80,
            -r0 + 1.1,
            plane - 1.0,
            plane + 1.0,
        ),
    )
    bake(f, rz(angle))
    reg(f, "fixed", "optic")
    for face in (-1, 1):
        z = plane + face * 0.963
        stop = box(
            n.split(" |")[0] + " | etched field stop",
            -1.35,
            1.35,
            -r0 - 1.24,
            -r0 + 1.24,
            z - 0.037,
            z + 0.037,
        )
        sub(
            stop,
            box("light stop", -0.15, 0.15, -r0 - 0.5, -r0 + 0.5, z - 0.09, z + 0.09),
        )
        reg(bake(stop, rz(angle)), "fixed", "inox")
    return f


head = None
for i, phi in enumerate(BEAMS):
    fork("Q" + str(i + 1) + " | EE-SX1320", phi, RAD, PLANE)
    support = bake(
        box(
            "FR4 | strobe " + str(i + 1),
            -2.2,
            2.2,
            -RAD - 4.0,
            -RAD - 3.0,
            PLANE - 4.6,
            PLANE + 4.6,
        ),
        rz(phi),
    )
    reg(support, "fixed", "board")
    sock = bake(
        box("foot", -2.55, 2.55, -RAD - 6.0, -RAD - 4.0, PLANE - 3.25, PLANE + 3.25),
        rz(phi),
    )
    if head is None:
        head = sock
        head.name = "Readhead | four faceted fork seats"
    else:
        union(head, sock)
# Continuous rigid backbone behind the individual soldered readhead blades.
back = [xy(a, 43.5) for a in range(-20, 21)] + [xy(a, 46.5) for a in range(20, -21, -1)]
union(head, poly("backbone", back, -21.4, -15.0))
# Rearward steel plunger: in-plane tongue, fixed hard shoulders, antirotation rails.
# R39.6 is seated; free-travel shoulder stops the thin hardened nose at R38.15.
nose = poly(
    "Follower | shaped steel nose",
    [
        (0, -SEATED),
        (0.72, -SEATED - 0.85),
        (0.72, -47.2),
        (-0.72, -47.2),
        (-0.72, -SEATED - 0.85),
    ],
    -18.36,
    -17.64,
)
union(nose, box("slider stem", -1.08, 1.08, -56.35, -45.8, -18.73, -17.27))
union(nose, box("lower shoulder", -2.3, 2.3, -49.0, -47.2, -19.22, -16.78))
# Measure spring travel from the material shoulder, not a virtual actuator.
union(nose, rod("spring pilot", (0, -56.10, -18), (0, -59.30, -18), 0.43))
reg(nose, "follower", "inox")
guidebody = box(
    "Readhead | radial-follower bridge", -4.0, 4.0, -73.8, -44.2, -22.2, -13.8
)
sub(guidebody, box("stem passage", -1.22, 1.22, -72.3, -43.9, -18.94, -17.06))
sub(
    guidebody,
    box("captured shoulder channel", -2.48, 2.48, -54.8, -45.75, -19.38, -16.62),
)
sub(guidebody, rod("spring pocket", (0, -72.0, -18), (0, -47.3, -18), 2.43))
# A side opening lets the spring and follower enter, then a screwed cover retains them.
sub(guidebody, box("service opening", 1.12, 4.1, -71.8, -48.24, -20.45, -15.55))
sub(head, box("follower relief", -2.52, 2.52, -48, -41.2, -19.5, -16.5))
bake(guidebody, T(0, 0, -4.8))
union(head, guidebody)
# Two short mounting cheeks connect the lower spring guide to the optical backbone.
union(head, box("lower guide tie", -4.0, -2.9, -45.8, -44.25, -24.0, -17.2))
# Q5 measures motion directly on the follower. Its flag follows +radius increasing.
# Aperture width is radial, the emitter/detector beam is along local X.
flag = box("Follower | depth aperture flag", -0.20, 0.20, -56.9, -50.1, -15.60, -12.48)
sub(
    flag,
    box(
        "depth gauge aperture",
        -0.4,
        0.4,
        -54.0 - DOG_WINDOW / 2,
        -54.0 + DOG_WINDOW / 2,
        -14.95,
        -13.00,
    ),
)
union(flag, box("flag root", -0.2, 0.2, -51.0, -50.1, -18.1, -14.7))
reg(flag, "follower", "bronze")
sub(
    head,
    bake(
        box("flag stem passage", -0.4, 0.4, -58.8, -48.0, -18.1, -13.75), T(0, 0, -4.8)
    ),
)
# Q5 board above, aiming down; package slot axial along X with optical axis at y=-54.
q = box("Q5 | EE-SX1320 depth", -2.55, 2.55, -56.0, -52.0, -15.0, -11.0)
sub(q, box("depth beam gap", -1, 1, -56.1, -51.9, -15.1, -12.2))
reg(q, "fixed", "optic")
for side in (-1, 1):
    x = side * 0.963
    stop = box(
        "Q5 | etched field stop", x - 0.037, x + 0.037, -55.35, -52.65, -15.1, -12.9
    )
    sub(
        stop,
        box("depth stop aperture", x - 0.08, x + 0.08, -54.15, -53.85, -14.5, -13.5),
    )
    reg(stop, "fixed", "inox")
reg(box("FR4 | depth sensor", -4.6, 4.6, -56.2, -51.8, -11.0, -10.0), "fixed", "board")
sub(
    head,
    bake(
        box("depth case relief", -2.75, 2.75, -56.3, -51.7, -15.6, -13.55),
        T(0, 0, -4.8),
    ),
)
union(
    head,
    bake(box("cradle foot", -5.4, -3.6, -57.6, -50.4, -14.2, -11.16), T(0, 0, -4.8)),
)
union(
    head,
    bake(
        box("depth board cradle", -5.4, -4.60, -57.6, -50.4, -11.3, -9.8), T(0, 0, -4.8)
    ),
)
# Fixed aftermarket rod receives removable cross-pin; the optical bracket does not use the drive collar.
hanger = bpy.data.objects["Turret • pulley hanger"]
ends = [FRAME.inverted() @ (hanger.matrix_world @ Vector((0, 0, j))) for j in (0, 1)]
# Actual source rod has its origin on its starting end. Resolve both world datums analytically.
end1 = Vector((90.0, 15.0, -1.0))
end2 = FRAME.inverted() @ Vector((27, 33, 237))
pivot = end1.lerp(end2, 0.50)
v = (end2 - end1).normalized()
collar = rod("hanger pin boss", pivot - v * 7, pivot + v * 7, 6.0)
# Backbone runs below the belt/pod and outside the nosepiece radius.
path = [
    pivot,
    (pivot.x, pivot.y, -13.4),
    (53.0, 8.0, -22.8),
    (48.0, -23.0, -23.3),
    (24.0, -44.5, -21.1),
    (11.0, -44.5, -18.55),
]
path = [Vector(p) for p in path]
verts = []
sides = 32
for i, p in enumerate(path):
    direction = (path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]).normalized()
    u = direction.cross(Vector((1, 0, 0))).normalized()
    w = direction.cross(u)
    verts.extend(
        [
            p
            + 2.65
            * (u * math.cos(j * math.tau / sides) + w * math.sin(j * math.tau / sides))
            for j in range(sides)
        ]
    )
faces = [
    tuple(reversed(range(sides))),
    tuple(range((len(path) - 1) * sides, len(path) * sides)),
]
faces.extend(
    (
        i * sides + j,
        i * sides + (j + 1) % sides,
        (i + 1) * sides + (j + 1) % sides,
        (i + 1) * sides + j,
    )
    for i in range(len(path) - 1)
    for j in range(sides)
)
union(collar, kit.mesh("bent hanger spar", verts, faces))
sub(collar, rod("hanger barrel clearance", pivot - v * 8, pivot + v * 8, 3.74))
pindir = v.cross(Vector((0, 0, 1))).normalized()
sub(collar, rod("cross pin drill", pivot - pindir * 8, pivot + pindir * 8, 1.05))
reg(
    rod(
        "Hanger | M2 removable cross pin",
        pivot - pindir * 4.90,
        pivot + pindir * 8.3,
        0.99,
    ),
    "fixed",
    "inox",
)
sub(
    collar,
    rod("recessed M2 screw head", pivot - pindir * 6.55, pivot - pindir * 4.73, 1.90),
)
reg(
    rod(
        "Hanger | socket screw head", pivot - pindir * 5.88, pivot - pindir * 4.74, 1.80
    ),
    "fixed",
    "inox",
)
nut = rod(
    "Hanger | positive lock nut", pivot + pindir * 6.0, pivot + pindir * 7.65, 2.32, 6
)
sub(nut, rod("M2 nominal envelope", pivot + pindir * 5.8, pivot + pindir * 7.9, 1.02))
reg(nut, "fixed", "inox")
# Split collar opens around existing brace; retained by positive through pin and snap/clinched clip.
sub(
    collar,
    box(
        "assembly slot",
        pivot.x - 10,
        pivot.x + 10,
        pivot.y - 12,
        pivot.y + 12,
        pivot.z + 1.35,
        pivot.z + 7.5,
    ),
)
union(head, collar)
reg(head, "fixed", "body")
flat("sensor-hanger", head)


# Spring is loaded against fixed plug at R66.5; visualize its actual working length.
def coil():
    pts = []
    start = 56.35
    end = 69.85
    wire = 0.13
    rad = 0.66
    curve = bpy.data.curves.new("Loaded spring centerline", "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = wire / 2
    curve.bevel_resolution = 3
    s = curve.splines.new("POLY")
    s.points.add(196)
    for i, p in enumerate(s.points):
        t = i / 196
        p.co = (
            rad * math.sin(t * math.tau * 23.0),
            -start - t * (end - start),
            -18 + rad * math.cos(t * math.tau * 23.0),
            1,
        )
    o = bpy.data.objects.new("Follower | CB0050C 09 E", curve)
    tool.collection.objects.link(o)
    return o


o = coil()
o.data.materials.append(bpy.data.materials["OR / inox"])
o["objective_group"] = "spring"
new[o.name] = "spring"
seat = rod(
    "Follower | fixed guide bush and blind spring seat",
    (0, -71.65, -18),
    (0, -58.45, -18),
    2.39,
)
sub(seat, rod("spring pocket 1.65 mm", (0, -69.85, -18), (0, -58.3, -18), 0.825))
reg(seat, "fixed", "bronze")
cover = box("Readhead | removable spring cover", 4.0, 5.45, -73.0, -46.0, -20.9, -15.1)
for yy in (-72.25, -47.1):
    sub(cover, rod("cover M1.4 bore", (3.9, yy, -18), (5.6, yy, -18), 0.77))
    sub(head, rod("M1.4 pilot", (2.2, yy, -22.8), (4.1, yy, -22.8), 0.55))
    reg(
        rod("Cover | M1.4 screw", (2.4, yy, -18), (5.45, yy, -18), 0.67),
        "fixed",
        "inox",
    )
reg(cover, "fixed", "body")
flat("spring-cover", cover)
for nn, gg in new.items():
    if gg in ("follower", "spring") or nn.startswith(
        ("Q5 |", "FR4 | depth", "Follower | fixed", "Readhead | removable", "Cover |")
    ):
        bpy.data.objects[nn].location.z -= 4.8
bpy.context.view_layer.update()


def lead(n, points, r):
    c = bpy.data.curves.new(n, "CURVE")
    c.dimensions = "3D"
    c.resolution_u = 10
    c.bevel_depth = r
    c.bevel_resolution = 3
    sp = c.splines.new("BEZIER")
    sp.bezier_points.add(len(points) - 1)
    for bp, pt in zip(sp.bezier_points, points):
        bp.co = pt
        bp.handle_left_type = "AUTO"
        bp.handle_right_type = "AUTO"
    ob = bpy.data.objects.new(n, c)
    tool.collection.objects.link(ob)
    ob["objective_group"] = "fixed"
    new[n] = "fixed"
    c.materials.append(bpy.data.materials["OR / board"])
    return ob


# Local wire end silhouettes, ±0.4 mm. Service slack and external endpoint loom are cut-to-fit.
for i, phi in enumerate(BEAMS):
    p = xy(phi, 42.15)
    q = xy(phi, 46.6)
    lead(
        "Readhead tail " + str(i + 1),
        [
            (p[0], p[1], -13.63),
            (p[0], p[1], -12.3),
            (q[0], q[1], -11.9),
            (13 + i * 0.83, -45.7, -12.0),
            (17 + i * 0.75, -46.3, -13.2),
        ],
        0.35,
    )
lead(
    "Depth board tail",
    [
        (-3.8, -53.0, -14.8),
        (-5.5, -54.0, -14.3),
        (-6.4, -50.5, -13.4),
        (9, -47.9, -11.0),
        (20.5, -46.4, -13.0),
    ],
    0.35,
)
# Manufacture coupons and rigid assets in local coordinates, before installing the frame.
for key, o in prints.items():
    kit.export_stl(o, P / "print" / (key + ".stl"))
bpy.context.window.scene = installed
root = bpy.data.collections.new("Objective reader • independent barrel and detent")
installed.collection.children.link(root)
for n, g in list(new.items()):
    o = bpy.data.objects[n]
    root.objects.link(o)
    tool.collection.objects.unlink(o)
    o.matrix_world = FRAME @ o.matrix_world
bpy.data.scenes.remove(tool)
# The only altered host part in this sibling is the pre-existing external retrofit brace.
# Create its service drill from the actual fitted pin axis, without changing source CAD.
pincut = rod(
    "post-fit cross drill",
    FRAME @ (pivot - pindir * 8),
    FRAME @ (pivot + pindir * 8),
    1.05,
)
sub(hanger, pincut)
for key, c in (
    ("source_sha256", hashlib.sha256(src.read_bytes()).hexdigest()),
    (
        "interface",
        "Gemko comparison geometry, replaceable aftermarket hanger with one 2.1 mm cross drill",
    ),
):
    root[key] = c
root["turret_center_world_mm"] = list(center)
root["turret_axis_world"] = list(axis)
root["registered_dry_station"] = "10x"
camdata = bpy.data.cameras.new("Objective service camera")
cam = bpy.data.objects.new("Camera | Independent objective reader", camdata)
installed.collection.objects.link(cam)
target = FRAME @ Vector((12, -25, -14))
cam.location = target + Vector((40, -125, 30))
cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
camdata.type = "ORTHO"
camdata.ortho_scale = 133
camdata.clip_end = 3000
installed.camera = cam
for marker in installed.timeline_markers:
    if marker.camera:
        marker.camera = None
bpy.ops.wm.save_as_mainfile(
    filepath=str(P / "review/Objective-reader.blend"), compress=True
)
