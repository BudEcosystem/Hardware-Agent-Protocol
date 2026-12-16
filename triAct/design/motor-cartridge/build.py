"""Editable cartridge for full-length PM15S terminals, based on the isolated vendor fit study."""

import argparse
import hashlib
import importlib.util
import math
import sys
from pathlib import Path

import bpy
import bmesh
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "motor-fit"
spec = importlib.util.spec_from_file_location("stock_motor_fit", BASE / "build.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
cyl, prism, boolean, xy = base.cyl, base.extrusion, base.boolean, base.xy

COLLAR = "Cartridge | One-piece sliding dog collar"
FORK = "Cartridge | Selector fork and tongue"
PAD = "Cartridge | Removable thumb cap"
PIN = "Cartridge | M1.2 retaining screw"
SEAT = "Cartridge | Seat with four-way lead comb"
GAUGE = "Gauge | D mandrel"
CAP_GAUGE = "Gauge | Full terminal and solder envelope"
SHAFT = "Cartridge | Machined D shaft"
HEAD = "Cartridge | Reflective head carrier"
CLAMP = "Cartridge | Split pinion hub"
CLAMP_SCREW = "Cartridge | Pinion pinch screw"
GOLD = ("Machined drive member", (0.77, 0.52, 0.21))
MINT = ("Printed lead guide", (0.27, 0.53, 0.49))
BLUE = ("Stock winding insulation", (0.18, 0.36, 0.43))
PRINTS = {
    COLLAR: "dog-collar",
    FORK: "selector-fork",
    PAD: "thumb-cap",
    SEAT: "motor-seat-comb",
    GAUGE: "d-mandrel",
    CAP_GAUGE: "terminal-envelope-gauge",
    base.PINION: "pinion-fit-gauge",
    "Gear • 45T driven idler": "idler-with-dogs",
    HEAD: "dual-head-envelope-gauge",
}


def box(name, x0, x1, y0, y1, z0, z1):
    return prism(name, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0, z1)


def arc(name, ri, ro, a0, a1, lo, hi):
    angles = np.linspace(math.radians(a0), math.radians(a1), 50)
    points = [(ro * math.cos(a), ro * math.sin(a)) for a in angles]
    points += [(ri * math.cos(a), ri * math.sin(a)) for a in reversed(angles)]
    return prism(name, points, lo, hi)


def axis_bore(name, x, y, z, radius, direction, length):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64, radius=radius, depth=length, location=(x, y, z)
    )
    part = bpy.context.object
    part.name = name
    part.rotation_euler = Vector(direction).to_track_quat("Z", "Y").to_euler()
    bpy.context.view_layer.update()
    return part


def melt(obj):
    # Bake R4 bevels before precise seat/slot cuts and export.
    bpy.context.view_layer.objects.active = obj
    for m in list(obj.modifiers):
        bpy.ops.object.modifier_apply(modifier=m.name)


def weld(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)
    bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=1e-6)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def exterior_hash():
    parts = sorted(
        (
            o
            for o in bpy.data.objects
            if o.type == "MESH"
            and o.name.startswith(("Housing •", "Handwheel •", "Stay •", "Cable port •", "Cup •"))
        ),
        key=lambda o: o.name,
    )
    digest = hashlib.sha256()
    for o in parts:
        v, f, _ = base.geometry(o)
        digest.update(o.name.encode())
        digest.update(np.asarray(v, dtype="<f4").tobytes())
        digest.update(np.asarray(f, dtype="<i4").tobytes())
    return len(parts), digest.hexdigest()


def flat_tool(name, r, flat_x, lo, hi):
    p = cyl(name, 0, 0, r, lo, hi, 144)
    return boolean(p, box("mill flat", flat_x, 5, -5, 5, lo - 0.1, hi + 0.1), "DIFFERENCE")


