"""Size external power spans in the compact six-axis CHD arrangement.

Each branch follows an indexed four-channel post clamp until its drive stator.
Two fixed circular exits and a variable cubic between them preserve end tangents.
"""

import csv
from functools import lru_cache
import itertools
import json
from hashlib import sha256

import numpy as np

from joint_mount_chd25_layout import OUT, Fitted25
from kit import LIMIT_DEG, transform

DEST = OUT / "power-dress"
MISSION = OUT / "pickup/four-knob-mission"
RADIUS = 48.0
EXIT_DEG = 90.0
BEND = np.radians(EXIT_DEG)
END_ARCS = 2 * RADIUS * BEND
OD = 5.5
# Use 7.5 OD on the inside surface, allowing a half jacket on the centerline.
MIN_RADIUS = 8 * OD
LAYOUT = Fitted25.read(OUT / "pickup/assembly.json")
JOINTS = np.asarray(LAYOUT.frames([0.0] * 6)[0])[::2]
Z = np.array([0.0, 0.0, 1.0])
Y = np.array([0.0, 1.0, 0.0])
CHANNEL_X = (-15.0, -5.0, 5.0, 15.0)


def lane(branch):
    # Branches 1 and 2 use two central lanes on a second, opposite-side clamp.
    return (2, branch) if branch < 3 else (0, branch - 3)


def geometry(
    span,
    source_clock,
    target_clock,
    branch,
    angles,
    exit_deg=EXIT_DEG,
    exit_yaw=(0.0, 0.0),
):
    bend = np.radians(exit_deg)
    offset, channel = lane(branch)
    a = transform(roll_z=90 * (source_clock + offset))
    rel = np.linalg.inv(JOINTS[span - 1]) @ JOINTS[span]
    b = np.array([transform(roll_z=q) @ rel for q in angles]) @ transform(
        roll_z=90 * (target_clock + offset)
    )
    start = (a @ [CHANNEL_X[channel], 64, 75, 1])[:3]
    finish = (b @ [CHANNEL_X[channel], 64, 57, 1])[:, :3]
    sa, sb = np.radians(exit_yaw)
    outward_a = np.cos(sa) * a[:3, 1] - np.sin(sa) * a[:3, 0]
    outward_b = np.cos(sb) * b[:, :3, 1] - np.sin(sb) * b[:, :3, 0]
    end_z = b[:, :3, 2]
    tip_a = start + RADIUS * (np.sin(bend) * Z + (1 - np.cos(bend)) * outward_a)
    tip_b = finish + RADIUS * (-np.sin(bend) * end_z + (1 - np.cos(bend)) * outward_b)
    return start, finish, outward_a, outward_b, end_z, bend, tip_a, tip_b


def control_directions(g):
    bend = g[5]
    return (
        np.cos(bend) * Z + np.sin(bend) * g[2],
        -np.cos(bend) * g[4] + np.sin(bend) * g[3],
    )


def coefficients(g, t):
    """Derivative of the cubic is affine in equal handle length h."""
    a, b = g[-2:]
    na, nb = control_directions(g)
    t = np.asarray(t)[None, :, None]
    d = (b - a)[:, None, :]
    a = np.broadcast_to(na, nb.shape)[:, None, :]
    b = nb[:, None, :]
    return (
        6 * (1 - t) * t * d,
        3 * (1 - t) ** 2 * a + 6 * (1 - t) * t * (b - a) - 3 * t * t * b,
        6 * (1 - 2 * t) * d,
        -6 * (1 - t) * a + 6 * (1 - 2 * t) * (b - a) - 6 * t * b,
    )


@lru_cache
def quadrature(n):
    t, w = np.polynomial.legendre.leggauss(n)
    return (1 + t) / 2, w / 2


def geometry_length(g, h, quadrature_order=32):
    t, w = quadrature(quadrature_order)
    v, slope, _, _ = coefficients(g, t)
    return (
        np.linalg.norm(v + np.asarray(h)[..., None, None] * slope, axis=-1) @ w
        + 2 * RADIUS * g[5]
    )


def solve(g, length):
    t, w = quadrature(24)
    v, slope, _, _ = coefficients(g, t)
    low = np.zeros(len(g[1]))
    high = low + 2 * length
    for _ in range(32):
        mid = (low + high) / 2
        short = (
            np.linalg.norm(v + mid[:, None, None] * slope, axis=-1) @ w
            < length - 2 * RADIUS * g[5]
        )
        low, high = np.where(short, mid, low), np.where(short, high, mid)
    return (low + high) / 2


