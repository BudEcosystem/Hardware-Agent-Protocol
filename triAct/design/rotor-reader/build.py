"""Fit RRP1 to the nine-drive CR01B derivative and make a separate product detail scene."""

from pathlib import Path
import bpy, hashlib, json, sys
import numpy as np
from mathutils import Vector

P = Path(__file__).resolve().parent
D = P.parent
sys.path.insert(0, str(P))
from wires import D as PORT, PIN, mesh as tube

B = D / "clutch-reader/revision-b/review/Clutch-reader-B.blend"
BASESHA = "995348ab5eaea5185fc68911031d71a9babe6d564ee5c4cc3376dfeb72920419"


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def mm(name, rgb, metal=0):
    m = bpy.data.materials.new("Rotor | " + name)
    m.diffuse_color = (*rgb, 1)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1)
    b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = 0.32
    return m


def meshdata(n, v, f):
    m = bpy.data.meshes.new(n)
    m.from_pydata(np.asarray(v).tolist(), [], [list(face) for face in f])
    m.update()
    return m


def add(n, v, f, m, cols):
    o = bpy.data.objects.new(n, meshdata(n, v, f))
    if m:
        o.data.materials.append(m)
    for c in cols:
        c.objects.link(o)
    return o


def cubemesh(lo, hi):
    vs = [
        [x, y, z]
        for z in (lo[2], hi[2])
        for y in (lo[1], hi[1])
        for x in (lo[0], hi[0])
    ]
    fs = []
    for a, b, c, d in (
        (2, 3, 1, 0),
        (5, 7, 6, 4),
        (4, 5, 1, 0),
        (2, 3, 7, 6),
        (6, 2, 0, 4),
        (1, 5, 7, 3),
    ):
        fs.extend([(a, b, c), (a, c, d)])
    return np.array(vs), np.array(fs)


def box(n, lo, hi, mat, cols):
    return add(n, *cubemesh(lo, hi), mat, cols)


def boolean(o, cut, operation="DIFFERENCE"):
    layer = bpy.context.scene.collection
    extra = not any(c == layer for c in o.users_collection)
    if extra:
        layer.objects.link(o)
    if o.data.users > 1:
        o.data = o.data.copy()
    bpy.context.view_layer.objects.active = o
    mo = o.modifiers.new("Rotor reader fit", "BOOLEAN")
    mo.operation = operation
    mo.solver = "EXACT"
    mo.object = cut
    with bpy.context.temp_override(object=o, active_object=o):
        bpy.ops.object.modifier_apply(modifier=mo.name)
    if extra:
        layer.objects.unlink(o)
    bpy.data.objects.remove(cut, do_unlink=True)


def steel_shaft(orig, v, f, mat):
    # Scope is only the mounted output segment of the actual rotor shaft, leaving all
    # existing motor carriers and explicit stage-drive/input animations unchanged.
    M = np.asarray(orig.matrix_world)
    v = (v - M[:3, 3]) @ np.linalg.inv(M[:3, :3]).T
    orig.data = meshdata("RR01 integral order-specific rotor shaft", v, f)
    orig.data.materials.append(mat)
    orig["rotor_part"] = "RR01"
    return orig


def scene_collection(sc, name):
    g = bpy.data.collections.new(name)
    sc.collection.children.link(g)
    return g


def light(sc, n, loc, target, power, sz):
    a = bpy.data.lights.new(n, "AREA")
    a.energy = power
    a.shape = "DISK"
    a.size = sz
    o = bpy.data.objects.new(n, a)
    sc.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = (Vector(target) - o.location).to_track_quat("-Z", "Y").to_euler()


