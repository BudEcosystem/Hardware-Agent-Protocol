"""Fit and load screening from finished part datums and stated test loads."""

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
T = 100.0
force = T / 17.90
side = min(2.5, 20.5 - 18.0)
# Minimum single loaded face after two edge breaks, floor thickness tolerance.
contact = (1.80 - 0.03 - 0.10) * (side - 0.20)
hole_shear = T / 13.3 + force + 5.0
section_area = math.pi * 1.50**2 / 4
# A simple conservative section: one 3.20 mm rib, 4.0 mm effective wall in
# inclined plane, lateral stress about its weak axis over a 28 mm lever.
rib_Z = 4.0 * 3.20**2 / 6
deck_pressure = force / contact
entry = math.sqrt(23.8**2 - (6.65 + 1) ** 2) - 20.25
data = {
    "units": "N, mm, MPa",
    "screen_cases": {
        "shaft_reaction_Nmm": T,
        "independent_lateral_hand_N": 5,
        "independent_axial_pull_N": 10,
    },
    "M4_foot_tangential_force_N": T / 46,
    "notch_tangential_force_N": force,
    "reduced_single_flank_area_mm2": contact,
    "floor_flank_mean_pressure_MPa": deck_pressure,
    "M2_bounding_shear_one_screw_N": hole_shear,
    "assumed_minor_root_mm": 1.5,
    "screen_M2_shear_MPa": hole_shear / section_area,
    "full_diameter_screw_engagement_mm": entry,
    "thread_contact_after_two_pitches_and_0p10_tolerance_mm": entry - 0.8 - 0.10,
    "single_rib_screen_moment_arm_mm": 28,
    "section_modulus_mm3": rib_Z,
    "crude_rib_bending_MPa": (T / 46 + 5) * 28 / rib_Z,
    "axial_pull_N": 10,
    "one_lip_reduced_bearing_area_mm2": (9.10 - 7.30 - 0.20) * (20.5 - 18 - 0.20),
    "one_lip_mean_pressure_MPa": 10 / ((9.10 - 7.30 - 0.20) * (20.5 - 18 - 0.20)),
    "key_to_notch_min_lateral_residual_per_face_mm": ((14.60 - 0.03) - (14.500 + 0.015))
    / 2
    - 0.010
    - 0.005,
    "key_to_notch_min_axial_residual_per_face_mm": ((1.980 - 0.025) - (1.80 + 0.03)) / 2
    - 0.025,
    "scope": "Illustrative 0.10 Nm spindle service case plus separate 5 N lateral and 10 N extraction checks. No material safety factor, fatigue, friction or certified capacity. Proof-load real conditioned shell/deck and M4 host termination to agreed acceptance limits.",
}
assert (
    min(
        data["key_to_notch_min_lateral_residual_per_face_mm"],
        data["key_to_notch_min_axial_residual_per_face_mm"],
    )
    > 0
)
(HERE / "review/load-screen.json").write_text(json.dumps(data, indent=2) + "\n")
