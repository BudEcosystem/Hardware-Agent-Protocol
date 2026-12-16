"""Three J1–J2 power leads in the four-axis CHD installation."""

from dataclasses import asdict
from itertools import combinations
import json

import numpy as np
from scipy.optimize import elementwise

from joint_mount_chd_middle_cable import (
    BASE,
    CLAMP,
    OUT,
    DEFAULT_RADIUS,
    JACKET_MM,
    Span,
    local_bend,
)
from joint_mount_chd_distal_cable import middle
from joint_mount_chd_middle_pair import chord_tubes, segment_distance
from joint_mount_chd_swept_cable import rz
from kit import Layout, transform

DEST = OUT / "root"
LEADS = tuple(Span(lane, 1, 80, 95, 0, 0) for lane in (2, 3, 4))
TARGET_CLOCK = 270


def geometry(angles, lead):
    angles = np.atleast_1d(angles)
    frames = Layout.read(BASE / "layout.json").frames([0.0] * 4)[0]
    source = transform(roll_z=90 * lead.source_clock)[:3, :3]
    target = (
        rz(angles)
        @ np.linalg.inv(frames[0])
        @ frames[4]
        @ transform(roll_z=TARGET_CLOCK)
    )
    first, last = np.deg2rad([lead.departure, lead.arrival])
    a = source @ local_bend(lead.lane, 75, 1, lead.source_yaw, first)
    b = (target @ np.r_[local_bend(lead.lane, 57, -1, lead.target_yaw, last), 1])[:, :3]
    u = source @ (
        transform(roll_z=lead.source_yaw)[:3, 1] * np.sin(first) + [0, 0, np.cos(first)]
    )
    v = target[:, :3, :3] @ (
        -transform(roll_z=lead.target_yaw)[:3, 1] * np.sin(last) + [0, 0, np.cos(last)]
    )
    chord = b - a
    end_length = DEFAULT_RADIUS * (first + last)
    index = np.arange(len(angles))

    def residual(k, ids):
        _, one, two, handle = middle(chord[ids], u, v[ids], k)
        error = end_length + one[0] * one[1] + two[0] * two[1] - lead.length
        return np.where(handle > 0, error, np.nan)

    lo = np.zeros(len(angles))
    hi = np.zeros(len(angles))
    previous = 0.0
    prev_error = residual(previous, index)
    for k in np.geomspace(1e-6, 0.1, 180):
        error = residual(k, index)
        found = (hi == 0) & (prev_error * error <= 0)
        lo[found], hi[found] = previous, k
        if np.all(hi > 0):
            break
        previous, prev_error = k, error
    if np.any(hi == 0):
        raise ValueError(f"J1 lane {lead.lane} has no positive-handle length bracket")
    roots = elementwise.find_root(
        residual, (lo, hi), args=(index,), tolerances={"xatol": 1e-16, "fatol": 1e-11}
    )
    if not np.all(roots.success):
        raise ValueError("J1 cable length solve failed")
    _, one, two, handle = middle(chord, u, v, roots.x)
    lengths = np.stack(
        np.broadcast_arrays(
            DEFAULT_RADIUS * first,
            one[0] * one[1],
            two[0] * two[1],
            DEFAULT_RADIUS * last,
        ),
        axis=1,
    )
    if np.any(handle <= 0) or np.max(abs(lengths.sum(1) - lead.length)) > 1e-7:
        raise ValueError("J1 cable length or handle invalid")
    return dict(
        A=a, B=b, u=u, v=v, S=source, F=target, a=one, b=two, lengths=lengths, k=roots.x
    )


def run():
    DEST.mkdir(exist_ok=True)
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    angles, ticks = np.unique(q[:, 0], return_index=True)
    solves = [geometry(angles, lead) for lead in LEADS]
    summary = []
    for lead, g in zip(LEADS, solves):
        tangent_a = (
            g["u"] * np.cos(g["a"][1])[:, None] + g["a"][2] * np.sin(g["a"][1])[:, None]
        )
        tangent_b = (
            g["v"] * np.cos(g["b"][1])[:, None] - g["b"][2] * np.sin(g["b"][1])[:, None]
        )
        radius = min(g["a"][0].min(), g["b"][0].min())
        tangent_error = np.linalg.norm(tangent_a - tangent_b, axis=1).max()
        assert radius >= DEFAULT_RADIUS and tangent_error < 1e-8
        summary.append(
            dict(
                parameters=asdict(lead),
                minimum_central_radius_mm=radius,
                maximum_length_error_mm=abs(g["lengths"].sum(1) - lead.length).max(),
                unit_tangent_error=tangent_error,
            )
        )
    bins = np.floor(np.rad2deg(angles) / 0.08)
    cuts = np.r_[0, np.flatnonzero(np.diff(bins)) + 1, len(angles)]
    lowest = {}
    for start, end in zip(cuts[:-1], cuts[1:]):
        tubes = [
            chord_tubes(lead, g, slice(start, end), 24)
            for lead, g in zip(LEADS, solves)
        ]
        for i, j in combinations(range(len(tubes)), 2):
            (a, b, r), (c, d, s) = tubes[i], tubes[j]
            gap = float(
                (segment_distance(a[:, None], b[:, None], c, d) - r[:, None] - s).min()
            )
            key = f"{LEADS[i].lane}-{LEADS[j].lane}"
            if key not in lowest or gap < lowest[key]["bound_mm"]:
                lowest[key] = dict(
                    bound_mm=gap,
                    J1_deg=list(np.rad2deg(angles[[start, end - 1]])),
                    representative_tick=int(ticks[start]),
                )
    assert min(row["bound_mm"] for row in lowest.values()) > 0
    result = dict(
        states=len(q),
        unique_J1_angles=len(angles),
        J1_range_deg=list(np.rad2deg(angles[[0, -1]])),
        leads=summary,
        pair_bounds=lowest,
        bins=len(cuts) - 1,
        bin_width_deg=0.08,
        chords_per_arc=24,
        target_clock_deg=TARGET_CLOCK,
        jacket_mm=JACKET_MM,
    )
    (DEST / "routes.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
