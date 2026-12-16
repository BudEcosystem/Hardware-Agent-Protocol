"""Choose one fixed-length path per DC span, then replay their joint clearance."""

import ctypes
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import numpy as np
from joint_mount_chd25_fillet_route import (
    R,
    full_curve,
    ports,
    fixed_length,
    radial_direction,
    rounded,
)
from joint_mount_chd25_power_spans import (
    LAYOUT,
    MISSION,
    DEST,
    OD,
    geometry,
    solve,
    curves,
    control_directions,
)

OUT = DEST / "rounded-routes"
CLOCKS = (3, 3, 1, 1, 3)
SLOTS = [(i, b) for i in range(1, 6) for b in range(i + 1, 7)]


def recorded():
    records = [
        (file.parent.name, m["id"], m["settled_deg"])
        for file in sorted(MISSION.glob("*/mission.json"))
        for m in json.loads(file.read_bytes())["moves"]
    ]
    q = np.asarray([r[-1] for r in records])
    return records, q


def separated(q, count):
    ids = [int(np.argmin(np.linalg.norm(q, axis=1)))]
    for _ in range(count - 1):
        ids.append(int(np.argmax(np.linalg.norm(q[:, None] - q[ids], axis=2).min(1))))
    return np.asarray(ids)


def world_path(candidate, q, frames, n):
    i, b, ca, cb, *design = candidate
    if len(design) == 1:
        g = geometry(i, ca, cb, b, q[:, i - 1])
        h = solve(g, design[0])
        loc = curves(g, h, np.linspace(0, 1, 3 * n + 1))
        u, v = control_directions(g)
        interior = np.linalg.norm(
            (g[-1] + h[:, None] * v) - (g[-2] + h[:, None] * u), axis=1
        )
        cover = np.maximum(R * g[5], 3 * np.maximum(h, interior)) / (6 * n)
        vertices = None
    else:
        loc, cover, vertices = full_curve(i, b, (ca, cb), q[:, i - 1], design, n)
    f = frames[:, i - 1]
    return loc @ f[:, :3, :3].transpose(0, 2, 1) + f[:, None, :3, 3], cover, vertices


def choose_samples(rows, count):
    if not len(rows):
        return rows
    # Keep short alternatives and extremes of the route geometry in the catalog.
    features = rows[:, [1, 2, 3, 4, 5]].copy()
    theta = np.radians(features[:, 1])
    features = np.column_stack(
        (features[:, 0] / 300, np.cos(theta), np.sin(theta), features[:, 2:] / 100)
    )
    ids = list(dict.fromkeys([int(rows[:, 1].argmin()), int(rows[:, 0].argmax())]))
    nearest = np.full(len(rows), np.inf)
    for i in ids:
        nearest = np.minimum(nearest, np.linalg.norm(features - features[i], axis=1))
    for _ in range(min(count, len(rows)) - len(ids)):
        i = int(nearest.argmax())
        ids.append(i)
        nearest = np.minimum(nearest, np.linalg.norm(features - features[i], axis=1))
    return rows[ids]


def candidates(pool, count, first_clock):
    result = []
    for i, b in SLOTS:
        ca = first_clock if i == 1 else CLOCKS[i - 1]
        for cb in range(4) if i == 5 else [CLOCKS[i]]:
            rows = np.load(pool / f"hms-fillet-{i}-{b}-{ca}-{cb}.npy")
            for _, *design in choose_samples(rows, count):
                result.append((i, b, ca, cb, *design))
    for r in csv.DictReader((DEST / "span-schedule.csv").open()):
        i, b, ca, cb = (
            int(r[k]) for k in ("span", "branch", "source_clock", "target_clock")
        )
        if i < 5 and (i != 1 or first_clock == ca):
            result.append((i, b, ca, cb, float(r["free_length_mm"])))
    return result


