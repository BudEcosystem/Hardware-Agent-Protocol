"""Measure the reopened, populated service cartridge, including positive and negative controls."""

import hashlib, itertools, json, math, re, sys
from pathlib import Path
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

P = Path(__file__).resolve().parent
D = P.parent
sys.path.insert(0, str(D / "motor-fit"))
from build import geometry


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def tree(v, f):
    return BVHTree.FromPolygons(v.tolist(), f.tolist(), all_triangles=True)


def make(n, v, f):
    return dict(n=n, v=v, f=f, lo=v.min(0), hi=v.max(0), t=tree(v, f))


def overlap(a, b):
    return (
        not np.any(a["lo"] > b["hi"] + 0.0001)
        and not np.any(b["lo"] > a["hi"] + 0.0001)
        and bool(a["t"].overlap(b["t"]))
    )


def move(a, deg=0, offset=(0, 0, 0)):
    x = math.radians(deg)
    cs, ss = math.cos(x), math.sin(x)
    v = a["v"] @ np.array([[cs, ss, 0], [-ss, cs, 0], [0, 0, 1]]) + np.asarray(offset)
    return make(a["n"], v, a["f"])


def travel(a, b, start, end):
    """Continuous translation. First boundary crossing is a vertex/face or edge/edge event."""
    V = a["v"] + start
    d = np.asarray(end) - start
    length = np.linalg.norm(d)
    unit = d / length
    F = a["f"]
    if np.any(np.minimum(V.min(0), V.min(0) + d) > b["hi"] + 0.00001) or np.any(
        np.maximum(V.max(0), V.max(0) + d) < b["lo"] - 0.00001
    ):
        return False
    e = np.unique(
        np.sort(np.vstack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1), axis=0
    )
    i, j = e.T
    N = len(V)
    swept = tree(
        np.vstack([V, V + d]),
        np.vstack(
            [
                F,
                F + N,
                np.stack([i, j, j + N], axis=1),
                np.stack([i, j + N, i + N], axis=1),
            ]
        ),
    )
    if swept.overlap(b["t"]):
        return True
    # A static vertex may pass through the interior of a translating face.
    caster = tree(V, F)
    lo = np.minimum(V.min(0), V.min(0) + d) - 1e-6
    hi = np.maximum(V.max(0), V.max(0) + d) + 1e-6
    for vertex in b["v"][((b["v"] >= lo) & (b["v"] <= hi)).all(axis=1)]:
        if caster.ray_cast(vertex, -unit, length)[0] is not None:
            return True
    lo = np.minimum(b["lo"], b["lo"] - d) - 1e-6
    hi = np.maximum(b["hi"], b["hi"] - d) + 1e-6
    for vertex in V[((V >= lo) & (V <= hi)).all(axis=1)]:
        if b["t"].ray_cast(vertex, unit, length)[0] is not None:
            return True
    return False


def first_angle(a, b, lo=0, hi=10):
    assert not overlap(a, b), (a["n"], b["n"], "already contacts")
    results = []
    for sign in (-1, 1):
        l, h = lo, hi
        assert overlap(move(a, sign * h), b), (a["n"], b["n"], sign)
        for _ in range(14):
            m = (l + h) / 2
            if overlap(move(a, sign * m), b):
                h = m
            else:
                l = m
        results.append(sign * h)
    return results


path = Path(bpy.data.filepath)
dg = bpy.context.evaluated_depsgraph_get()
gearfile = D / "service-gears/review/gear-cartridge.blend"
pcbfile = D.parent / "electronics/pod-internal/review/Integrated-pod.blend"
assert bpy.context.scene.collection["Spindle donor SHA256"] == sha(
    gearfile
) and bpy.context.scene.collection["Active PCB donor SHA256"] == sha(pcbfile)
allp = {}
for o in bpy.context.scene.objects:
    if o.type not in ("MESH", "FONT", "CURVE") or o.name.startswith("Gauge |"):
        continue
    vertices, faces, _ = geometry(o)
    if len(vertices) and len(faces):
        allp[o.name] = make(o.name, vertices, np.asarray(faces))


def own(n):
    return allp["Spindle | " + n]


