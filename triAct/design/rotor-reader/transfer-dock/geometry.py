"""The registered transfer frame and first-article dimensions, millimeters in the fitted workstation."""
from math import hypot, sin, radians
PIN_X,PIN_Y=-89.0,19.8
DOCK_X,DOCK_Y=0.30,0.23
# The datum camera is zeroed to the demonstrated dock after physical installation.
BUSH=(PIN_X-DOCK_X,PIN_Y-DOCK_Y)
SEATED_RADIAL_MM=.04
CAPTURE_RADIAL_MM=.45
PIN_TRAVEL=8.0
# Native world is Z up. Motion is down upon docking.
UP_TIP=166.35
DOWN_TIP=UP_TIP-PIN_TRAVEL
RECEIVER_BOTTOM=158.80
RECEIVER_TOP=163.75
PINSZ=4.
ACTIVE_Z=156.0
def mechanical_budget():
    journal=3.995;max_bore=4.040
    radial=(max_bore-journal)/2
    # Load face / guide / bushing are a matched installation. No adjustment
    # allowance may be counted twice when enrolling the true seated position.
    setup=.008;flex=.009
    assert radial+setup+flex<=SEATED_RADIAL_MM
    # Bias leaves positive insertion clearance against both rigid support faces
    # before deliberate compliant seating. Error budgets do not imply site certification.
    halfwidth=.05;yaw=radians(.08);fixture=.025;wide=.10
    minx=DOCK_X-SEATED_RADIAL_MM-halfwidth-12.55*sin(yaw)-fixture
    miny=DOCK_Y-SEATED_RADIAL_MM-halfwidth-37.55*sin(yaw)-fixture
    pad_preload=.48
    jaw_min=pad_preload-(DOCK_Y+SEATED_RADIAL_MM)-wide-.025
    jaw_max=pad_preload+DOCK_Y+SEATED_RADIAL_MM+.025
    assert minx>.14 and miny>.055 and jaw_min>.08 and jaw_max<.80
    # Fixed pads never authorize an exchange at the neutral unclamped witness.
    return dict(capture_radius_mm=CAPTURE_RADIAL_MM,qualified_example_seat_mm=[DOCK_X,DOCK_Y],seated_radial_error_mm=SEATED_RADIAL_MM,bush_pin_worst_radial_mm=radial,repeat_mount_mm=setup,loaded_structure_max_mm=flex,min_free_hard_end_entry_mm=minx,min_free_hard_long_entry_mm=miny,jaw_pad_compression_min_max_mm=[jaw_min,jaw_max],registered_max_abs_yaw_deg=.08,max_glass_full_length_or_width_error_mm=.10,loader_repeat_error_mm=fixture)


def elastic_budget():
    """Beam and spring calculations for the proposed parts; all loads are test targets."""
    steel_e=200_000.
    leaf_e=193_000.
    stiffness=2*leaf_e*1.20*.075**3/8.30**3
    # Longitudinal X registered heel, two thinner fixed-guided beams. A
    # practical preload limit prevents it pushing glass through a loose clamp.
    heel_stiffness=2*leaf_e*2.00*.05**3/7.80**3
    pad_normal=2*.48*stiffness
    glass_weight=.075*.025*.001*2500.*9.80665
    inertia=3.8*19.5**3/12.
    spring_k=77_000*.25**4/(8*2.50**3*8)
    sh=SEATED_RADIAL_MM
    return dict(edge_shoe_N_per_mm=stiffness,heel_N_per_mm=heel_stiffness,
                total_nominal_jaw_squeeze_N=pad_normal,glass_weight_N=glass_weight,
                gravitational_grip_factor_at_mu_0p40=.40*pad_normal/glass_weight,
                leaf_max_stress_at_0p80_MPa=3*leaf_e*.075*.80/(8.30**2),
                nominal_longitudinal_heel_force_on_return_N=.30*heel_stiffness,
                nominal_longitudinal_heel_force_in_slot_N=.20*heel_stiffness,
                worst_held_combined_gravity_and_heel_N=hypot(glass_weight,.433*heel_stiffness),
                minimum_jaw_friction_at_mu_0p40_N=.4*stiffness*(2*.48-.10),
                arm_deflection_20N_mm=20*68.0**3/(3*steel_e*inertia),
                transmission_enrollment_test_force_N=20,whole_residual_structure_allowance_mm=.009,
                plunger_cushion_rate_N_per_mm=spring_k,
                plunger_spring_N_preloaded_6p9mm=spring_k*6.9,
                plunger_spring_N_blocked_extra_5p2mm=spring_k*(6.9+5.2),
                approximated_blocked_height_mm=8.075-5.2,
                maximum_solid_height_mm=2.5,
                scope='Conditional fixed-guided leaf/cantilever and compression spring estimates. Effective free span, preload, static friction, carriage float and frame stiffness must be measured on fitted structure.')


if __name__=='__main__':
    import json
    from pathlib import Path
    p=Path(__file__).resolve().parent/'review/mechanics.json'
    p.write_text(json.dumps(dict(dimensions=mechanical_budget(),estimates=elastic_budget()),indent=2)+'\n')
