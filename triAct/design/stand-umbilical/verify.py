"""Reopen the installed lead and compare actual component surfaces, contacts and service travel."""

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import layout as k
from wiring import wire_schedule

DES = HERE.parent
spec = importlib.util.spec_from_file_location(
    "base_geometry", DES / "dry-workstation/verify.py"
)
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
from index_check import tree
from slide_path import triangle_intersects_box, contains_center

cache = Path(sys.argv[sys.argv.index("--") + 1])
cat = json.loads((cache / "geometry.json").read_text())
scene = bpy.context.scene
scene.frame_set(1)
parts = host.gathered()
our = {
    p["name"].split(" | ", 1)[1]: p
    for p in parts
    if p["name"].startswith("Stand lead | ")
}
rest = [p for p in parts if not p["name"].startswith("Stand lead | ")]
panel = json.loads((DES / "hub-chassis/board-datums.json").read_text())["hub-interface"]
assert (
    hashlib.sha256(
        (DES.parent / "electronics/hub-interface/hub-interface.kicad_pcb").read_bytes()
    ).hexdigest()
    == panel["sha256"]
)
pads = panel["parts"]["J1"]["pads"]
co = {int(q): [298 + 34 - u, 133.3 - v] for q, u, v, d in pads if q}
coords = np.array(list(co.values()))


def axes(name):
    matrix = k.connector_matrix(name)
    raw = cat[name]["contact_xy_mm"]
    return (np.c_[raw, np.zeros(len(raw)), np.ones(len(raw))] @ matrix.T)[:, [0, 2]]


def registration(xy):
    dist = np.linalg.norm(coords[:, None, :] - xy[None, :, :], axis=2)
    j = dist.argmin(1)
    assert len(set(j)) == 44
    return float(dist[np.arange(44), j].max())


mis = [registration(axes(n)) for n in ("male", "socket")]
assert max(mis) < 0.001
ref = our["Fixed PCB • 180-M44-113R001"]
socket = our["Removable • 180-M44-203L001"]
assert abs(ref["lo"][1] - (29.9 - 1.6 - 1.25)) < 0.001
# Read solid intersections along each actual pin center. Sampling just off-center avoids mesh edges.
penetrations = []
bottom = []
rows = wire_schedule()
for pin, (x, z) in co.items():
    events = []
    for piece in [ref, socket]:
        ray = tree(piece)
        p = Vector((x + 0.017, 24, z + 0.011))
        d = Vector((0, 1, 0))
        hits = []
        while True:
            point, _, face, _ = ray.ray_cast(p, d)
            if face is None:
                break
            hits.append(float(point.y))
            p = point + d * 0.0005
        events.append(hits)
    mh, fh = events
    assert len(mh) == 2 and len(fh) >= 2, (pin, events)
    pp = Vector((x + 0.017, 24, z + 0.011))
    # The rear of each supplier socket's entry bore lies in the flange plane. The front
    # is read from neighboring female dielectric at +0.8 mm, inside the pitch.
    tip = mh[-1]
    back = fh[0]
    pt, _, f, _ = tree(socket).ray_cast(pp + Vector((0.8, 0, 0)), Vector((0, 1, 0)))
    assert f is not None

    penetrations.append(tip - float(pt.y))
    bottom.append(back - tip)
print(
    "Axial extrema",
    min(penetrations),
    max(penetrations),
    min(bottom),
    max(bottom),
    flush=True,
)
assert min(penetrations) > 2.0 and min(bottom) > 0.45
cable = [our["1401A • exposed jacket"], our["Oblique overmoulded relief"]]
# Prove the cable surface from its stored vertices, independently of the render.
q = cable[0]["v"].reshape(-1, 36, 3).mean(axis=1)
target = k.bezier(k.REST, np.linspace(0, 1, len(q)))[0]
assert np.abs(q - target).max() < 0.001


def hits(p, r):
    if host.gap((p["lo"], p["hi"]), (r["lo"], r["hi"])) > 1e-5:
        return False
    return bool(tree(p).overlap(tree(r)))


