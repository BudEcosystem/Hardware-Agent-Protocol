"""Run Blender -b [released Index-brake.blend] -P fit.py, after verify.py --export."""

from pathlib import Path
import hashlib
import itertools
import json
import math
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

BASE = Path(__file__).resolve().parent
layout = json.loads((BASE / "review/board.json").read_text())
scene = bpy.context.scene
scene.frame_set(164)
dog = bpy.data.objects["Brake | dog stroke in +X"]
lift = bpy.data.objects["Magazine Z indexing carriage"]
dog.location.x = 0
lift.location.z = 0
bpy.context.view_layer.update()


def bbox(ob, m):
    v = np.asarray(ob.bound_box) @ m[:3, :3].T + m[:3, 3]
    return np.array([v.min(0), v.max(0)])


def has_parent(obj, which):
    while obj:
        if obj == which:
            return True
        obj = obj.parent
    return False


core = {}
for name in ["endpoint reader PCB", "applied EE-SX1320", "released EE-SX1320"]:
    ob = bpy.data.objects["Brake | " + name]
    core[name] = bbox(ob, np.asarray(ob.matrix_world)).tolist()
assert np.allclose(
    core["endpoint reader PCB"],
    [[-36, -161.3, 91.25], [-18, -132.7, 92.25]],
    atol=0.001,
)


def world(q):
    return np.array([-36 + q[0], -132.7 - q[1]])


for ref, key in (("Q1", "applied EE-SX1320"), ("Q2", "released EE-SX1320")):
    assert np.allclose(
        world(layout["parts"][ref]["local_xy"]),
        np.mean(core[key], axis=0)[:2],
        atol=0.001,
    )
screws = [
    bpy.data.objects["Brake | PCB screw head"],
    bpy.data.objects["Brake | PCB screw head.001"],
]
holes = [world(z) for z in layout["mounts_xy"]]
assert all(
    min(np.linalg.norm(h - np.asarray(o.matrix_world.translation)[:2]) for o in screws)
    < 0.002
    for h in holes
)
# Use conservative maximum package envelopes, independent of signal-placeholder geometry.
parts = {}
for ref, d in layout["parts"].items():
    if ref.startswith("Q"):
        continue
    xy = world(d["local_xy"])
    w, h, z = (2.5, 1.65, 1.05) if ref.startswith(("R", "C")) else (3.1, 3.1, 1.55)
    if ref == "C1":
        z = 1.50  # 1.25 mm nominal 0805 ceramic plus solder stack
    if ref == "J1":
        w, h, z = (
            1.4,
            6.85,
            2.5,
        )  # four insulated, soldered lead ends, before the service loom
    parts[ref] = np.array(
        [
            [xy[0] - w / 2, xy[1] - h / 2, 92.25],
            [xy[0] + w / 2, xy[1] + h / 2, 92.25 + z],
        ]
    )
# Four hand-soldered wire ends trimmed no more than 0.60 mm below the bottom laminate.
p = parts["J1"]
parts["J1 trimmed tails"] = np.array([[*p[0, :2], 90.65], [*p[1, :2], 91.25]])


def triangle_clearance(tri, box):
    """Separating-axis lower distance bound between each real triangle and an axis-aligned solid."""
    c = box.mean(0)
    h = (box[1] - box[0]) / 2
    rel = tri - c[None, None, :]
    diff = np.maximum(rel.min(1) - h, -rel.max(1) - h)
    gap = np.max(diff, axis=1)
    active = np.flatnonzero(gap < 2.5)
    if len(active):
        t = rel[active]
        edges = t[:, [1, 2, 0]] - t
        axes = [np.cross(edges[:, 0], edges[:, 1])]
        axes += [np.cross(edges[:, j], unit) for j in range(3) for unit in np.eye(3)]
        for axis in axes:
            norm = np.linalg.norm(axis, axis=1)
            unit = axis / np.maximum(norm, 1e-14)[:, None]
            v = np.einsum("nij,nj->ni", t, unit)
            r = np.abs(unit) @ h
            gap[active] = np.maximum(
                gap[active], np.maximum(v.min(1) - r, -v.max(1) - r)
            )
    return float(gap.min())


