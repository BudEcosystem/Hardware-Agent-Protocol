"""Replay the selected CAN exit arcs against the moving DC harness and one another."""

import json
from hashlib import sha256
from tempfile import TemporaryDirectory
import numpy as np
from joint_mount_chd25_fillet_fit import LAYOUT, matrix, native, world_path
from joint_mount_chd25_fillet_review import sample_errors
from joint_mount_chd25_can_replay import DATA, OUT
from kit import transform


def check(out=OUT):
    cfg = json.loads((out / "focus-fit.json").read_bytes())
    mounts = json.loads((out / "grip-replay.json").read_bytes())["placements"]
    source = DATA / "installed-selection-replay.json"
    records = json.loads(source.read_bytes())["rows"]
    design = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    q, counts = np.unique([r["pose_deg"] for r in records], axis=0, return_counts=True)
    n = 32
    theta = np.linspace(0, np.pi / 2, 9 * n + 1)
    can_error = 100 * (1 - np.cos(np.pi / (4 * 9 * n)))
    arcs = []
    for spec in cfg["bends"]:
        j = spec["joint"]
        m = mounts[j - 1]
        yaw = np.radians(spec["yaw_about_grip_axis_deg"])
        offset = 100 * (1 - np.cos(theta))
        up = spec["direction"] == "outward"
        xyz = np.stack(
            [
                -np.sin(yaw) * offset,
                90 + np.cos(yaw) * offset,
                (75 if up else 57) + (1 if up else -1) * 100 * np.sin(theta),
            ],
            axis=1,
        )
        bank = transform(z=m["shift_z_mm"], roll_z=m["clock_deg"])
        arcs.append((j - 1, xyz @ bank[:3, :3].T + bank[:3, 3]))
    names = [f"P{c[1]}-J{c[0]}-J{c[0] + 1}" for c in design] + [
        f"CAN-J{a['joint']}-{a['direction']}" for a in cfg["bends"]
    ]
    group = np.array([0] * len(design) + list(range(1, len(arcs) + 1)), dtype=np.int32)
    radii = np.array([2.75] * len(design) + [4.75] * len(arcs))
    a, b = np.triu_indices(len(group), 1)
    mask = group[a] != group[b]
    a, b = a[mask], b[mask]
    best = np.inf
    clear = hit = 0
    with TemporaryDirectory() as temp:
        fn = native(temp)
        for start in range(0, len(q), 32):
            qs = q[start : start + 32]
            frames = np.array([LAYOUT.frames(x)[0][::2] for x in qs])
            worlds, errors = [], []
            for c in design:
                pts, _, v = world_path(c, qs, frames, n)
                worlds.append(pts)
                errors.append(sample_errors(c, qs, v, n))
            for j, pts in arcs:
                f = frames[:, j]
                worlds.append(pts @ f[:, :3, :3].transpose(0, 2, 1) + f[:, None, :3, 3])
                errors.append(np.full(len(qs), can_error))
            worlds = np.array(worlds)
            err = np.array(errors)
            for i, pose in enumerate(qs):
                d = matrix(fn, worlds[:, i], group, 80.0)[a, b] - radii[a] - radii[b]
                error = err[a, i] + err[b, i]
                lower = d - error
                k = lower.argmin()
                if lower[k] < best:
                    best = float(lower[k])
                    witness = dict(
                        pose_deg=pose.tolist(), pair=[names[a[k]], names[b[k]]]
                    )
                clear += int(counts[start + i]) if lower.min() > 0 else 0
                hit += int(counts[start + i]) if (d + error).min() < 0 else 0
    result = dict(
        samples=len(records),
        unique_poses=len(q),
        confirmed_no_cable_hit=clear,
        confirmed_cable_hit=hit,
        inconclusive=len(records) - clear - hit,
        min_lower_gap_mm=best,
        limiting_sample=witness,
        source_sha256=sha256(source.read_bytes()).hexdigest(),
        focus_configuration_sha256=sha256(
            (out / "focus-fit.json").read_bytes()
        ).hexdigest(),
        scope="Ten CAN quarter-circle exits against 15 DC spans and one another. Intermediate CAN spans and motion against hardware are outside this check.",
    )
    (out / "exit-replay.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    check(parser.parse_args().out)
