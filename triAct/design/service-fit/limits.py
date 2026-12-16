"""Conservative hard-clearance stacks and independent transverse tooth measurements."""

import hashlib, json, math, sys
from pathlib import Path
import numpy as np
from shapely import Polygon

P = Path(__file__).resolve().parent
R = P / "review"
sys.path.insert(0, str(P.parent / "service-gears"))
from check_mesh import exterior, profile_metrics, witness, tolerance, PIN, IDLER


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def dd_bound(male_min, span, r, damage, limit):
    # For opposing parallel faces, translation cancels. Evaluate final half-width against the socket.
    y = math.sqrt(r * r - span * span) - damage
    lo, hi = 0.0, math.radians(5.0)
    for _ in range(52):
        a = (lo + hi) / 2
        if male_min * math.cos(a) + y * math.sin(a) < limit:
            lo = a
        else:
            hi = a
    return math.degrees(hi)


def fit(a):
    return a[1] - a[0]


native = json.loads((R / "native-check.json").read_text())
angles = native["phase_contact_degrees"]
cup = native["cup_contact_degrees"]
slices = np.load(R / "gear-sections.npz")
edges = [
    exterior(slices[k], np.array(c))
    for k, c in [("pinion", [-15.5, 0]), ("idler", [0, 0])]
]
profiles = [profile_metrics(e, g) for e, g in zip(edges, [PIN, IDLER])]
meshes = [
    witness(Polygon(edges[0]), Polygon(edges[1]), c) for c in [15.44, 15.50, 15.56]
]
teeth = [tolerance(c) for c in [15.44, 15.50, 15.56]]
# Worst matched widths are inspected on the finished parts including local profile.
dog_rad = [0.020, 0.015, 0.007, 0.006]
dog_edge = [0.010, 0.010, 0.004]
dog_dev = math.degrees(math.asin((sum(dog_rad) + sum(dog_edge)) / 4.60))
dog_min = 1.10 - dog_dev
dog_max = 1.10 + dog_dev
# Two flats on each member. Radius loss of .015 at each shaft edge allows hand deburring.
c_D = dd_bound(2.317, 2.323, 2.995, 0.015, 2.337 + 0.003)
w_D = dd_bound(1.697, 1.703, 2.197, 0.015, 1.719 + 0.003)
hex_deg = dd_bound(15.434 / 2, 15.446 / 2, 8.852, 0.020, 15.522 / 2 + 0.003)
shaft_clear = (2.334 - 0.003) - (2.320 + 0.003) - 0.004
upper_clear = (1.716 - 0.003) - (1.700 + 0.003) - 0.004
hex_clear = (15.490 - 15.446) / 2 - 0.010 - 0.004
hex_corner = (
    (15.490 / math.sqrt(3) - 0.30 * (2 / math.sqrt(3) - 1)) - 8.864 - 0.010 - 0.004
)
mesh_nom = max(meshes[1]["native_circumferential_lost_motion_at_operating_pitch_mm"])
operating = lambda centre: 11.25 * centre / 15.5
mesh_worst = math.degrees(
    teeth[-1]["loaded_thickness_and_profile_envelope_lash_mm"][1] / operating(15.56)
)
mesh_min = math.degrees(
    teeth[0]["loaded_thickness_and_profile_envelope_lash_mm"][0] / operating(15.44)
)
native_path = fit(angles["gear_dogs"]) + fit(angles["sliding_DD_0"]) + fit(cup["fine"])
native_hand = fit(angles["hand_DD"]) + fit(cup["fine"])
radial_overlap = 0.85 - sum(dog_rad) - 0.020
axial_overlap = 30.15 - 29.17 - 0.44 - 0.20 - 0.08
cap_gap = 48.90 - 48.36
summary = dict(
    native_sha256=native["native_sha256"],
    native_check_sha256=sha(R / "native-check.json"),
    gear_profiles=profiles,
    gear_geometry_contact=meshes,
    gear_tolerance_corners=teeth,
    input_clearances_mm=dict(
        max_idler_center_shift=dog_rad[0],
        max_collar_center_shift=dog_rad[1],
        gear_index_radial_eccentricity=dog_rad[2],
        collar_index_radial_eccentricity=dog_rad[3],
        tangential_flank_errors_and_thermal_debris=dog_edge,
        shaft_lower_flats_half_width=[2.317, 2.323],
        collar_flats_half_width=[2.331, 2.337],
        shaft_upper_flats_half_width=[1.697, 1.703],
        sleeve_and_wheel_half_width=[1.713, 1.719],
        cup_socket_AF=[15.490, 15.522],
        male_AF=[15.434, 15.446],
        corner_tip_radius=[8.852, 8.864],
    ),
    min_alignment_clearance=dict(
        dog_phase_per_flank_deg=dog_min,
        dog_full_depth_linear_mm=4.60 * math.sin(math.radians(dog_min)),
        sliding_DD_per_face_mm=shaft_clear,
        upper_DD_per_face_mm=upper_clear,
        hex_per_face_mm=hex_clear,
        hex_corner_mm=hex_corner,
        dog_axial_overlap_mm=axial_overlap,
        dog_radial_overlap_mm=radial_overlap,
        worst_single_dog_nominal_pressure_at_100_Nmm_MPa=100
        / (4.60 * radial_overlap * axial_overlap),
        release_gap_mm=1.15 - 0.44 - 0.20 - 0.08,
        wheel_to_upper_cap_nominal_mm=cap_gap,
        wheel_to_upper_cap_after_width_machining_clamp_stack_and_axial_float_mm=cap_gap
        - 0.12
        - 0.04
        - 0.03
        - 0.05
        - 0.03,
    ),
    one_sided_manufacturing_upper_angular_traversal_deg=dict(
        dog=dog_max, collar_DD=c_D, wheel_and_sleeve_DD=w_D, hex=hex_deg
    ),
    output_reversal_degrees=dict(
        nominal_idler_to_cup=native_path,
        nominal_handwheel_to_cup=native_hand,
        nominal_encoder_sleeve_to_shaft=fit(angles["encoder_DD"]),
        nominal_mesh_at_output=math.degrees(mesh_nom / 11.25),
        nominal_with_mesh=native_path + math.degrees(mesh_nom / 11.25),
        mesh_limits=[mesh_min, mesh_worst],
        bounded_worst_idler_to_cup=2 * (dog_max + c_D + hex_deg),
        bounded_worst_with_mesh=2 * (dog_max + c_D + hex_deg) + mesh_worst,
        bounded_worst_handwheel_to_cup=2 * (w_D + hex_deg),
    ),
)
assert min(shaft_clear, upper_clear, hex_clear, hex_corner, dog_min) > 0
assert (
    summary["output_reversal_degrees"]["bounded_worst_with_mesh"] < 8
    and summary["output_reversal_degrees"]["nominal_idler_to_cup"] < 4
)
(R / "fit-limits.json").write_text(json.dumps(summary, indent=2) + "\n")
print("LIMITS", summary["min_alignment_clearance"], summary["output_reversal_degrees"])