clear = {k: (1e5, None) for k in parts}
count = 0
for ins in bpy.context.evaluated_depsgraph_get().object_instances:
    ob = ins.object
    if ob.hide_render or ob.type not in ("MESH", "FONT", "CURVE"):
        continue
    name = ob.original.name
    if (
        name.startswith(
            ("Studio", "Brake | endpoint reader PCB", "Brake | signal conditioning")
        )
        or name == "Desk"
    ):
        continue
    mat = np.asarray(ins.matrix_world)
    b = bbox(ob, mat)
    motion = np.zeros((2, 3))
    if has_parent(ob.original, lift):
        motion[:, 2] = [-15, 22.62]
    if has_parent(ob.original, dog):
        motion[1, 0] = 2.45
    if np.any(b[1] + motion[1] < [-55, -185, 60]) or np.any(
        b[0] + motion[0] > [5, -107, 132]
    ):
        continue
    mesh = ob.to_mesh()
    mesh.calc_loop_triangles()
    if not len(mesh.loop_triangles):
        ob.to_mesh_clear()
        continue
    v = np.asarray([p.co[:] for p in mesh.vertices]) @ mat[:3, :3].T + mat[:3, 3]
    polys = np.asarray([p.vertices[:] for p in mesh.loop_triangles])
    tri = v[polys]
    ob.to_mesh_clear()
    count += 1
    for ref, part in parts.items():
        p = part - motion[::-1]
        gap = float(np.linalg.norm(np.maximum(0, np.maximum(b[0] - p[1], p[0] - b[1]))))
        if gap < 2.5:
            gap = triangle_clearance(tri, p)
            if gap > 0 and np.all(b[0] < p.mean(0)) and np.all(p.mean(0) < b[1]):
                surface = BVHTree.FromPolygons(
                    v.tolist(), polys.tolist(), all_triangles=True
                )
                pos, normal, _, _ = surface.find_nearest(Vector(p.mean(0)))
                if (Vector(p.mean(0)) - pos).dot(normal) < 0:
                    raise ValueError("Component enclosed by " + name + " " + ref)
        if gap < clear[ref][0]:
            clear[ref] = (gap, name)
assert all(c[0] > 0.05 for c in clear.values()), clear
screw_gap = min(
    np.linalg.norm(np.maximum(0, np.maximum(q[0][:2] - h, h - q[1][:2]))) - 2.1
    for q in parts.values()
    for h in holes
)
assert screw_gap > 0.2, screw_gap


# Uniform mid-cell aperture samples; this is geometric open area, not predicted photocurrent.
def tree(name):
    o = bpy.data.objects["Brake | " + name + " window vane"].evaluated_get(
        bpy.context.evaluated_depsgraph_get()
    )
    mesh = o.to_mesh()
    m = o.matrix_world
    v = [m @ p.co for p in mesh.vertices]
    f = [list(p.vertices) for p in mesh.polygons]
    t = BVHTree.FromPolygons(v, f)
    o.to_mesh_clear()
    return t


def transmitted(t, y, dx, dz):
    clear = 0
    for x in -28 + dx + ((np.arange(15) + 0.5) / 15 - 0.5) * 0.3:
        for z in 88.25 + dz + ((np.arange(40) + 0.5) / 40 - 0.5):
            clear += t.ray_cast(Vector((x, y - 1, z)), Vector((0, 1, 0)), 2)[2] is None
    return clear / 600


reads = []
for stroke in (0, 0.4, 1.1, 1.8, 2.45):
    dog.location.x = stroke
    bpy.context.view_layer.update()
    pair = []
    for label, y in (("applied", -154.6), ("released", -139.4)):
        t = tree(label)
        nominal = transmitted(t, y, 0, 0)
        corners = [
            transmitted(t, y, dx, dz)
            for dx, dz in itertools.product((-0.2, 0.2), (-0.4, 0.4))
        ]
        pair.append(
            dict(
                nominal=nominal, challenge_min=min(corners), challenge_max=max(corners)
            )
        )
    reads.append(dict(stroke_mm=stroke, applied=pair[0], released=pair[1]))
assert (
    reads[0]["applied"]["nominal"] > 0.90
    and reads[0]["released"]["nominal"] == 0
    and reads[-1]["released"]["nominal"] > 0.90
    and reads[2]["applied"]["nominal"] == reads[2]["released"]["nominal"] == 0
)
receipt = dict(
    source_sha256=hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    pcb_sha256=layout["pcb_sha256"],
    host_boxes=core,
    sensor_plane_z_mm=88.25,
    aperture_width_height_mm=[0.3, 1.0],
    nominal_and_challenge_open_fractions=reads,
    challenge_center_dx_mm=0.2,
    challenge_center_dz_mm=0.4,
    checked_nearby_instances=count,
    top_envelope_clearances_mm=clear,
    min_screw_tool_radius_2p1_clearance_mm=screw_gap,
    scope="Released loader at frame 164; conservative static/swept neighbor bounds for dog X0..2.45 and carriage Z -15..22.62. Tails beyond solder ends and real solder/optical transfer require installation measurement.",
)
(BASE / "review/fit.json").write_text(json.dumps(receipt, indent=2) + "\n")
print(json.dumps(receipt))
