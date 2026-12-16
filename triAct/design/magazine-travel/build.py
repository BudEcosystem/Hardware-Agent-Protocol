"""Build a registered six-shelf cassette, retained comb and print gauges from the saved R4 mesh."""

import argparse
import hashlib
import math
from pathlib import Path
import sys

import bpy
import bmesh
import numpy as np
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from travel import SCENE, LIFT, GATE  # noqa: E402

COLLECTION = "Slide transfer station"
BASE = HERE.parent / "review/TriAct.blend"
POSE = (-80, -144, 0)
BODY = "Cassette | printable shell"
COMB = "Cassette | printable comb"
PLATE = "Lift • receiver carriage"
GAUGE = "Gauge | slide and coverslip blank"
KEYS = [(-22.0, -15.7), (24.0, 15.2)]
SCREWS = [(-31.0, -16.1), (-31.0, 15.2)]


def object_from(name, vertices, faces, material=None):
    m = bpy.data.meshes.new(name)
    m.from_pydata(vertices, [], faces)
    m.update()
    obj = bpy.data.objects.new(name, m)
    bpy.context.scene.collection.objects.link(obj)
    if material:
        obj.data.materials.append(material)
    return obj


def extrude(name, points, z0, z1):
    n = len(points)
    verts = [(x, y, z) for z in (z0, z1) for x, y in points]
    f = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
    f += [(j, (j + 1) % n, (j + 1) % n + n, j + n) for j in range(n)]
    return object_from(name, verts, f)


def box(name, x0, x1, y0, y1, z0, z1):
    return extrude(name, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0, z1)


def circle(name, x, y, r, lo, hi, n=72):
    return extrude(
        name,
        [(x + r * math.cos(a), y + r * math.sin(a)) for a in np.arange(n) * math.tau / n],
        lo,
        hi,
    )


def cone(name, x, y, r0, r1, z0, z1):
    n = 72
    q = circle(name, x, y, r0, z0, z1, n)
    for v in list(q.data.vertices)[n:]:
        v.co.x = x + (v.co.x - x) * r1 / r0
        v.co.y = y + (v.co.y - y) * r1 / r0
    q.data.update()
    return q


def capsule(name, x, y, r, ex, lo, hi):
    points = []
    for dx, a0 in ((ex, -math.pi / 2), (-ex, math.pi / 2)):
        for a in np.linspace(a0, a0 + math.pi, 33):
            points.append((x + dx + r * math.cos(a), y + r * math.sin(a)))
    return extrude(name, points, lo, hi)


def boolean(body, tool, kind):
    bpy.context.view_layer.objects.active = body
    m = body.modifiers.new(kind, "BOOLEAN")
    m.operation = kind
    m.object = tool
    m.solver = "EXACT"
    bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.data.objects.remove(tool, do_unlink=True)
    if not body.data.polygons:
        raise RuntimeError(f"Empty boolean {body.name}: {kind}")
    return body


def clone(obj):
    c = obj.copy()
    c.data = obj.data.copy()
    bpy.context.scene.collection.objects.link(c)
    return c


def original_parts(scene, loader):
    scene.frame_set(1)
    requested = set(loader.all_objects)
    graph = bpy.context.evaluated_depsgraph_get()
    records = {}
    for item in graph.object_instances:
        ev = item.object
        o = ev.original
        if not item.is_instance or o not in requested or o.type != "MESH" or o.name in records:
            continue
        m = ev.to_mesh()
        xyz = (
            np.array([v.co[:] for v in m.vertices]) @ np.asarray(item.matrix_world)[:3, :3].T
            + np.asarray(item.matrix_world)[:3, 3]
            - POSE
        )
        faces = [tuple(f.vertices) for f in m.polygons]
        mats = tuple(o.data.materials)
        records[o.name] = (xyz, faces, mats[0] if mats else None)
        ev.to_mesh_clear()
    return records


def finish_print(part):
    bm = bmesh.new()
    bm.from_mesh(part.data)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=0.00006)
    bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=0.000015)
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bm.to_mesh(part.data)
    bm.free()
    part.data.update()


