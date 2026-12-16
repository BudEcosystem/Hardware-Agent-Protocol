"""Reopen and check added rigid bodies against actual installed interface meshes."""

import bpy, math, numpy as np, json, hashlib
from pathlib import Path
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
A = Vector((0, -0.42, 0.9075)).normalized()
C = Vector((0, -14, 218))
T = Vector((1, 0, 0))
D = A.cross(T)
F = Matrix((T, D, A)).transposed().to_4x4()
F.translation = C
inv = F.inverted()


def geom(it):
    o = it.object
    m = o.to_mesh()
    m.calc_loop_triangles()
    v = np.array([inv @ it.matrix_world @ x.co for x in m.vertices])
    f = np.array([list(p.vertices) for p in m.loop_triangles], dtype=int)
    o.to_mesh_clear()
    return v, f


def bbox(v):
    return v.min(0), v.max(0)


def common(b, c):
    return not ((b[1] < c[0]) | (b[0] > c[1])).any()


def data(v, f):
    return (
        v,
        f,
        bbox(v),
        BVHTree.FromPolygons(v.tolist(), f.tolist(), all_triangles=True),
    )


def overlap(first, second):
    if not common(first[2], second[2]):
        return False
    return bool(first[3].overlap(second[3]))


fixed = {}
moving = {}
host = {}
lenses = {}
dg = bpy.context.evaluated_depsgraph_get()
for it in dg.object_instances:
    o = it.object
    if o.type not in ("MESH", "CURVE") or not o.bound_box:
        continue
    v0 = np.array([inv @ it.matrix_world @ Vector(pt) for pt in o.bound_box])
    lo, hi = bbox(v0)
    if ((hi < [-80, -80, -50]) | (lo > [85, 55, 30])).any():
        continue
    v, f = geom(it)
    if not len(f):
        continue
    group = o.get("objective_group")
    cache = (
        moving
        if group and group.startswith("barrel")
        else fixed
        if group
        else lenses
        if o.name.startswith(("4x •", "10x •", "40x •", "100x •"))
        else host
    )
    cache[o.name] = data(v, f)
print("PARTS", len(fixed), len(moving), len(host), len(lenses), flush=True)
hits = {}


def check(na, va, table, deg):
    for nb, vb in table.items():
        key = (na, nb)
        if key in hits:
            continue
        if overlap(va, vb):
            hits[key] = deg


for n, v in fixed.items():
    check(n, v, host, 0.0)
for n, v in fixed.items():
    if bpy.data.objects[n].get("objective_group") != "follower":
        continue
    for shift in [-1.44, *np.linspace(-1.40, 1.65, 62)]:
        vv = v[0] + [0, -shift, 0]
        rigid = {
            k: o
            for k, o in fixed.items()
            if bpy.data.objects[k].get("objective_group") == "fixed"
            and not k.startswith("Cover |")
        }
        check(n, data(vv, v[1]), rigid, round(float(shift), 3))
for n, v in moving.items():
    check(n, v, lenses, 0.0)
for deg in range(0, 360, 2):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    M = np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])
    for n, geo in {**moving, **lenses}.items():
        v, f = geo[:2]
        vv = v @ M
        bb = bbox(vv)
        table = {**(host if n in moving else {}), **fixed}
        candidates = {
            k: x for k, x in table.items() if (n, k) not in hits and common(bb, x[2])
        }
        if candidates:
            check(n, data(vv, f), candidates, deg)
# Reuse the same published representative hand/eye probes, on this sibling's
# evaluated scene. Only additional reader parts are included in these bounds.
import sys

sys.path.insert(0, str(P.parent))
from manual_access import minimum_gap, bounds, segment

obstacles = []
eyes = []
wheel = None
for it in dg.object_instances:
    o = it.object
    m = it.matrix_world.copy()
    if o.name == "Focus • fine":
        wheel = m
    if o.name.startswith("Coated eye lens"):
        axis = m.to_3x3().col[2].normalized()
        face = m @ Vector((0, 0, max(k.co.z for k in o.data.vertices)))
        eyes.append((face, axis))
    if o.get("objective_group") and o.type in ("CURVE", "MESH"):
        obstacles.append(
            {
                "object": o.original.evaluated_get(dg),
                "matrix": m,
                "bbox": bounds([m @ Vector(p) for p in o.bound_box]),
            }
        )
assert len(eyes) == 2 and wheel is not None
access = {}
for i, (eye, ax) in enumerate(sorted(eyes, key=lambda x: x[0].x)):
    access["ocular " + str(i + 1)] = minimum_gap(
        obstacles, segment(eye + 12 * ax, eye + 92 * ax), 18
    )
pad = Vector((0, 18, 61.32))
access["focus side"] = minimum_gap(
    obstacles, segment(wheel @ (pad + Vector((0, 0, 80))), wheel @ pad), 8
)
access["focus face"] = minimum_gap(
    obstacles,
    [
        wheel
        @ Vector(
            (18 * math.sin(math.radians(t)), 18 * math.cos(math.radians(t)), 61.32)
        )
        for t in range(0, 91, 2)
    ],
    8,
)
# Absolute lower Z for every rotor point at all angles. No interpolation.
lowest = min(
    C.z + v[2] * A.z - math.hypot(v[0], v[1]) * abs(D.z)
    for x in moving.values()
    for v in x[0]
)
fixed_z = min((F @ Vector(v)).z for x in fixed.values() for v in x[0])
stop0 = fixed["Follower | shaped steel nose"]
stop_target = fixed["Readhead | four faceted fork seats"]
assert overlap(data(stop0[0] + [0, 1.45, 0], stop0[1]), stop_target)
assert not overlap(data(stop0[0] + [0, 1.44, 0], stop0[1]), stop_target)
intended = (
    lambda a, b: a.endswith("registered lower cam")
    and b == "Follower | shaped steel nose"
)
unexpected = [list(k) + [v] for k, v in hits.items() if not intended(*k)]
report = {
    "absent_lens_hard_stop": "shoulder contacts guide at -1.45 mm; clears at -1.44",
    "manual_probes": access,
    "rotating_min_z_full_angle": lowest,
    "fixed_min_z": fixed_z,
    "clearance_to_156_75_plane_mm": min(lowest, fixed_z) - 156.75,
    "unexpected": unexpected,
    "pass": not unexpected,
    "blend_sha256": hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    "sample_increment_deg": 2,
    "checks": "all added fixed solids vs existing static solids, all barrel group additions and native objectives vs fixed reader, mounted barrel additions vs their native lenses and all fixed OEM/retrofit meshes",
    "intersection_first_deg": [list(k) + [v] for k, v in hits.items()],
    "minimum_added_world_z": min(
        (F @ Vector(p)).z
        for d in list(fixed.values()) + list(moving.values())
        for p in d[0]
    ),
}
(
    (Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else P / "review")
    / "installed-fit.json"
).write_text(json.dumps(report, indent=2) + "\n")
print("FIT", json.dumps(report, indent=2), flush=True)
if unexpected:
    raise AssertionError(unexpected)
