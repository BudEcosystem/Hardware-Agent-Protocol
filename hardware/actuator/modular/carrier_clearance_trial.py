"""Compare every retained clearance minimum against exhaustive MuJoCo distance queries."""

import argparse
import json
from pathlib import Path
import time

import mujoco
import numpy as np

from kit import Layout, ROOT
from motor_harness import RouteMonitor


def exhaustive(model, data, pairs, cap, previous):
    best = previous
    hit = None
    for a, b in pairs:
        gap = 1000 * mujoco.mj_geomDistance(model, data, a, b, cap, None)
        if gap < best:
            best = gap
            hit = gap, a, b
    return hit


def qualify(operations=None):
    layout = Layout.read(
        ROOT / "layouts/guided-camera/six-axis-360-ace-rack-f-inertia-sim.json"
    )
    audit = RouteMonitor(layout, [0, 0, 0]).audit
    poses = [
        [0] * 6,
        [6, -7, 10, 8, -9, 15],
        [50, -45, 30, -15, 20, -10],
        *np.random.default_rng(81).uniform(-64, 64, (18, 6)).tolist(),
    ]
    configurations = (
        ("carrier", audit.carrier_clearance, audit.pairs, 0.2),
        ("stationary_frame", audit.frame_clearance, audit.frame_pairs, 0.25),
    )
    results = {}
    for name, query, pairs, cap in configurations:
        rows = []
        elapsed = {"pruned": 0.0, "exhaustive": 0.0}
        previous = np.inf
        for index, pose in enumerate(poses):
            audit.d.qpos[:] = np.radians(pose)
            mujoco.mj_forward(audit.m, audit.d)
            for incumbent in (np.inf, previous):
                observed = {}
                for method in (
                    ("pruned", "exhaustive") if index % 2 else ("exhaustive", "pruned")
                ):
                    start = time.thread_time_ns()
                    observed[method] = (
                        query.nearest(audit.m, audit.d, cap, incumbent)
                        if method == "pruned"
                        else exhaustive(audit.m, audit.d, pairs, cap, incumbent)
                    )
                    elapsed[method] += (time.thread_time_ns() - start) / 1e6
                assert observed["pruned"] == observed["exhaustive"], (
                    name,
                    pose,
                    observed,
                )
                if incumbent == np.inf:
                    minimum, a, b = observed["pruned"]
            rows.append(
                dict(
                    pose_deg=pose,
                    min_mm=minimum,
                    parts=[audit.m.geom(a).name, audit.m.geom(b).name],
                )
            )
            previous = min(previous, minimum)
        results[name] = dict(
            pairs_per_pose=len(pairs),
            poses=rows,
            cold_and_running_comparisons=2 * len(rows),
            cpu_ms=elapsed,
        )
    if operations is not None:
        from bearing_trial import check_pose, directions
        from twin import Twin

        campaign = json.loads(operations.read_bytes())
        assert campaign["assembly"] == layout.identity
        arm = Twin(
            layout,
            tool_force_n=campaign["force_n"],
            holding_force_radius_n=campaign["holding_radius_n"],
        )
        receipts = []
        for entry in campaign["records"]:
            audit_row = check_pose(arm, entry["final_deg"], directions())
            expected = np.array(audit_row["bounds"])[:, 3]
            np.testing.assert_allclose(
                expected, entry["final_bearing_bound_n"], atol=1e-8, rtol=0
            )
            receipts.append(
                dict(operation_id=entry["operation"]["operationId"], **audit_row)
            )
        results["microscope_carrier"] = dict(
            assembly=layout.identity, observations=receipts
        )
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--operations", type=Path)
    args = p.parse_args()
    args.output.write_text(json.dumps(qualify(args.operations), indent=2) + "\n")
