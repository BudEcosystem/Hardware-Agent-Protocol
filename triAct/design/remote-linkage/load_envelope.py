"""Exchange work between motor, crank, core and terminal at every commissioned pulse."""

import argparse
import csv
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from triAct.design import beam_geometry as beam, iris_geometry as iris
from triAct.console.remote_optics import LinkageSettings, STEP_DEG


def slope(kind, crank_deg):
    """Output travel per radian of shaft movement. Angle ratios use radians throughout."""
    q = math.radians(crank_deg)
    if kind == "beam_path":
        return beam.CRANK_RADIUS_MM * math.cos(
            math.radians(beam.CRANK_INDEX_DEG) + q
        ) / beam.LOWER_Z, None
    r, rod = iris.REAR_CRANK_MM, iris.REAR_LINK_MM
    offset = r * (1 - math.cos(q))
    wire_ratio = r * math.cos(q) - offset * r * math.sin(q) / math.sqrt(
        rod**2 - offset**2
    )
    phi = math.radians(iris.lever_angle_deg(crank_deg))
    x = iris.FRONT_PIN_X_MM
    y = iris.FRONT_PIN_Y_MM - iris.LEVER_AXIS_MM[1]
    delta_x = x * math.cos(phi) - y * math.sin(phi) - x
    dx = -x * math.sin(phi) - y * math.cos(phi)
    dy = x * math.cos(phi) - y * math.sin(phi)
    front_ratio = dy - delta_x * dx / math.sqrt(iris.FRONT_LINK_MM**2 - delta_x**2)
    return wire_ratio, -wire_ratio / front_ratio


def calculate(motor, gear_eff, external_eff):
    if (
        not math.isfinite(motor)
        or motor <= 0
        or not all(0 < e <= 1 for e in (gear_eff, external_eff))
    ):
        raise ValueError(
            "Enter finite positive motor torque and efficiencies in (0, 1]."
        )
    spindle = motor * 45 / 17 * gear_eff
    torque = spindle * external_eff
    cfg = LinkageSettings(40)
    rows = []
    for axis, ctrl in (("AX07", "iris_pct"), ("AX08", "beam_path")):
        lo, hi = cfg.windows[ctrl]
        for step in range(lo, hi + 1):
            angle = cfg.angle(ctrl, step)
            wire_ratio, lever_ratio = slope(ctrl, angle)
            assert wire_ratio > 0 and (lever_ratio is None or lever_ratio < 0)
            # Independent difference of the two assembled endpoint equations, including end stops.
            get_wire = (
                iris.wire_travel_mm if axis == "AX07" else beam.selector_travel_mm
            )
            geom = iris if axis == "AX07" else beam
            a = max(geom.MIN_ANGLE_DEG, angle - 1e-4)
            b = min(geom.MAX_ANGLE_DEG, angle + 1e-4)
            check = (get_wire(b) - get_wire(a)) / math.radians(b - a)
            assert math.isclose(wire_ratio, check, rel_tol=2e-6)
            if lever_ratio is not None:
                check = (iris.lever_angle_deg(b) - iris.lever_angle_deg(a)) / (b - a)
                assert math.isclose(lever_ratio, check, rel_tol=2e-6)
            rows.append(
                dict(
                    axis=axis,
                    pulses_from_reference=step,
                    crank_deg=angle,
                    wire_mm_per_input_rad=wire_ratio,
                    lever_rad_per_input_rad=lever_ratio,
                    available_axial_N=torque / wire_ratio,
                    available_iris_lever_mNm=torque / abs(lever_ratio)
                    if lever_ratio is not None
                    else None,
                )
            )
    return spindle, rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--motor-mnm",
        type=float,
        default=2.0,
        help="Use measured running torque at the actual drive rate if available. Default is the catalog holding reference.",
    )
    parser.add_argument("--gear-efficiency", type=float, default=0.8)
    parser.add_argument("--external-efficiency", type=float, default=0.8)
    parser.add_argument("--out", type=Path, default=HERE / "review")
    args = parser.parse_args()
    spindle, rows = calculate(
        args.motor_mnm, args.gear_efficiency, args.external_efficiency
    )
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "Load-by-pulse.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    ranges = {}
    for axis in ("AX07", "AX08"):
        sub = [r for r in rows if r["axis"] == axis]
        fields = ["wire_mm_per_input_rad", "available_axial_N"] + (
            ["available_iris_lever_mNm"] if axis == "AX07" else []
        )
        ranges[axis] = {
            k: [min(r[k] for r in sub), max(r[k] for r in sub)] for k in fields
        }
    result = dict(
        scenario_motor_mNm=args.motor_mnm,
        gear_efficiency=args.gear_efficiency,
        external_efficiency=args.external_efficiency,
        spindle_torque_mNm=spindle,
        increment_degrees=STEP_DEG,
        registered_settings=len(rows),
        ranges=ranges,
        measured_running_torque_mNm=None,
        measured_control_loads=None,
        scope="Virtual work at the nominal registered positions with constant assumed torque and efficiencies. Slip, backlash, inertia, preload, wire strain, rate dependence and actual detents require measurement.",
    )
    (args.out / "Load-envelope.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
