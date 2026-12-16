"""Bound moving CAD envelopes against the new base on the sampled six-axis poses."""

import argparse
from itertools import product
import json
import numpy as np

from kit import transform
from joint_mount_chd25_layout import OUT, Fitted25

DEST = OUT / "foundation"


def frames(layout, angles):
    inputs, _ = layout.frames(angles)
    joints = iter(angles)
    result = {}
    for i, ((kind, _), frame) in enumerate(zip(layout.modules, inputs, strict=True), 1):
        result[f"{i}-fixed"] = frame
        if kind == "joint":
            result[f"{i}-rotor"] = frame @ transform(roll_z=next(joints))
    return result


def extract():
    from cad import location
    from joint_mount_chd25_foundation import solids

    geom = solids(DEST / "six-axis-on-base.step")
    layout = Fitted25.read(OUT / "six-axis.json")
    ref = frames(
        layout, json.loads((OUT / "cad-readback.json").read_bytes())["pose_deg"]
    )
    fixed = json.loads((DEST / "cad-fit.json").read_bytes())["stationary_parts"]
    groups = {}
    for name, shape in geom.items():
        if name in fixed:
            group = "foundation"
        elif name.startswith("seam-"):
            group = f"{int(name.split('-')[1]) + 1}-fixed"
        else:
            i, kind, part = name.split("-", 2)
            rotor = kind == "joint" and (
                part.startswith(("rotor-", "CHD-rotor")) or part == "joint-key"
            )
            group = f"{int(i)}-{'rotor' if rotor else 'fixed'}"
        if group == "1-fixed":
            continue
        if group != "foundation":
            shape = shape.moved(location(np.linalg.inv(ref[group])))
        box = shape.BoundingBox()
        groups.setdefault(group, []).append(
            [(box.xmin, box.ymin, box.zmin), (box.xmax, box.ymax, box.zmax)]
        )
    bounds = {}
    for group, parts in groups.items():
        a = np.array(parts)
        bounds[group] = dict(
            parts=len(parts), lo=a[:, 0].min(0).tolist(), hi=a[:, 1].max(0).tolist()
        )
    (DEST / "envelopes.json").write_text(json.dumps(bounds, indent=2) + "\n")


def check():
    from workcell.microscope_acceptance.acceptance import sources

    sources()
    from joint_mount_chd25_loads import Twin, sampled_pose
    from twin import CLEARANCE_M

    layout = Fitted25.read(OUT / "six-axis.json")
    twin = Twin(layout)
    b = json.loads((DEST / "envelopes.json").read_bytes())
    base = b.pop("foundation")
    vertices = {
        k: np.array(list(product(*zip(a["lo"], a["hi"], strict=True))))
        for k, a in b.items()
    }

    def gap(q):
        placement = frames(layout, q)
        best = (float("inf"), "")
        for k, v in vertices.items():
            m = placement[k]
            xyz = v @ m[:3, :3].T + m[:3, 3]
            separation = np.maximum(
                np.maximum(xyz.min(0) - base["hi"], base["lo"] - xyz.max(0)), 0
            )
            best = min(best, (float(np.linalg.norm(separation)), k))
        return best

    records = []
    for idx, q in enumerate(sampled_pose(layout.axes)):
        if twin.clearance(twin.state(q)) >= CLEARANCE_M:
            dist, group = gap(q)
            records.append((dist, group, idx))
    n = len(records)
    minimum = min(records)
    traces = {}
    for rate, name in [(150, "loads-150.json"), (180, "loads.json")]:
        row = json.loads((OUT / name).read_bytes())["achieved_on_sample"][
            "upright_powered_stop"
        ]
        qs = np.deg2rad(row["pose_deg"])
        v = np.array(row["speed_rad_s"])
        a = np.array(row["accel_rad_s2"])
        ts = np.array([p["t"] for p in row["stop_trace"]])
        limits = [gap(np.rad2deg(qs + t * v + 0.5 * t * t * a))[0] for t in ts]
        # Triangle inequality for all upstream joint arcs. Six joint lengths
        # and five elbow centerline lengths plus 0.25 m for a component envelope.
        lever_m = 6 * 0.160 + 5 * 0.152 + 0.25
        movement = 1000 * lever_m * np.abs(v).sum() * max(np.diff(ts)) / 2
        traces[rate] = dict(
            sample_min_mm=min(limits),
            between_sample_allowance_mm=movement,
            continuous_lower_mm=min(limits) - movement,
        )
    report = dict(
        sampled_poses=n,
        nominal_boxes_overlap=sum(r[0] <= 0 for r in records),
        min_gap_mm=minimum[0],
        limiting_group=minimum[1],
        limiting_sample=minimum[2],
        checked_moving_solids=sum(a["parts"] for a in b.values()),
        stop_traces=traces,
    )
    (DEST / "clearance.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["extract", "check"])
    if parser.parse_args().command == "extract":
        extract()
    else:
        check()
