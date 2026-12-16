"""Independently confirm specific seated-stand service obstructions with the actual solids."""

from pathlib import Path
import sys
import json
import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import verify as v  # noqa: E402

parts, _ = v.c.gather()
st = v.c.stationdata()
out = {}
for station, target in (
    ("Stage X", "Illumination level • nut carrier"),
    ("Nosepiece index", "DR | beam | Photo arm bridge cradle and reference rail"),
):
    axis = st[station][1][:3, 2]
    fixed = next(p for p in parts if p.name == target)
    out[station] = {
        "obstruction": target,
        "seated_pose_hits": [],
        "first_sample_with_triangle_intersections_mm": {},
    }
    for n in (
        "Spindle | 01 Integral output spindle",
        "Spindle | 05 D-bore handwheel",
        v.patch.JACKET,
    ):
        p = next(p for p in parts if p.instance_root == station and p.name == n)
        for dist in np.arange(0, 12.01, 0.5):
            moved = v.q.mesh(n, p.xyz + axis * dist, p.faces)
            if not v.c.mounts.in_range(moved, fixed):
                continue
            overlap = v.c.mounts.surface(moved).overlap(v.c.mounts.surface(fixed))
            if overlap:
                assert dist > 0
                out[station]["first_sample_with_triangle_intersections_mm"][n] = {
                    "stroke": float(dist),
                    "triangle_pairs": len(overlap),
                }
                break
    assert (
        "Spindle | 05 D-bore handwheel"
        in out[station]["first_sample_with_triangle_intersections_mm"]
    )
(HERE / "review" / "extract-limits.json").write_text(
    json.dumps(
        {
            "native_sha256": v.sha(Path(bpy.data.filepath)),
            "units": "mm",
            "sample": 0.5,
            "seated_unmoved_adjacent_hardware": out,
        },
        indent=2,
    )
    + "\n"
)
