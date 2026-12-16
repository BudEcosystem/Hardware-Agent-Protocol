"""Build and export a separate bench service tray from the R4 scene and routed board datums (mm)."""

import importlib.util
import json
import math
import struct
from pathlib import Path

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
SOURCE = HERE.parent / "review/TriAct.blend"
BOARD = json.loads((HERE / "boards.json").read_text())
spec = importlib.util.spec_from_file_location(
    "motor_fit_shapes", HERE.parent / "motor-fit/build.py"
)
shape = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shape)
EXTRUDE, CYL, BOOL = shape.extrusion, shape.cyl, shape.boolean
X0, Y0 = -344.0, -18.0
WIDTH, DEPTH = 208.0, 182.0
DECK, TOP, PCB_TOP = 32.0, 36.0, 44.0
FEET = [(6.0, 7.0), (202.0, 7.0), (6.0, 175.0), (202.0, 175.0)]
BUCK = (162.0, 151.0)
# Board pads on the selected regulator are at opposite corners.
BUCK_HOLES = [
    (BUCK[0] - 13.462 / 2, BUCK[1] - 16.002 / 2),
    (BUCK[0] + 13.462 / 2, BUCK[1] + 16.002 / 2),
]
data = {}
hardware = {}
service = {}
bpy.ops.wm.open_mainfile(filepath=str(SOURCE))
installed = next(s for s in bpy.data.scenes if s.name.startswith("02"))
scene = bpy.data.scenes.new("11 · Loader electronics tray")
bpy.context.window.scene = scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.scale_length = 0.001
assembly = bpy.data.collections.new("Loader tray • bench assembly")
scene.collection.children.link(assembly)


def col(name):
    c = bpy.data.collections.new(name)
    assembly.children.link(c)
    return c


prints = col("01 · PETG print set")
boards = col("02 · Routed boards and component envelopes")
plug = col("03 · Mated interfaces")
loom = col("04 · Cable service runs")
fast = col("05 · Service hardware")
labels = col("06 · Identification")


def mat(name, c, metal=0):
    m = bpy.data.materials.new("Tray • " + name)
    m.diffuse_color = (*c, 1)
    m.use_nodes = True
    bs = m.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = m.diffuse_color
    bs.inputs["Metallic"].default_value = metal
    bs.inputs["Roughness"].default_value = 0.4
    return m


shell = mat("Limestone", (0.50, 0.52, 0.47))
dark = mat("Basalt", (0.042, 0.052, 0.052))
green = mat("Solder mask", (0.035, 0.165, 0.135))
silver = mat("Nickel", (0.36, 0.40, 0.39), 0.66)
cream = mat("Insulator", (0.82, 0.78, 0.65))
charcoal = mat("IC", (0.07, 0.075, 0.07))
signal = mat("Signal", (0.10, 0.31, 0.27))
orange = mat("Brake", (0.51, 0.18, 0.085))
silk = mat("Silk", (0.78, 0.82, 0.72))


def keep(o, collection, material, kind):
    for co in list(o.users_collection):
        co.objects.unlink(o)
    collection.objects.link(o)
    o.data.materials.append(material)
    o["tray_kind"] = kind
    return o


def rr(x1, y1, x2, y2, r):
    poly = []
    for x, y, angle in (
        (x2 - r, y1 + r, -90),
        (x2 - r, y2 - r, 0),
        (x1 + r, y2 - r, 90),
        (x1 + r, y1 + r, 180),
    ):
        for i in range(9):
            a = math.radians(angle + 90 * i / 8)
            poly.append((X0 + x + r * math.cos(a), Y0 + y + r * math.sin(a)))
    return poly


def box(name, x1, y1, x2, y2, z1, z2):
    return EXTRUDE(
        name,
        [
            (X0 + x1, Y0 + y1),
            (X0 + x2, Y0 + y1),
            (X0 + x2, Y0 + y2),
            (X0 + x1, Y0 + y2),
        ],
        z1,
        z2,
    )


def cyl(name, x, y, r, lo, hi, n=40):
    return CYL(name, X0 + x, Y0 + y, r, lo, hi, n)


def cut(o, tool):
    return BOOL(o, tool, "DIFFERENCE")


def union(o, tool):
    return BOOL(o, tool, "UNION")


def hole(part, x, y, diam, lo, hi):
    cut(part, cyl("Bore", x, y, diam / 2, lo, hi))


