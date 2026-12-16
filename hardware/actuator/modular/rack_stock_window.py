"""Test proposed coupon bins and cut tolerances against independent bends, reactions and swept volumes."""

from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json

import numpy as np

from harness_elastic import inspect
from motor_harness import (
    BASE,
    DEST,
    ROOT,
    STARTS,
    Layout,
    carrier_frames,
    json_at,
    points,
)
from sleeve_trial import closest_independent_pair
from twin import Twin

OUT = DEST / "rack-f"


def evaluate(args, *, settings=None):
    name, layout_name, q, tool_force = args
    layout = Layout.read(BASE / layout_name)
    config = layout.harness
    frames = carrier_frames(layout, q, config["clocks"])
    model = Twin(layout, tool_force_n=tool_force)
    state = model.state(q)
    bias = state.qfrc_bias.copy()
    if model.loaded:
        bias -= model.applied_tool_torque(state)
    lengths = np.array(config["lengths_mm"])
    # These are proposed acceptance samples, pending measured cable and sleeve curves.
    if settings is None:
        settings = [
            (cut, ei, modulus)
            for cut in (-2, 0, 2)
            for ei, modulus in [(4500, 6), (4500, 10), (5500, 6), (5500, 10), (5000, 8)]
        ]
    branches = [[] for _ in range(12)]
    moments = []
    summary = []
    labels = [
        f"J{i}-{branch}" for i, branch in product(range(1, 7), ("motor", "feedback"))
    ]
    fixed = [
        (n, np.array(lo), np.array(hi)) for n, lo, hi in config["stationary_boxes_mm"]
    ]
    for cut, ei, modulus in settings:
        res = inspect(
            layout, q, 8, ei, modulus, lengths_mm=lengths + cut, include_paths=True
        )
        torque = np.zeros((12, 6))
        nearest = float("inf")
        closest = []
        for j, ((cloud, radius), rod) in enumerate(zip(res.pop("paths"), res["leads"])):
            i, k = divmod(j, 2)
            branches[j].append((cloud, radius))
            clamp = points(frames[i], STARTS)[k]
            for axis, f in enumerate(frames[:i]):
                moment = (
                    np.cross(clamp - f[:3, 3], rod["force_on_clamp_n"])
                    + rod["moment_on_clamp_nmm"]
                )
                torque[j, axis] = -f[:3, 2] @ moment / 1000
            lo, hi = cloud.min(axis=0), cloud.max(axis=0)
            for part, lower, upper in fixed:
                if part == labels[j] + "-socket":
                    continue
                bound = np.maximum(0, np.maximum(lower - hi, lo - upper))
                if bound.any() and np.linalg.norm(bound) - radius - 1 >= nearest:
                    continue
                d = np.maximum(lower - cloud, cloud - upper)
                distance = (
                    (
                        np.linalg.norm(np.maximum(d, 0), axis=1)
                        + np.minimum(d.max(axis=1), 0)
                    ).min()
                    - radius
                    - 1
                )
                if distance < nearest:
                    nearest, closest = distance, [labels[j], part]
        moments.append(torque)
        summary.append(
            dict(
                setting=[cut, ei, modulus],
                min_radius_mm=res["min_bend_mm"],
                max_support_n=res["max_support_n"],
                min_solid_mm=res["min_drop_to_solid_mm"],
                min_exit_mm=res["min_exit_forward_mm"],
                min_frame_mm=nearest,
                frame_witness=closest,
            )
        )
    near, witness = closest_independent_pair(branches, labels, settings)
    torques = np.array(moments)
    lower = bias + torques.min(axis=0).sum(axis=0)
    upper = bias + torques.max(axis=0).sum(axis=0)
    checks = dict(
        bend=min(r["min_radius_mm"] for r in summary) >= 100,
        tension=max(r["max_support_n"] for r in summary) <= 10,
        solid_clearance=min(r["min_solid_mm"] for r in summary) >= 3,
        frame_clearance=min(r["min_frame_mm"] for r in summary) >= 3,
        exit=min(r["min_exit_mm"] for r in summary) >= -1e-8,
        branch_clearance=near >= 3,
        holding=np.max(np.abs([lower, upper])) <= 14,
    )
    return dict(
        station=name,
        assembly=layout.identity,
        joints_deg=q,
        tool_force_world_n=tool_force,
        min_independent_gap_mm=near,
        gap_witness=witness,
        joint_holding_limits_nm=[lower.tolist(), upper.tolist()],
        settings=summary,
        checks={k: bool(v) for k, v in checks.items()},
        passes=all(checks.values()),
    )


if __name__ == "__main__":
    load = json_at(OUT / "loaded-trial.json")
    run = json_at(ROOT / "workcell/results/motor-harness/zeiss-live-f/center.json")
    compact = "six-axis-360-ace-rack-f.json"
    extended = "six-axis-180-2link-ace-rack-f.json"
    mid = json_at(DEST / "loaded-route/baseline.json")["legs"][0]["sampled_deg"][12]
    index = json_at(ROOT / "workcell/results/motor-harness/roll-live-f/roll.json")
    indexed = next(
        c["observation"]["value"]
        for c in reversed(index["calls"])
        if c["name"] == "index_camera" and c["state"] == "completed"
    )
    near_socket = json_at(OUT / "frame-initial.json")["offset_hangers_centered_socket"][
        "frame-load.json"
    ]["lead_to_frame"]["joints_deg"]
    camera_end = json_at(OUT / "installed-pose.json")["joints_deg"]
    roll_mid = json_at(OUT / "two-link/installed-trial.json")["sampled_joints_deg"][
        "index-1-middle"
    ]
    stations = [
        ("home", compact, load["start_deg"], load["force_n"]),
        ("loaded-mid-baseline", compact, mid, load["force_n"]),
        ("loaded-socket-crossing", compact, near_socket, load["force_n"]),
        ("loaded", compact, load["observed_deg"], load["force_n"]),
        ("camera-dock", compact, run["dock_joints"], None),
        ("camera-centered", compact, camera_end, None),
        ("camera-index-mid", extended, roll_mid, None),
        ("camera-index", extended, indexed, None),
    ]
    with ProcessPoolExecutor(5) as pool:
        rows = list(pool.map(evaluate, stations))
    (OUT / "coupon-window.json").write_text(
        json.dumps(dict(stations=rows), indent=2) + "\n"
    )
