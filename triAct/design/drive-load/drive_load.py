"""Compute nine leverage screens from the physical drivetrain. Report torque assumptions separately."""

import argparse
import csv
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rotary_geometry import (  # noqa: E402
    MOTOR_STEPS_PER_SPINDLE_TURN,
    POD_PITCH_RADIUS_MM,
    TURRET_PITCH_RADIUS_MM,
)

AXES = (
    (
        "AX01",
        "Fine focus",
        "direct",
        18.55,
        "Stage height and focus after both approaches",
    ),
    (
        "AX02",
        "Coarse focus",
        "direct",
        27.55,
        "Independent stage height through parking flank",
    ),
    (
        "AX03",
        "Stage X",
        "belt",
        12.0,
        "Independent stage displacement or calibrated field fiducial",
    ),
    (
        "AX04",
        "Stage Y",
        "belt",
        10.7,
        "Independent stage displacement or calibrated field fiducial",
    ),
    (
        "AX05",
        "Objective turret",
        "unequal belt",
        TURRET_PITCH_RADIUS_MM,
        "OR1 barrel identity and stable physical seat",
    ),
    (
        "AX06",
        "Lamp level",
        "belt",
        11.5,
        "Fixed-exposure raw intensity on a stable target",
    ),
    (
        "AX07",
        "Aperture iris",
        "push-pull",
        9.0,
        "Iris opening and signed stroke in both directions",
    ),
    (
        "AX08",
        "Photo path",
        "push-pull",
        9.0,
        "Optical transmission and detent at fixed exposure and lamp",
    ),
    (
        "AX09",
        "Condenser height",
        "direct",
        8.0,
        "Independent condenser-height gauge and unpowered sag",
    ),
)


def crank(angle):
    t = math.radians(angle)
    x = 9 * math.cos(t) - 7 * math.sin(t)
    z = -9 * math.sin(t) - 7 * math.cos(t)
    length = math.hypot(x - 9, z + 27)
    return length, ((x - 9) * z - (z + 27) * x) / length


def rows_for(motor, gear_eff, adapter_eff):
    if (
        not all(math.isfinite(x) for x in (motor, gear_eff, adapter_eff))
        or motor <= 0
        or not 0 < gear_eff <= 1
        or not 0 < adapter_eff <= 1
    ):
        raise ValueError(
            "Supply finite positive motor torque and efficiencies in (0,1]."
        )
    rows = []
    for axis, name, drive, radius, observe in AXES:
        ratio = TURRET_PITCH_RADIUS_MM / POD_PITCH_RADIUS_MM if axis == "AX05" else 1.0
        eta = 1.0 if drive == "direct" else adapter_eff
        ideal = motor * 45 / 17 * ratio
        scenario = ideal * gear_eff * eta
        rows.append(
            dict(
                axis=axis,
                control=name,
                transmission=drive,
                external_ratio=ratio,
                radius_mm=radius,
                degree_per_pulse_at_rotary_output=360
                / MOTOR_STEPS_PER_SPINDLE_TURN
                / ratio,
                ideal_output_mNm=ideal,
                loss_scenario_output_mNm=scenario,
                ideal_tangent_N=ideal / radius,
                loss_scenario_tangent_N=scenario / radius,
                downstream_check=observe,
                measured_capacity_mNm=None,
                measured_demand_mNm=None,
            )
        )
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--motor-mnm",
        type=float,
        default=2.0,
        help="Default is catalog holding reference only",
    )
    ap.add_argument("--gear-efficiency", type=float, default=0.8)
    ap.add_argument("--adapter-efficiency", type=float, default=0.8)
    ap.add_argument("--out", type=Path, default=HERE / "review")
    args = ap.parse_args()
    rows = rows_for(args.motor_mnm, args.gear_efficiency, args.adapter_efficiency)
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "axes.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    per_pulse = rows[4]["degree_per_pulse_at_rotary_output"]
    scenarios = {}
    for name, file, field in [
        ("original", "cam-relief.json", "original"),
        ("relieved", "cam-assembled.json", "spring"),
    ]:
        cam = json.loads((HERE / "review" / file).read_text())[field][
            "peak_ideal_cam_torque_N_mm"
        ]
        budget = rows[4]["loss_scenario_output_mNm"]
        scenarios[name] = dict(
            cam_mNm=cam,
            net_efficiency_needed_cam_only=cam / rows[4]["ideal_output_mNm"],
            minimum_motor_mNm_cam_only=args.motor_mnm * cam / budget,
            remaining_OEM_and_friction_mNm_at_1p5_factor=budget / 1.5 - cam,
        )
    ifs = 5 * 10000 / (116200 + 10000) / 3
    park = 0.74 * 1.45
    speeds = []
    for period in (100, 2):
        rate = 1000 / period
        speeds.append(
            dict(
                period_ms=period,
                motor_microsteps_s=rate,
                equivalent_full_steps_s=rate / 8,
                motor_rpm=rate / 160 * 60,
                spindle_rpm=rate / MOTOR_STEPS_PER_SPINDLE_TURN * 60,
                turret_deg_s=rate * per_pulse,
            )
        )
    out = dict(
        scenario=dict(
            motor_mNm=args.motor_mnm,
            gear_efficiency=args.gear_efficiency,
            external_efficiency_except_direct=args.adapter_efficiency,
            interpretation="Scenario only. No measured Gemko load or installed motor curve.",
        ),
        command_rate_endpoints=speeds,
        spindle_pulses_per_turn=MOTOR_STEPS_PER_SPINDLE_TURN,
        spindle_edges_per_turn=96,
        spindle_edges_per_pulse=96 / MOTOR_STEPS_PER_SPINDLE_TURN,
        nominal_IFS_A=ifs,
        ideal_sine_two_winding_copper_W_30ohm=ifs**2 * 30,
        turret=dict(
            centreline_radii_mm=[POD_PITCH_RADIUS_MM, TURRET_PITCH_RADIUS_MM],
            quarter_turn_pulses=90 / per_pulse,
            quarter_turn_324_pulses_deg=324 * per_pulse,
            cam=scenarios,
        ),
        cranks=[
            dict(
                angle_deg=a, free_length_mm=crank(a)[0], signed_dL_dtheta_mm=crank(a)[1]
            )
            for a in (-45, -30, 0, 30, 45)
        ],
        optional_focus_park=dict(
            operating_point_axial_equivalent_N=park,
            comparison_only_Nikon_Ei_mNm=dict(
                fine=park * 0.2 / (2 * math.pi), coarse=park * 37.7 / (2 * math.pi)
            ),
        ),
    )
    (args.out / "drive-load.json").write_text(json.dumps(out, indent=2) + "\n")
    print("Nine leverages calculated. Measured motor/load pairs supplied: zero.")


if __name__ == "__main__":
    main()