def deck_xy(which, x, y):
    return (10 + x, 128 - y) if which == "carrier" else (44 + x, 178 - y)


def record_box(name, bounds, co=boards, material=charcoal, kind="part"):
    x1, y1, z1, x2, y2, z2 = bounds
    o = keep(box(name, x1, y1, x2, y2, z1, z2), co, material, kind)
    hardware[o.name] = list(bounds)
    return o


def text(name, txt, x, y, z, size=2.4, material=dark):
    cu = bpy.data.curves.new(name, "FONT")
    cu.body = txt
    cu.size = size
    cu.extrude = 0.012
    cu.align_x = "CENTER"
    o = bpy.data.objects.new(name, cu)
    labels.objects.link(o)
    o.location = (X0 + x, Y0 + y, z)
    o["is_tray_label"] = True
    cu.materials.append(material)


def store_stl(obj, name):
    me = obj.data
    me.calc_loop_triangles()
    verts = [obj.matrix_world @ v.co for v in me.vertices]
    low = Vector(tuple(min(v[i] for v in verts) for i in range(3)))
    body = bytearray(b"TriAct service hardware - millimetres".ljust(80, b" "))
    body += struct.pack("<I", len(me.loop_triangles))
    for t in me.loop_triangles:
        poly = [verts[i] - low for i in t.vertices]
        normal = (poly[1] - poly[0]).cross(poly[2] - poly[0]).normalized()
        body += struct.pack("<12fH", *normal, *poly[0], *poly[1], *poly[2], 0)
    (OUT / "print" / (name + ".stl")).write_bytes(body)


def tube(name, points, r, material, role):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.resolution_u = 8
    cu.bevel_depth = r
    cu.bevel_resolution = 4
    cu.use_fill_caps = True
    # Tangent circular-fillet cubics replacing sharp changes of direction.
    p = [Vector((X0 + x, Y0 + y, z)) for x, y, z in points]
    seg = []
    end = p[0]

    def line(a, b):
        if (b - a).length > 1e-4:
            seg.append((a, a + (b - a) / 3, b - (b - a) / 3, b))

    for a, b, c in zip(p, p[1:], p[2:]):
        u = (b - a).normalized()
        v = (c - b).normalized()
        angle = u.angle(v)
        if angle < 1e-5:
            continue
        trim = min(
            11 * math.tan(angle / 2), 0.485 * (b - a).length, 0.485 * (c - b).length
        )
        radius = trim / math.tan(angle / 2)
        start = b - u * trim
        after = b + v * trim
        line(end, start)
        h = 4 / 3 * radius * math.tan(angle / 4)
        seg.append((start, start + u * h, after - v * h, after))
        end = after
    line(end, p[-1])
    sp = cu.splines.new("BEZIER")
    sp.bezier_points.add(len(seg))
    for i, bp in enumerate(sp.bezier_points):
        bp.handle_left_type = bp.handle_right_type = "FREE"
        bp.co = seg[i][0] if i < len(seg) else seg[-1][3]
        bp.handle_left = seg[i - 1][2] if i else bp.co
        bp.handle_right = seg[i][1] if i < len(seg) else bp.co
    o = bpy.data.objects.new(name, cu)
    loom.objects.link(o)
    cu.materials.append(material)
    o["tray_kind"] = "wire"
    o["endpoints"] = role
    return o


# Open-top deck with an underside recess for each service nut. Through mounting
# holes remain accessible even after four board-level screws have been removed.
tray = EXTRUDE("Service deck", rr(0, 0, WIDTH, DEPTH, 6), DECK, TOP)
centres = {}
for name, b in BOARD.items():
    centres[name] = [deck_xy(name, *b["parts"][f"H{i}"]["datum"]) for i in range(1, 5)]
centres["buck"] = BUCK_HOLES
for group, points in centres.items():
    for x, y in points:
        r = 2.7 if group == "buck" else 3.3
        union(tray, cyl("Boss", x, y, r, TOP - 0.25, PCB_TOP - 1.6))
        hole(tray, x, y, 2.3 if group == "buck" else 2.8, DECK - 1, PCB_TOP)
        nut = 3.8 if group == "buck" else 5.3
        cut(
            tray,
            cyl("Nut pocket", x, y, nut / math.sqrt(3), DECK - 0.1, DECK + 1.85, 6),
        )
