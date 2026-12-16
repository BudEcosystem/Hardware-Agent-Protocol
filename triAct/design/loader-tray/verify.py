"""Check the saved service tray and its installed R4 context without editing either blend."""

import hashlib
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
sys.path.insert(0, str(HERE.parent))
from extension_check import curve_measurements  # noqa: E402


def require(condition, message):
    if not condition:
        raise ValueError(message)


def worldbox(obj, matrix):
    a = np.array([matrix @ Vector(v) for v in obj.bound_box])
    return np.array([a.min(0), a.max(0)])


def boxgap(a, b):
    return float(np.linalg.norm(np.maximum(np.maximum(a[0] - b[1], b[0] - a[1]), 0)))


def geometry(obj, matrix):
    me = obj.to_mesh()
    try:
        me.calc_loop_triangles()
        verts = [matrix @ v.co for v in me.vertices]
        faces = [list(t.vertices) for t in me.loop_triangles]
        return verts, BVHTree.FromPolygons(verts, faces, all_triangles=True)
    finally:
        obj.to_mesh_clear()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


scene = next(s for s in bpy.data.scenes if s.name.startswith("11"))
bpy.context.window.scene = scene
dg = bpy.context.evaluated_depsgraph_get()
model = json.loads((HERE / "boards.json").read_text())
for board in model.values():
    require(
        sha(HERE.parents[1] / board["file"]) == board["sha256"], "Routed PCB changed"
    )
info = json.loads((OUT / "interfaces.json").read_text())
x0, y0, _ = info["origin_mm"]
ob = {
    o.name: o
    for o in scene.objects
    if o.get("tray_kind") and o.type in ("MESH", "CURVE")
}
bounds = {n: worldbox(o, o.matrix_world) for n, o in ob.items()}
trees = {n: geometry(o.evaluated_get(dg), o.matrix_world)[1] for n, o in ob.items()}
tray_min = np.array([b[0] for b in bounds.values()]).min(0)
tray_max = np.array([b[1] for b in bounds.values()]).max(0)
for name, board in model.items():
    actual = [(x0 + x, y0 + y) for x, y in info["mounts"][name]]
    for x, y in actual:
        # An upward ray through the centre misses both PCB material and printed deck.
        for n in (name + " PCB", "Service deck"):
            require(
                trees[n].ray_cast(Vector((x, y, 31)), Vector((0, 0, 1)), 16)[0] is None,
                f"{n} obstructs a mounting bore",
            )
            ring = 3.1 if n == "Service deck" else 2.1
            require(
                trees[n].ray_cast(Vector((x + ring, y, 31)), Vector((0, 0, 1)), 16)[0]
                is not None,
                f"Missing material beside {n} bore",
            )
for x, y in info["mounts"]["buck"]:
    for n in ("Pololu 2851 PCB", "Service deck"):
        require(
            trees[n].ray_cast(Vector((x + x0, y + y0, 31)), Vector((0, 0, 1)), 16)[0]
            is None,
            f"{n} blocks converter bore",
        )
# The cable and tagged service-plug geometries have explicit joints only at
# their named terminals. Look for actual triangle intersections elsewhere.
wires = [n for n, o in ob.items() if o["tray_kind"] == "wire"]
contacts = []
for i, n in enumerate(wires):
    o = ob[n]
    if n.startswith("Buck termination"):
        mate = ["Pololu 2851 PCB", "J14 to converter"] + [
            w for w in wires if w.startswith("Buck termination")
        ]
    elif n.startswith("Field "):
        mate = ["carrier J" + n.split()[1] + " plug"]
    elif n == "J2 to AX09 J1":
        mate = ["carrier J2 plug", "aux J1 plug"]
    elif n == "J14 to converter":
        mate = ["carrier J14 plug", "Pololu 2851 PCB", "D24V50F5 components"]
    else:
        mate = ["aux J2 plug"]
    if n == "J14 to converter":
        mate.extend(w for w in wires if w.startswith("Buck termination"))
    for m, other in ob.items():
        if (
            m == n
            or m in mate
            or m in wires[:i]
            or boxgap(bounds[n], bounds[m]) > 0.0001
        ):
            continue
        if trees[n].overlap(trees[m]):
            contacts.append([n, m])
# Swept axial plug withdrawal against fixed hardware, with the removable field
# cables and own connector body excluded. Full aperture sizes include each plug.
pulls = {}
for n, q in info["ports"].items():
    b = bounds[n].copy()
    d = 12 if q["axis"][2] else 8
    v = np.array(q["axis"]) * d
    swept = np.array([np.minimum(b[0], b[0] + v), np.maximum(b[1], b[1] + v)])
    foreign = [
        (boxgap(swept, bounds[m]), m)
        for m, o in ob.items()
        if o["tray_kind"] in ("part", "plug", "jack", "pcb", "fastener", "deck", "leg")
        and m != n.replace("plug", "header")
        and m != n
    ]
    gap, near = min(foreign)
    pulls[n] = {
        "withdrawal_mm": d,
        "axis": q["axis"],
        "neighbor_aabb_lower_bound_mm": round(gap, 3),
        "neighbor": near,
    }
