"""Reopen both registered assemblies, compare original contents, sweep couplings, recover actual gear contours."""

import hashlib, itertools, json, math, re, sys
from pathlib import Path
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
D = P.parent
sys.path.insert(0, str(D / "motor-fit"))
from build import geometry

sys.path.insert(0, str(D))
import cup_interface as cu


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def part(n, v, f):
    return dict(
        n=n,
        v=v,
        f=f,
        lo=v.min(0),
        hi=v.max(0),
        t=BVHTree.FromPolygons(v.tolist(), f.tolist(), all_triangles=True),
    )


def read(o):
    v, f, _ = geometry(o)
    return part(o.name, v, np.asarray(f))


def objects():
    return [
        o
        for o in bpy.context.scene.objects
        if o.type in ("MESH", "CURVE", "FONT") and not o.name.startswith("Gauge |")
    ]


def fingerprint(o):
    v, f, _ = geometry(o)
    d = hashlib.sha256()
    d.update(np.ascontiguousarray(v, dtype="<f4").tobytes())
    d.update(np.ascontiguousarray(f, dtype="<i4").tobytes())
    return d.hexdigest()


def moving(a, ang=0, xyz=(0, 0, 0)):
    co = math.cos(math.radians(ang))
    si = math.sin(math.radians(ang))
    return part(
        a["n"],
        a["v"] @ np.array([[co, si, 0], [-si, co, 0], [0, 0, 1.0]]) + xyz,
        a["f"],
    )


def hit(a, b):
    return not (
        np.any(a["lo"] > b["hi"] + 1e-5) or np.any(b["lo"] > a["hi"] + 1e-5)
    ) and bool(a["t"].overlap(b["t"]))


def contacts(a, b, limit=3):
    assert not hit(a, b), (a["n"], b["n"])
    ans = []
    for sign in [-1, 1]:
        lo, hi = 0.0, limit
        assert hit(moving(a, sign * hi), b), (a["n"], b["n"], hi)
        for _ in range(15):
            m = (lo + hi) / 2
            if hit(moving(a, sign * m), b):
                hi = m
            else:
                lo = m
        ans.append(sign * hi)
    return ans


def travel(a, b, low, high):
    # Continuous triangles over the entire translation, including coplanar edge ribbons and vertex-face events.
    v = a["v"] + low
    d = np.array(high) - low
    l = np.linalg.norm(d)
    u = d / l
    f = a["f"]
    lower = np.minimum(v.min(0), v.min(0) + d)
    upper = np.maximum(v.max(0), v.max(0) + d)
    if np.any(lower > b["hi"] + 0.00001) or np.any(upper < b["lo"] - 0.00001):
        return False
    e = np.unique(
        np.sort(np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1), axis=0
    )
    i, j = e.T
    n = len(v)
    sides = np.vstack(
        [f, f + n, np.stack([i, j, j + n], axis=1), np.stack([i, j + n, i + n], axis=1)]
    )
    if part("swept", np.vstack([v, v + d]), sides)["t"].overlap(b["t"]):
        return True
    back = part("start", v, f)["t"]
    for h in b["v"][((b["v"] >= lower - 1e-6) & (b["v"] <= upper + 1e-6)).all(axis=1)]:
        if back.ray_cast(h, -u, l)[0] is not None:
            return True
    lo = np.minimum(b["lo"], b["lo"] - d)
    hi = np.maximum(b["hi"], b["hi"] - d)
    for q in v[((v >= lo - 1e-6) & (v <= hi + 1e-6)).all(axis=1)]:
        if b["t"].ray_cast(q, u, l)[0] is not None:
            return True
    return False


def section(a, z):
    tri = a["v"][a["f"]]
    tri = tri[(tri[:, :, 2].min(1) < z) & (tri[:, :, 2].max(1) > z)]
    nxt = np.roll(tri, -1, axis=1)
    use = (tri[:, :, 2] < z) != (nxt[:, :, 2] < z)
    aa = tri[use].reshape(-1, 2, 3)
    bb = nxt[use].reshape(-1, 2, 3)
    return (
        aa + (bb - aa) * ((z - aa[:, :, 2]) / (bb[:, :, 2] - aa[:, :, 2]))[:, :, None]
    )[:, :, :2]