for x, y in FEET:
    hole(tray, x, y, 3.4, DECK - 1, TOP + 1)
for x in range(25, 186, 16):
    for y in (56, 89, 114):
        cut(
            tray,
            EXTRUDE("Vent", rr(x - 2, y - 6, x + 2, y + 6, 1.8), DECK - 1, TOP + 1),
        )
for x in (3, 205):
    union(
        tray, box("Side stiffener", x - 1.25, 16, x + 1.25, 165, TOP - 0.2, TOP + 3.0)
    )
# Centred harness exits and paired tie slots at each bundle's last bend.
# Axial lead sizes are service bundle envelopes, not an individual conductor.
field_exits = {}
for ref in (1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15):
    original = BOARD["carrier"]["parts"]["J" + str(ref)]
    a, b = original["bounds"]
    host_x = 10 + (a[0] + b[0]) / 2
    x = {11: 119.0, 12: 151.0, 13: 184.0}.get(ref, host_x)
    y = 139.0 if ref in (4, 5, 6, 7) else 8.0
    radius = {
        1: 2.3,
        3: 1.45,
        4: 2.1,
        5: 2.1,
        6: 2.1,
        7: 1.8,
        8: 2.1,
        9: 2.1,
        10: 2.1,
        11: 1.25,
        12: 1.25,
        13: 1.25,
        15: 1.5,
    }[ref]
    field_exits[ref] = (x, y, radius)
    hole(tray, x, y, 2 * radius + 1.8, DECK - 1, TOP + 1)
    cut(
        tray,
        box("Strain tie", x - 1.5, y - 5.4, x + 1.5, y - 3.9, DECK - 0.3, TOP + 0.3),
    )
keep(tray, prints, shell, "deck")
store_stl(tray, "deck")
for i, (x, y) in enumerate(FEET):
    leg = cyl("Stand-off %d" % (i + 1), x, y, 5.6, 0, DECK)
    union(leg, cyl("Sole", x, y, 7.5, 0, 3.1))
    hole(leg, x, y, 3.4, -0.4, DECK + 0.4)
    cut(leg, cyl("M3 underside trap", x, y, 5.65 / math.sqrt(3), -0.1, 2.7, 6))
    keep(leg, prints, dark, "leg")
    if i == 0:
        store_stl(leg, "foot")
    for name, r, lo, hi in (
        ("M3 screw", 1.47, 0.9, TOP + 0.15),
        ("M3 head", 2.65, TOP, TOP + 1.8),
    ):
        keep(cyl(name, x, y, r, lo, hi), fast, silver, "fastener")
for name, points in centres.items():
    for x, y in points:
        r = 1 if name == "buck" else 1.25
        keep(
            cyl("Mount screw", x, y, r, DECK + 0.5, PCB_TOP + 0.35),
            fast,
            silver,
            "fastener",
        )
        keep(
            cyl(
                "Mount screw head",
                x,
                y,
                1.8 if name == "buck" else 2.2,
                PCB_TOP,
                PCB_TOP + 1.45,
            ),
            fast,
            silver,
            "fastener",
        )