checked = []
connected = []
for tag, p in our.items():
    for r in rest:
        if hits(p, r):
            connected.append((tag, r["name"]))
# New substrates and shell interfaces are reported separately from field clearances.
bad = []
for tag, o in connected:
    if tag == "Oblique overmoulded relief" and o.startswith("Axis loom • fixed fan-in"):
        continue
    if tag.startswith(("Fixed PCB", "4-40", "SFSO", "Internal")) and o in (
        "06 | Thin HD44 flange insert",
        "HD44 | routed board",
    ):
        continue
    bad.append((tag, o))
    print("HOST INTERSECTION", tag, o, flush=True)
pairs = []
for i, (name, p) in enumerate(our.items()):
    for name2, r in list(our.items())[i + 1 :]:
        if hits(p, r):
            pairs.append([name, name2])
# Check axial cable removal, using raw mesh distances from the desk equipment and
# a Lipschitz bound along each sampled curve segment. Remove the boot only at the bonded endpoint.
mobile = []
fixed = []
for r in rest:
    (lo, hi), moving = host.envelope(r)
    if moving:
        mobile.append((lo, hi, r["name"]))
    else:
        fixed.append(r)
rmin = 1.0e5
min_fixed = 1.0e5
moving_gap = 1.0e5
lengths = []
for pull in np.linspace(0, 22, 111):
    poly = k.controls(pull)
    rmin = min(rmin, k.tightest_radius(poly))
    lengths.append(k.length(poly))
    pts, _, _ = k.bezier(poly, np.linspace(0, 1, 143))
    step = np.linalg.norm(np.diff(pts, axis=0), axis=1).max()
    for lo, hi, n in mobile:
        dist = np.linalg.norm(
            np.maximum(np.maximum(lo - pts, pts - hi), 0), axis=1
        ).min()
        moving_gap = min(moving_gap, dist - k.OD / 2 - step / 2)
    if pull in (0, 11, 22):
        for r in fixed:
            dist = np.linalg.norm(
                np.maximum(np.maximum(r["lo"] - pts, pts - r["hi"]), 0), axis=1
            )
            idx = np.flatnonzero(dist < min(min_fixed + 2 * k.OD, 23))
            if not len(idx):
                continue
            for j in idx:
                h = tree(r).find_nearest(Vector(pts[j]))
                if h[0] is not None:
                    gap = h[-1] - k.OD / 2 - step / 2
                    if gap < min_fixed:
                        min_fixed = gap
                        fixed_name = r["name"]
assert (
    max(lengths) - min(lengths) < 1e-5
    and rmin - k.OD / 2 > k.MIN_BEND
    and moving_gap > 0
)
# Audit the panel register against the actual 46 holes in the saved display board.
daughter = next(r for r in rest if r["name"] == "HD44 | routed board")
for number, u, v, diameter in pads:
    x, z = 332 - u, 133.3 - v
    surface = tree(daughter)
    for dx in (0.015, diameter * 0.465):
        assert (
            surface.ray_cast(Vector((x + dx, 26, z + 0.006)), Vector((0, 1, 0)), 5)[2]
            is None
        )
    assert (
        surface.ray_cast(
            Vector((x + diameter * 0.58, 26, z + 0.008)), Vector((0, 1, 0)), 5
        )[2]
        is not None
    )
# Volume of each moving component is bounded by its complete 0–22 mm swept box.
# Case panels with a recess have a misleading broad AABB; test the native triangles inside it.
removable = [
    p
    for n, p in our.items()
    if n.startswith(
        (
            "Lower casting",
            "Upper casting",
            "Removable •",
            "4-40 jack screw",
            "Cable clamp",
            "Parked clamp",
            "Housing screw",
            "Opposite entry",
            "Unused entry",
        )
    )
]
rigid_obstructions = []
for p in removable:
    lo = p["lo"]
    hi = p["hi"] + np.array([0.0, k.STROKE, 0.0])
    for r in rest:
        if host.gap((lo, hi), (r["lo"], r["hi"])) > 0.0001:
            continue
        if triangle_intersects_box(r["v"][r["f"]], lo, hi) or contains_center(
            tree(r), lo, hi
        ):
            rigid_obstructions.append([p["name"], r["name"]])
