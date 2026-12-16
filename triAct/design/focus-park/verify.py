"""Independently read the saved cam surface, bracket and all R4 installed surfaces."""

import importlib.util
import json
from pathlib import Path
from mathutils import Vector

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "focus-reference"
spec = importlib.util.spec_from_file_location("reference_fit", BASE / "verify.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
OUT = HERE / "review"


def req(ok, msg):
    if not ok:
        raise ValueError(msg)


def section(part, x):
    """Intersect the mesh with a contact-plane and retain only its outward +Y face."""
    faces = []
    for tri in part["v"][part["f"]]:
        if not (
            min(tri[:, 0]) <= x <= max(tri[:, 0])
            and min(tri[:, 1]) < 7.7
            and max(tri[:, 1]) >= 6.39
            and max(tri[:, 2]) >= 108
            and min(tri[:, 2]) <= 130.1
        ):
            continue
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        if n[1] <= 1e-7:
            continue
        out = []
        for a, b in zip(tri, np.roll(tri, -1, axis=0)):
            if (a[0] < x) != (b[0] < x):
                p = a + (b - a) * (x - a[0]) / (b[0] - a[0])
                out.append((p[2], p[1]))
        if len(out) == 2:
            a, b = sorted(out)
            if b[0] - a[0] > 1e-7:
                faces.append((a[0], a[1], b[0], b[1]))
    req(bool(faces), "No exposed cam face")
    return faces


def maximum(faces, delta, half_tip):
    lo, hi = 112.5 - delta - half_tip, 112.5 - delta + half_tip
    heights = []
    for z1, y1, z2, y2 in faces:
        left, right = max(z1, lo), min(z2, hi)
        if left <= right:
            heights.extend(y1 + (y2 - y1) * (z - z1) / (z2 - z1) for z in (left, right))
    return max([7.05, *heights])


def edges(faces, threshold, half_tip):
    def crossing(lo, hi, rising):
        for _ in range(48):
            m = (lo + hi) / 2
            if (maximum(faces, m, half_tip) >= threshold) == rising:
                hi = m
            else:
                lo = m
        return (lo + hi) / 2

    req(
        maximum(faces, -6.5, half_tip) < threshold
        and maximum(faces, 2.5, half_tip) < threshold
        and maximum(faces, -2.85, half_tip) > threshold,
        "No single park transition",
    )
    return [crossing(-6.5, -2.85, True), crossing(-2.85, 2.5, False)]


scene = bpy.data.scenes[v.SCENE]
bpy.context.window.scene = scene
parts = v.capture(scene)
names = {p["name"]: p for p in parts}
clamp = names["FR | stage clamp and twin cams"]
frame = names["FR | gearbox right frame"]
sw = names["PK | D2F-01F"]
tip = names["PK | park plunger"]
req(
    np.allclose(sw["hi"] - sw["lo"], [5.8, 6.5, 12.8], atol=0.00002),
    "Switch body datum",
)
req(np.allclose(tip["hi"] - tip["lo"], [2.0, 0.95, 1.2], atol=0.00002), "Tip datum")
families = {p["name"]: p["family"] for p in parts if p["name"].startswith("PK |")}
req(len(families) == 9, repr(families))
term = {
    n: bpy.data.objects["PK | " + n + " " + g].get("wire")
    for n, g in (("COM", "GP3"), ("NC", "GP4"), ("NO", "GP5"))
}
# Across the entire accepted 2 mm pin footprint plus 0.15 mm centring allowance,
# all positive-Y vertices of the cam are extruded in X. Test every facet boundary.
# Use the positive actuation coordinate p = -Y for this forward-facing switch.
profile = dict(clamp, v=clamp["v"].copy(), f=clamp["f"][:, ::-1].copy())
profile["v"][:, 1] *= -1
tri = profile["v"][profile["f"]]
sel = tri[
    (tri[:, :, 0].min(1) < 36.56)
    & (tri[:, :, 0].max(1) > 34.24)
    & (tri[:, :, 1].max(1) >= 6.39)
    & (tri[:, :, 1].max(1) < 7.71)
    & (tri[:, :, 2].max(1) >= 108.8)
    & (tri[:, :, 2].min(1) < 128)
]
for t in sel:
    n = np.cross(t[1] - t[0], t[2] - t[0])
    req(
        n[1] <= 1e-7 or abs(n[0]) < 1e-5,
        "Profile changes laterally over the accepted tip",
    )
sections = [section(profile, x) for x in (34.25, 34.7, 35.4, 36.1, 36.55)]
f = sections[2]
# A linear mesh profile can change direction only at a section vertex.
z_events = sorted(
    {round(z, 5) for z1, _, z2, _ in f for z in (z1, z2) if 109 <= z <= 127}
)
events = [-6.5, 2.5] + [
    112.5 - z + b
    for z in z_events
    for b in (-0.63, 0.63)
    if -6.5 <= 112.5 - z + b <= 2.5
]
for s in sections:
    for d in events:
        req(
            abs(maximum(s, d, 0.63) - maximum(f, d, 0.63)) < 0.00003,
            "Cam section inconsistent at a facet edge",
        )
    traces = [maximum(s, d, 0.63) for d in sorted(set(events))]
    peak = max(traces)
    n = traces.index(peak)
    req(
        all(b + 0.00005 >= a for a, b in zip(traces[:n], traces[1 : n + 1]))
        and all(b <= a + 0.00005 for a, b in zip(traces[n:], traces[n + 1 :])),
        "Unexpected secondary high island",
    )
nominal = edges(f, 7.50, 0.60)
release = edges(f, 7.50 - 0.12, 0.60)
# Qualification bands to be measured on the as-built assembly.
# The .020 additive radial profile bound includes finishing and elastic change.
possible = edges(f, 7.50 - 0.025 - 0.12 - 0.020, 0.63)
possible = [possible[0] - 0.05, possible[1] + 0.05]
guaranteed = edges(f, 7.50 + 0.025 + 0.020, 0.57)
guaranteed = [guaranteed[0] + 0.05, guaranteed[1] - 0.05]
req(
    -3.9 < possible[0] < guaranteed[0] < -3 < guaranteed[1] < possible[1] < -1.8,
    "Park assertion escapes studied window",
)
peak = maximum(f, -2.85, 0.60)
over = peak + 0.020 - (7.50 - 0.025)
req(0 < over < 0.25, "Excess plunger overtravel")
# The catalogue +/-0.3 OP alone is insufficient; the early setting is a
# reproducible negative control independent of the commissioned OP band.
unadjusted = edges(f, 7.50 - 0.30 - 0.12, 0.63)
req(unadjusted[0] < -3.9 and unadjusted[1] > -1.8, "Missing out-of-window OP witness")
# Rerun the original continuous installed moving-vs-fixed triangle/enclosure sweep.
sweep = v.mesh_clear(parts)
req(not sweep["intrusions"], repr(sweep["intrusions"]))
# Static switch, terminations, washers and screw head against unrelated fixed parts.
rigid = [p for p in parts if p["family"] == "fixed"]
self_hits = []
for p in rigid:
    if not p["name"].startswith("PK |"):
        continue
    for q in rigid:
        if q["name"].startswith("PK |") or q["name"] == "FR | gearbox right frame":
            continue
        if v.box_intersects(p, q, 0, 0) and v.static(p, q):
            self_hits.append([p["name"], q["name"]])
req(not self_hits, repr(self_hits))
# Verify both real level-setting apertures pass an M1.6 shank at the nominal datum.
for z in (112.5 - 1.35, 112.5 + 5.15):
    for radius, part in ((0.79, sw), (0.79, frame)):
        origin = 35.4 - 6.15 if part is frame else 35.4 - 2.95
        length = 3.32 if part is frame else 6.0
        offsets = (
            [(0, 0)]
            if part is sw
            else [(y, z) for y in (-0.55, 0.55) for z in (-0.28, 0.28)] + [(0, 0)]
        )
        for off_y, off_z in offsets:
            for angle in np.linspace(0, 2 * np.pi, 24, endpoint=False):
                yy = -13.0 + off_y + radius * np.cos(angle)
                zz = z + off_z + radius * np.sin(angle)
                req(
                    v.tree(part).ray_cast(
                        Vector((origin, yy, zz)), Vector((1, 0, 0)), length
                    )[0]
                    is None,
                    f"Obstructed shank {part['name']} {yy:.3f} {zz:.3f}",
                )
for i in (1, 2):
    nut = names[f"PK | M1.6 nut {i}"]
    req(
        not v.static(v.shift(nut, [-0.025, 0, 0]), frame),
        "Nut interferes outside its nominal seat",
    )
    req(v.static(v.shift(nut, [0.025, 0, 0]), frame), "Nut seat missing")
out = dict(
    traces_mm=[
        [round(float(d), 4), round(maximum(f, float(d), 0.60), 5)]
        for d in sorted(set(np.linspace(-6.5, 2.5, 181)).union(events))
    ],
    neutral_plunger_displacement_mm=max(0.0, maximum(f, 0.0, 0.60) - 7.05),
    nominal_peak_plunger_displacement_mm=peak - 7.05,
    nominal_peak_to_case_gap_mm=8.0 - peak,
    checked_radial_upper_edge_mm=min(-p[1] for p in names["PK | park plunger"]["v"]),
    schema="triact.focus-park/1",
    passed=True,
    source_sha256=v.sha(bpy.data.filepath),
    reference_sha256=v.sha(BASE / "review/Focus-reference.blend"),
    shaft_axis="-Y",
    switch_centre_x_mm=35.4,
    plunger_centre_z_mm=112.5,
    material_stage_travel_mm=[-6.5, 2.5],
    original_park_band_mm=[-3.9, -1.8],
    nominal_make_edges_mm=nominal,
    nominal_release_edges_at_max_hysteresis_mm=release,
    any_possible_assertion_envelope_mm=possible,
    guaranteed_assertion_interval_mm=guaranteed,
    margins_to_studied_boundary_mm=[possible[0] + 3.9, -1.8 - possible[1]],
    qualification_inputs=dict(
        installed_operating_minus_y_mm=[7.475, 7.525],
        total_vertical_registration_error_mm=0.05,
        tip_vertical_span_mm=[1.14, 1.26],
        horizontal_centre_error_mm=0.15,
        per_point_cam_radial_profile_error_mm=0.020,
        catalog_max_movement_differential_mm=0.12,
        nominal_peak_minus_y_mm=peak,
        maximum_overtravel_mm=over,
        catalog_minimum_overtravel_mm=0.25,
        nominal_free_tip_minus_y_mm=7.05,
    ),
    unadjusted_catalog_op_counterexample_mm=unadjusted,
    three_complementary_nodes=term,
    continuous_sweep=sweep,
    other_fixed_hardware_intersections=self_hits,
    limits="Conditional CAD and contact geometry. Verify both make and break directions, cam finish/deformation, contact force, bounce, stick/slip, wire faults and setting drift on the physical stand.",
)
(OUT / "fit.json").write_text(json.dumps(out, indent=2) + "\n")
print("PARK", possible, guaranteed, over, sweep)