def native(directory):
    library = Path(directory) / "clearance.so"
    source = Path(__file__).with_name("joint_mount_chd25_fillet_clearance.cpp")
    subprocess.run(
        [
            "c++",
            "-O3",
            "-std=c++17",
            "-fPIC",
            "-shared",
            str(source),
            "-o",
            str(library),
        ],
        check=True,
    )
    fn = ctypes.CDLL(str(library)).pose_distances
    array = np.ctypeslib.ndpointer
    fn.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        array(dtype=np.float64, flags="C_CONTIGUOUS"),
        array(dtype=np.int32, flags="C_CONTIGUOUS"),
        ctypes.c_double,
        array(dtype=np.float64, flags="C_CONTIGUOUS"),
    ]
    fn.restype = None
    return fn


def matrix(fn, world, group, cap):
    dist = np.full((len(world), len(world)), cap, dtype=float)
    fn(len(world), world.shape[1], np.ascontiguousarray(world), group, cap, dist)
    return dist


def assign(dist, group, designs, gap):
    # Forward-check the finite compatibility graph. Always branch on the span
    # with fewest surviving paths. Shorter options are attempted first.
    valid = dist > OD + gap
    pools = {
        k: np.array(sorted(np.flatnonzero(group == k), key=lambda j: designs[j][4]))
        for k in np.unique(group)
    }

    def visit(remaining, sol):
        if not remaining:
            return sol
        while True:
            removed = False
            for slot, current in remaining.items():
                feasible = current
                for other, choices in remaining.items():
                    if other != slot:
                        feasible = feasible[
                            valid[np.ix_(feasible, choices)].any(axis=1)
                        ]
                if not len(feasible):
                    return None
                if len(feasible) < len(current):
                    remaining[slot] = feasible
                    removed = True
            if not removed:
                break
        k = min(remaining, key=lambda s: len(remaining[s]))
        for a in remaining[k]:
            nexts = {j: c[valid[a, c]] for j, c in remaining.items() if j != k}
            if all(len(c) for c in nexts.values()):
                found = visit(nexts, sol | {k: int(a)})
                if found is not None:
                    return found
        return None

    return visit(pools, {})


def search(pool, count=16, first_clock=3):
    _, q = recorded()
    ids = separated(q, 12)
    frame = np.array([LAYOUT.frames(x)[0][::2] for x in q[ids]])
    options = candidates(pool, count, first_clock)
    # A 1 degree screen eliminates fixed-length solutions with invalid fillets.
    angles = np.linspace(-65, 65, 131)
    kept = []
    for c in options:
        if len(c) == 5:
            kept.append(c)
            continue
        i, b, ca, cb, length, yaw, *rest = c
        v = fixed_length(
            ports(i, b, (ca, cb), angles), radial_direction(yaw, angles), rest, length
        )
        total, lines, *_ = rounded(v)
        if lines.min() > 0.5 and np.max(abs(total - length)) < 0.001:
            kept.append(c)
    options = kept
    group = np.array([SLOTS.index(c[:2]) for c in options], dtype=np.int32)
    ws = []
    for c in options:
        world, _, _ = world_path(c, q[ids], frame, 24)
        ws.append(world)
    ws = np.array(ws)
    with TemporaryDirectory() as tmp:
        fn = native(tmp)
        dist = np.full((len(ws), len(ws)), 20.0)
        for p in range(len(ids)):
            dist = np.minimum(dist, matrix(fn, ws[:, p], group, 20.0))
    # Maximum individual arc chord error at 24 subdivisions for a pi bend.
    allowance = 2 * R * (1 - np.cos(np.pi / 48))
    for gap in (3.0, 2.0, 1.0, 0.25):
        selection = assign(dist, group, options, gap + allowance)
        if selection is not None:
            break
    if selection is None:
        raise ValueError(f"No compatible assignment in {len(options)} candidates")
    chosen = [options[selection[i]] for i in range(len(SLOTS))]
    OUT.mkdir(exist_ok=True)
    (OUT / f"clock-{first_clock}-selection.json").write_text(
        json.dumps(
            dict(
                candidates=len(options),
                minimum_design_gap_mm=gap,
                rows=chosen,
                poses=ids.tolist(),
            ),
            indent=2,
        )
        + "\n"
    )
    print("selection", len(options), gap, flush=True)
    return chosen


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pool", type=Path)
    parser.add_argument("--count", type=int, default=16)
    parser.add_argument("--first-clock", type=int, default=3)
    args = parser.parse_args()
    search(args.pool, args.count, args.first_clock)