def stl(part, output, orientation):
    finish_print(part)
    c = clone(part)
    if orientation == "back":
        rot = Matrix.Rotation(math.pi / 2, 4, "Y")
    elif orientation == "on-guide":
        rot = Matrix.Rotation(-math.pi / 2, 4, "X")
    else:
        rot = Matrix.Identity(4)
    c.data.transform(rot)
    points = np.array([v.co[:] for v in c.data.vertices])
    c.location = (
        -float(np.mean([points[:, 0].min(), points[:, 0].max()])),
        -float(np.mean([points[:, 1].min(), points[:, 1].max()])),
        -float(points[:, 2].min()),
    )
    bpy.ops.object.select_all(action="DESELECT")
    c.select_set(True)
    bpy.context.view_layer.objects.active = c
    bpy.ops.wm.stl_export(
        filepath=str(output),
        export_selected_objects=True,
        use_scene_unit=False,
        forward_axis="Y",
        up_axis="Z",
    )
    bpy.data.objects.remove(c, do_unlink=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, default=BASE)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(a.source.resolve()))
    scene = bpy.data.scenes[SCENE]
    bpy.context.window.scene = scene
    loader = bpy.data.collections[COLLECTION]
    orig = original_parts(scene, loader)
    lift = bpy.data.objects[LIFT]
    gate = bpy.data.objects[GATE]
    scratch = bpy.data.scenes.new("Cassette manufacturing workspace")
    bpy.context.window.scene = scratch

    def take(name):
        v, f, m = orig[name]
        return object_from("machining | " + name, v, f, m)

    def color(obj, source):
        if orig[source][2]:
            obj.data.materials.append(orig[source][2])
        return obj

    def install(obj, name, parent, replace=None):
        if replace is not None:
            bpy.data.objects.remove(replace, do_unlink=True)
        for c in list(obj.users_collection):
            c.objects.unlink(obj)
        loader.objects.link(obj)
        obj.name = name
        obj.parent = parent

    # All structural shelf parts are evaluated R4 solids. Leave actuator, guide pin and
    # spring mechanical components individually replaceable in the assembly.
    body_names = [
        n
        for n in orig
        if n.startswith(("Cassette • ", "Slot "))
        and not ("retaining tooth" in n or "tooth return" in n)
    ]
    body_names = [n for n in body_names if not n.startswith("Slot index")]
    body_names += [
        n
        for n in orig
        if n.startswith(
            ("Comb guide • fixed support", "Comb spring • fixed seat", "Comb actuator • clamp")
        )
    ]
    floor = "Cassette • removable floor"
    body_names.remove(floor)
    shell = take(floor)
    boolean(shell, box("flatten register underside", -45, 45, -25, 25, 126, 130.0), "DIFFERENCE")
    for x, y in SCREWS:
        boolean(shell, circle("M2 clearance", x, y, 1.13, 129, 133), "DIFFERENCE")
        boolean(
            shell, cone("flush M2 countersink", x, y, 1.13, 2.38, 130.941, 132.191), "DIFFERENCE"
        )
    # Bridge the catalog illustration's 0.55 mm air below its removable lifting grip.
    # Join each disconnected side above the distal stop and keep the central viewing channel.
    for s in (-1, 1):
        boolean(
            shell,
            box("grip root", 37.95, 40.08, 11 * s - 2.0, 11 * s + 2.0, 131.65, 176.30),
            "UNION",
        )
    # Attach the cheeks/rails, then the grip/colour accent, to minimize coincident Boolean faces.
    order = sorted(body_names, key=lambda n: (int("lift-out" in n or "release" in n), n))
    for n in order:
        boolean(shell, take(n), "UNION")
    for i, (x, y) in enumerate(KEYS):
        cut = (
            circle("round locator bore", x, y, 1.63, 129, 132.1)
            if i == 0
            else capsule("relieved locator bore", x, y, 1.63, 0.40, 129, 132.1)
        )
        boolean(shell, cut, "DIFFERENCE")
    # Real coaxial holes at the fixed pin supports and a seated register for the
    # solenoid envelope. Insert the guide pin through the closed comb eye from above.
    boolean(shell, circle("guide pin bores", -21, 17, 1.09, 130.45, 174), "DIFFERENCE")
    boolean(shell, circle("solenoid socket", -16.5, 17, 2.89, 133.14, 141.94), "UNION")
    boolean(shell, circle("coil pocket", -16.5, 17, 2.30, 133.49, 142.04), "DIFFERENCE")
    boolean(shell, circle("plunger entry", -16.5, 17, 1.02, 133.02, 142.08), "DIFFERENCE")
    boolean(shell, box("flat print datum", 40.14, 43, -25, 25, 125, 184), "DIFFERENCE")
    stl(shell, out / "six-slot-cassette.stl", "back")
    # Bolts engage captive hex nuts in the stationary receiver on its underside.
    plate = take(PLATE)
    pins = []
    hardware = []
    for i, (x, y) in enumerate(KEYS, 1):
        boolean(plate, circle("reamed dowel socket", x, y, 1.50, 127.35, 131), "DIFFERENCE")
        pins.append(
            color(
                circle(f"Register | 3 mm dowel {i}", x, y, 1.50, 127.40, 131.61),
                "Lift • guide left",
            )
        )
    for i, (x, y) in enumerate(SCREWS, 1):
        boolean(plate, circle("M2 clearance", x, y, 1.12, 125, 131), "DIFFERENCE")
        boolean(
            plate,
            circle("M2 nut capture", x, y, 4.16 / math.sqrt(3), 125.8, 127.65, 6),
            "DIFFERENCE",
        )
        nut = circle("nut", x, y, 4 / math.sqrt(3), 126.05, 127.65, 6)
        boolean(nut, circle("nominal thread", x, y, 1.0, 125.9, 127.8), "DIFFERENCE")
        bolt = circle("bolt", x, y, 0.999, 125.76, 130.84)
        boolean(bolt, cone("90 degree flush head", x, y, 0.999, 1.96, 130.81, 131.771), "UNION")
        boolean(
            bolt, circle("hex socket", x, y, 1.3 / math.sqrt(3), 131.02, 131.9, 6), "DIFFERENCE"
        )
        hardware += [
            (color(nut, "Lift • guide left"), f"Register | M2 nut {i}"),
            (color(bolt, "Lift • guide left"), f"Register | M2x6 screw {i}"),
        ]
    stl(plate, out / "keyed-receiver.stl", "flat")
    # Retainer tooth active X face remains at −37.72. Thicken it away from the slide.
    # Yoke, spring tie and bushing make one moving component. The steel plunger stays separate.
    comb_names = [
        n
        for n in orig
        if n.startswith(
            (
                "Comb • vertical spine",
                "Comb • guide tang",
                "Comb • yoke",
                "Comb • spring tie",
                "Comb spring • moving seat",
                "Comb guide • sliding eye",
            )
        )
        or (n.startswith("Slot ") and ("retaining tooth" in n or "tooth return" in n))
    ]
    comb = take("Comb • vertical spine")
    comb_names.remove("Comb • vertical spine")
    for name in comb_names:
        q = take(name)
        if "retaining tooth" in name:
            for v in q.data.vertices:
                v.co.x = -37.72 + (v.co.x + 37.72) * 1.30
        if name.startswith("Slot "):
            z = 156 + (int(name[5:7]) - 4) * 7.5
            for v in q.data.vertices:
                v.co.z = z + (v.co.z - z) * 1.25
        q.data.update()
        boolean(comb, q, "UNION")
    boolean(
        comb,
        box("closed spine running clearance", -28, -21, 15.5, 19.5, 130.5, 131.96),
        "DIFFERENCE",
    )
    boolean(comb, circle("finish Ø2.52 sliding guide", -21, 17, 1.26, 142.8, 149.2), "DIFFERENCE")
    boolean(comb, circle("plunger insertion pilot", -16.5, 17, 0.81, 144.94, 146.30), "DIFFERENCE")
    stl(comb, out / "six-tooth-comb.stl", "on-guide")
    # 75 x 25 x 1 geometric slide, 0.25-raised 22 mm window matching carried payload bounds.
    gauge = box(GAUGE, -37.5, 37.5, -12.5, 12.5, 0, 1)
    boolean(gauge, box("window", -9, 13, -11, 11, 0.98, 1.25), "UNION")
    stl(gauge, out / "slide-envelope-gauge.stl", "flat")
    bpy.data.objects.remove(gauge, do_unlink=True)
    # Preserve all optical slot witness text and each interchangeable optical payload.
    for n in [floor, *body_names, *comb_names, "Comb • vertical spine"]:
        bpy.data.objects.remove(bpy.data.objects[n], do_unlink=True)
    install(shell, BODY, lift)
    install(comb, COMB, gate)
    install(plate, PLATE, lift, replace=bpy.data.objects[PLATE])
    for i, q in enumerate(pins, 1):
        install(q, f"Register | 3 mm dowel {i}", lift)
    for q, n in hardware:
        install(q, n, lift)
    bpy.context.window.scene = scene
    bpy.data.scenes.remove(scratch)
    # Enrich all five neighbouring glass pieces with the real coverslip and target.
    payload = bpy.data.objects["Specimen slide on stage"]
    templates = [
        o for o in payload.children if o.name.startswith(("Coverslip", "Calibration target"))
    ]
    for i in (1, 2, 3, 5, 6):
        for source in templates:
            copy = source.copy()
            copy.name = f"Neighbour {i:02d} | " + source.name
            loader.objects.link(copy)
            copy.parent = lift
            copy.location = source.location.copy()
            copy.location.z += 156 + (i - 4) * 7.5
            copy["shelf_number"] = i
    scene["cassette_baseline_sha256"] = hashlib.sha256(a.source.read_bytes()).hexdigest()
    scene["magazine_engineering_variant"] = (
        "Registered cassette, thickened comb and five fully dressed neighbouring slides"
    )
    scene.frame_set(1)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "Registered-cassette.blend"), compress=True)


if __name__ == "__main__":
    main()