path = Path(bpy.data.filepath)
donor = D / "service-spindle/review/Service-cartridge.blend"
bpy.ops.wm.open_mainfile(filepath=str(donor))
source = {o.name: fingerprint(o) for o in objects()}
bpy.ops.wm.open_mainfile(filepath=str(path))
assert bpy.context.scene.collection["Fit source SHA256"] == sha(donor)
current = {o.name: fingerprint(o) for o in objects()}
assert set(current) == set(source)
altered = {n for n in current if current[n] != source[n]}
cad = json.loads((P / "review/cad.json").read_text())
expected = {
    "Spindle | " + n for n, r in cad["part_map"].items() if r["changed"] or r["delta_z"]
}
assert altered == expected, (altered - expected, expected - altered)
geom = {o.name: read(o) for o in objects()}


def own(short):
    return geom["Spindle | " + short]


shaft = own("01 Integral output spindle")
collar = own("02 Sliding D dog collar")
sleeve = own("04 Keyed encoder and upper journal")
wheel = own("05 D-bore handwheel")
fork = own("03 Tapped selector fork")
carrier = own("07 Floating upper bearing bridge")
gear = geom["Service | 45T bronze idler with fixed dogs"]
pin = geom["Service | 17T steel split pinion"]
controller = set(
    o.name
    for o in bpy.data.collections["Integrated controller • board and leads"].all_objects
)
assert len(controller) == 111 and not controller & altered
prev = json.loads((D / "service-spindle/review/fit.json").read_text())
prior = {frozenset(t) for t in prev["expected_interface_contacts"]}
prior.update(
    frozenset("Spindle | " + s for s in pair)
    for pair in prev["service_part_seating_or_fastener_contacts"]
)
seen = []
for n in sorted(altered):
    for m, q in geom.items():
        if m == n or (m in altered and m < n):
            continue
        if hit(geom[n], q):
            seen.append([n, m])
            assert frozenset((n, m)) in prior, (n, m)
angles = {
    "gear_dogs": contacts(collar, gear),
    "sliding_DD_0": contacts(collar, shaft),
    "sliding_DD_mid": contacts(moving(collar, xyz=(0, 0, 1.175)), shaft),
    "sliding_DD_full": contacts(moving(collar, xyz=(0, 0, 2.35)), shaft),
    "hand_DD": contacts(wheel, shaft),
    "encoder_DD": contacts(moving(sleeve, xyz=(0, 0, 0.018)), shaft),
}
profiles = {k: section(a, 27.03) for k, a in [("pinion", pin), ("idler", gear)]}
source_slice = np.load(D / "service-gears/review/native-sections.npz")
for n, q in profiles.items():
    assert np.allclose(q, source_slice[n], rtol=0, atol=0.000001), n
np.savez_compressed(P / "review/gear-sections.npz", **profiles)
# All three windows accept an aligned complete stroke; blind insertion at intermediate phases is obstructed.
paths = 0
blocked = 0
for phase in (0, 120, 240):
    for error in (-0.65, 0, 0.65):
        rotated = moving(collar, phase + error)
        assert not travel(
            rotated, gear, np.array([0.0, 0.0, 0.0]), np.array([0.0, 0.0, 2.35])
        ), (phase, error)
        paths += 1
    for error in (-6.0, 6.0, 60.0):
        rotated = moving(collar, phase + error)
        assert not hit(moving(rotated, xyz=(0, 0, 2.35)), gear)
        assert hit(rotated, gear) and travel(
            rotated, gear, np.array([0.0, 0.0, 2.35]), np.array([0.0, 0.0, 0.0])
        )
        blocked += 1
for ang in range(0, 361, 5):
    assert not hit(moving(collar, ang, (0, 0, 2.35)), gear)
