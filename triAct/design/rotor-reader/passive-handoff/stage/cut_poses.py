"""Evaluate the original glass pose at each measured transfer cut, including subframes."""

import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np

folder = Path(sys.argv[sys.argv.index("--") + 1])
requests = json.loads((folder / "cuts.json").read_text())
scene = bpy.context.scene
glass = scene.objects["Glass slide"]
names = [
    "Glass slide",
    "Stage holder • sprung jaw",
    "Stage holder • finger spine",
    "Stage holder • transverse bar",
    "Stage holder • follower dogleg",
]
deps = bpy.context.evaluated_depsgraph_get()
origin = sum((Vector(v) for v in glass.bound_box), Vector()) / 8


def point(frame):
    scene.frame_set(int(frame), subframe=frame - int(frame))
    return glass.evaluated_get(deps).matrix_world @ origin


seated = point(1).x
arrays = {"names": np.array(names)}
for i, name in enumerate(names):
    obj = scene.objects[name].evaluated_get(deps)
    mesh = obj.to_mesh()
    mesh.calc_loop_triangles()
    arrays[f"vertices{i}"] = [v.co[:] for v in mesh.vertices]
    arrays[f"triangles{i}"] = [t.vertices[:] for t in mesh.loop_triangles]
    obj.to_mesh_clear()

for i, row in enumerate(requests):
    load = row["direction"] == "load"
    target = seated + row["plant_x_mm"]
    lo, hi = (267.0, 295.0) if load else (1.0, 25.0)
    assert min(point(lo).x, point(hi).x) < target < max(point(lo).x, point(hi).x)
    for _ in range(24):
        mid = (lo + hi) / 2
        if (point(mid).x < target) == load:
            lo = mid
        else:
            hi = mid
    frame = (lo + hi) / 2
    center = point(frame)
    assert abs(center.x - target) < 0.0001
    arrays[f"poses{i}"] = [
        np.array(scene.objects[n].evaluated_get(deps).matrix_world) for n in names
    ]
    arrays[f"state{i}"] = [
        frame,
        *center,
        -scene.objects["Slide retainer flexure"].location.y,
    ]
np.savez_compressed(folder / "cut-poses.npz", **arrays)