def manual():
    data = bpy.data.objects
    for obj in list(data):
        if obj.name.startswith(
            (
                "Clutch • sliding",
                "Clutch • lifting",
                "Clutch • selector groove",
                "Release • shifter fork",
                "Release • fork stem",
                "Output • selector spline",
            )
        ):
            bpy.data.objects.remove(obj, do_unlink=True)
    shaft = data["Output • common spindle"]
    melt(shaft)
    shaft.name = SHAFT
    boolean(shaft, box("D mill", 2.32, 4, -4, 4, 28.12, 36.86), "DIFFERENCE")
    collar = cyl(COLLAR, 0, 0, 5.60, 30.26, 30.77, 144)
    boolean(collar, cyl("stepped lower shoulder", 0, 0, 4.78, 30.74, 31.16, 144), "UNION")
    boolean(collar, cyl("waist", 0, 0, 3.90, 31.14, 33.03, 144), "UNION")
    boolean(collar, cyl("upper lip", 0, 0, 4.78, 33.00, 34.06, 144), "UNION")
    for i in range(3):
        boolean(
            collar,
            arc("castellated drive dog", 4.61, 5.55, i * 120 + 63.5, i * 120 + 116.5, 28.95, 30.29),
            "UNION",
        )
    boolean(collar, flat_tool("D broach", 3.18, 2.50, 28.5, 34.6), "DIFFERENCE")
    base.color(collar, *GOLD)
    fork = arc(FORK, 4.13, 7.45, -68, 68, 31.39, 32.79)
    boolean(fork, box("stem", 6.8, 24.8, -1.17, 1.17, 31.56, 32.76), "UNION")
    boolean(fork, box("tongue", 24.1, 26.56, -0.88, 0.88, 31.52, 33.32), "UNION")
    boolean(
        fork,
        axis_bore("M1.2 x 0.25 tap pilot", 25.18, 0, 32.42, 0.475, (1, 0, 0), 3.06),
        "DIFFERENCE",
    )
    base.color(fork, *BLUE)
    pad = data["Release • clutch selector"]
    melt(pad)
    pad.name = PAD
    boolean(pad, box("stand proud of escutcheon", 20, 26.56, -6, 6, 25, 37), "DIFFERENCE")
    for ridge in [o for o in data if o.name.startswith("Release • tactile ridge")]:
        melt(ridge)
        boolean(pad, ridge, "UNION")
    for a, b in ((-1.44, -0.99), (0.99, 1.44)):
        boolean(pad, box("anti-roll ear", 25.66, 26.64, a, b, 31.51, 33.31), "UNION")
    boolean(pad, axis_bore("screw clearance", 26.8, 0, 32.42, 0.69, (1, 0, 0), 3), "DIFFERENCE")
    boolean(pad, axis_bore("head seat", 27.94, 0, 32.42, 1.12, (1, 0, 0), 1.48), "DIFFERENCE")
    pin = axis_bore(PIN, 25.70, 0, 32.42, 0.60, (1, 0, 0), 3)
    boolean(pin, axis_bore("slotted low head", 27.47, 0, 32.42, 1.0, (1, 0, 0), 0.54), "UNION")
    boolean(pin, box("screwdriver slot", 27.50, 28, -1.2, 1.2, 32.27, 32.57), "DIFFERENCE")
    base.color(pin, *GOLD)
    gauge = flat_tool(GAUGE, 3, 2.32, 1.55, 16.5)
    boolean(gauge, cyl("grip", 0, 0, 5.7, 0, 1.60), "UNION")
    return gauge


def terminals():
    data = bpy.data.objects
    for obj in list(data):
        if obj.name.startswith(("Proposed lead", base.MOTOR + "0.42 square terminal")):
            bpy.data.objects.remove(obj, do_unlink=True)
    seat = data[base.SEAT]
    seat.name = SEAT
    # Captured lead comb grown from the load-bearing floor, below the encoder and above the idler.
    guide = base.rect("integral comb", -11.35, -9.75, 7.30, 10.28, 21.09, 34.88)
    for i in range(4):
        z = 33.15 - i * 1.05
        x, y = xy(-10.55, 8.92)
        direction = (-math.sin(base.CLOCK), math.cos(base.CLOCK), 0)
        boolean(guide, axis_bore("lead passage", x, y, z, 0.46, direction, 3), "DIFFERENCE")
    boolean(seat, guide, "UNION")
    base.color(seat, *MINT)
    items = []
    for i, u in enumerate((-3, -1, 1, 3)):
        metal = base.rect(
            f"Terminal {i+1} | Stock untrimmed pin", u - 0.21, u + 0.21, 7.40, 9.50, 34.25, 34.67
        )
        base.color(metal, *GOLD)
        # Joint and individual insulation are intentionally conservative occupied-volume gauges.
        # The stock section remains straight, with the stripped wire lapped on its side.
        boot = base.rect(
            f"Terminal {i+1} | Joint and insulation envelope",
            u - 0.51,
            u + 0.51,
            8.04,
            9.60,
            33.94,
            34.98,
        )
        base.color(boot, *BLUE)
        z = 33.15 - i * 1.05
        coords = [
            (*xy(u, 8.69), 34.37),
            (*xy(u, 8.56), 33.95),
            (*xy(u, 8.56), z + 0.42),
            (*xy(u - 0.43, 8.62), z),
            (*xy(-8.6, 8.92), z),
            (*xy(-10.55, 8.92), z),
            (*xy(-12.2, 8.92), z),
            (*xy(-14.0, 8.25), z),
        ]
        wire = base.wire(f"Terminal {i+1} | Insulated lead", coords, 0.265)
        items.append((metal, boot, wire))

    # Fit a dummy in the same two ears and pilot. Each finger reproduces the occupied
    # enclosure of a full pin and its solder/insulation envelope on the real motor datums.
    def duplicate(part):
        clone = part.copy()
        clone.data = part.data.copy()
        bpy.context.scene.collection.objects.link(clone)
        return clone

    gauge = duplicate(data[base.MOTOR + "23 mm flange"])
    gauge.name = CAP_GAUGE
    for part in (
        data[base.MOTOR + "15 mm can"],
        data[base.MOTOR + "6 mm pilot"],
        data[base.MOTOR + "rear cap envelope"],
        data[base.MOTOR + "terminal molding proxy"],
    ):
        boolean(gauge, duplicate(part), "UNION")
    for metal, boot, wire in items:
        for part in (metal, boot):
            boolean(gauge, duplicate(part), "UNION")
    return gauge