for lift in (0, 1.175, 2.35):
    shifted_fork = moving(fork, xyz=(0, 0, lift))
    for ang in range(0, 121, 4):
        assert not hit(moving(collar, ang, (0, 0, lift)), shifted_fork)
assert not travel(
    collar, shaft, np.array([0.0, 0.0, 0.002]), np.array([0.0, 0.0, 26.0])
)
assert not travel(
    own("upper transverse pin"),
    gear,
    np.array([0.0, 0.002, 0.0]),
    np.array([0.0, 14.0, 0.0]),
)
# Reuse the saved assembly's three cup shapes. The replacement register changes only the male spindle.
cupfig = {}
axlock = {}
for k in ("fine", "small", "coarse"):
    if k == "fine":
        receiver = geom["fine • integral keyed cup"]
        keeper = geom["fine • captive fork"]
    else:
        col = bpy.data.collections["Cup." + k.title()]
        bpy.context.scene.collection.children.link(col)
        bpy.context.view_layer.update()
        dz = -17.0 if k == "coarse" else 0.0
        receiver = moving(
            read(
                next(
                    o for o in col.all_objects if o.name.endswith("integral keyed cup")
                )
            ),
            xyz=(0, 0, dz),
        )
        keeper = moving(
            read(next(o for o in col.all_objects if o.name.endswith("captive fork"))),
            xyz=(0, 0, dz),
        )
    cupfig[k] = contacts(receiver, shaft)
    assert not travel(receiver, shaft, np.zeros(3), np.array([0.0, 0.0, -12.0]))
    assert not travel(keeper, shaft, np.zeros(3), np.array([13.2, 0.0, 0.0]))
    assert not travel(
        keeper, shaft, np.array([13.2, 0.0, 0.0]), np.array([13.2, 0.0, -12.0])
    )
    axlock[k] = next(
        float(u)
        for u in np.arange(0, 0.41, 0.025)
        if hit(moving(keeper, xyz=(0, 0, -u)), shaft)
    )
    assert axlock[k] <= 0.25
    if k != "fine":
        bpy.context.scene.collection.children.unlink(col)
# Translate the collar against all three gear dogs using the maximum specified relative
# center displacement and adverse relative flank placement, both error signs.
adverse = 0
for phi in range(0, 360, 15):
    offset = (
        0.048 * math.cos(math.radians(phi)),
        0.048 * math.sin(math.radians(phi)),
        0,
    )
    for sign in (-1, 1):
        phase_error = sign * (0.15 + math.degrees(math.asin(0.024 / 4.60)))
        trial = moving(collar, phase_error, offset)
        assert not hit(trial, gear), (phi, phase_error)
        adverse += 1
# A single orientation of the raised handwheel is insufficient. Its nearest keeper is
# a complete annulus. Probe the wheel pocket at three land radii and all clockings.
axial_pocket = []
keeper_plate = own("09 Upper keeper plate")
for rad in (5.55, 7.35, 8.67):
    for theta in range(0, 360, 5):
        z = wheel["t"].ray_cast(
            (
                rad * math.cos(math.radians(theta)),
                rad * math.sin(math.radians(theta)),
                48.37,
            ),
            (0, 0, 1),
            2,
        )[0]
        assert z is not None, (rad, theta)
        axial_pocket.append(z.z - keeper_plate["hi"][2])
assert min(axial_pocket) > 0.53
# Populate component tolerance boxes, then apply biaxial mounting and axial PCB/bridge variation.
corners = np.array(list(itertools.product((0, 1), repeat=3)))
F = np.array(
    [
        (0, 1, 3),
        (0, 3, 2),
        (4, 6, 7),
        (4, 7, 5),
        (0, 4, 5),
        (0, 5, 1),
        (2, 3, 7),
        (2, 7, 6),
        (0, 2, 6),
        (0, 6, 4),
        (1, 5, 7),
        (1, 7, 3),
    ]
)
packages = [geom[n] for n in controller if re.match(r"^(U|R|C|D|Q|L)\d+ \|", n)]
assert len(packages) == 57
boxes = 0
for obj in packages:
    # .15 original component envelope each side + .05 XY; +.10 board bow and +.05 axial stack.
    lo = obj["lo"] - np.array([0.20, 0.20, 0.30])
    hi = obj["hi"] + np.array([0.20, 0.20, 0.30])
    b = part("expanded", lo + corners * (hi - lo), F)
    for n in expected:
        q = geom[n]
        assert not hit(b, q) and not (
            np.all(q["lo"] >= lo) and np.all(q["hi"] <= hi)
        ), (obj["n"], n)
        boxes += 1
