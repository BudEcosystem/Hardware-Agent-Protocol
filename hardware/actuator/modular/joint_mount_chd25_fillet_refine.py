"""Constrain the route assignment with the worst intermediate postures from replay."""

import argparse
from pathlib import Path
import json
from tempfile import TemporaryDirectory
import numpy as np
from joint_mount_chd25_fillet_fit import (
    SLOTS,
    separated,
    world_path,
    choose_samples,
    native,
    matrix,
    assign,
    LAYOUT,
    R,
)
from joint_mount_chd25_fillet_route import (
    body_gap,
    extra_hardware_gap,
    ports,
    radial_direction,
    fixed_length,
    rounded,
)
from joint_mount_chd25_power_spans import DEST, OD
from joint_mount_chd25_power_wrist import clearance


def refine(reference, pool, slots, out, wrist_clock, replay=None):
    original = json.loads(reference.read_bytes())["rows"]
    report = json.loads(
        (replay or reference.with_name(reference.stem + "-replay.json")).read_bytes()
    )
    poses = np.array([r["pose_deg"] for r in report["rows"]])
    failed = [
        r
        for r in report["rows"]
        if min(r["jacket_lower_mm"], r["fixture_lower_mm"], r["body_envelope_lower_mm"])
        < 2
    ]
    if failed:
        bad = np.array([r["pose_deg"] for r in failed])
        poses = np.concatenate(
            [
                poses[separated(poses, 25)],
                bad[separated(bad, min(14, len(bad)))],
                [min(failed, key=lambda r: r["jacket_lower_mm"])["pose_deg"]],
            ]
        )
    else:
        poses = poses[separated(poses, 30)]
    q = np.unique(poses, axis=0)
    f = np.array([LAYOUT.frames(p)[0][::2] for p in q])
    fixture = json.loads((DEST / "fixture-bounds.json").read_bytes())
    options = []
    tracks = []
    dense = np.linspace(-65, 65, 261)
    for idx, old in enumerate(original):
        i, b, ca, old_cb, *_ = old
        clocks = [
            original[0][2],
            *[next(c[3] for c in original if c[0] == j) for j in range(1, 6)],
        ]
        clocks[4] = wrist_clock
        ca = clocks[i - 1]
        old_cb = clocks[i]
        options_slot = [old] if old[2:4] == [ca, old_cb] else []
        if idx in slots:
            for cb in range(4) if i == 5 else [old_cb]:
                pool_rows = np.load(pool / f"hms-fillet-{i}-{b}-{ca}-{cb}.npy")
                options_slot += [
                    [i, b, ca, cb, *r[1:]]
                    for r in choose_samples(pool_rows, 110 if i == 1 else 48)
                ]
        if idx in slots and i == 1 and len(old) == 9:
            rng = np.random.default_rng(871 + idx)
            base = np.array(old[4:])
            spread = np.array([52.0, 18.0, 14.0, 14.0, 20.0])
            for changes in rng.normal(size=(140, 5)) * spread:
                adj = base + changes
                adj[0] = round(adj[0])
                if min(adj[2:4]) > 1:
                    options_slot.append([*old[:4], *adj])
        for row in options_slot:
            i, b, ca, cb, *spec = row
            if len(spec) > 1:
                length, yaw, *shape = spec
                v = fixed_length(
                    ports(i, b, (ca, cb), dense),
                    radial_direction(yaw, dense),
                    shape,
                    length,
                )
                total, straight, *_ = rounded(v)
                if straight.min() < 0.5 or abs(total - length).max() > 0.001:
                    continue
            pts, cover, _ = world_path(row, q, f, 32)
            if min(body_gap(pts, f, cover)) < 1:
                continue
            if clearance(pts, cover, fixture)[0] < 1:
                continue
            current_clocks = clocks.copy()
            current_clocks[i] = cb
            if (
                idx in slots
                and min(extra_hardware_gap(pts, f, cover, row, current_clocks, 32))
                < 0.25
            ):
                continue
            options.append(row)
            tracks.append(pts)
    group = np.array([SLOTS.index(tuple(row[:2])) for row in options], dtype=np.int32)
    print("options", np.bincount(group, minlength=15), flush=True)
    if len(set(group)) != len(SLOTS):
        raise ValueError("A span has no options that cleared the rigid geometry")
    tracks = np.array(tracks)
    with TemporaryDirectory() as tmp:
        fn = native(tmp)
        dist = np.full((len(tracks), len(tracks)), 20.0)
        for p in range(len(q)):
            dist = np.minimum(dist, matrix(fn, tracks[:, p], group, 20.0))
    allowance = 2 * R * (1 - np.cos(np.pi / 64))
    for gap in (3, 2, 1, 0.5):
        selected = assign(dist, group, options, gap + allowance)
        if selected:
            break
    if not selected:
        conflict = list(range(15))
        for k in list(conflict):
            subset = [i for i in conflict if i != k]
            keep = np.flatnonzero(np.isin(group, subset))
            if (
                assign(
                    dist[np.ix_(keep, keep)],
                    group[keep],
                    [options[i] for i in keep],
                    0.5 + allowance,
                )
                is None
            ):
                conflict = subset
        print("conflicting slots", conflict, flush=True)
        for i in range(15):
            for j in range(i):
                best = dist[group == i][:, group == j].max(initial=0)
                if best < OD + 0.5 + allowance:
                    print("incompatible", i, j, best, flush=True)
        raise ValueError("no assignment passed the intermediate constraints")
    chosen = [options[selected[idx]] for idx in range(15)]
    out.write_text(
        json.dumps(
            dict(
                candidates=len(options),
                minimum_design_gap_mm=gap,
                rows=chosen,
                screen_poses_deg=q.tolist(),
            ),
            indent=2,
        )
        + "\n"
    )
    print("selected", gap, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("selection", type=Path)
    p.add_argument("pool", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("slots", type=int, nargs="+")
    p.add_argument("--wrist-clock", type=int, default=3)
    p.add_argument("--replay", type=Path)
    a = p.parse_args()
    refine(a.selection, a.pool, a.slots, a.out, a.wrist_clock, a.replay)
