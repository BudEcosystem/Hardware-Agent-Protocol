"""Bound absolute gravitational proof torque using measured quantities and angle."""

import argparse
import json
import math
from pathlib import Path
from joint_mount_coupon_load import COUPON
from joint_mount_brake_faults import read, save


def torque_interval(
    *,
    mass_g,
    mass_error_g,
    arm_mm,
    arm_error_mm,
    gravity_m_s2,
    gravity_error_m_s2,
    angle_deg,
    angle_error_deg
):
    inputs = (
        mass_g,
        mass_error_g,
        arm_mm,
        arm_error_mm,
        gravity_m_s2,
        gravity_error_m_s2,
        angle_deg,
        angle_error_deg,
    )
    if not all(type(v) in (int, float) and math.isfinite(v) for v in inputs):
        raise ValueError("finite measured values and uncertainty bounds required")
    if (
        min(mass_error_g, arm_error_mm, gravity_error_m_s2, angle_error_deg) < 0
        or min(
            mass_g - mass_error_g,
            arm_mm - arm_error_mm,
            gravity_m_s2 - gravity_error_m_s2,
        )
        <= 0
    ):
        raise ValueError("invalid measured bounds")
    if abs(angle_deg) + angle_error_deg >= 90:
        raise ValueError("use a side with a known lever torque sign")
    least_angle = max(0, abs(angle_deg) - angle_error_deg)
    most_angle = abs(angle_deg) + angle_error_deg
    nom = mass_g * arm_mm * gravity_m_s2 * 1e-6 * math.cos(math.radians(angle_deg))
    lo = (
        (mass_g - mass_error_g)
        * (arm_mm - arm_error_mm)
        * (gravity_m_s2 - gravity_error_m_s2)
        * 1e-6
        * math.cos(math.radians(most_angle))
    )
    hi = (
        (mass_g + mass_error_g)
        * (arm_mm + arm_error_mm)
        * (gravity_m_s2 + gravity_error_m_s2)
        * 1e-6
        * math.cos(math.radians(least_angle))
    )
    return dict(
        nominal_nm=nom,
        interval_nm=[lo, hi],
        max_reference_error_nm=max(nom - lo, hi - nom),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--measurements",
        type=Path,
        help="JSON containing all eight measured inputs, using g, mm, m/s² and degrees",
    )
    a = p.parse_args()
    if a.measurements:
        print(json.dumps(torque_interval(**read(a.measurements)), indent=2))
    else:
        folder = COUPON / "wrist-proof"
        cad = read(folder / "properties.json")
        inputs = dict(
            mass_g=cad["mass_stack_kg"] * 1000,
            mass_error_g=0.1,
            arm_mm=cad["radius_mm"],
            arm_error_mm=0.10,
            gravity_m_s2=9.81,
            gravity_error_m_s2=0.01,
            angle_error_deg=0.25,
        )
        save(
            folder / "reference-budget.json",
            dict(
                source="CAD mass and hypothesized measurement bounds; substitute measured inputs and tare",
                examples=[
                    dict(
                        inputs=dict(inputs, angle_deg=a),
                        **torque_interval(**inputs, angle_deg=a)
                    )
                    for a in (0, 15)
                ],
            ),
        )
