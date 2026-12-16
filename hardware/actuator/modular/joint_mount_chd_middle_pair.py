"""Bound cable-to-cable spacing using circular chord sag and measured endpoint motion."""

import json
import numpy as np

from joint_mount_chd_middle_cable import (
    CLAMP,
    DEFAULT_RADIUS,
    DEST,
    JACKET_MM,
    LEADS,
    geometry,
    sections,
)


def segment_distance(a, b, c, d):
    """Pairwise Euclidean segment distance, including parallel and endpoint cases."""
    u = b - a
    v = d - c

    def point_edge(p, origin, vec):
        diff = p - origin
        frac = np.clip(np.sum(diff * vec, axis=-1) / np.sum(vec * vec, axis=-1), 0, 1)
        return np.linalg.norm(diff - frac[..., None] * vec, axis=-1)

    closest = np.minimum.reduce(
        np.broadcast_arrays(
            point_edge(a, c, v),
            point_edge(b, c, v),
            point_edge(c, a, u),
            point_edge(d, a, u),
        )
    )
    n = np.cross(u, v)
    den = np.sum(n * n, axis=-1)
    safe = np.where(den > 1e-20, den, 1.0)
    w = c - a
    first = np.sum(np.cross(w, v) * n, axis=-1) / safe
    second = np.sum(np.cross(w, u) * n, axis=-1) / safe
    inside = (den > 1e-20) & (first >= 0) & (first <= 1) & (second >= 0) & (second <= 1)
    return np.minimum(
        closest, np.where(inside, abs(np.sum(w * n, axis=-1)) / np.sqrt(safe), np.inf)
    )


def chord_tubes(lead, g, sl, divisions):
    # Slice the already-solved geometry without repeating the inverse length search.
    from joint_mount_chd_middle_clearance import section_slice

    z = section_slice(g, sl)
    curves = sections(lead, z, np.linspace(0, 1, divisions + 1))
    motion = np.linalg.norm(curves - curves[0], axis=-1).max(axis=0)
    radii = np.stack(
        np.broadcast_arrays(DEFAULT_RADIUS, z["a"][0], z["b"][0], DEFAULT_RADIUS),
        axis=1,
    )
    # Stable form of R*(1-cos(theta/2)) for each circular chord.
    sag = (2 * radii * np.sin(z["lengths"] / (4 * radii * divisions)) ** 2).max(axis=0)
    inflation = JACKET_MM / 2 + sag[:, None] + np.maximum(motion[:, :-1], motion[:, 1:])
    return (
        curves[0, :, :-1].reshape(-1, 3),
        curves[0, :, 1:].reshape(-1, 3),
        inflation.ravel(),
    )


def run():
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"][:, 1]
    unique, ticks = np.unique(q, return_index=True)
    solves = [geometry(unique, lead) for lead in LEADS]
    # Bound every recorded shape with time-independent chord tubes over small J2 angle bins.
    bin_ids = np.floor(np.rad2deg(unique) / 0.05)
    limits = np.r_[0, np.flatnonzero(np.diff(bin_ids)) + 1, len(unique)]
    best = np.inf
    for start, end in zip(limits[:-1], limits[1:]):
        tubes = [
            chord_tubes(lead, g, slice(start, end), 24)
            for lead, g in zip(LEADS, solves)
        ]
        (a, b, r), (c, d, s) = tubes
        gap = segment_distance(a[:, None], b[:, None], c, d) - r[:, None] - s
        i, j = np.unravel_index(gap.argmin(), gap.shape)
        if gap[i, j] < best:
            best = float(gap[i, j])
            witness = dict(
                angle_range_deg=np.rad2deg(unique[[start, end - 1]]).tolist(),
                representative_tick=int(ticks[start]),
                slices=[int(i), int(j)],
            )
    report = dict(
        minimum_jacket_clearance_bound_mm=best,
        bin_width_deg=0.05,
        bins=len(limits) - 1,
        chords_per_arc=24,
        states=len(q),
        unique_angles=len(unique),
        witness=witness,
    )
    (DEST / "pair-clearance.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    run()
