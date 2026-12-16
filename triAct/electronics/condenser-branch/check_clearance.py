"""Blender read-only first-article fit screen against the saved covered loader."""

import bpy
import hashlib
import itertools
import json
import sys
from pathlib import Path
from mathutils import Vector
from mathutils.bvhtree import BVHTree

source = Path(bpy.data.filepath)
graph = bpy.context.evaluated_depsgraph_get()
instances = []
for instance in graph.object_instances:
    obj = instance.object
    if obj.type not in {"MESH", "CURVE", "FONT"}:
        continue
    matrix = instance.matrix_world.copy()
    corners = [matrix @ Vector(v) for v in obj.bound_box]
    limits = [[fn(p[i] for p in corners) for i in range(3)] for fn in (min, max)]
    if limits[1][0] < -333 or limits[0][0] > -295:
        continue
    if limits[1][1] < 23 or limits[0][1] > 103 or limits[1][2] < 50:
        continue
    mesh = obj.to_mesh()
    vertices = [matrix @ p.co for p in mesh.vertices]
    faces = [tuple(poly.vertices) for poly in mesh.polygons]
    obj.to_mesh_clear()
    if vertices and faces:
        instances.append(
            (obj.name, limits, BVHTree.FromPolygons(vertices, faces), vertices)
        )

base = next(bounds for name, bounds, _, _ in instances if name == "carrier U1 Pico H")
center_x = (base[0][0] + base[1][0]) / 2
center_y = (base[0][1] + base[1][1]) / 2
z_board = base[0][2]
shim_base = z_board + 8.51 + 3.40
shim_rise = 3.40 + 1.60 + 8.51
faces = [
    (0, 1, 3, 2),
    (4, 6, 7, 5),
    (0, 4, 5, 1),
    (2, 3, 7, 6),
    (0, 2, 6, 4),
    (1, 5, 7, 3),
]


def survey(low, high):
    corners = [Vector(v) for v in itertools.product(*zip(low, high))]
    tree = BVHTree.FromPolygons(corners, faces)
    contacts = []
    for name, (a, b), other, vertices in instances:
        if name == "carrier U1 Pico H" or any(
            b[i] <= low[i] or a[i] >= high[i] for i in range(3)
        ):
            continue
        contains_vertex = any(
            all(low[i] < v[i] < high[i] for i in range(3)) for v in vertices
        )
        nearest = other.find_nearest(corners[0])
        inside = (
            nearest[0] is not None
            and (corners[0] - nearest[0]).dot(nearest[1]) < -0.001
        )
        if tree.overlap(other) or contains_vertex or inside:
            contacts.append(name)
    return {"bounds_mm": [low, high], "intersections": contacts}


width = 22
length = 52
lo = [center_x - width / 2, center_y - length / 2, shim_base]
hi = [center_x + width / 2, center_y + length / 2, base[1][2] + shim_rise]
old = survey([center_x - 6.5, lo[1] - 12, 55.11], [center_x + 6.5, lo[1], 60.11])
assert old["intersections"] == ["carrier U2 TSR 1-2450"], old
results = {
    "installed module stack": survey(lo, hi),
    "straight vertical 5.4mm initial unmate": survey(lo, [hi[0], hi[1], hi[2] + 5.4]),
    "horizontal 12mm shim plug egress": survey(
        [center_x - 6.5, lo[1] - 12, shim_base + 1.6],
        [center_x + 6.5, lo[1], shim_base + 1.6 + 5.0],
    ),
}
cover = next(
    tree for name, b, tree, v in instances if name == "Cover | vented lift-off shell"
)
dist = []
for i in range(23):
    for j in range(53):
        p = (lo[0] + i, lo[1] + j, hi[2])
        hit = cover.ray_cast(Vector(p), Vector((0, 0, 1)))
        if hit[0] is not None:
            dist.append(hit[-1])
report = {
    "source": source.name,
    "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
    "original_Pico_proxy_mm": base,
    "stack_rise_mm": shim_rise,
    "rejected_1mm_spacer_egress": old,
    "eligible_nearby_geometry_instances": len(instances),
    "regions": results,
    "nearest_roof_above_seated_stack_mm_on_1mm_grid": min(dist) if dist else None,
    "scope": "Original Pico family envelope and actual assembled surrounding geometry. Plug/harness routing beyond 12mm, USB pigtail and external active plate are unqualified.",
}
assert all(not row["intersections"] for row in results.values()), results
Path(sys.argv[sys.argv.index("--") + 1]).write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report))