def prepare():
    assert digest(B) == BASESHA
    bpy.ops.wm.open_mainfile(filepath=str(B))
    stage = bpy.data.scenes["Cabled Gemko field workstation"]
    bpy.context.window.scene = stage
    stage.frame_set(350)
    a = np.load(P / "cad/shapes.npz")
    rows = json.loads((P / "cad/parts.json").read_text())
    w = np.load(P / "cad/internal.npz")
    head = P.parents[1] / "electronics/rotor-reader/review/geometry.json"
    geo = json.loads(head.read_text())
    mats = {
        k: mm(k, col, met)
        for k, col, met in [
            ("steel", (0.35, 0.39, 0.42), 0.77),
            ("bronze", (0.53, 0.28, 0.075), 0.72),
            ("magnet", (0.62, 0.23, 0.18), 0.53),
            ("opposite", (0.16, 0.32, 0.42), 0.53),
            ("polymer", (0.63, 0.74, 0.69), 0.04),
            ("elastomer", (0.07, 0.105, 0.11), 0.04),
            ("pcb", (0.025, 0.25, 0.19), 0.18),
            ("chip", (0.055, 0.06, 0.07), 0.24),
            ("copper", (0.62, 0.34, 0.13), 0.75),
            ("silver", (0.57, 0.65, 0.65), 0.77),
            ("jacket", (0.13, 0.20, 0.21), 0.04),
        ]
    }
    colors = [
        mm(f"core {i + 1}", rgb)
        for i, rgb in enumerate(
            [
                (0.68, 0.20, 0.19),
                (0.12, 0.14, 0.16),
                (0.26, 0.52, 0.51),
                (0.77, 0.67, 0.33),
                (0.52, 0.65, 0.79),
                (0.67, 0.46, 0.57),
            ]
        )
    ]
    deck = bpy.data.objects["LP | Cartridge | Seat with four-way lead comb"]
    motor = bpy.data.objects["LP | Selected winding / variable shaft"]
    fixed = list(deck.users_collection)
    rot = list(motor.users_collection)
    host = stage.collection
    objs = {}
    cutter = lambda k: add("RRP temporary " + k, a[k + "v"], a[k + "f"], None, [host])
    boolean(deck, cutter("floor_bosses"), "UNION")
    boolean(deck, cutter("floor_cut"))
    shell = [
        o
        for o in bpy.data.objects
        if o.type == "MESH"
        and (
            o.name == "Stationary stay | two-hole jacket"
            or o.get("service_fit_part") == "Housing • warm pearl jacket"
        )
        and any(c for c in o.users_collection if not c.name.startswith("Bench"))
    ]
    bezel = [
        o
        for o in bpy.data.objects
        if o.original.name.endswith("Housing • undercut service bezel")
        or o.name == "Housing • undercut service bezel"
    ]
    for o in bezel:
        boolean(o, cutter("bezel_relief"))
        o["rotor_bezel_relief"] = True
    for o in shell:
        boolean(o, cutter("shell_bore"))
        o["rotor_shell_bore"] = True
    for k, r in rows.items():
        if k == "RR01":
            o = steel_shaft(motor, a[k + "v"], a[k + "f"], mats["steel"])
        else:
            o = add(
                "Rotor | " + r["label"],
                a[k + "v"],
                a[k + "f"],
                mats[r["material"]],
                rot if r["group"] == "rotor" else fixed,
            )
        o["rotor_part"] = k
        objs[k] = o
    for k, r in geo["components"].items():
        if k != "J1":
            center = np.array(r["center_xyz_mm"])
            size = np.array(r["bounds_xyz_mm"])
            base = center + [0, 0, size[2] / 2]
            objs[k] = box(
                "Rotor | " + k + " package",
                base - size / 2,
                base + size / 2,
                mats["chip"],
                fixed,
            )
        for pin, pad in r["pads"].items():
            x, y = pad["xy_mm"]
            width, height = pad["width_height_board_mm"]
            key = k + " Pad " + str(pin)
            # Position includes z=19.300 seating; component envelope is drawn from
            # the board face and thus intentionally meets its own mounting copper.
            objs[key] = box(
                "Rotor | " + key,
                [x - width / 2, y - height / 2, 19.300],
                [x + width / 2, y + height / 2, 19.335],
                mats["copper"],
                fixed,
            )
    for i, k in enumerate(PIN):
        pts = w[k]
        pt = pts[-1] + PORT * 3.0
        ends = np.vstack([pts, pt])
        length = np.r_[0, np.cumsum(np.linalg.norm(np.diff(ends, axis=0), axis=1))]
        cut = np.searchsorted(length, 1.25)
        start = ends[: cut + 1 : 3]
        jacket = np.vstack([ends[cut:-1:5], ends[-1]])
        x, y = geo["components"]["J1"]["pads"][str(i + 1)]["xy_mm"]
        ring = np.linspace(0, 2 * np.pi, 25)[:-1]
        loops = [
            (0.18, 0.29, 19.320),
            (0.22, 0.32, 19.37),
            (0.16, 0.26, 19.45),
            (0.07, 0.18, 19.505),
        ]
        vv = [
            (x + u * np.cos(t), y + v * np.sin(t), z) for u, v, z in loops for t in ring
        ]
        ff = [
            (
                j * 24 + b,
                j * 24 + (b + 1) % 24,
                (j + 1) * 24 + (b + 1) % 24,
                (j + 1) * 24 + b,
            )
            for j in range(3)
            for b in range(24)
        ]
        ff.extend([tuple(range(23, -1, -1)), tuple(range(72, 96))])
        objs["Solder " + k] = add(
            "Rotor | J1 solder " + k, vv, ff, mats["silver"], fixed
        )
        objs["Bare " + k] = add(
            "Rotor | bare " + k, *tube(start, 0.143), mats["copper"], fixed
        )
        objs["Wire " + k] = add(
            "Rotor | core " + k, *tube(jacket, 0.325), colors[i], fixed
        )
        # Remove only the lead envelope that crosses the existing lower deck;
        # the load-bearing nuts, pillars and lower spindle bearing remain present.
        inside = ends[:-1:15]
        c = add("Rotor | temporary internal channel", *tube(inside, 0.49), None, [host])
        boolean(deck, c)
    deck["rotor_deck"] = True
    # Add field-rated geometry only from the reconciled route design. These
    # are jacket envelopes; six individual cores are identified at both ends.
    from rack import install_rack

    install_rack(stage, mats, add, box, tube)
    bench = bpy.data.scenes.new("Rotor witness | exploded service detail")
    group = scene_collection(bench, "Exploded | shaft • target • reader")
    baseids = [
        "RR01",
        "RR02",
        "RR03",
        "RR04",
        "RR05",
        "PCB",
        *["B" + str(i) for i in range(1, 5)],
        *["SH" + str(i) for i in range(1, 5)],
        *geo["components"],
    ]
    for origkey in list(objs):
        if origkey not in baseids and " Pad " not in origkey:
            continue
        o = objs[origkey].copy()
        o.name = "Detail | " + objs[origkey].name
        group.objects.link(o)
        if origkey == "RR01":
            o.location.z += 5.0
        elif origkey == "RR02":
            o.location.z += 1.4
            o.location.y += 2.6
        elif origkey == "RR04":
            o.location.x -= 5.4
            o.location.z += 2.2
        elif origkey.startswith(("B", "SH")) and origkey not in ("PCB",):
            o.location.z -= 0.32
        elif origkey == "RR03":
            o.location.z -= 1.86
            o.location.x -= 1.0
        elif origkey == "RR05":
            o.location.z -= 7.4
        else:
            o.location.z -= 5.0
    # The camera and all meshes are embedded; installed and exploded scenes have
    # separate object transforms. Add an unlit neutral studio and area lights.
    from motion import add_scene

    add_scene(stage, objs, [])
    cam = bpy.data.cameras.new("Rotor | product camera")
    oc = bpy.data.objects.new("Rotor | product camera", cam)
    bench.collection.objects.link(oc)
    bench.camera = oc
    target = Vector((-15.4, 0, 22.1))
    oc.location = target + Vector((27, -38, 20))
    oc.rotation_euler = (target - oc.location).to_track_quat("-Z", "Y").to_euler()
    cam.type = "ORTHO"
    cam.ortho_scale = 39
    cam.clip_start = 0.01
    cam.clip_end = 500
    for i, (loc, en, size) in enumerate(
        [
            ((-20, -34, 48), 16000, 27),
            ((8, 7, 39), 10800, 21),
            ((-42, 23, 32), 14000, 20),
        ]
    ):
        light(bench, "RR | softbox " + str(i), loc, target, en, size)
    white = bpy.data.worlds.new("Rotor | neutral studio")
    white.color = (0.45, 0.48, 0.47)
    bench.world = white
    bench.render.engine = "CYCLES"
    bench.cycles.samples = 48
    bench.cycles.use_denoising = True
    bench.render.resolution_x = 1320
    bench.render.resolution_y = 1000
    bench.render.resolution_percentage = 100
    bench["presentation"] = (
        "Exploded for visibility; calibrated installed coordinates are in Cabled Gemko field workstation."
    )
    stage["rotor_reader_original_sha256"] = BASESHA
    stage["rotor_reader_pcb_pose_sha256"] = digest(head)
    bpy.context.window.scene = stage
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(
        filepath=str(P / "review/Rotor-workstation.blend"), compress=True
    )


if __name__ == "__main__":
    prepare()
