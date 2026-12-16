"""Design five fixed-length CAN spans between the six outboard grips."""

import itertools
import json
from hashlib import sha256
from tempfile import TemporaryDirectory
import numpy as np
from scipy.spatial import cKDTree

from joint_mount_chd25_can_layout import move, RADIUS, body_cloud, box_cloud, CLOCKS
from joint_mount_chd25_can_replay import DATA, OUT, BOXES
from joint_mount_chd25_fillet_fit import LAYOUT, separated, world_path, native, matrix
from joint_mount_chd25_fillet_route import (
    rounded,
    fixed_length,
    sample,
    polygon,
    radial_direction,
)
from kit import transform

WORK = OUT / "motion-selected"
ZERO = np.asarray(LAYOUT.frames([0] * 6)[0])[::2]


def ports(j, mounts, angles):
    # A straight tangent at each clamp allows the first and last fillets to start
    # where the length solution requires them, while preserving the axial exit.
    q = np.radians(angles)
    sa, co = np.sin(q), np.cos(q)
    rot = np.broadcast_to(np.eye(3), (len(q), 3, 3)).copy()
    rot[:, 0, 0] = rot[:, 1, 1] = co
    rot[:, 1, 0] = sa
    rot[:, 0, 1] = -sa
    a, b = mounts["placements"][j : j + 2]
    left = transform(z=a["shift_z_mm"], roll_z=a["clock_deg"])
    right = (
        np.linalg.inv(ZERO[j])
        @ ZERO[j + 1]
        @ transform(z=b["shift_z_mm"], roll_z=b["clock_deg"])
    )
    start = move(np.array([0.0, 90.0, 75.0]), left)
    end = move(np.array([0.0, 90.0, 57.0]), right)
    return (
        np.broadcast_to(start, (len(q), 3)),
        rot @ end,
        np.broadcast_to(left[:3, 2], (len(q), 3)),
        rot @ (-right[:3, 2]),
    )


def path(j, mounts, angle, design, n=20):
    P = ports(j, mounts, angle)
    length, yaw, h1, h2, z = design
    v = fixed_length(
        P, radial_direction(yaw, angle), (h1, h2, z), length, radius=RADIUS
    )
    pts, cover = sample(v, n, RADIUS)
    total, st, _, ang, _ = rounded(v, RADIUS)
    err = RADIUS * (1 - np.cos(ang.max(1) / (2 * n)))
    return pts, err, total, st, v, cover


def campaign():
    review = json.loads((DATA / "five-mission-review.json").read_bytes())
    entries = []
    sources = {}
    for case, info in review["cases"].items():
        file = DATA / case / "mission.json"
        digest = sha256(file.read_bytes()).hexdigest()
        assert digest == info["mission_sha256"]
        src = json.loads(file.read_bytes())["rounded_harness"]
        rows = [r["pose_deg"] for m in src["motions"] for r in m["geometry_samples"]]
        assert len(rows) == info["checked_poses"]
        entries.extend(rows)
        sources[case] = dict(sha256=digest, samples=len(rows))
    return np.array(entries), sources


