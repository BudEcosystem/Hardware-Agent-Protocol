"""Select six grip placements and ten exit directions on a representative motion set.

The point clouds rank candidates; the separate solid and full-replay checks verify them.
"""

import itertools
import json
from hashlib import sha256
import numpy as np
from scipy.spatial import cKDTree
from joint_mount_chd25_can_replay import DATA, OUT, BOXES, evaluate
from joint_mount_chd25_fillet_fit import LAYOUT, separated, world_path
from kit import transform

SPLIT, RADIUS = 90.0, 100.0
CLOCKS = ((0, 180), (90, 270), (90,), (90,), (90,), (270,))


def move(p, frame):
    return p @ frame[:3, :3].T + frame[:3, 3]


def box_cloud(lo, hi, pitch=7):
    axes = [
        np.linspace(a, b, 1 + int(np.ceil((b - a) / pitch))) for a, b in zip(lo, hi)
    ]
    faces = []
    for i in range(3):
        for edge in (lo[i], hi[i]):
            ranges = axes.copy()
            ranges[i] = [edge]
            faces.append(
                np.stack(np.meshgrid(*ranges, indexing="ij"), axis=-1).reshape(-1, 3)
            )
    return np.unique(np.concatenate(faces), axis=0)


def body_cloud():
    pieces = []

    def cylinder(radius, z0, z1, x=0, y=0):
        for z in np.linspace(z0, z1, 1 + int(np.ceil((z1 - z0) / 6))):
            rs = (
                np.linspace(0, radius, 1 + int(np.ceil(radius / 6)))
                if z in (z0, z1)
                else [radius]
            )
            for r in rs:
                a = np.linspace(
                    0,
                    2 * np.pi,
                    max(1, int(np.ceil(2 * np.pi * r / 6))),
                    endpoint=False,
                )
                pieces.append(
                    np.column_stack(
                        [x + r * np.cos(a), y + r * np.sin(a), np.full(len(a), z)]
                    )
                )

    for rad, z0, z1 in ((45, 32.2, 132), (76, 132, 139), (76, 0, 10), (48, 150, 160)):
        cylinder(rad, z0, z1)
    for x, y in itertools.product((-48.083, 48.083), repeat=2):
        cylinder(6, -7.6, 115.5, x, y)
        cylinder(8, 107, 132, x, y)
    return np.concatenate(pieces)


def local_arc(up, yaw, n):
    a = np.linspace(0, np.pi / 2, n)
    delta = RADIUS * (1 - np.cos(a))
    beta = np.radians(yaw)
    return np.column_stack(
        [
            -np.sin(beta) * delta,
            SPLIT + np.cos(beta) * delta,
            (75 if up else 57) + (1 if up else -1) * RADIUS * np.sin(a),
        ]
    )