# Existing R4 installed solids are evaluated from their actual scene instances,
# including both cable curves and moving carriage at four animation poses.
installed = next(s for s in bpy.data.scenes if s.name.startswith("02"))
bpy.context.window.scene = installed
original_hits = []
stats = []
for frame in (1, 48, 100, 164):
    installed.frame_set(frame)
    dg = bpy.context.evaluated_depsgraph_get()
    candidate = 0
    close = []
    nearest = 1000.0
    name = ""
    for item in dg.object_instances:
        obj = item.object
        if (
            not item.is_instance
            or obj.type not in ("CURVE", "MESH", "FONT")
            or obj.hide_render
            or obj.get("tray_kind")
            or obj.get("is_tray_label")
        ):
            continue
        b = worldbox(obj, item.matrix_world)
        if boxgap([tray_min, tray_max], b) > 22:
            continue
        test = [n for n in ob if boxgap(bounds[n], b) < 22]
        if not test:
            continue
        points, tree = geometry(obj, item.matrix_world)
        arr = np.array(points)
        bb = [arr.min(0), arr.max(0)]
        for n in test:
            if boxgap(bounds[n], bb) > 22:
                continue
            candidate += 1
            if not boxgap(bounds[n], bb) and trees[n].overlap(tree):
                original_hits.append([frame, n, obj.name])
            if boxgap(bounds[n], bb) > nearest:
                continue
            # An observed vertex-to-surface separation qualifies the fitted surfaces
            # only; triangle overlap is tested independently above.
            for point in arr:
                if (
                    np.linalg.norm(
                        np.maximum(
                            np.maximum(bounds[n][0] - point, point - bounds[n][1]), 0
                        )
                    )
                    > nearest
                ):
                    continue
                hit = trees[n].find_nearest(point)
                if hit and hit[3] < nearest:
                    nearest = hit[3]
                    name = f"{n} / {obj.name}"
        close.append(obj.name)
    stats.append(
        dict(
            frame=frame,
            actual_surface_pairs_screened=candidate,
            closest_observed_vertex_to_surface_mm=round(nearest, 3),
            pair=name,
        )
    )
# Use evaluated cable curvature only where the route is fabricated as drawn.
bpy.context.window.scene = scene
curves = {}
for n in wires:
    pts, ln, rad, step = curve_measurements(ob[n])
    curves[n] = dict(
        centerline_mm=round(ln, 3),
        minimum_nominal_bend_radius_mm=round(rad, 3),
        jacket_diameter_mm=2 * ob[n].data.bevel_depth,
    )
    if n in ("Field 15 Index brake", "J14 to converter", "J2 to AX09 J1"):
        own = {
            "Field 15 Index brake": {"carrier J15 plug"},
            "J14 to converter": {"carrier J14 plug"},
            "J2 to AX09 J1": {"carrier J2 plug", "aux J1 plug"},
        }[n]
        lower = float("inf")
        nearest = ""
        for m, o in ob.items():
            if m in own or o["tray_kind"] not in {
                "plug",
                "jack",
                "fastener",
                "part",
                "pcb",
            }:
                continue
            if boxgap(bounds[n], bounds[m]) > lower + 4:
                continue
            gap = (
                min(trees[m].find_nearest(Vector(point))[3] for point in pts)
                - ob[n].data.bevel_depth
                - step / 2
            )
            if gap < lower:
                lower, nearest = gap, m
        curves[n].update(
            fixed_hardware_surface_gap_lower_bound_mm=round(lower, 3),
            nearest_fixed_hardware=nearest,
        )
        require(lower > 0, "Cable lacks margin to fixed hardware: " + n)
result = dict(
    schema="triact.loader-tray/1",
    source_r4_sha256=sha(HERE.parent / "review/TriAct.blend"),
    tray_sha256=sha(OUT / "Loader-tray.blend"),
    board_hashes={n: b["sha256"] for n, b in model.items()},
    actual_mount_bores=10,
    feet=4,
    bench_bounds_mm=[tray_min.round(3).tolist(), tray_max.round(3).tolist()],
    assembly_to_original=stats,
    original_hits=original_hits,
    wiring_collisions=contacts,
    plug_service=pulls,
    harnesses=curves,
    scope="Nominal KiCad courtyards, connector family envelopes and static harnesses. Existing R4 hardware checked at four handoff poses. Cable flex, actual components and hands require physical fit testing.",
)
print("WIRING", contacts)
print(
    "PULLS",
    [(n, v) for n, v in pulls.items() if v["neighbor_aabb_lower_bound_mm"] <= 0],
)
print("R4", original_hits, stats)
require(
    not original_hits
    and not contacts
    and all(q["neighbor_aabb_lower_bound_mm"] > 0 for q in pulls.values()),
    "Tray fittings or wiring contact hardware",
)

result["pass"] = True
(OUT / "fit.json").write_text(json.dumps(result, indent=2) + "\n")
