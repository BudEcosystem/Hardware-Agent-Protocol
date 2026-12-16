"""Measure manufacturing lengths and closest points on the actual installed/service polylines."""

import csv
import json
from itertools import combinations
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
import layout as k

OUT = Path(__file__).resolve().parent / "review"


def densify(p, maxlen=0.8):
    points = []
    for a, b in zip(p, p[1:]):
        n = max(1, int(np.ceil(np.linalg.norm(b - a) / maxlen)))
        points.extend(a + (b - a) * np.arange(n)[:, None] / n)
    return np.asarray([*points, p[-1]])


def segments(p):
    p = densify(p)
    v = np.diff(p, axis=0)
    a = p[:-1]
    return a, v, cKDTree(a + v / 2)


def distance(s1, s2, cutoff=1.04):
    a, u, ka = s1
    b, v, kb = s2
    pairs = ka.sparse_distance_matrix(kb, cutoff + 0.81, output_type="coo_matrix")
    if not pairs.nnz:
        return cutoff
    i, j = pairs.row, pairs.col
    u, v = u[i], v[j]
    w = a[i] - b[j]

    def dot(x, y):
        return np.einsum("ij,ij->i", x, y)

    aa, bv, cc = dot(u, u), dot(u, v), dot(v, v)
    d, e = dot(u, w), dot(v, w)
    best = np.full(len(w), np.inf)
    # Each closest pair is at an endpoint or at an interior stationary pair.
    for s, t in [
        (0, np.clip(e / cc, 0, 1)),
        (1, np.clip((e + bv) / cc, 0, 1)),
        (np.clip(-d / aa, 0, 1), 0),
        (np.clip((bv - d) / aa, 0, 1), 1),
    ]:
        diff = w + np.asarray(s)[..., None] * u - np.asarray(t)[..., None] * v
        best = np.minimum(best, dot(diff, diff))
    det = aa * cc - bv * bv
    valid = det > 1e-16
    s = (bv * e - cc * d) / np.where(valid, det, 1)
    t = (aa * e - bv * d) / np.where(valid, det, 1)
    valid &= (s >= 0) & (s <= 1) & (t >= 0) & (t <= 1)
    if np.any(valid):
        delta = (w + s[:, None] * u - t[:, None] * v)[valid]
        best[valid] = np.minimum(best[valid], dot(delta, delta))
    return min(cutoff, float(np.sqrt(best.min())))


def min_radius(p):
    d = np.diff(p, axis=0)
    a = np.linalg.norm(d, axis=1)
    twice = np.linalg.norm(np.cross(d[:-1], d[1:]), axis=1)
    return float(
        np.min(
            np.linalg.norm(d[:-1] + d[1:], axis=1)
            * a[:-1]
            * a[1:]
            / (2 * np.maximum(twice, 1e-16))
        )
    )


def main():
    rows = []
    pins = list(range(20))
    reference = {}
    for i in pins:
        ch, p = divmod(i, 4)
        wire = k.wire(ch, p)
        reference[i] = k.length(wire)
        cut = 5 * np.ceil((reference[i] + 1.75 + 10) / 5)
        rows.append(
            [
                f"J{ch + 1}",
                p + 1,
                k.NAMES[p],
                k.INTERFACE["headers"][f"J{ch + 1}"]["identity"],
                k.COLORS[p],
                round(reference[i], 3),
                1.75,
                10,
                int(cut),
            ]
        )
    with (OUT / "cut-list.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "Carrier plug",
                "Pin",
                "Fork pad",
                "Head",
                "Insulation",
                "Finished insulation centerline mm",
                "Fork tip and joint allowance mm",
                "Crimp and trim allowance mm",
                "Blank cut mm",
            ]
        )
        w.writerows(rows)
    fixed = {i: segments(k.wire(*divmod(i, 4))) for i in pins}
    static = min((distance(fixed[i], fixed[j]), i, j) for i, j in combinations(pins, 2))
    err = 0.0
    worst = (10.0,)
    min_bend = 1000.0

    # Only the housing, arch and split behind the west notch move. The
    # common loom and sensor-end wires are fixed in every service operation.
    def tail(ch, p, s):
        return k.path_join(k.breakout(ch, p, s), k.connector_wire(ch, p, s))

    rest = {i: segments(tail(*divmod(i, 4), 0)) for i in pins}
    for i in pins:
        min_bend = min(min_bend, min_radius(k.wire(*divmod(i, 4))))
    for ch in range(5):
        moving = list(range(4 * ch, 4 * ch + 4))
        for s in np.linspace(0.5, 8, 16):
            data = rest.copy()
            for i in moving:
                p = i % 4
                t = tail(ch, p, s)
                err = max(err, abs(k.length(t) - k.length(tail(ch, p, 0))))
                min_bend = min(min_bend, min_radius(t))
                data[i] = segments(t)
            for i in moving:
                for j in pins:
                    if i == j or (j in moving and j < i):
                        continue
                    d = distance(data[i], data[j])
                    worst = min(worst, (d, ch + 1, round(float(s), 2), i, j))
    assert min(static[0], worst[0]) > 2 * k.WIRE_R, (static, worst)
    assert err < 1e-5 and min_bend > 1.2, (err, min_bend)
    report = dict(
        conductors=20,
        blank_total_m=sum(r[-1] for r in rows) / 1000,
        finished_range_mm=[min(reference.values()), max(reference.values())],
        smallest_centerline_bend_radius_mm=min_bend,
        wire_OD_nominal_mm=2 * k.WIRE_R,
        static_minimum_wire_surface_gap_mm=static[0] - 0.8,
        service_minimum_wire_surface_gap_mm=worst[0] - 0.8,
        worst_service=[int(worst[1]), float(worst[2]), int(worst[3]), int(worst[4])],
        release_increment_mm=0.5,
        number_separate_housing_poses=80,
        single_housing_lift_mm=8,
        max_wire_length_change_mm=err,
        method="Exact shortest segment-to-segment distance on tessellated centre lines. Independently lifted housing with its nylon strap and case lid removed.",
    )
    (OUT / "routing.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    main()