def choose(qs, design):
    frames = np.array([LAYOUT.frames(q)[0][::2] for q in qs])
    dcs = np.concatenate([world_path(c, qs, frames, 32)[0] for c in design], axis=1)
    fboxes = json.loads((DATA.parent / "fixture-bounds.json").read_bytes())
    fixture = np.concatenate([box_cloud(lo, hi, 10) for lo, hi in fboxes.values()])
    bare = body_cloud()
    grip = np.concatenate([box_cloud(lo, hi) for lo, hi in BOXES])
    dcgrip = np.concatenate(
        [box_cloud(*BOXES[0]), box_cloud([-31, 64, 57], [31, 77, 75])]
    )
    bodies = [
        np.concatenate([bare] + [move(dcgrip, transform(roll_z=a)) for a in clocks])
        for clocks in CLOCKS
    ]
    options = []
    for j in range(6):
        # Aggregate the obstacles at all search poses into this station's frame.
        obstacles = [[], [], []]
        for t, fs in enumerate(frames):
            inv = np.linalg.inv(fs[j])
            motor = np.concatenate([move(b, inv @ f) for b, f in zip(bodies, fs)])
            adjacent = np.concatenate(
                [move(b, inv @ f) for k, (b, f) in enumerate(zip(bodies, fs)) if k != j]
            )
            fixed = move(fixture, inv)
            for dest, cloud in zip(
                obstacles,
                (
                    np.vstack([motor, fixed]),
                    np.vstack([adjacent, fixed]),
                    move(dcs[t], inv),
                ),
            ):
                dest.append(cloud[np.linalg.norm(cloud - [0, 0, 65], axis=1) < 350])
        trees = [
            cKDTree(np.unique(np.round(np.vstack(s), 1), axis=0)) for s in obstacles
        ]
        local_options = []
        for clock, dz in itertools.product((0, 90, 180, 270), (-26, 26)):
            bank = transform(z=dz, roll_z=clock)
            stock = move(grip, bank)
            base = min(
                trees[1].query(stock)[0].min(), trees[2].query(stock)[0].min() - 2.75
            )
            rows = []
            for up in (True, False):
                if (j == 0 and not up) or (j == 5 and up):
                    rows.append([(None, 100.0, np.empty((0, 3)))])
                    continue
                ranked = []
                for yaw in range(-180, 180, 15):
                    arc = move(local_arc(up, yaw, 33), bank)
                    gap = min(
                        trees[0].query(arc)[0].min() - 4.75,
                        trees[2].query(arc)[0].min() - 7.5,
                    )
                    ranked.append((yaw, gap, arc))
                rows.append(sorted(ranked, key=lambda r: -r[1])[:8])
            for outward, inward in itertools.product(*rows):
                gap = min(base, outward[1], inward[1])
                if gap > 1:
                    paths = np.concatenate([outward[2], inward[2]])
                    local_options.append(
                        (gap, (clock, dz, outward[0], inward[0]), stock, paths)
                    )
        if not local_options:
            raise ValueError(f"No candidate for J{j + 1}")
        options.append(sorted(local_options, key=lambda r: -r[0]))
    # Include each of the other five installed grips and their selected cable arcs.
    selected = [o[0] for o in options]
    for _ in range(5):
        changed = False
        for j in (2, 3, 1, 4, 0, 5):
            other_grips = []
            other_arcs = []
            for fs in frames:
                for k, (_, _, s, a) in enumerate(selected):
                    if k != j:
                        t = np.linalg.inv(fs[j]) @ fs[k]
                        other_grips.append(move(s, t))
                        other_arcs.append(move(a, t))
            ot, at = [
                cKDTree(np.unique(np.round(np.vstack(s), 1), axis=0))
                for s in (other_grips, other_arcs)
            ]
            best_score = -np.inf
            for row in options[j]:
                gap, _, s, a = row
                if gap < best_score:
                    break
                score = min(
                    gap,
                    ot.query(a)[0].min() - 4.75,
                    at.query(a)[0].min() - 9.5,
                    ot.query(s)[0].min(),
                    at.query(s)[0].min() - 4.75,
                )
                if score > best_score:
                    best_score = score
                    best = row
            changed |= best[1] != selected[j][1]
            selected[j] = best
        if not changed:
            break
    return [r[1] for r in selected]


def run():
    source = DATA / "installed-selection-replay.json"
    records = json.loads(source.read_bytes())["rows"]
    qs = np.unique([r["pose_deg"] for r in records], axis=0)
    sample = qs[separated(qs, 48)]
    witness = json.loads(
        (OUT / "motion-selected/first-motion-witness.json").read_bytes()
    )["limiting_sample"]["pose_deg"]
    sample = np.vstack([sample, witness])
    design = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    selected = choose(sample, design)
    keys = [(j, s[0], s[1]) for j, s in enumerate(selected)]
    dc = evaluate(qs, design, keys, 32)
    rows = []
    bends = []
    for (j, clock, dz), (_, _, outward, inward) in zip(keys, selected, strict=True):
        val, index, span = dc[j, clock, dz]
        rows.append(
            dict(
                joint=j + 1,
                clock_deg=clock,
                shift_z_mm=dz,
                min_dc_gap_lower_mm=val,
                limiting_pose_deg=qs[index].tolist(),
                span_branch=span,
            )
        )
        for dr, yaw in (("outward", outward), ("inward", inward)):
            if yaw is not None:
                bends.append(
                    dict(joint=j + 1, direction=dr, yaw_about_grip_axis_deg=yaw)
                )
    out = OUT / "motion-selected"
    out.mkdir(exist_ok=True)
    doc = dict(
        source_replay_sha256=sha256(source.read_bytes()).hexdigest(),
        samples=len(records),
        unique_poses=len(qs),
        search_poses_deg=sample.tolist(),
        placements=rows,
        bends=bends,
    )
    (out / "grip-replay.json").write_text(json.dumps(doc, indent=2) + "\n")


if __name__ == "__main__":
    run()
