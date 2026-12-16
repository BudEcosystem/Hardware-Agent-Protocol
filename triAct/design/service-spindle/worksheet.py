"""Compute conditional assembly and trial-load figures from the native clearance checks."""

import hashlib
import json
from math import cos, degrees, pi, radians, sqrt, tan
from pathlib import Path

out = Path(__file__).resolve().parent / "review"
fit = json.loads((out / "fit.json").read_text())
angles = fit["both_direction_first_contact_degrees"]
travel = {key: hi - lo for key, (lo, hi) in angles.items()}
# Forces in N, lengths in mm, stresses in N/mm². Output-side nominal static trial.
torque = 100.0
hand_force = 5.0
axial = 10.0
pitch_radius = 11.25
phi = radians(20)
gear_tangent = torque / pitch_radius
gear_resultant = gear_tangent / cos(phi)
spacing = fit["lower_upper_bearing_center_distance_mm"]
gear_arm, wheel_arm = 27.40 - 21.75, 52.0 - 21.75


def reactions(force, offset):
    upper = force * offset / spacing
    return [force - upper, upper]


def flat(radius, intercept, strip_width, length):
    half_chord = sqrt(radius**2 - intercept**2)
    arm = half_chord - strip_width / 2
    return dict(
        strip_width_mm=strip_width,
        axial_engagement_mm=length,
        assumed_force_arm_mm=arm,
        contact_force_N=torque / arm,
        mean_projected_MPa=torque / (arm * strip_width * length),
    )


gear_load = reactions(gear_resultant, gear_arm)
hand_load = reactions(hand_force, wheel_arm)
cpu_gap = fit["processor_to_upper_carrier_axial_bound_mm"]
temp_motion = spacing * (23.6 - 10.8) * 1e-6 * 20
outcome = {
    "native_sha256": fit["native_sha256"],
    "fit_receipt_sha256": hashlib.sha256((out / "fit.json").read_bytes()).hexdigest(),
    "nominal_reversal_clearance_deg": {
        "45T_gear_to_cup_excluding_gear_mesh_and_clamp_slip": sum(
            travel[k]
            for k in (
                "fixed_dogs_to_moving_dogs",
                "collar_to_shaft_at_0",
                "cup_to_integral_spindle_hex",
            )
        ),
        "handwheel_to_cup_excluding_clamp_slip": travel["direct_handwheel_to_spindle"]
        + travel["cup_to_integral_spindle_hex"],
        "loose_encoder_sleeve_to_spindle": travel["encoder_to_spindle"],
        "gear_mesh_circumferential_0p0156_to_0p1863_mm_at_output_pitch_circle_deg": [
            degrees(x / pitch_radius) for x in [0.0156, 0.1863]
        ],
    },
    "assembly_selective_fit_mm": {
        "washer_sum_for_target_0p040_float_and_nominal_gear_pin_dimensions": 29.52
        - 25.29
        - 1.0
        - 2.8
        - 0.04,
        "allow_idler_float": [0.02, 0.08],
        "allow_lower_outer_axial_float": [0.005, 0.025],
        "require_incoming_bearing_width": [3.88, 4.00],
        "original_cpu_expansion_per_face": 0.15,
        "residual_after_cpu_growth_alone": cpu_gap - 0.15,
        "differential_growth_20K_assumed_Al23p6_steel10p8_ppm_per_K": temp_motion,
        "nonthermal_stack_offset_allowance_to_measure": 0.07,
        "upper_outer_axial_residual_after_0p07_stack_and_20K_delta": min(
            fit["upper_outer_nominal_lower_upper_stop_gap_mm"]
        )
        - 0.07
        - temp_motion,
    },
    "illustrative_unverified_load_case": {
        "output_static_torque_Nmm": torque,
        "handwheel_lateral_force_N": hand_force,
        "cup_axial_force_N": axial,
        "gear_tangent_radial_resultant_N": [
            gear_tangent,
            gear_tangent * tan(phi),
            gear_resultant,
        ],
        "gear_reaction_lower_upper_N": gear_load,
        "side_push_reaction_lower_upper_N": hand_load,
        "combined_worst_bearing_reaction_magnitude_N": [
            abs(g) + abs(h) for g, h in zip(gear_load, hand_load)
        ],
        "upper_wheel_D": flat(2.199, 1.700, 0.60, 49.60 - 46.93),
        "collar_D": flat(2.9965, 2.320, 0.70, 34.06 - 30.26),
        "one_solid_dowel_nominal_double_shear_MPa": axial / (2 * pi * 0.5**2),
        "3p4_OD_2p0_ID_circular_shank_nominal_torsion_MPa": 16
        * torque
        * 3.4
        / (pi * (3.4**4 - 2.0**4)),
        "conditions": "Projected pressure uses an assumed contact strip. Actual edge/line contact pressure, thread/flat/pin stresses, fits, load, galling, shock, creep, retention and life need physical trials.",
    },
}
assert (
    outcome["nominal_reversal_clearance_deg"][
        "45T_gear_to_cup_excluding_gear_mesh_and_clamp_slip"
    ]
    > 14.0
)
assert (
    outcome["assembly_selective_fit_mm"][
        "upper_outer_axial_residual_after_0p07_stack_and_20K_delta"
    ]
    > 0.15
)
(out / "stack-and-load.json").write_text(json.dumps(outcome, indent=2) + "\n")