# Use the straight shaft as a control. Its 60 mm approach crosses the cable
# on one head. The offset key has its own continuous service sweep.
straight_tool = {}
for side, x in (("left", 276.48), ("right", 323.52)):
    touched = set()
    for theta in np.linspace(0, 2 * np.pi, 24, endpoint=False):
        a = Vector(
            (x + 1.25 * np.cos(theta), k.HOOD + 12.45, 123 + 1.25 * np.sin(theta))
        )
        b = a + Vector((0, 60, 0))
        for part in parts:
            if (
                host.gap((np.asarray(a), np.asarray(b)), (part["lo"], part["hi"]))
                > 0.001
            ):
                continue
            if tree(part).ray_cast(a, Vector((0, 1, 0)), 60)[2] is not None:
                touched.add(part["name"])
    straight_tool[side] = sorted(touched)
driver_obstructions = sorted(set(straight_tool["left"]) | set(straight_tool["right"]))
# The 44 circuits enter the common jacket at the fixed overmould. Keep the
# individually routed leads distinct in the voltage-drop estimate.
branches = {}
for ob in bpy.data.objects:
    if not ob.name.endswith("• loom branch"):
        continue
    points = ob.data.splines[0].bezier_points
    total = 0.0
    for a, b in zip(list(points), list(points)[1:]):
        bez = np.array(
            [ob.matrix_world @ p for p in [a.co, a.handle_right, b.handle_left, b.co]]
        )
        total += k.length(bez)
    branches[ob.name] = {
        "contact_numbers": list(ob["contacts"]),
        "exposed_centerline_mm": float(total),
    }
assert len(branches) == 9

native = Path(bpy.data.filepath)
rec = dict(
    schema="triact.stand-lead/1",
    native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),
    aligned_field_contacts=44,
    cable_pair_count=25,
    capped_spare_cores=6,
    pin_board_SHA256=panel["sha256"],
    part_sha256={n: d["sha256"] for n, d in cat.items()},
    max_pin_axis_error_mm=dict(zip(("board_pin", "cable_socket"), mis)),
    male_pin_entry_mm=[min(penetrations), max(penetrations)],
    pin_tip_to_socket_floor_mm=[min(bottom), max(bottom)],
    assembled_free_span_mm=k.SPAN,
    axial_service_mm=k.STROKE,
    unchanged_cable_length_mm=[min(lengths), max(lengths)],
    sampled_service_poses=len(lengths),
    minimum_centerline_radius_mm=rmin,
    minimum_inside_radius_mm=rmin - k.OD / 2,
    cable_inside_bend_design_floor_mm=k.MIN_BEND,
    minimum_full_motion_box_gap_mm=moving_gap,
    minimum_fixed_surface_gap_at_three_jacket_poses_mm=[min_fixed, fixed_name],
    board_display_drilled_at_all_46_j1_pads=True,
    rigid_release_crossings_against_host=rigid_obstructions,
    rear_tool_obstructions=driver_obstructions,
    straight_driver_by_head=straight_tool,
    shaft_diameter_mm=2.5,
    permanently_moulded_branches=branches,
    static_surfaces_against_host=connected,
    new_surface_pairs=pairs,
    unexpected_host_crossings=bad,
    scope="CAD axes and nominal bought part surfaces. The STEP socket omits contact spring detail. No physical clamp, mating-depth, electrical, motion, or endurance test.",
)
(HERE / "review/registration.json").write_text(json.dumps(rec, indent=2) + "\n")
print(
    "AUDIT",
    mis,
    min(penetrations),
    min(bottom),
    rmin,
    min_fixed,
    moving_gap,
    len(bad),
    flush=True,
)

assert not bad and not rigid_obstructions, (bad, rigid_obstructions)
assert straight_tool == {
    "left": ["Stand lead | 1401A • exposed jacket"],
    "right": [],
}, straight_tool
