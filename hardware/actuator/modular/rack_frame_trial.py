"""Replay installed HMS operations and measure clearance to the rack F stationary support envelopes."""

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
import json
import sys

import mujoco
import numpy as np

from harness_trial import replay_arm
from motor_harness import (
    BASE,
    DEST,
    ROOT,
    RADII,
    Inspection,
    Layout,
    fixture_model,
    json_at,
)
from rack_frame import members

OUT = DEST / "rack-f"
EVIDENCE = ROOT / "workcell/results/motor-harness"


def trial(task):
    extended = task == "roll"
    layout = Layout.read(
        BASE
        / (
            "six-axis-180-2link-ace-rack-f.json"
            if extended
            else "six-axis-360-ace-rack-f.json"
        )
    )
    local = OUT / "two-link" if extended else OUT
    if task == "load":
        run = json_at(OUT / "loaded-trial.json")
        ops = [run["operation"], run["return_operation"]]
        force = run["force_n"]
    elif task == "center":
        run = json_at(EVIDENCE / "zeiss-live-f/center.json")
        ops = [
            run["dock_operation"],
            *[c["operation"] for c in run["calls"] if c["name"] == "place_camera_xy"],
        ]
        force = None
    else:
        run = json_at(EVIDENCE / "roll-live-f/roll.json")
        ops = [
            c["operation"]
            for c in run["calls"]
            if c["name"] == "index_camera" and c["state"] == "completed"
        ]
        force = None
    assert run["assembly"] == layout.identity and ops
    config = layout.harness
    parts = list(members(config["anchors_mm"]))
    bare = replace(layout, motor_harness=None)
    model, _ = fixture_model(
        bare, config["clocks"], fixed_boxes=[(p.label, p.low, p.high) for p in parts]
    )
    state = mujoco.MjData(model)
    fixed = {model.geom(p.label).id for p in parts}
    moving = set(range(model.ngeom)) - fixed - {model.geom("table").id}
    audit = Inspection(
        bare,
        config["clocks"],
        np.array(config["anchors_mm"]),
        np.array(config["lengths_mm"]),
        np.zeros(3) if force is None else force,
        True,
        config,
    )
    previous = None
    worst = {}

    def track(key, value, pair):
        if key not in worst or worst[key]["mm"] > value:
            worst[key] = dict(mm=float(value), pair=pair, joints_deg=list(q))

    for twin, offset in replay_arm(layout, ops, tool_force_n=force):
        path = twin.path[offset:]
        for i, q in enumerate(path):
            if (
                previous is not None
                and np.max(np.abs(q - previous)) < 1
                and i != len(path) - 1
            ):
                continue
            previous = q
            audit.sample(q)
            state.qpos[:] = np.radians(q)
            mujoco.mj_forward(model, state)
            for g in fixed:
                for h in moving:
                    gap = 1000 * mujoco.mj_geomDistance(model, state, g, h, 0.25, None)
                    track(
                        "rigid_to_frame", gap, [model.geom(h).name, model.geom(g).name]
                    )
            for lead, path_mm in audit.scene["spans"].items():
                line = np.array(path_mm)
                radius = RADII[int(lead.endswith("feedback"))] + 3 + audit.spacing / 2
                for p in parts:
                    if p.label == lead + "-socket":
                        continue
                    outside = np.maximum(
                        np.array(p.low) - line, line - np.array(p.high)
                    )
                    distance = np.linalg.norm(
                        np.maximum(outside, 0), axis=1
                    ) + np.minimum(outside.max(axis=1), 0)
                    track("lead_to_frame", distance.min() - radius, [lead, p.label])
    report = dict(
        task=task,
        assembly=layout.identity,
        operations=[op["operationId"] for op in ops],
        integrated_states=len(twin.path),
        stationary_members=len(parts),
        extrema=worst,
        nominal_harness=audit.result(),
    )
    report["passes_3mm"] = (
        all(w["mm"] >= 3 for w in worst.values())
        and report["nominal_harness"]["all_pass"]
    )
    (local / f"frame-{task}.json").write_text(json.dumps(report, indent=2) + "\n")
    return task, report["passes_3mm"], {k: round(v["mm"], 3) for k, v in worst.items()}


if __name__ == "__main__":
    with ProcessPoolExecutor(3) as pool:
        for result in pool.map(trial, sys.argv[1:] or ["load", "center", "roll"]):
            print(result, flush=True)
