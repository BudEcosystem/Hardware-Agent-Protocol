"""Generate repeatable candidates for one moving DC cable using the installed clamp ports."""

from pathlib import Path
import argparse
import numpy as np
from joint_mount_chd25_fillet_route import (
    ports,
    radial_direction,
    polygon,
    rounded,
    fixed_length,
    end_arcs,
    sample,
    body_gap,
    OD,
    R,
)
from joint_mount_chd25_power_spans import MISSION, LAYOUT, DEST
import json


def stage(i, b, ca, cb, seed, batch=6000):
    rng = np.random.default_rng(seed)
    q = np.array(
        [
            m["settled_deg"]
            for path in sorted(MISSION.glob("*/mission.json"))
            for m in json.loads(path.read_bytes())["moves"]
        ]
    )
    q = np.r_[[np.zeros(6)], q]
    F = np.array([LAYOUT.frames(p)[0][::2] for p in q])
    ids = [0]
    for _ in range(7):
        ids.append(np.argmax(np.linalg.norm(q[:, None] - q[ids], axis=2).min(1)))
    fixture = json.loads((DEST / "fixture-bounds.json").read_bytes())
    best = []
    for rep in range(5):
        h1, h2, z, yaw, d = rng.uniform(
            (28, 28, -150, -180, 65), (165, 160, 165, 180, 520), size=(batch, 5)
        ).T
        angles = np.zeros(batch)
        P0 = ports(i, b, (ca, cb), [0])
        P = tuple(np.broadcast_to(x, (batch, 3)) for x in P0)
        params = (h1, h2, z)
        v = polygon(P, radial_direction(yaw, angles), params, d)
        total, st, *_ = rounded(v)
        total = np.round(total)
        keep = np.flatnonzero((st.min(1) > 2) & (total < 1300) & (total > 150))
        for angle in (-65, 65, -32, 32, 0):
            P0 = ports(i, b, (ca, cb), [angle])
            P = tuple(np.broadcast_to(x, (len(keep), 3)) for x in P0)
            v = fixed_length(
                P,
                radial_direction(yaw[keep], np.full(len(keep), angle)),
                [x[keep] for x in params],
                total[keep],
                iterations=14,
            )
            L, st, *_ = rounded(v)
            keep = keep[(st.min(1) > 2) & (np.abs(L - total[keep]) < 0.17)]
        scores = np.full(batch, np.inf)
        for j in ids:
            if not len(keep):
                break
            P0 = ports(i, b, (ca, cb), [q[j, i - 1]])
            P = tuple(np.broadcast_to(x, (len(keep), 3)) for x in P0)
            v = fixed_length(
                P,
                radial_direction(yaw[keep], np.full(len(keep), q[j, i - 1])),
                [x[keep] for x in params],
                total[keep],
                16,
            )
            pts, err = sample(v, 18)
            ends = end_arcs(i, b, (ca, cb), [q[j, i - 1]], 18)
            pts = np.concatenate(
                [np.broadcast_to(e, (len(keep), *e.shape[1:])) for e in ends] + [pts],
                axis=1,
            )
            err = np.maximum(err, R * np.pi / 72)
            f = F[j, i - 1]
            world = pts @ f[:3, :3].T + f[:3, 3]
            frames = np.broadcast_to(F[j], (len(keep), *F[j].shape))
            bound = body_gap(world, frames, err)
            for name, (lo, hi) in fixture.items():
                if np.all(
                    np.linalg.norm(
                        np.maximum(0, np.maximum(world.min(1) - hi, lo - world.max(1))),
                        axis=1,
                    )
                    - OD / 2
                    - err
                    > bound
                ):
                    continue
                gap = (
                    np.linalg.norm(
                        np.maximum(0, np.maximum(lo - world, world - hi)), axis=2
                    ).min(1)
                    - OD / 2
                    - err
                )
                bound = np.minimum(bound, gap)
            scores[keep] = np.minimum(scores[keep], bound)
            keep = keep[bound > 0.25]
        for k in keep:
            best.append((scores[k], total[k], yaw[k], h1[k], h2[k], z[k]))
    return sorted(best, reverse=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pool", type=Path)
    p.add_argument("span", type=int)
    p.add_argument("branch", type=int)
    p.add_argument("source_clock", type=int)
    p.add_argument("target_clock", type=int)
    a = p.parse_args()
    rows = stage(a.span, a.branch, a.source_clock, a.target_clock, 910 + a.target_clock)
    a.pool.mkdir(parents=True, exist_ok=True)
    np.save(
        a.pool
        / f"hms-fillet-{a.span}-{a.branch}-{a.source_clock}-{a.target_clock}.npy",
        np.array(rows),
    )
    print(a.span, a.branch, a.source_clock, a.target_clock, len(rows), flush=True)