def candidates(j, mounts, qs, frames, dc, seed, batch=12000):
    rng = np.random.default_rng(seed)
    h1, h2, z, yaw, dis = rng.uniform(
        (50, 50, -290, -180, 65), (450, 450, 320, 180, 650), (batch, 5)
    ).T
    params = (h1, h2, z)
    P = ports(j, mounts, [0.0])
    P = tuple(np.broadcast_to(x, (batch, 3)) for x in P)
    length, st, *_ = rounded(
        polygon(P, radial_direction(yaw, np.zeros(batch)), params, dis), RADIUS
    )
    length = length.round()
    keep = np.flatnonzero((st.min(1) > 4) & (length < 2100))
    for deg in (-65, 65, -40, 40, -15, 15):
        if not len(keep):
            break
        P = ports(j, mounts, [deg])
        P = tuple(np.broadcast_to(x, (len(keep), 3)) for x in P)
        v = fixed_length(
            P,
            radial_direction(yaw[keep], np.full(len(keep), deg)),
            [x[keep] for x in params],
            length[keep],
            iterations=15,
            radius=RADIUS,
        )
        L, st, *_ = rounded(v, RADIUS)
        keep = keep[(st.min(1) > 3) & (abs(L - length[keep]) < 0.1)]
    scores = np.full(batch, 75.0)
    bare = body_cloud()
    dcgrip = np.concatenate(
        [box_cloud(*BOXES[0]), box_cloud([-31, 64, 57], [31, 77, 75])]
    )
    cangrip = np.concatenate([box_cloud(lo, hi) for lo, hi in BOXES])
    obstacles = []
    for k, m in enumerate(mounts["placements"]):
        pieces = [bare]
        if k not in (j, j + 1):
            pieces.append(
                move(cangrip, transform(z=m["shift_z_mm"], roll_z=m["clock_deg"]))
            )
        pieces.extend(move(dcgrip, transform(roll_z=a)) for a in CLOCKS[k])
        obstacles.append(np.concatenate(pieces))
    fixtures = json.loads((DATA.parent / "fixture-bounds.json").read_bytes())
    fixture = np.concatenate([box_cloud(lo, hi, 10) for lo, hi in fixtures.values()])
    for t, q in enumerate(qs):
        if not len(keep):
            break
        P = ports(j, mounts, [q[j]])
        P = tuple(np.broadcast_to(x, (len(keep), 3)) for x in P)
        v = fixed_length(
            P,
            radial_direction(yaw[keep], q[j]),
            [x[keep] for x in params],
            length[keep],
            iterations=14,
            radius=RADIUS,
        )
        mid, _ = sample(v, 12, RADIUS)
        pts = move(mid, frames[t, j])
        tree = cKDTree(
            np.vstack([fixture] + [move(s, f) for s, f in zip(obstacles, frames[t])])
        )
        near = tree.query(pts, distance_upper_bound=80.0)[0].min(1) - 4.75
        dcgap = dc[t].query(pts, distance_upper_bound=80.0)[0].min(1) - 7.5
        scores[keep] = np.minimum(scores[keep], np.minimum(near, dcgap))
        keep = keep[scores[keep] > 1.0]
    rows = sorted(
        [(scores[k], length[k], yaw[k], h1[k], h2[k], z[k]) for k in keep], reverse=True
    )
    # Keep short alternatives spanning different middle-bend directions.
    selected = []
    for r in sorted(rows, key=lambda r: r[1] - 8 * min(r[0], 20.0)):
        if all(
            abs(r[2] - s[2]) > 20 or abs(r[1] - s[1]) > 130 or abs(r[5] - s[5]) > 95
            for s in selected
        ):
            selected.append(r)
            if len(selected) == 16:
                break
    print("span", j + 1, "feasible", len(rows), "retained", len(selected), flush=True)
    return selected


def run():
    mounts = json.loads((WORK / "grip-replay.json").read_bytes())
    poses, _ = campaign()
    unique = np.unique(poses, axis=0)
    qs = unique[separated(unique, 14)]
    frames = np.array([LAYOUT.frames(q)[0][::2] for q in qs])
    dcdesign = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    dcs = np.concatenate([world_path(c, qs, frames, 32)[0] for c in dcdesign], axis=1)
    dc = [cKDTree(p) for p in dcs]
    pools = [candidates(j, mounts, qs, frames, dc, 5600 + j) for j in range(5)]
    if not all(pools):
        raise ValueError("A span has no geometrically feasible path in this pool")
    groups = np.array([i for i, g in enumerate(pools) for r in g], dtype=np.int32)
    flat = [r for g in pools for r in g]
    groupids = [np.flatnonzero(groups == i) for i in range(5)]
    worlds = []
    for j, row in zip(groups, flat):
        p = path(j, mounts, qs[:, j], row[1:], 8)[0]
        f = frames[:, j]
        worlds.append(p @ f[:, :3, :3].transpose(0, 2, 1) + f[:, None, :3, 3])
    worlds = np.array(worlds)
    with TemporaryDirectory() as tmp:
        fn = native(tmp)
        distance = (
            np.minimum.reduce(
                [matrix(fn, worlds[:, i], groups, 80.0) for i in range(len(qs))]
            )
            - 9.5
        )
    # Evaluate every remaining five-span configuration in batches.
    best = -np.inf
    for first in groupids[0]:
        choices = np.asarray(list(itertools.product([first], *groupids[1:])))
        gaps = np.minimum.reduce(
            [
                distance[choices[:, a], choices[:, b]]
                for a, b in itertools.combinations(range(5), 2)
            ]
        )
        intrinsic = np.array([r[0] for r in flat])[choices].min(1)
        total = np.array([r[1] for r in flat])[choices].sum(1)
        score = np.minimum(np.minimum(gaps, intrinsic), 25.0) - total / 4500
        k = score.argmax()
        if score[k] > best:
            best = score[k]
            selected = choices[k].tolist()
    doc = dict(
        grip_sha256=sha256((WORK / "grip-replay.json").read_bytes()).hexdigest(),
        parameters=[
            "middle_length_mm",
            "yaw_deg",
            "source_corner_mm",
            "target_corner_mm",
            "middle_z_mm",
        ],
        rows=[flat[k][1:] for k in selected],
        search_poses_deg=qs.tolist(),
    )
    (WORK / "full-span-design.json").write_text(json.dumps(doc, indent=2) + "\n")


if __name__ == "__main__":
    run()