def stack():
    """Raise motor face 0.35, preserve the gear pair, open the stationary gear relief."""
    data = bpy.data.objects
    for o in data:
        if o.name.startswith(
            (base.MOTOR, "Terminal ", "Motor mounting / M2x10", "Motor mounting / socket head")
        ):
            o.location.z += 0.35
    seat = data[SEAT]
    for v in seat.data.vertices:
        if v.co.z > 26.9:
            v.co.z += 0.35
    seat.data.update()
    boolean(seat, cyl("idler clearance", 0, 0, 12.23, 25.10, 29.46, 144), "DIFFERENCE")
    boolean(seat, cyl("pinion clearance", base.DX, 0, 5.29, 25.05, 28.88, 144), "DIFFERENCE")
    # Order-specific straight 6.5 mm shaft example. The cut-free round shaft
    # slides into a split metal hub. A partial annular relief frees both jaws.
    shaft = data[base.MOTOR + "variable shaft"]
    for v in shaft.data.vertices:
        if v.co.z < base.FRONT - 4:
            v.co.z -= 2
    shaft.data.update()
    x = base.DX
    hub = cyl(CLAMP, x, 0, 2.90, 23.20, 25.27, 120)
    web = prism(
        "rear web",
        [(x + 2.89 * math.cos(a), 2.89 * math.sin(a)) for a in np.linspace(math.pi, math.tau, 72)],
        25.24,
        25.52,
    )
    boolean(hub, web, "UNION")
    boolean(hub, cyl("shaft bore", x, 0, 0.765, 23, 25.65, 96), "DIFFERENCE")
    boolean(hub, box("pinch slit", x - 0.11, x + 0.11, 0.2, 3.3, 23, 25.6), "DIFFERENCE")
    # Facing the open -X side before installing the external housing.
    boolean(
        hub, axis_bore("thread pilot", x + 1.36, 1.68, 24.32, 0.475, (1, 0, 0), 2.75), "DIFFERENCE"
    )
    boolean(
        hub,
        axis_bore("free jaw clearance", x - 1.5, 1.68, 24.32, 0.68, (1, 0, 0), 3.1),
        "DIFFERENCE",
    )
    boolean(
        hub, axis_bore("head clearance", x - 2.48, 1.68, 24.32, 1.12, (1, 0, 0), 2.12), "DIFFERENCE"
    )
    base.color(hub, *GOLD)
    screw = axis_bore(CLAMP_SCREW, x + 0.33, 1.68, 24.32, 0.60, (1, 0, 0), 3.50)
    boolean(screw, axis_bore("head", x - 1.69, 1.68, 24.32, 1.00, (1, 0, 0), 0.54), "UNION")
    boolean(screw, box("slot", x - 2.15, x - 1.76, 0.45, 2.9, 24.18, 24.46), "DIFFERENCE")
    base.color(screw, *BLUE)
    for dog in [o for o in data if o.name.startswith("Clutch • fixed drive dog")]:
        for v in dog.data.vertices:
            r = math.hypot(v.co.x, v.co.y)
            if r > 6.0:
                v.co.x *= 5.60 / r
                v.co.y *= 5.60 / r
        dog.data.update()
    # Keep the approved encoder's 24 marks and central shaft fit. Reduce only
    # the outer rim and mark edge, maintaining the 7 mm optical read radius.
    for o in list(data):
        if o.name.startswith(("Sensor • encoder wheel", "Sensor • code strip")):
            for v in o.data.vertices:
                r = math.hypot(v.co.x, v.co.y)
                if r > 7.4:
                    target = 7.30 if o.name.startswith("Sensor • encoder") else 7.24
                    v.co.x *= target / r
                    v.co.y *= target / r
            o.location.z += 0.85
            o.data.update()
        elif o.name.startswith(("Sensor • optical read head board", "Sensor • interrupter")):
            bpy.data.objects.remove(o, do_unlink=True)
    # Same 18.75 degree phase offset and 7 mm read radius as the board interface.
    # Parallel package sides leave space between adjacent encapsulations.
    carrier = arc(HEAD, 5.12, 17.6, -83, -36, 39.84, 40.64)
    base.color(carrier, "Prototype head PCB", (0.09, 0.32, 0.29))
    for i, deg in enumerate((-69.375, -50.625)):
        a = math.radians(deg)
        ca = math.cos(math.radians(-60))
        sa = math.sin(math.radians(-60))
        x, y = 7 * math.cos(a), 7 * math.sin(a)
        poly = [
            (x + ca * u - sa * v, y + sa * u + ca * v)
            for u, v in ((-1.25, -1), (1.25, -1), (1.25, 1), (-1.25, 1))
        ]
        base.color(
            prism(f"Read head {i+1} | VCNT2020 envelope", poly, 39.04, 39.84),
            "Reflective sensor package",
            (0.12, 0.12, 0.15),
        )
    for i, deg in enumerate((-72, -48)):
        a = math.radians(deg)
        x, y = 14.9 * math.cos(a), 14.9 * math.sin(a)
        boolean(seat, cyl("carrier boss", x, y, 1.75, 21.10, 39.84), "UNION")
        boolean(seat, cyl("M1.6 pilot", x, y, 0.625, 35.84, 39.99), "DIFFERENCE")
        boolean(carrier, cyl("carrier clearance", x, y, 0.91, 39.70, 40.8), "DIFFERENCE")
        screw = cyl(f"Read head {i+1} | M1.6 screw", x, y, 0.80, 36.64, 40.66)
        boolean(screw, cyl("M1.6 head", x, y, 1.40, 40.64, 41.64), "UNION")
        boolean(screw, cyl("M1.6 driver", x, y, 0.70, 41.00, 41.8, 6), "DIFFERENCE")
        base.color(screw, *GOLD)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, default=BASE / "review/PM15S-fit.blend")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    if Path(bpy.data.filepath).resolve() != args.source.resolve():
        bpy.ops.wm.open_mainfile(filepath=str(args.source.resolve()))
    exterior_count, exterior_digest = exterior_hash()
    gauges = [manual(), terminals()]
    stack()
    scene = bpy.context.scene
    scene.name = "PM15S full-terminal cartridge"
    scene["baseline_sha256"] = hashlib.sha256(args.source.read_bytes()).hexdigest()
    scene["baseline_exterior_mesh_count"] = exterior_count
    scene["baseline_exterior_sha256"] = exterior_digest
    scene["study"] = "Full-length stock terminals, guided 0.53 mm OD leads and 2.35 mm stroke."
    bpy.context.view_layer.update()
    for name, slug in PRINTS.items():
        obj = bpy.data.objects[name]
        if slug in ("idler-with-dogs", "pinion-fit-gauge", "dual-head-envelope-gauge"):
            joined = obj.copy()
            joined.data = obj.data.copy()
            bpy.context.scene.collection.objects.link(joined)
            melt(joined)
            weld(joined)
            mates = {
                "idler-with-dogs": [
                    o for o in bpy.data.objects if o.name.startswith("Clutch • fixed drive dog")
                ],
                "pinion-fit-gauge": [bpy.data.objects[CLAMP]],
                "dual-head-envelope-gauge": [
                    o for o in bpy.data.objects if "VCNT2020 envelope" in o.name
                ],
            }
            for dog in mates[slug]:
                part = dog.copy()
                part.data = dog.data.copy()
                bpy.context.scene.collection.objects.link(part)
                melt(part)
                weld(part)
                if not len(part.data.vertices):
                    raise ValueError("Empty coupon component: " + dog.name)
                boolean(joined, part, "UNION")
                if not len(joined.data.vertices):
                    raise ValueError("Empty Boolean union: " + slug + " / " + dog.name)
            base.export_stl(joined, out / (slug + ".stl"))
            bpy.data.objects.remove(joined, do_unlink=True)
        else:
            base.export_stl(obj, out / (slug + ".stl"))
    samples = bpy.data.collections.new("Bench gauges • remove before installation")
    scene.collection.children.link(samples)
    for i, g in enumerate(gauges):
        for c in list(g.users_collection):
            c.objects.unlink(g)
        samples.objects.link(g)
        g.location.x += 40 + i * 16
    bpy.context.view_layer.update()
    for scr in bpy.data.screens:
        for area in scr.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_distance = 85
                area.spaces.active.region_3d.view_location = Vector((-2, 0, 32))
                area.spaces.active.shading.color_type = "MATERIAL"
    scene.render.fps = 24
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "PM15S-cartridge.blend"), compress=True)


if __name__ == "__main__":
    main()