ours = [v for k, v in allp.items() if k.startswith("Spindle | ")]
others = [v for k, v in allp.items() if not k.startswith("Spindle | ")]
electronics = set(
    o.name
    for o in bpy.data.collections["Integrated controller • board and leads"].all_objects
)
electronics = [p for p in others if p["n"] in electronics]
assert len(electronics) >= 100

# Build a closed AABB around each original electronic package, expanding every face.
package_shapes = [p for p in electronics if re.match(r"^(U|R|C|D|Q|L)\d+ \|", p["n"])]
corners = np.array(list(itertools.product([0, 1], repeat=3)))
boxfaces = np.array(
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
inflated_crossings = []
for p in package_shapes:
    lo = p["lo"] - 0.15
    hi = p["hi"] + 0.15
    expanded = make("expanded", lo + corners * (hi - lo), boxfaces)
    for q in ours:
        contained = np.all(q["lo"] >= lo) and np.all(q["hi"] <= hi)
        if contained or overlap(expanded, q):
            inflated_crossings.append((p["n"], q["n"]))
assert len(package_shapes) == 57 and not inflated_crossings, inflated_crossings
host_contacts = []
for p in ours:
    for q in others:
        if not overlap(p, q):
            continue
        n = p["n"][10:]
        h = q["n"]
        allowed = (
            n == "03 Tapped selector fork"
            and h
            in ["Cartridge | M1.2 retaining screw", "Cartridge | Removable thumb cap"]
            or n == "04 Keyed encoder and upper journal"
            and h.startswith("Sensor • code strip")
            or n == "05 D-bore handwheel"
            and h == "Handwheel • index bar"
            or n == "06 Lower bearing bridge"
            and h == "Cartridge | Seat with four-way lead comb"
            or n.startswith(("Ground tower ", "PCB clamp spacer "))
            and h == "Integrated PCB | 0.80 mm FR4"
        )
        assert allowed, (p["n"], h)
        host_contacts.append([p["n"], h])
# Adjacent solids may share machined shoulders, clamping faces and modeled thread envelopes.
allow_self = set()


def seat(name, *mating):
    for mate in mating:
        allow_self.add(frozenset((name, mate)))


for side, bridge, cap, race in [
    ("lower", "06 Lower bearing bridge", "08 Lower keeper plate", "locating"),
    ("upper", "07 Floating upper bearing bridge", "09 Upper keeper plate", "floating"),
]:
    seat(bridge, cap)
    seat(
        side + " transverse pin",
        "01 Integral output spindle",
        side + " idler thrust washer",
    )
    seat(race + " outer ring", race + " shield 1", race + " shield 2")
    for i in (1, 2, 3):
        seat(f"{side} plate M1.4x3 {i}", bridge, cap)
for i in (1, 2, 3):
    tower = f"Ground tower {i}"
    spacer = f"PCB clamp spacer {i}"
    seat(
        tower,
        "06 Lower bearing bridge",
        spacer,
        f"Deck M2x8 countersunk {i}",
        f"Upper bridge M1.4 nut {i}",
    )
    seat("07 Floating upper bearing bridge", spacer, f"Upper bridge M1.4 nut {i}")
seat(
    "04 Keyed encoder and upper journal",
    "01 Integral output spindle",
    "floating inner ring",
)
seat("locating inner ring", "01 Integral output spindle", "10 Ground inner spacer")
seat("locating outer ring", "06 Lower bearing bridge")
seat("floating inner ring", "05 D-bore handwheel")
seat("Wheel load washer", "05 D-bore handwheel", "Wheel M2x6 socket screw")
seat("Wheel M2x6 socket screw", "01 Integral output spindle")
self_hits = []
for i, a in enumerate(ours):
    for b in ours[:i]:
        if overlap(a, b):
            pair = [a["n"][10:], b["n"][10:]]
            assert frozenset(pair) in allow_self, pair
            self_hits.append(pair)
# Independently import the gear donor's three purchased/machined bodies into a temporary scene.
gear_names = [p["n"] for p in others if p["n"].startswith("Service |")]
assert len(gear_names) == 3
with bpy.data.libraries.load(str(gearfile), link=False) as (available, new):
    new.objects = gear_names[:]
for name, obj in zip(gear_names, new.objects):
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    ref_verts, ref_faces, _ = geometry(obj)
    assert np.array_equal(ref_faces, allp[name]["f"]) and np.allclose(
        ref_verts, allp[name]["v"], rtol=0, atol=0.000001
    ), name
    bpy.data.objects.remove(obj, do_unlink=True)
shaft = own("01 Integral output spindle")
collar = own("02 Sliding D dog collar")
fork = own("03 Tapped selector fork")
wheel = own("05 D-bore handwheel")
sleeve = own("04 Keyed encoder and upper journal")
gear = allp["Service | 45T bronze idler with fixed dogs"]
cup = allp["fine • integral keyed cup"]
keeper = allp["fine • captive fork"]
positive = {}
for offset in (0, 1.175, 2.35):
    positive["collar_to_shaft_at_" + str(offset)] = first_angle(
        move(collar, offset=(0, 0, offset)), shaft, hi=3.5
    )
positive["direct_handwheel_to_spindle"] = first_angle(wheel, shaft, hi=3.5)
# Encoder sleeve bears on a common plane against its integral shaft shoulder. Compare its bore a little above the stop.
positive["encoder_to_spindle"] = first_angle(
    move(sleeve, offset=(0, 0, 0.018)), shaft, hi=3.0
)
positive["fixed_dogs_to_moving_dogs"] = first_angle(collar, gear, hi=12)
positive["cup_to_integral_spindle_hex"] = first_angle(cup, shaft, hi=7)
for u in [
    0.0,
    0.025,
    0.050,
    0.075,
    0.1,
    0.125,
    0.15,
    0.175,
    0.2,
    0.225,
    0.25,
    0.275,
    0.3,
    0.325,
    0.35,
    0.375,
    0.40,
]:
    if overlap(move(keeper, offset=(0, 0, -u)), shaft):
        break
assert 0 < u <= 0.4
for a in range(0, 361, 5):
    assert not overlap(move(collar, a, (0, 0, 2.35)), gear), a
assert not travel(collar, shaft, [0, 0, 0.001], [0, 0, 26.0])
for a in [-8, 0, 8]:
    # A loose gear can turn in the ground journal in manual; the farthest shaft radius is inside the specified bore.
    assert not overlap(move(shaft, a), gear)
# With the fork kept at the matching Z, the journal can revolve at engaged or released settings.
for a in range(0, 121, 4):
    for lift in (0, 1.175, 2.35):
        assert not overlap(
            move(collar, a, (0, 0, lift)), move(fork, offset=(0, 0, lift))
        )
# Check axial-control pin insertion at the service phase against the already mounted idler.
pin = own("upper transverse pin")
assert not travel(pin, gear, np.array([0, 0.002, 0]), np.array([0, 14.0, 0]))
# Two independent nominal gaps to the released PCB are close to a thermal/stacking tolerance.
cpu = next(q for q in electronics if q["n"].startswith("U1 |"))
upper = own("07 Floating upper bearing bridge")
cpu_gap = upper["lo"][2] - cpu["hi"][2]
assert cpu_gap > 0.17
board = allp["Integrated PCB | 0.80 mm FR4"]
exit_limits = []
for idx, xy in enumerate([(4.6044, -14.1707), (9.97, -11.0729), (-4, 17)], 1):
    radius = board["t"].ray_cast((*xy, 40.12), (1, 0, 0), 1.5)[3]
    assert 0.905 < radius < 0.915
    tower = own("Ground tower " + str(idx))
    r = tower["t"].ray_cast((*xy, 40.12), (1, 0, 0), 1.15)[3]
    assert 0.878 < r < 0.889
    exit_limits.append([idx, radius, r, radius - r])
track = max(q["hi"][2] for q in others if q["n"].startswith("Sensor • code strip"))
faces = [q["lo"][2] for q in electronics if "VCNT2020" in q["n"]]
assert len(faces) == 2 and abs(min(faces) - track - 0.50) < 0.002
# Entire rigid loaded PCB + bodies, excluding the flexible leads, moves up after removing upper bridge and spacers.
check_board = [
    q
    for q in electronics
    if q["n"].startswith(("Integrated PCB |", "U", "R", "C", "Q", "D"))
    and " | " in q["n"]
]
support = [
    shaft,
    sleeve,
    collar,
    fork,
    *[own("Ground tower " + str(i)) for i in (1, 2, 3)],
]
clashes = []
for obj in check_board:
    for ob in support:
        if travel(obj, ob, [0, 0, 0.025], [0, 0, 13.0]):
            clashes.append([obj["n"], ob["n"]])
assert not clashes, clashes
# Nominal physical stack. Results use actual saved fixed planes.
lower_face = own("locating inner ring")["lo"][2]
upper_face = own("floating inner ring")["lo"][2]
lo = own("lower idler thrust washer")
hi = own("upper idler thrust washer")
gear_z0 = gear["lo"][2]
gear_z1 = 28.8
float_idler = (gear_z0 - lo["hi"][2]) + (hi["lo"][2] - gear_z1)
rw = own("Wheel load washer")
ms = own("Wheel M2x6 socket screw")
assert 0.029 < float_idler < 0.031 and abs(upper_face - lower_face - 23.18) < 0.001
float_lo = upper_face - 42.70
float_hi = 47.16 - (upper_face + 4)
assert min(float_lo, float_hi) > 0.20
# Continuous dog release lower bound and quantitative radial clearance from the original floor/solder comb.
released = 28.95 + 2.35 - gear["hi"][2]
assert abs(released - 1.15) < 0.002
# Direct tests of mechanical access with the three active-board clamps retain the two different optical heads.
report = dict(
    passed=True,
    native_sha256=sha(path),
    service_gears_sha256=sha(gearfile),
    active_PCB_native_sha256=sha(pcbfile),
    step_index_sha256=sha(P / "review/cad-check.json"),
    length_units="mm",
    service_solid_count=len(ours),
    formed_controller_objects=len(electronics),
    package_expansion_mm_per_cartesian_face=0.15,
    expanded_package_count=len(package_shapes),
    expanded_package_crossings=inflated_crossings,
    matched_donor_gear_and_screw_meshes=gear_names,
    service_part_seating_or_fastener_contacts=self_hits,
    expected_interface_contacts=host_contacts,
    unexpected_service_to_host_contacts=[],
    both_direction_first_contact_degrees=positive,
    actual_fork_locked_cup_axial_interference_mm=u,
    full_manual_release_checked_phases=73,
    nominal_released_dog_gap=round(released, 5),
    residual_dog_gap_after_0p44_fork_and_0p20_stop_and_0p08_idler=round(
        released - 0.44 - 0.2 - 0.08, 5
    ),
    full_spindle_collar_removal_sweep_mm=26.0,
    upper_dowel_service_side_Y_sweep_mm=14.0,
    board_vertical_service_sweep_mm=13.0,
    populated_board_objects_in_sweep=len(check_board),
    board_tower_diametral_alignment_radii_mm=exit_limits,
    processor_to_upper_carrier_axial_bound_mm=cpu_gap,
    actual_optical_face_to_code_z_mm=min(faces) - track,
    optical_head_count=len(faces),
    lower_upper_bearing_center_distance_mm=upper_face - lower_face,
    idler_nominal_axial_endfloat_mm=float_idler,
    idler_incoming_diametral_running_clearance_mm=[0.022, 0.040],
    upper_outer_nominal_lower_upper_stop_gap_mm=[float_lo, float_hi],
    lower_inner_spacer_nominal_clearance_mm=25.29
    - 0.50
    - own("10 Ground inner spacer")["hi"][2],
    shaft_tip_under_wheel_washer_mm=rw["lo"][2] - shaft["hi"][2],
    screw_tip_above_tap_floor_mm=ms["lo"][2] - 43.45,
    scope="Nominal solid models and proposed incoming machining limits. Check bearing drag/play, installed torque and backlash, actual loads, physical service, optics, wear and life on real components.",
)
(P / "review/fit.json").write_text(json.dumps(report, indent=2) + "\n")
print("VERIFIED SPINDLE", report["native_sha256"], flush=True)
