"""Trace the physical window across both finite detector apertures. No photometric threshold is inferred."""

from pathlib import Path
import hashlib
import json
import sys
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import geometry as g

scene = bpy.data.scenes["Clutch pickup | bench detail"]
bpy.context.window.scene = scene
scene.frame_set(1)
fork = next(o for o in scene.objects if o.get("pickup_part") == "CR01").evaluated_get(
    bpy.context.evaluated_depsgraph_get()
)
v = [fork.matrix_world @ q.co for q in fork.data.vertices]
t = BVHTree.FromPolygons(
    v, [list(q.vertices) for q in fork.data.polygons], all_triangles=False
)


def clear(i, rise, dx=0.0, missing=False):
    if missing:
        return 1.0
    # Rectangular 0.12 by 0.60 aperture as drawn, equal-area midpoint samples.
    hits = 0
    n = 13
    m = 17
    for x in 15.24 + dx + ((np.arange(m) + 0.5) / m - 0.5) * 0.60:
        for z in g.HEAD_Z[i] - rise + ((np.arange(n) + 0.5) / n - 0.5) * 0.12:
            pt, _, _, _ = t.ray_cast(Vector((x, 4.799, z)), Vector((0, -1, 0)), 1.20)
            hits += int(pt is None)
    return hits / (m * n)


rows = []
for rise in np.linspace(0, g.STROKE, 189):
    fractions = [clear(i, rise) for i in range(2)]
    rows.append([float(rise), *fractions])
a = np.array(rows)
assert list(a[0, 1:]) == [1.0, 0.0] and list(a[-1, 1:]) == [0.0, 1.0]
assert not np.any((a[:, 1] > 0.01) & (a[:, 2] > 0.01))
both = a[(a[:, 1] == 0) & (a[:, 2] == 0), 0]
assert both.min() < 0.2 and both.max() > 2.15
ends = {}
for label, lift in [("engaged", 0.0), ("transit", 1.175), ("released", 2.35)]:
    ends[label] = [clear(i, lift) for i in range(2)]
ends["missing_vane"] = [clear(i, 0, missing=True) for i in range(2)]
assert ends["transit"] == [0.0, 0.0] and ends["missing_vane"] == [1.0, 1.0]
# .20 total qualified inner boundary = .15 fixture scan + .05 further in-service motion/detection allowance.
inner = 0.15 + 0.05


def flanks_dog(x):
    return 0.98 - x - 0.44 - 0.20 - 0.08


def clearance_released(x):
    return 1.15 - x - 0.44 - 0.20 - 0.08


def as_json(x):
    return round(float(x), 7)


out = {
    "native_sha256": hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    "finite_aperture_mm": [0.12, 0.60],
    "sample_grid_per_eye": [13, 17],
    "travel_samples": len(rows),
    "examples_clear_fractions": ends,
    "both_dark_nominal_sampled_region_mm": [as_json(both.min()), as_json(both.max())],
    "lift_mm_ENG_REL_clear_fraction": np.round(a, 6).tolist(),
    "mechanical_guard": {
        "accepted_as_installed_eng_max_mm": 0.15,
        "accepted_as_installed_rel_min_mm": 2.20,
        "further_inservice_allowance_mm": 0.05,
        "fork_to_collar_axial_looseness_mm": 0.44,
        "stack_and_stop_allowance_mm": 0.20,
        "idler_float_allowance_mm": 0.08,
        "conservative_full_depth_overlap_at_inner_ENG_guard_mm": as_json(
            flanks_dog(inner)
        ),
        "conservative_full_release_gap_at_inner_REL_guard_mm": as_json(
            clearance_released(inner)
        ),
        "off_phase_first_axial_tip_contact_lift_mm": 1.20,
        "minimum_predicted_fork_lift_for_offphase_tip_block_including_stack_mm": as_json(
            1.20 - 0.44 - 0.20 - 0.08
        ),
        "photometric_acceptance": "Measure both travel directions and all clockings. Reject an ENG indication outside the 0.15 mm accepted edge or a REL indication below 2.20 mm, as measured from the assembled, gauged engaged reference; check actual overlap under the intended proof load.",
    },
    "scope": "Binary line of sight on dimensioned CAD across each finite drawing aperture. Commercial limits for beam profile, scatter, mask burr, detector response and board mounting require a photometric acceptance scan.",
}
assert (
    out["mechanical_guard"][
        "minimum_predicted_fork_lift_for_offphase_tip_block_including_stack_mm"
    ]
    > inner
)
(P / "review/transfer.json").write_text(json.dumps(out, indent=2) + "\n")
