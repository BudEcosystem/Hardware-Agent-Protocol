"""Screen alternate CAN grip locations against the recorded moving DC cable curves."""

import itertools
import json
from hashlib import sha256
import numpy as np
from joint_mount_chd25_fillet_fit import OD, LAYOUT, world_path
from joint_mount_chd25_power_spans import DEST

DATA = DEST / "rounded-routes"
OUT = DEST / "can-grip-trial"
# Union covers the assembled power grip and the new grip with the same exterior.
BOXES = [([-62, 36, 57], [62, 68, 75]), ([-31, 64, 57], [31, 103, 75])]


def evaluate(poses, design, choices, n):
    best = {k: (float("inf"), None, None) for k in choices}
    for start in range(0, len(poses), 48):
        qs = poses[start : start + 48]
        frames = np.array([LAYOUT.frames(q)[0][::2] for q in qs])
        for c in design:
            pts, cover, _ = world_path(c, qs, frames, n)
            for axis in range(6):
                frame = frames[:, axis]
                local = (pts - frame[:, None, :3, 3]) @ frame[:, :3, :3]
                for key in choices:
                    joint, clock, dz = key
                    if joint != axis:
                        continue
                    theta = np.radians(clock)
                    clock_frame = np.array(
                        [
                            [np.cos(theta), -np.sin(theta), 0],
                            [np.sin(theta), np.cos(theta), 0],
                            [0, 0, 1],
                        ]
                    )
                    p = local @ clock_frame
                    # Conservative broad phase on the full polyline bounds.
                    lo, hi = p.min(1), p.max(1)
                    for left, right in BOXES:
                        a, b = np.array(left) + [0, 0, dz], np.array(right) + [0, 0, dz]
                        lower = (
                            np.linalg.norm(
                                np.maximum(0, np.maximum(lo - b, a - hi)), axis=1
                            )
                            - cover
                            - OD / 2
                        )
                        ix = np.flatnonzero(lower < best[key][0])
                        if len(ix):
                            delta = np.maximum(0, np.maximum(p[ix] - b, a - p[ix]))
                            d = (
                                np.sqrt((delta * delta).sum(-1).min(1))
                                - cover[ix]
                                - OD / 2
                            )
                            j = d.argmin()
                            if d[j] < best[key][0]:
                                best[key] = (float(d[j]), start + int(ix[j]), c[:2])
    return best


def run():
    path = DATA / "installed-selection-replay.json"
    replay = json.loads(path.read_bytes())
    design = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    qs = np.unique([r["pose_deg"] for r in replay["rows"]], axis=0)
    stops = np.unique(
        [r["pose_deg"] for r in replay["rows"] if r["point"] == "stop"], axis=0
    )
    choices = list(itertools.product(range(6), (0, 90, 180, 270), (-26, 26)))
    ranked = evaluate(stops[:: max(1, len(stops) // 15)], design, choices, 16)
    selected = [
        max((k for k in choices if k[0] == axis), key=lambda k: ranked[k][0])
        for axis in range(6)
    ]
    result = evaluate(qs, design, selected, 32)
    rows = [
        dict(
            joint=k[0] + 1,
            clock_deg=k[1],
            shift_z_mm=k[2],
            min_dc_gap_lower_mm=result[k][0],
            limiting_pose_deg=qs[result[k][1]].tolist(),
            span_branch=result[k][2],
        )
        for k in selected
    ]
    report = dict(
        source_replay_sha256=sha256(path.read_bytes()).hexdigest(),
        samples=len(replay["rows"]),
        unique_poses=len(qs),
        scope="DC jacket to two conservative grip envelopes per proposed station. CAN free spans, installations against other solids and physical retention require separate checks.",
        placements=rows,
    )
    OUT.mkdir(exist_ok=True)
    (OUT / "grip-replay.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    run()