cpu = next(p for p in packages if p["n"].startswith("U1 |"))
gap = carrier["lo"][2] - cpu["hi"][2]
assert gap > 0.68
moving_board = [
    geom[n]
    for n in controller
    if n.startswith(("Integrated PCB |", "U", "R", "C", "Q", "D", "L")) and " | " in n
]
for item in moving_board:
    for obstacle in (
        shaft,
        sleeve,
        collar,
        fork,
        *(own("Ground tower " + str(i)) for i in (1, 2, 3)),
    ):
        assert not travel(
            item, obstacle, np.array([0.0, 0.0, 0.025]), np.array([0.0, 0.0, 13.0])
        ), (item["n"], obstacle["n"])
rw = own("Wheel load washer")
screw = own("Wheel M2x6 socket screw")
axial = dict(
    upper_bearing_low_z=own("floating inner ring")["lo"][2],
    lower_bearing_low_z=own("locating inner ring")["lo"][2],
    washer_to_shaft_tip=rw["lo"][2] - shaft["hi"][2],
    wheel_screw_tip_above_full_thread_floor=screw["lo"][2] - 43.45,
    wheel_screw_below_rim=wheel["hi"][2] - screw["hi"][2],
    upper_cap_top=own("09 Upper keeper plate")["hi"][2],
    wheel_to_cap_land_min_216_rays=min(axial_pocket),
    released_dogs=collar["lo"][2] + 2.35 - gear["hi"][2],
    track_to_detector=min(o["lo"][2] for o in packages if "VCNT2020" in o["n"])
    - max(q["hi"][2] for n, q in geom.items() if n.startswith("Sensor • code strip")),
)
report = dict(
    native_sha256=sha(path),
    source_sha256=sha(donor),
    cad_index_sha256=sha(P / "review/cad.json"),
    unaltered_world_mesh_count=len(current) - len(altered),
    altered_parts=sorted(altered),
    complete_geometry_count=len(current),
    all_111_active_board_and_lead_objects_identical=True,
    verified_nominal_seating_and_fastener_contacts=seen,
    unexpected_contacts=[],
    phase_contact_degrees=angles,
    cup_contact_degrees=cupfig,
    locked_keeper_first_axial_contact_mm=axlock,
    cup_continuous_extractions_mm=[13.2, 12.0],
    aligned_full_dog_strokes=paths,
    misaligned_blocked_dog_strokes=blocked,
    aligned_adverse_eccentricity_and_flank_error_poses=adverse,
    full_manual_free_phases=73,
    rotating_fork_checks=93,
    collar_service_sweep_mm=26.0,
    pin_service_sweep_mm=14.0,
    rigid_board_service_shapes=len(moving_board),
    board_service_sweep_mm=13.0,
    expanded_component_count=57,
    expanded_XYZ_mm=[0.20, 0.20, 0.30],
    expanded_component_to_altered_body_checks=boxes,
    MCU_to_support_axial_lower_bound_mm=gap,
    MCU_residual_after_package_variation_bow_and_stack_mm=gap - 0.30,
    axial_mm=axial,
    original_generated_gear_sections_match_um=0.001,
    gear_sections_sha256=sha(P / "review/gear-sections.npz"),
)
(P / "review/native-check.json").write_text(json.dumps(report, indent=2) + "\n")
print("NATIVE OK", angles, cupfig, axial, gap)
