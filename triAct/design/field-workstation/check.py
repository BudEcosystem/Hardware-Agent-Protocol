"""Check complete field leads/dock against the objective sweep and the calibrated seated frustum."""

import sys, hashlib, json, math, importlib.util
from pathlib import Path
import bpy, numpy as np
from mathutils import Vector, Matrix

P = Path(__file__).resolve().parent
D = P.parent
out = Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else P / "review"


def load(name, f):
    spec = importlib.util.spec_from_file_location(name, f)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


mod = load("dry_field_checks", D / "dry-workstation/verify.py")
s = bpy.context.scene
s.frame_set(350)
pieces = mod.gathered()
A = np.array([0.0, -0.42, 0.9075])
A /= np.linalg.norm(A)
C = np.array([0.0, -14, 218.0])
radial = np.sqrt(1 - A * A)
axis_y = np.cross(A, [1.0, 0, 0])


def bounds(p):
    a, b = p["lo"], p["hi"]
    g = p["original"].get("objective_group", "")
    if g.startswith("barrel"):
        v = p["v"] - C
        h = v @ A
        r = np.linalg.norm(v - h[:, None] * A, axis=1)
        low = C + h[:, None] * A - r[:, None] * radial
        high = C + h[:, None] * A + r[:, None] * radial
        a, b = low.min(0), high.max(0)
    elif g in ("follower", "spring"):
        v = np.multiply.outer([-1.45, 1.65], axis_y)
        a, b = a + v.min(0), b + v.max(0)
    return np.array([a, b])


reader = [p for p in pieces if p["original"].get("objective_group")]
assert len(reader) > 65 and len(set(p["name"] for p in reader)) == len(reader)
by = {k: [] for k in ("stand lead", "loader EXT", "loader dock", "fixed label head")}
ext_parts = set(bpy.data.collections["EXT field umbilical"].all_objects)
for p in pieces:
    n = p["name"]
    if n.startswith("Stand lead | "):
        by["stand lead"].append(p)
    if p["original"] in ext_parts:
        by["loader EXT"].append(p)
    if n.startswith("Dock | "):
        by["loader dock"].append(p)
    if p["reader"]:
        by["fixed label head"].append(p)
assert all(by.values()), "Both final harnesses and the dock must be present"
near = {}
for name, parts in by.items():
    if not parts:
        continue
    # 25 mm all-axis enlargement encloses both connector straight pulls and the
    # 18 mm camera-dock lift. Flexible cable centerlines also checked separately
    # when their quadratic/cubic control shapes are available in source studies.
    near[name] = min(
        (mod.gap(bounds(p), (q["lo"] - 25, q["hi"] + 25)), p["name"], q["name"])
        for p in reader
        for q in parts
    )
    if near[name][0] <= 0:
        raise ValueError((name, near[name]))
# Cubic jackets stay inside the hull of their centerline control points.
stand = load("field_hd44_model", D / "stand-umbilical/layout.py")
v = np.vstack(
    [
        stand.polygon(pull, first, last)
        for pull in (0, stand.STROKE)
        for first in (67.817, 101.281)
        for last in (30.0, 105.0)
    ]
)
sb = np.array([v.min(0) - stand.OD / 2, v.max(0) + stand.OD / 2])
ext_source = json.loads((D / "loader-umbilical/review/fit.json").read_text())
eb = np.array(ext_source["outer_jacket_bounds_mm"])
dx = ext_source["continuous_service_envelopes"]["jacket_displacement_upper_bound_mm"]
eb[0] -= dx
eb[1] += dx
service = {
    "HD44 all cable controls and 22mm withdrawal": min(
        mod.gap(bounds(p), sb) for p in reader
    ),
    "EXT published cable envelope all service positions": min(
        mod.gap(bounds(p), eb) for p in reader
    ),
}
assert min(service.values()) > 0, service
fit = mod.imported("wholefield_sight", mod.READER / "fit.py")
fit.col = bpy.data.collections["Fixed slide identity station"]
count, clash, occlusion = fit.measure(s, bpy.data.objects["Stage UID mark"], True)
assert not occlusion, occlusion
# Native dock inspection records its intentionally bored stem/socket and cross pin.
source = json.loads((D / "reader-dock/review/dock-fit.json").read_text())
native_clashes = [
    q
    for q in clash
    if tuple(q)
    in {
        ("Reader | camera positioning stem", "Dock | captured steel cross pin"),
        ("Reader | camera positioning stem", "Dock | head block and bored socket"),
    }
]
unexpected = [q for q in clash if q not in native_clashes]
assert not unexpected, unexpected
outer = np.array(
    [
        np.min([t["lo"] for t in pieces], axis=0),
        np.max([t["hi"] for t in pieces], axis=0),
    ]
)
j = {
    "complete_geometry_bounds_mm": outer.tolist(),
    "complete_geometry_dimensions_mm": (outer[1] - outer[0]).tolist(),
    "model_sha256": hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
    "parent_sha256": s.collection["Combined cabled source"],
    "kit_sha256": s.collection["Objective-reader source"],
    "objectives_added": len(reader),
    "cable_receivers": {k: len(v) for k, v in by.items()},
    "expanded_25mm_min_gap_mm": near,
    "continuous_flexible_jacket_vs_full_turret_lower_bounds_mm": service,
    "frustum": {
        "seated_frame": 350,
        "tested_members": count,
        "occluders": occlusion,
        "dock_mating_pairs": native_clashes,
    },
    "pass": True,
}
(out / "composite.json").write_text(json.dumps(j, indent=2) + "\n")
print("FIELD", j)
