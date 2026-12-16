"""Full edge-pad, retention and hard-entry tolerance stacks, including angular errors."""

from geometry import mechanical_budget, elastic_budget
from pathlib import Path
from math import radians, sin, hypot
import json


def evaluate():
    base = mechanical_budget()
    nominal = 0.48
    y = 0.23
    x = 0.30
    stage = 0.040
    slide_half = 0.050
    loader = 0.025
    yaw = radians(0.08)
    # At either edge pad corner, angular error from the center of the loaded
    # slide cannot exceed the centered 31.85 mm longitudinal arm below.
    jaw_arm = 31.85
    jaw_uncertainty = stage + slide_half + loader + jaw_arm * sin(yaw)
    q_min = nominal - y - jaw_uncertainty
    q_max = nominal + y + jaw_uncertainty
    # The heel acts at the center of the short edge rather than at a corner.
    heel_arm = 1.30
    heel_err = stage + slide_half + loader + heel_arm * sin(yaw)
    heel_max = 0.60 - x + heel_err
    inertial_mass = 0.0751 * 0.0251 * 0.001 * 2500.0
    stiffness = elastic_budget()["heel_N_per_mm"]
    grip = elastic_budget()["edge_shoe_N_per_mm"] * (2 * nominal - 0.10) * 0.40
    force = hypot(9.80665 * inertial_mass, heel_max * stiffness + 0.20 * inertial_mass)
    assert q_min > 0.08 and q_max < 0.90
    assert grip / force > 1.15
    b = dict(
        registered_pin_and_hard_entries=base,
        nominal_jaw_compression_mm=nominal,
        extreme_jaw_corner_distance_mm=jaw_arm,
        individual_jaw_extrema_mm=[q_min, q_max],
        qualification_max_jaw_stroke_mm=0.90,
        stroke_into_relieved_pocket_mm=0.90,
        pocket_depth_from_slide_center_mm=14.37,
        outer_shoe_position_at_qualification_mm=12.28 + 1.15 + 0.90,
        minimum_radial_wall_gap_at_qualified_max_mm=14.37 - (12.28 + 1.15 + 0.90),
        jaw_bending_stress_at_0p90_mm_MPa=3 * 193000 * 0.075 * 0.9 / (8.3**2),
        heel_excursion_mm=[0.60 - x - heel_err, heel_max],
        minimum_jaw_friction_mu=0.40,
        conservative_max_glass_mass_kg=inertial_mass,
        illustrative_max_horizontal_acceleration_m_s2=0.20,
        worst_combined_positive_heel_gravity_inertia_N=force,
        worst_available_edge_friction_N=grip,
        worst_grip_margin_factor=grip / force,
        operating_scope="Dry clean 75×25×1.00 mm-class slides. Verify friction, grip/mouth and peak accelerations, including emergency-stop transients, on actual equipment.",
    )
    b["registered_pin_and_hard_entries"].pop("jaw_pad_compression_min_max_mm")
    return b


if __name__ == "__main__":
    (Path(__file__).resolve().parent / "review/tolerance.json").write_text(
        json.dumps(evaluate(), indent=2) + "\n"
    )
