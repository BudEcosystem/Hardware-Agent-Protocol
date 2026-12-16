"""Check the actual pod service fastener rays and inherited jacket contact surfaces."""

import hashlib
import json
from math import cos, radians, sin
from pathlib import Path
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

graph = bpy.context.evaluated_depsgraph_get()


def tree(name):
    obj = bpy.data.objects[name].evaluated_get(graph)
    return BVHTree.FromPolygons(
        [obj.matrix_world @ v.co for v in obj.data.vertices],
        [tuple(p.vertices) for p in obj.data.polygons],
    )


def crossings(body, point, direction):
    ray = Vector(direction)
    pos = Vector(point)
    hits = []
    while len(hits) < 20:
        hit, _, _, _ = body.ray_cast(pos, ray, 70)
        if hit is None:
            return hits
        hits.append(tuple(round(float(v), 4) for v in hit))
        pos = hit + ray * 0.003
    raise ValueError("Unexpected number of intersections")


names = (
    "Housing • warm pearl jacket",
    "Housing • undercut service bezel",
    "Cartridge | Seat with four-way lead comb",
)
surfaces = {k: tree(k) for k in names}
bezel = surfaces[names[1]]
screw_axes = {}
for angle in (30, 150, 270):
    start = (21.7 * cos(radians(angle)), 21.7 * sin(radians(angle)), 0)
    screw_axes[angle] = crossings(bezel, start, (0, 0, 1))
assert not screw_axes[30] and not screw_axes[150]
assert [p[2] for p in screw_axes[270]] == [16.45, 18.5]
jack = {k: crossings(body, (0, 0, 32), (0, 1, 0)) for k, body in surfaces.items()}
assert not any(jack.values())
overlap_counts = {
    name: len(surfaces[names[0]].overlap(tree(name)))
    for name in (
        "Stay • body key",
        "Stay • slotted rail -1",
        "Stay • slotted rail 1",
        "Stay • cross tie",
        "Housing • keyed cable ferrule",
        "Housing • undercut service bezel",
    )
}
assert (
    min(
        overlap_counts[n]
        for n in ("Stay • body key", "Stay • slotted rail -1", "Stay • slotted rail 1")
    )
    > 0
)
native = Path(bpy.data.filepath)
out = Path(sys.argv[sys.argv.index("--") + 1])
out.write_text(
    json.dumps(
        {
            "source": native.name,
            "sha256": hashlib.sha256(native.read_bytes()).hexdigest(),
            "units": "mm",
            "service_bezel_at_radius_21_7_degrees_vs_xyz_intersections": screw_axes,
            "port_axis_from_0_0_32_plus_y": jack,
            "jacket_surface_triangle_overlap_counts": overlap_counts,
            "scope": "Rays distinguish two real floor through positions from the unbored third marker. Surface intersections identify interfaces needing joint detail. Counts have no strength meaning.",
        },
        indent=2,
    )
    + "\n"
)
