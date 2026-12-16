"""Reopen the actual installed shutter, exercise terminal/crossed/missing state optics and render the revised fork."""

from pathlib import Path
import hashlib
import itertools
import json
import numpy as np
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
scene = bpy.data.scenes["Clutch pickup | bench detail"]
bpy.context.window.scene = scene
scene.frame_set(1)
fork = next(o for o in scene.objects if o.get("pickup_revision") == "CR01B")


def make_tree(o):
    ev = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return BVHTree.FromPolygons(
        [ev.matrix_world @ v.co for v in ev.data.vertices],
        [list(p.vertices) for p in ev.data.polygons],
    )


tree = make_tree(fork)
inds = np.linspace(14.91, 15.63, 9)


def frac(device, rise, registration=0.0, span=0.120, aperture=0.320):
    # Exact A/B corner variants of the three-dimensional native shutter. Vary the
    # sheet half-width by shifting the sampled ray toward the drawn window edge.
    center = 31.45 + 2.35 * device + registration
    clear = 0
    for x, z in itertools.product(
        inds, np.linspace(center - span / 2, center + span / 2, 17)
    ):
        z -= rise
        if aperture != 0.320:
            z = 31.45 + np.sign(z - 31.45) * max(
                0.0, abs(z - 31.45) - (0.5 * (aperture - 0.320))
            )
        pt, _, _, _ = tree.ray_cast(Vector((x, 4.799, z)), Vector((0, -1, 0)), 1.20)
        clear += int(pt is None)
    return clear / (len(inds) * 17)


rows = []
for z in np.linspace(0, 2.35, 189):
    rows.append([float(z), frac(0, z), frac(1, z)])
assert rows[0][1:] == [1.0, 0.0] and rows[-1][1:] == [0.0, 1.0]
corners = []
for aperture, span, registration in itertools.product(
    (0.310, 0.330), (0.100, 0.150), (-0.055, 0.055)
):
    for pos, expect in (
        (0, (1, 0)),
        (0.296, (0, 0)),
        (1.175, (0, 0)),
        (2.054, (0, 0)),
        (2.35, (0, 1)),
    ):
        light = [frac(k, pos, registration, span, aperture) for k in range(2)]
        assert light == list(expect), (aperture, span, registration, pos, light)
        corners.append([aperture, span, registration, pos, light])
# A removed shutter with both devices fitted: cast across the open gap against the
# entire remaining bench assembly at both true sensor heights.
others = [
    (o.name, make_tree(o)) for o in scene.objects if o.type == "MESH" and o != fork
]
blockers = set()
for dev, x, dz in itertools.product((0, 1), inds, (-0.075, 0.0, 0.075)):
    z = 31.45 + dev * 2.35 + dz
    for name, t in others:
        if t.ray_cast(Vector((x, 4.79, z)), Vector((0, -1, 0)), 1.18)[0] is not None:
            blockers.add(name)
assert not blockers, blockers
native = Path(bpy.data.filepath)
sha = hashlib.sha256(native.read_bytes()).hexdigest()
out = {
    "native_sha256": sha,
    "positive_ENG_REL_at_each_nominal_lift_mm": rows,
    "bounded_corner_visual_tests": corners,
    "removed_vane_remaining_bench_geometry_occluders": sorted(blockers),
    "missing_state": "both clear",
    "scope": "Native aperture/collision geometry. Corner variants alter only the two notch edges. Finite support and relative registration have to be received on actual hardware.",
}
(P / "review/optics.json").write_text(json.dumps(out, indent=2) + "\n")
scene.render.filepath = str(P / "review/First-article-B.png")
bpy.ops.render.render(write_still=True)
(P / "review/render.json").write_text(
    json.dumps(
        {
            "native_sha256": sha,
            "frame": scene.frame_current,
            "png_sha256": hashlib.sha256(
                (P / "review/First-article-B.png").read_bytes()
            ).hexdigest(),
        },
        indent=2,
    )
    + "\n"
)
