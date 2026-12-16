"""Choose elbow clock positions for a requested six-axis flange pose."""

import argparse
from collections import Counter
from dataclasses import replace
from itertools import product
import json
from pathlib import Path

import mujoco
import numpy as np

from kit import Layout
from twin import Twin


def choose(base, stations, position, quaternion, seed, tolerance_mm, tolerance_deg, *,
           tool_force_n=None, holding_force_radius_n=0.0):
    if base.axes != 6:
        raise ValueError("Cartesian selection requires six axes")
    if len(stations) != len(set(stations)) or any(
        i < 1 or i > len(base.modules) or base.modules[i - 1][0] != "elbow" for i in stations
    ):
        raise ValueError("stations must identify distinct elbows, counting from 1 at the base")
    home = [0.0] * base.axes
    base.frames(seed)
    if not all(np.isfinite(x) and x > 0 for x in (tolerance_mm, tolerance_deg)):
        raise ValueError("pose tolerances must be finite and positive")
    loading = dict(tool_force_n=tool_force_n, holding_force_radius_n=holding_force_radius_n)
    load_requested = tool_force_n is not None or holding_force_radius_n != 0
    declined = Counter()
    solutions = []
    for clocks in product(range(4), repeat=len(stations)):
        modules = list(base.modules)
        for i, clock in zip(stations, clocks):
            modules[i - 1] = ("elbow", clock)
        try:
            layout = replace(base, modules=tuple(modules))
            sim = Twin(layout, **loading)
            zero = sim.held_state(home)
            static = sim.state(home)
            sim.screen(zero, static)
            pose = sim.solve_flange(seed, position, quaternion)
            endpoint = sim.held_state(pose)
            sim.screen(endpoint, static)
            gravity = float(max(abs(zero.qfrc_bias).max(), abs(endpoint.qfrc_bias).max()))
            peak = gravity
            if load_requested:
                demands = np.maximum(sim.pose_holding_demands(home), sim.pose_holding_demands(pose))
                sim.check_holding_demands(demands)
                peak = float(demands.max())
        except ValueError as exc:
            declined[str(exc)] += 1
            continue
        solutions.append((peak, clocks, layout, pose, gravity))
    # Rank by endpoint demand, then screen the complete loaded path in both directions.
    for peak, clocks, layout, pose, gravity in sorted(solutions, key=lambda row: row[:2]):
        sim = Twin(layout, **loading)
        try:
            arrived = sim.move(home, pose)
            tip = arrived.site("tcp")
            reached = tip.xpos * 1000
            measured_q, rotation_error = np.empty(4), np.empty(3)
            mujoco.mju_mat2Quat(measured_q, tip.xmat.ravel())
            mujoco.mju_subQuat(rotation_error, np.asarray(quaternion), measured_q)
            linear_error = float(np.linalg.norm(reached - position))
            angular_error = float(np.degrees(np.linalg.norm(rotation_error)))
            if linear_error > tolerance_mm or angular_error > tolerance_deg:
                raise ValueError("settled flange missed the requested pose tolerance")
            sim.move(np.degrees(arrived.qpos), home)
        except ValueError as exc:
            declined["trajectory: " + str(exc)] += 1
            continue
        return {
            "evidence": "simulated",
            "position_mm": position,
            "quaternion_wxyz": quaternion,
            "ik_seed_deg": seed,
            "elbow_stations_from_base": stations,
            "combinations_examined": 4 ** len(stations),
            "endpoint_solutions": len(solutions),
            "refusals_observed": dict(declined),
            "selected_quarter_turns": clocks,
            "max_gravity_nm_at_endpoints": gravity,
            **(dict(tool_force_n=sim.tool_force_n.tolist(),
                    holding_force_radius_n=sim.holding_force_radius_n,
                    max_static_holding_nm_at_endpoints=peak) if load_requested else {}),
            "target_joint_deg": pose,
            "reached_mm": reached.tolist(),
            "tolerance_mm": tolerance_mm,
            "tolerance_deg": tolerance_deg,
            "position_error_mm": linear_error,
            "orientation_error_deg": angular_error,
            "round_trip_completed": True,
            "assembly_digest": layout.identity,
            "layout": layout.to_spec(),
        }
    raise ValueError(f"no screened round trip with the supplied seed; refusals {dict(declined)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", type=Path)
    parser.add_argument("--elbows", type=int, nargs="+", required=True, help="module stations, base = 1")
    parser.add_argument("--position-mm", type=float, nargs=3, required=True)
    parser.add_argument("--quaternion", type=float, nargs=4, required=True, help="world-frame w,x,y,z")
    parser.add_argument("--seed-deg", type=float, nargs=6, default=[0.0] * 6)
    parser.add_argument("--save-layout", type=Path)
    parser.add_argument("--tolerance-mm", type=float, default=0.25)
    parser.add_argument("--tolerance-deg", type=float, default=0.05)
    parser.add_argument("--tool-force-n", type=float, nargs=3, metavar=("FX", "FY", "FZ"))
    parser.add_argument("--holding-force-radius-n", type=float, default=0.0)
    args = parser.parse_args()
    try:
        result = choose(
            Layout.read(args.layout),
            args.elbows,
            args.position_mm,
            args.quaternion,
            args.seed_deg,
            args.tolerance_mm,
            args.tolerance_deg,
            tool_force_n=args.tool_force_n,
            holding_force_radius_n=args.holding_force_radius_n,
        )
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    if args.save_layout:
        args.save_layout.write_text(json.dumps(result["layout"], indent=2) + "\n")
    print(json.dumps(result, indent=2))
