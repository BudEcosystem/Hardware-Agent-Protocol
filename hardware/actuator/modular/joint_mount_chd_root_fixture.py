"""Enclose circular cable arcs with finite chords when a midpoint sphere meets a fixture."""

import numpy as np
from joint_mount_chd_middle_cable import DEFAULT_RADIUS, JACKET_MM, sections


def segment_box_distance(start, end, half):
    """Minimum Euclidean distance to a centered box from each finite segment."""
    direction = end - start
    moving = direction != 0
    safe = np.where(moving, direction, 1.0)
    # Between face crossings the squared distance is a quadratic in segment fraction.
    faces = np.concatenate([(-half - start) / safe, (half - start) / safe], axis=-1)
    faces = np.where(np.concatenate([moving, moving], axis=-1), faces, 0.0)
    n = len(start)
    nodes = np.sort(
        np.concatenate([np.zeros((n, 1)), faces.clip(0, 1), np.ones((n, 1))], axis=1),
        axis=1,
    )
    low, high = nodes[:, :-1], nodes[:, 1:]
    center = start[:, None, :] + ((low + high) / 2)[:, :, None] * direction[:, None, :]
    outside = abs(center) > half
    vel = np.where(outside, direction[:, None, :], 0)
    intercept = np.where(outside, start[:, None, :] - np.sign(center) * half, 0)
    denom = (vel * vel).sum(2)
    opt = np.clip(
        -(vel * intercept).sum(2) / np.where(denom > 0, denom, 1.0), low, high
    )
    closest = start[:, None, :] + opt[:, :, None] * direction[:, None, :]
    return np.linalg.norm(np.maximum(abs(closest) - half, 0), axis=2).min(1)


def refine_fixture(lead, g, fixture, slices=24):
    p = sections(lead, g, np.linspace(0, 1, slices + 1))
    p = (p - np.asarray(fixture["center"])) @ np.asarray(fixture["axes"])
    a, b = p[:, :, :-1], p[:, :, 1:]
    half = np.asarray(fixture["half"])
    radii = np.stack(
        np.broadcast_arrays(DEFAULT_RADIUS, g["a"][0], g["b"][0], DEFAULT_RADIUS),
        axis=1,
    )
    sag = 2 * radii * np.sin(g["lengths"] / (4 * slices * radii)) ** 2
    inflate = (JACKET_MM / 2 + sag)[:, :, None]
    # Enclosing each segment in a box cheaply rejects distant segments.
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    box_lower = (
        np.linalg.norm(np.maximum(np.maximum(lo - half, -half - hi), 0), axis=-1)
        - inflate
    )
    # The nearest arc endpoint supplies an upper bound for the minimum of chord
    # distances minus inflation, so every possible limiting chord is retained.
    upper = np.min(np.linalg.norm(np.maximum(abs(a) - half, 0), axis=-1) - inflate)
    i, j, k = np.where(box_lower <= upper + 1e-8)
    gap = segment_box_distance(a[i, j, k], b[i, j, k], half) - inflate[i, j, 0]
    n = gap.argmin()
    return float(gap[n]), int(i[n]), int(j[n])