def bounds(which, bb):
    a = deck_xy(which, *bb[0])
    b = deck_xy(which, *bb[1])
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def populated(which, ref, info, x1, y1, x2, y2):
    if ref.startswith("H"):
        return
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    if ref.startswith("J"):
        role = info["footprint"]
        if which == "carrier":
            family = "PH" if "PH_" in role else ("VH" if "VH_" in role else "XH")
            h = {"PH": 8.0, "XH": 9.8, "VH": 16.5}[family]
            w = x2 - x1 - 0.5
            d = {"PH": 4.5, "XH": 5.75, "VH": 10.5}[family]
            base = PCB_TOP
            record_box(
                which + " " + ref + " header",
                (cx - w / 2, cy - d / 2, base, cx + w / 2, cy + d / 2, base + h * 0.53),
                plug,
                cream,
                "jack",
            )
            kn = which + " " + ref + " plug"
            record_box(
                kn,
                (
                    cx - w / 2 + 0.25,
                    cy - d / 2 + 0.18,
                    base + h * 0.53,
                    cx + w / 2 - 0.25,
                    cy + d / 2 - 0.18,
                    base + h,
                ),
                plug,
                dark,
                "plug",
            )
            service[kn] = dict(
                x=cx, y=cy, z=base + h, axis=[0, 0, 1], height=h, group=family
            )
        else:
            # PH side-entry J1 points left, J2 right, as their mated footprints require.
            out = -1 if ref == "J1" else 1
            record_box(
                which + " " + ref + " header",
                (x1 + 0.2, y1 + 0.25, PCB_TOP, x2 - 0.2, y2 - 0.25, PCB_TOP + 4.8),
                plug,
                cream,
                "jack",
            )
            face = x1 + 0.2 if out == -1 else x2 - 0.2
            xx = sorted([face, face + out * 4.3])
            kn = which + " " + ref + " plug"
            record_box(
                kn,
                (xx[0], y1 + 0.67, PCB_TOP + 0.45, xx[1], y2 - 0.67, PCB_TOP + 4.45),
                plug,
                dark,
                "plug",
            )
            service[kn] = dict(
                x=face + out * 4.3,
                y=cy,
                z=PCB_TOP + 2.45,
                axis=[out, 0, 0],
                height=4.8,
                group="PH side",
            )
        return
    # Conservative family height above seated PCB; horizontal bounds use its
    # actual footprint courtyard. Tall removable devices are separately identified.
    f = info["footprint"]
    val = info["value"]
    back = info["back"]
    h = 1.65
    if "CP_" in f:
        h = 12.2
    if ref[0] == "K":
        h = 16.5 if which == "carrier" else 11.0
    if ref == "U1":
        h = 13.5 if which == "carrier" else 11.5
    if which == "carrier" and ref in ("U14", "U15", "U16"):
        h = 13.2
    if ref == "U2":
        h = 12.5
    if "DIP" in f:
        h = max(h, 7.5)
    z0, z1 = (PCB_TOP - 1.6 - h, PCB_TOP - 1.6) if back else (PCB_TOP, PCB_TOP + h)
    record_box(
        which + " " + ref + " " + val,
        (x1 + 0.15, y1 + 0.15, z0, x2 - 0.15, y2 - 0.15, z1),
        material=green
        if "Socket" in f
        else (silver if ref[0] == "C" and h > 4 else charcoal),
    )


for which, b in BOARD.items():
    part = EXTRUDE(
        which + " PCB",
        [(X0 + x, Y0 + y) for x, y in [deck_xy(which, *p) for p in b["outline"]]],
        PCB_TOP - 1.6,
        PCB_TOP,
    )
    for x, y in centres[which]:
        hole(part, x, y, 2.7, PCB_TOP - 2, PCB_TOP + 0.4)
    keep(part, boards, green, "pcb")
    for ref, info in b["parts"].items():
        populated(which, ref, info, *bounds(which, info["bounds"]))
bx, by = BUCK
buck = box(
    "Pololu 2851 PCB",
    bx - 8.89,
    by - 10.16,
    bx + 8.89,
    by + 10.16,
    PCB_TOP - 1.6,
    PCB_TOP,
)
for x, y in BUCK_HOLES:
    hole(buck, x, y, 2.1844, PCB_TOP - 2, PCB_TOP + 0.3)
pad_row = [(bx - 3.175 + 2.54 * i, by - 8.89) for i in range(5)]
for x, y in pad_row:
    hole(buck, x, y, 1.02, PCB_TOP - 2, PCB_TOP + 0.4)
keep(buck, boards, green, "pcb")
record_box(
    "D24V50F5 switching parts",
    (bx - 7.4, by - 4, PCB_TOP, bx + 6.5, by + 6, PCB_TOP + 6.1),
)
record_box(
    "D24V50F5 underside allowance",
    (bx - 5.6, by - 3, PCB_TOP - 2.67, bx + 5.6, by + 6, PCB_TOP - 1.6),
)
for i, net in enumerate(("VIN", "GND-A", "GND-B", "VOUT")):
    px, py = pad_row[i + 1]
    endx = bx + 3.175 + (i - 1.5) * 0.49
    tube(
        "Buck termination " + net,
        [
            (px, py, PCB_TOP - 0.50),
            (px, py, PCB_TOP + 2.3),
            (endx, py, PCB_TOP + 6.5),
            (endx, py, PCB_TOP + 8.5),
        ],
        0.36,
        orange if net == "VIN" else signal,
        net,
    )