def minimum_radius(g, h, n=101):
    v, s, accel, ds = coefficients(g, np.linspace(0, 1, n))
    v, accel = v + h[:, None, None] * s, accel + h[:, None, None] * ds
    return np.min(
        np.linalg.norm(v, axis=-1) ** 3
        / np.maximum(np.linalg.norm(np.cross(v, accel), axis=-1), 1e-15),
        axis=1,
    )


def curves(g, h, t):
    a, b, na, nb, z, bend, c, d = g
    u, v = control_directions(g)
    alpha = (bend * t)[:, None]
    x = a + RADIUS * (np.sin(alpha) * Z + (1 - np.cos(alpha)) * na)
    end = b[:, None, :] + RADIUS * (
        -np.sin(alpha) * z[:, None, :] + (1 - np.cos(alpha)) * nb[:, None, :]
    )
    t = t[:, None]
    cubic = (
        (1 - t) ** 3 * c
        + 3 * (1 - t) ** 2 * t * (c + h[:, None, None] * u)
        + 3 * (1 - t) * t**2 * (d[:, None, :] + h[:, None, None] * v[:, None, :])
        + t**3 * d[:, None, :]
    )
    return np.concatenate(
        (np.broadcast_to(x[:-1], (len(b), len(x) - 1, 3)), cubic, end[:, -2::-1, :]),
        axis=1,
    )


def clock_clearance(viable, choose, poses):
    """Rank bend-feasible clocks by cable contact at home and four seated poses."""
    from scipy.spatial import cKDTree

    frames = np.array([LAYOUT.frames(q)[0][::2] for q in poses])

    @lru_cache(None)
    def section(i, ca, cb, branch):
        g = geometry(i, ca, cb, branch, poses[:, i - 1])
        h = solve(g, choose(i, ca, cb, branch))
        local = curves(g, h, np.linspace(0, 1, 101))
        world = (
            local @ frames[:, i - 1, :3, :3].transpose(0, 2, 1)
            + frames[:, i - 1, None, :3, 3]
        )
        return [(x, cKDTree(x), x.min(0), x.max(0)) for x in world]

    @lru_cache(None)
    def pair_score(a, b):
        gaps = []
        for (x, _, lo, hi), (_, tree, lo2, hi2) in zip(
            section(*a), section(*b), strict=True
        ):
            box = np.linalg.norm(np.maximum(0, np.maximum(lo - hi2, lo2 - hi)))
            gaps.append(box - OD if box > OD + 5 else tree.query(x)[0].min() - OD)
        return sum(g < 0 for g in gaps), min(gaps)

    scores = []
    for length, clocks in viable:
        sections = [
            (i, *clocks[i - 1 : i + 1], b) for i in range(1, 6) for b in range(i + 1, 7)
        ]
        gaps = [pair_score(a, b) for a, b in itertools.combinations(sections, 2)]
        scores.append(
            (sum(n for n, _ in gaps), -min(g for _, g in gaps), length, clocks)
        )
    return sorted(scores)


