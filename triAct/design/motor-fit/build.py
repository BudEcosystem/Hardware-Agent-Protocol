"""Build an independent stock stepper envelope and printable mount from the R4 library."""

import argparse
import hashlib
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import convex_hull_2d

HOME = Path(__file__).resolve().parent
DX = -15.5
CLOCK = math.radians(-8)
FRONT = 29.0
GEAR_LOW, GEAR_HIGH = 25.45, 28.25
MOTOR = "Selected winding / "
SEAT = "Trial floor and motor seat"
PINION = "17T pinion, shaft fit coupon"
EXCLUDE = ("Motor •", "Cradle • motor tie", "Gear • 17T", "Cradle • floor")


def xy(u, v, angle=CLOCK):
    return (
        DX - math.sin(angle) * u + math.cos(angle) * v,
        math.cos(angle) * u + math.sin(angle) * v,
    )


def mesh(name, verts, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(verts, [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def extrusion(name, poly, low, high):
    n = len(poly)
    faces = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
    faces += [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
    # Normalize upward face orientation after transforming a clockwise outline.
    p = np.asarray(poly)
    area = np.sum(p[:, 0] * np.roll(p[:, 1], -1) - p[:, 1] * np.roll(p[:, 0], -1))
    if area < 0:
        faces = [tuple(reversed(f)) for f in faces]
    return mesh(name, [(x, y, z) for z in (low, high) for x, y in poly], faces)


def cyl(name, x, y, r, lo, hi, n=72, angle=0):
    return extrusion(
        name,
        [
            (
                x + r * math.cos(angle + i * math.tau / n),
                y + r * math.sin(angle + i * math.tau / n),
            )
            for i in range(n)
        ],
        lo,
        hi,
    )


def rect(name, u0, u1, v0, v1, lo, hi):
    return extrusion(
        name, [xy(u, v) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))], lo, hi
    )


def boolean(part, tool, op):
    bpy.context.view_layer.objects.active = part
    modifier = part.modifiers.new(op, "BOOLEAN")
    modifier.operation = op
    modifier.solver = "EXACT"
    modifier.object = tool
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    bpy.data.objects.remove(tool, do_unlink=True)
    return part


def color(obj, name, rgb):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.diffuse_color = (*rgb, 1)
    obj.data.materials.clear()
    obj.data.materials.append(m)
    obj.color = (*rgb, 1)
    return obj


def geometry(o):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = o.evaluated_get(dg)
    m = ev.to_mesh()
    m.calc_loop_triangles()
    v = np.array([ev.matrix_world @ t.co for t in m.vertices])
    f = [tuple(t.vertices) for t in m.loop_triangles]
    ev.to_mesh_clear()
    return v, f, BVHTree.FromPolygons(v.tolist(), f, all_triangles=True)


def fixture():
    floor = cyl(SEAT, 0, 0, 23.30, 19.55, 21.35, 160)
    boolean(floor, cyl("cut center", 0, 0, 8.89, 18, 22.5), "DIFFERENCE")
    # Two high columns secure the motor with captured M2 nuts at the floor.
    for u in (-10, 10):
        x, y = xy(u, 0)
        boolean(floor, cyl("column", x, y, 2.8, 21.15, FRONT), "UNION")
    bridge = rect("crossbeam", -10, 10, -2.45, 2.45, 27.2, FRONT)
    boolean(bridge, cyl("center rim", DX, 0, 5.65, 27.2, FRONT), "UNION")
    # The two gears share part of the plane under the seat; keep teeth out.
    boolean(
        bridge, cyl("17T clearance", DX, 0, 4.99, 25, GEAR_HIGH + 0.28), "DIFFERENCE"
    )
    boolean(bridge, cyl("45T clearance", 0, 0, 11.98, 25, FRONT + 0.10), "DIFFERENCE")
    boolean(floor, bridge, "UNION")
    boolean(floor, cyl("pilot passage", DX, 0, 3.10, 24, FRONT + 0.5), "DIFFERENCE")
    for u in (-10, 10):
        x, y = xy(u, 0)
        boolean(floor, cyl("M2 through", x, y, 1.10, 19, FRONT + 0.5), "DIFFERENCE")
        boolean(
            floor,
            cyl("M2 nut recess", x, y, 4.20 / math.sqrt(3), 19.4, 21.65, 6, CLOCK),
            "DIFFERENCE",
        )
    for a in (30, 150):
        x, y = 21.7 * math.cos(math.radians(a)), 21.7 * math.sin(math.radians(a))
        boolean(floor, cyl("M1.6 through", x, y, 0.90, 19, 22.5), "DIFFERENCE")
    notch = extrusion(
        "stay relief",
        [(-7.30, -28), (7.30, -28), (7.30, -17.65), (-7.30, -17.65)],
        19.0,
        22.0,
    )
    boolean(floor, notch, "DIFFERENCE")
    return color(floor, "Printed polymer / ochre", (0.88, 0.53, 0.12))


def stock(terminal_radius=8.35):
    circle = [
        (7.5 * math.cos(i * math.tau / 100), 7.5 * math.sin(i * math.tau / 100))
        for i in range(100)
    ]
    outline = circle + [(u, v) for u in (-11.5, 11.5) for v in (-1.7, 1.7)]
    points = [outline[i] for i in convex_hull_2d([Vector(p) for p in outline])]
    flange = extrusion(
        MOTOR + "23 mm flange", [xy(*p) for p in points], FRONT, FRONT + 0.8
    )
    for u in (-10, 10):
        boolean(
            flange,
            cyl("ear radius", *xy(u, 0), 1.15, FRONT - 0.1, FRONT + 0.9),
            "DIFFERENCE",
        )
        out = 12.2 if u > 0 else -12.2
        boolean(
            flange,
            rect(
                "open slot",
                min(u, out),
                max(u, out),
                -1.15,
                1.15,
                FRONT - 0.1,
                FRONT + 0.9,
            ),
            "DIFFERENCE",
        )
    parts = [
        flange,
        cyl(MOTOR + "15 mm can", DX, 0, 7.5, FRONT + 0.8, FRONT + 12, 100),
        cyl(MOTOR + "6 mm pilot", DX, 0, 3, FRONT - 0.5, FRONT, 80),
        cyl(MOTOR + "variable shaft", DX, 0, 0.75, FRONT - 4.5, FRONT, 64),
        cyl(MOTOR + "rear cap envelope", DX, 0, 2.8, FRONT + 12, FRONT + 13),
    ]
    for p in parts:
        color(p, "Stock motor / metal", (0.33, 0.48, 0.55))
    # Non-dimensioned mold and pin axial positions are proxies from the scaled
    # catalog outline. Overall 2 mm MAX terminal protrusion is manufacturer data.
    molding = rect(
        MOTOR + "terminal molding proxy", -3.5, 3.5, 6.5, 8.05, FRONT + 3.2, FRONT + 7.7
    )
    color(molding, "Insulator / black", (0.12, 0.17, 0.19))
    parts.append(molding)
    pins = []
    for i, u in enumerate((-3, -1, 1, 3)):
        p = rect(
            MOTOR + f"0.42 square terminal {i + 1}",
            u - 0.21,
            u + 0.21,
            7.40,
            terminal_radius,
            FRONT + 5.25,
            FRONT + 5.67,
        )
        color(p, "Terminal / brass", (0.76, 0.58, 0.22))
        parts.append(p)
        pins.append(p)
    return parts, pins


def gear_from_r4(original):
    gear = original.copy()
    gear.data = original.data.copy()
    gear.name = PINION
    bpy.context.scene.collection.objects.link(gear)
    for v in gear.data.vertices:
        r = math.hypot(v.co.x, v.co.y)
        if abs(r - 1.56) < 0.0001:
            v.co.x *= 0.765 / r
            v.co.y *= 0.765 / r
        v.co.z += GEAR_LOW - 26
    gear.data.update()
    return color(gear, "Trial pinion / brass", (0.91, 0.64, 0.23))


def screws_and_spacers():
    parts = []
    for u in (-10, 10):
        x, y = xy(u, 0)
        shaft = cyl(
            "Motor mounting / M2x10 simplified thread envelope",
            x,
            y,
            1,
            FRONT + 0.8 - 10,
            FRONT + 0.8,
        )
        head = cyl("Motor mounting / socket head", x, y, 1.90, FRONT + 0.8, FRONT + 2.8)
        boolean(
            head, cyl("socket", x, y, 0.85, FRONT + 1.75, FRONT + 3, 6), "DIFFERENCE"
        )
        nut = cyl(
            "Motor mounting / M2 hex nut",
            x,
            y,
            4 / math.sqrt(3),
            20.05,
            21.65,
            6,
            CLOCK,
        )
        boolean(nut, cyl("thread envelope", x, y, 1, 19.95, 21.75), "DIFFERENCE")
        parts.extend([shaft, head, nut])
    for a in (30, 150):
        x, y = 21.7 * math.cos(math.radians(a)), 21.7 * math.sin(math.radians(a))
        washer = cyl("Floor mounting / 1.05 spacer", x, y, 1.4, 18.50, 19.55)
        boolean(washer, cyl("washer hole", x, y, 0.90, 18.4, 19.65), "DIFFERENCE")
        nut = cyl(
            "Floor mounting / M1.6 hex nut",
            x,
            y,
            3.2 / math.sqrt(3),
            21.35,
            22.65,
            6,
            math.radians(a + 30),
        )
        boolean(nut, cyl("nut hole", x, y, 0.8, 21.2, 22.8), "DIFFERENCE")
        shaft = cyl("Floor mounting / M1.6x6 shank", x, y, 0.80, 16.85, 22.85)
        parts.extend([washer, nut, shaft])
    return [color(p, "Fasteners / stainless", (0.53, 0.58, 0.62)) for p in parts]


def wire(name, coords, radius):
    c = bpy.data.curves.new(name, "CURVE")
    c.dimensions = "3D"
    c.resolution_u = 10
    c.bevel_depth = radius
    c.bevel_resolution = 3
    c.use_fill_caps = True
    sp = c.splines.new("BEZIER")
    sp.bezier_points.add(len(coords) - 1)
    for b, pt in zip(sp.bezier_points, coords):
        b.co = pt
        b.handle_left_type = b.handle_right_type = "AUTO"
    o = bpy.data.objects.new(name, c)
    bpy.context.scene.collection.objects.link(o)
    return color(o, "Motor lead / green", (0.15, 0.62, 0.45))


def leads():
    # Four insulated conductors routed to a service tail near the controller PCB
    # zone. The terminal solder and unspecified board connector are open fit items.
    result = []
    for i, u in enumerate((-3, -1, 1, 3)):
        lane = 31.67 - i * 0.61
        pts = [
            (*xy(u, 8.30), FRONT + 5.46),
            (*xy(u, 8.33), FRONT + 4.65),
            (*xy(u, 8.33), lane + 0.40),
            (*xy(u - 0.45, 8.33), lane),
            (*xy(-6.1, 8.33), lane),
            (*xy(-8.5, 7.9), lane),
            (*xy(-11, 6.85), lane),
            (*xy(-13, 6.1), lane),
        ]
        result.append(wire(f"Proposed lead {i + 1}", pts, 0.235))
    return result


def export_stl(part, path):
    obj = part.copy()
    obj.data = part.data.copy()
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    target = geometry(obj)[0].min(axis=0)
    obj.location.z -= target[2]
    # Center at the part axis for slicer import.
    if part.name == PINION:
        obj.location.x -= DX
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.wm.stl_export(
        filepath=str(path),
        export_selected_objects=True,
        use_scene_unit=False,
        forward_axis="Y",
        up_axis="Z",
    )
    bpy.data.objects.remove(obj, do_unlink=True)


def check_objects(work, obstacles):
    def parts(objects):
        result = []
        for o in objects:
            if o.type not in {"MESH", "CURVE"}:
                continue
            v, f, t = geometry(o)
            if len(v):
                result.append((o.name, v, np.asarray(f), t, v.min(0), v.max(0)))
        return result

    ws, obs = parts(work), parts(obstacles)
    contacts = []
    for an, av, af, at, al, ah in ws:
        for bn, bv, bf, bt, bl, bh in obs:
            if np.any(al > bh) or np.any(bl > ah):
                continue
            ov = at.overlap(bt)
            if ov:
                mid = av[af[ov[0][0]]].mean(0)
                contacts.append([an, bn, mid.round(3).tolist()])
    return contacts


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(str(args.source.resolve())) as (src, dst):
        dst.collections = ["Pod"]
    base = dst.collections[0]
    sc = bpy.context.scene
    sc.name = "R4 stock motor fit"
    sc.collection.children.link(base)
    bpy.context.view_layer.update()
    retained = [o for o in base.all_objects if not o.name.startswith(EXCLUDE)]
    pinion = gear_from_r4(base.all_objects["Gear • 17T motor pinion"])
    for o in list(base.all_objects):
        if o not in retained:
            bpy.data.objects.remove(o, do_unlink=True)
    bezel = base.all_objects["Housing • undercut service bezel"]
    for deg in (30, 150):
        a = math.radians(deg)
        boolean(
            bezel,
            cyl(
                "M1.6 rear clearance",
                21.7 * math.cos(a),
                21.7 * math.sin(a),
                0.90,
                16.3,
                18.7,
            ),
            "DIFFERENCE",
        )
    seat = fixture()
    stock()
    screws_and_spacers()
    leads()
    bpy.context.view_layer.update()
    sc["origin"] = str(args.source.name)
    sc["r4_sha256"] = hashlib.sha256(args.source.read_bytes()).hexdigest()
    sc["fit_condition"] = (
        "Four terminal tips formed to maximum 0.85 mm beyond barrel; full-length control is tested by verify.py."
    )
    sc["stock_catalog"] = (
        "MinebeaMitsumi PM15S-020 catalog p. 21; shaft projection 4.5 mm is an example."
    )
    export_stl(seat, out / "motor-seat.stl")
    export_stl(pinion, out / "17T-pinion-fit-coupon.stl")
    for o in retained:
        if o.name.startswith(
            (
                "Housing • warm pearl jacket",
                "Housing • undercut service bezel",
                "Manual •",
                "Handwheel •",
                "Housing • dial reveal",
            )
        ):
            o.hide_set(True)
    bpy.context.view_layer.objects.active = seat
    seat.select_set(True)
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 0.001
    for scr in bpy.data.screens:
        for area in scr.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_distance = 95
                area.spaces.active.region_3d.view_location = Vector((-4, 0, 31))
                area.spaces.active.shading.color_type = "MATERIAL"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "PM15S-fit.blend"), compress=True)


if __name__ == "__main__":
    main()