text("Power caption", "5 V  /  SERVO", bx, by + 13, TOP + 0.02, 2.2)
text("Aux caption", "AX09    ISOLATED", 86, 139, TOP + 0.02, 2.1)
text("Tray identifier", "TRIACT   /   TRANSFER", 103, 2.8, TOP + 0.02, 3.0)
# Wire service runs. Filed end roles are electrical functions at the open
# field-loom boundary; the board-to-buck and AX09-primary links are continuous.
for ref in (1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15):
    q = service[f"carrier J{ref} plug"]
    x, y, z = q["x"], q["y"], q["z"]
    ex, ey, r = field_exits[ref]
    high = 76.0 + (ref - 11) * 2 if ref in (11, 12, 13) else z + 17.0
    pts = [(x, y, z), (x, y, high), (ex, ey, high), (ex, ey, DECK - 2.0)]
    role = {
        1: "EXT panel pigtail",
        3: "NC field chain and reset",
        4: "Witness bank A",
        5: "Witness bank B",
        6: "Witness bank C",
        7: "Witness bank D",
        8: "X winding and presence",
        9: "Y winding and presence",
        10: "Index winding and presence",
        11: "Jaw servo",
        12: "Stage clip servo",
        13: "Comb servo",
        15: "Index brake",
    }
    tube(
        "Field " + str(ref) + " " + role[ref],
        pts,
        r,
        orange if ref == 15 else dark,
        role[ref],
    )
q = service["carrier J2 plug"]
t = service["aux J1 plug"]
x, y, z = q["x"], q["y"], q["z"]
tube(
    "J2 to AX09 J1",
    [
        (x, y, z),
        (x, y, 79),
        (4.0, y, 79),
        (4.0, 112, 66),
        (7.0, t["y"], t["z"]),
        (t["x"], t["y"], t["z"]),
    ],
    1.95,
    signal,
    "carrier J2 to AX09 tile J1",
)
q = service["carrier J14 plug"]
x, y, z = q["x"], q["y"], q["z"]
tube(
    "J14 to converter",
    [
        (x, y, z),
        (x, y, 82),
        (199, y, 82),
        (199, by - 8.89, 72),
        (bx + 3.175, by - 8.89, 72),
        (bx + 3.175, by - 8.89, PCB_TOP + 8.5),
    ],
    1.65,
    signal,
    "J14 to soldered VIN/GND/VOUT/GND of external buck",
)
t = service["aux J2 plug"]
x, y, z = t["x"], t["y"], t["z"]
tube(
    "AX09 field tail",
    [(x, y, z), (144, y, z), (144, 134, TOP + 2)],
    1.6,
    dark,
    "AX09 field panel feed",
)
# Leave wires at their lacing exits. The flexible cable beyond each boundary is
# cut to the installed mechanism; static reach is checked separately.
for n, q in service.items():
    data[n] = q
(OUT / "interfaces.json").write_text(
    json.dumps(
        dict(
            origin_mm=[X0, Y0, 0],
            deck_mm=[WIDTH, DEPTH, DECK, TOP],
            mounts=centres,
            feet=FEET,
            ports=data,
            field_exits=field_exits,
            component_bounds=hardware,
        ),
        indent=2,
    )
    + "\n"
)
installed.collection.children.link(assembly)
# Open on the tray with the entire R4 installed scene available as another scene.
cam_data = bpy.data.cameras.new("Service view")
cam = bpy.data.objects.new("Tray camera", cam_data)
scene.collection.objects.link(cam)
target = Vector((X0 + WIDTH / 2, Y0 + DEPTH / 2, 35))
cam.location = target + Vector((100, -180, 260))
cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
cam_data.type = "ORTHO"
cam_data.ortho_scale = 292
cam_data.clip_end = 3000
scene.camera = cam
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.color_type = "MATERIAL"
scene.display.shading.light = "STUDIO"
scene.display.shading.show_shadows = True
scene.display.shading.show_cavity = True
scene.display.shading.cavity_type = "WORLD"
scene.display.shading.background_type = "WORLD"
scene.world = bpy.data.worlds.new("Service backdrop")
scene.world.color = (0.85, 0.86, 0.83)
scene.render.resolution_x = 1300
scene.render.resolution_y = 1040
scene.render.resolution_percentage = 100
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "Loader-tray.blend"), compress=True)
scene.render.filepath = str(OUT / "assembly.png")
bpy.ops.render.render(write_still=True)