def main(shortest=False):
    output = DEST / "shortest" if shortest else DEST
    output.mkdir(parents=True, exist_ok=True)
    missions = {}
    angles = []
    for path in sorted(MISSION.glob("*/mission.json")):
        doc = json.loads(path.read_bytes())
        assert doc["layout"] == LAYOUT.identity and all(
            m["state"] == "completed" for m in doc["moves"]
        )
        missions[path.parent.name] = sha256(path.read_bytes()).hexdigest()
        angles.extend(m["settled_deg"] for m in doc["moves"])
    observed = np.asarray(angles)
    trial = np.linspace(-LIMIT_DEG, LIMIT_DEG, 11)
    # Screen shared clamp directions first. The widest source/target tip chord
    # sets an infimum on the middle length before fitting the two end tangents.
    candidates = {}
    for i in range(1, 6):
        for ca, cb in itertools.product(range(4), repeat=2):
            minimum = []
            for branch in range(i + 1, 7):
                g = geometry(i, ca, cb, branch, trial)
                minimum.append(
                    float(np.linalg.norm(g[-1] - g[-2], axis=-1).max() + END_ARCS)
                )
            candidates[i, ca, cb] = minimum

    def rank(clocks):
        lengths = [
            v for i in range(1, 6) for v in candidates[i, *clocks[i - 1 : i + 1]]
        ]
        return sum(lengths), max(lengths)

    choices = sorted(itertools.product(range(4), repeat=6), key=rank)

    # Evaluate actual bend feasibility on each independently occurring span.
    @lru_cache(None)
    def choose(i, ca, cb, branch):
        g = geometry(i, ca, cb, branch, trial)
        lower = END_ARCS + np.linalg.norm(g[-1] - g[-2], axis=-1).max()
        for length in np.arange(5 * np.ceil(lower / 5) + 10, lower + 700, 10):
            h = solve(g, length)
            radius = minimum_radius(g, h, 41).min()
            if radius >= MIN_RADIUS + 3:
                return float(length)
        return None

    # Consider all 4096 possible clock sets, reusing each edge's fitted paths.
    viable = []
    for clocks in choices:
        spans = []
        for i in range(1, 6):
            values = [choose(i, *clocks[i - 1 : i + 1], b) for b in range(i + 1, 7)]
            if None in values:
                break
            spans.extend(values)
        else:
            viable.append((sum(spans), clocks))
    if not viable:
        raise ValueError("no clock pattern with feasible fixed-length curves")
    source = json.loads((MISSION / "original/mission.json").read_bytes())
    poses = [np.zeros(6)]
    for knob in ("light", "stage_x", "stage_y", "focus"):
        poses.append(
            next(
                m["settled_deg"]
                for m in source["moves"]
                if m["station"] == knob and m["label"] == "insert-0"
            )
        )
    scores = clock_clearance(viable, choose, np.array(poses))
    contacts, neg_gap, total, clocks = (
        min(scores, key=lambda x: (x[2], x[3])) if shortest else scores[0]
    )
    with (output / "clock-clearance.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "interfering pair observations",
                "minimum sampled jacket gap mm",
                "total free length mm",
                "J1",
                "J2",
                "J3",
                "J4",
                "J5",
                "J6",
            ]
        )
        for n, neg, length, clock in scores:
            w.writerow([n, -neg, length, *clock])
    rows = []
    sweep = np.linspace(-LIMIT_DEG, LIMIT_DEG, 261)
    for i in range(1, 6):
        for branch in range(i + 1, 7):
            ca, cb = clocks[i - 1 : i + 1]
            length = choose(i, ca, cb, branch)
            q = np.r_[sweep, observed[:, i - 1]]
            g = geometry(i, ca, cb, branch, q)
            h = solve(g, length)
            radius = minimum_radius(g, h, 301)
            residual = abs(geometry_length(g, h, 64) - length)
            chord = np.linalg.norm(g[1] - g[0], axis=-1)
            worst = np.argmin(radius)
            rows.append(
                dict(
                    span=i,
                    branch=branch,
                    source_clock=ca,
                    target_clock=cb,
                    free_length_mm=length,
                    minimum_middle_radius_mm=radius[worst],
                    limiting_joint_deg=q[worst],
                    max_length_residual_mm=residual.max(),
                    mission_min_chord_mm=chord[len(sweep) :].min(),
                    mission_max_chord_mm=chord[len(sweep) :].max(),
                )
            )
    with (output / "span-schedule.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    result = dict(
        layout=LAYOUT.identity,
        source_missions=missions,
        observed_moves=len(observed),
        mission_range_deg=np.array([observed.min(0), observed.max(0)]).T.tolist(),
        bend_target_centerline_mm=MIN_RADIUS,
        end_radius_mm=RADIUS,
        jacket_od_mm=OD,
        exit_angle_deg=EXIT_DEG,
        clocks_quarters=clocks,
        combinations=len(choices),
        coarse_bend_feasible=len(viable),
        clock_screen_interfering_pair_observations=int(contacts),
        clock_screen_min_sample_gap_mm=-neg_gap,
        total_interclamp_mm=total,
        min_middle_radius_mm=min(r["minimum_middle_radius_mm"] for r in rows),
        max_length_residual_mm=max(r["max_length_residual_mm"] for r in rows),
        full_joint_range_deg=[-LIMIT_DEG, LIMIT_DEG],
        grid_deg=0.5,
    )
    (output / "length-study.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result, flush=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shortest", action="store_true")
    main(parser.parse_args().shortest)
