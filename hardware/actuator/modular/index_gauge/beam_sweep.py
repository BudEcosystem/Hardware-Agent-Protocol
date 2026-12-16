"""Test the two-beam signature against both flag revisions and installation errors."""

import json
from itertools import product
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent


def occluded(x, y, triangles):
    """Batch vertical ray intersections for the reachable annulus of the actual STEP mesh."""
    n = len(x)
    hits = np.zeros(n, dtype=bool)
    for tri in triangles:
        a, b, c = tri
        ab, ac = b - a, c - a
        den = ab[0] * ac[1] - ab[1] * ac[0]
        if abs(den) < 1e-12:
            continue
        test = (
            (~hits)
            & (x >= min(tri[:, 0]) - 1e-9)
            & (x <= max(tri[:, 0]) + 1e-9)
            & (y >= min(tri[:, 1]) - 1e-9)
            & (y <= max(tri[:, 1]) + 1e-9)
        )
        if not np.any(test):
            continue
        u = ((x[test] - a[0]) * ac[1] - (y[test] - a[1]) * ac[0]) / den
        v = (ab[0] * (y[test] - a[1]) - ab[1] * (x[test] - a[0])) / den
        z = a[2] + u * ab[2] + v * ac[2]
        hits[test] = (
            (u >= -1e-10) & (v >= -1e-10) & (u + v <= 1 + 1e-10) & (z >= 5) & (z <= 24)
        )
    return hits


def hit_counts(path, web, angles, beam_radii):
    with np.load(path) as mesh:
        tri = mesh["vertices"][mesh["triangles"]]
    tri = tri[
        (np.linalg.norm(tri[:, :, :2], axis=2).max(axis=1) > 135)
        & (tri[:, :, 2].max(axis=1) > 5)
    ]
    c, s = np.cos(np.radians(angles)), np.sin(np.radians(angles))
    for radius in beam_radii:
        signals = {}
        for center, bias in product((web, 150.0), (-0.5, 0.0, 0.5)):
            # Beam center plus eight circumferential samples, with a tangential installation error.
            states = []
            for dx, dy in [(0.0, 0.0)] + [
                (radius * np.cos(a), radius * np.sin(a))
                for a in np.arange(8) * np.pi / 4
            ]:
                x = (center + dx) * c + (bias + dy) * s
                y = -(center + dx) * s + (bias + dy) * c
                states.append(occluded(x, y, tri))
            signals[center, bias] = np.sum(states, axis=0)
        for wb, hb in product((-0.5, 0.0, 0.5), repeat=2):
            web_hits = signals[web, wb]
            hole_hits = signals[150.0, hb]

            yield radius, wb, hb, web_hits, hole_hits


def sweep(path, web, *, angles=None, beam_radii=(0.2, 0.4, 0.6)):
    if angles is None:
        angles = np.round(np.arange(-95.0, 80.001, 0.05), 2)
    rows = []
    for radius, wb, hb, web_hits, hole_hits in hit_counts(
        path, web, angles, beam_radii
    ):

        def ranges(mask):
            accepts = angles[mask]
            splits = (
                np.flatnonzero(np.diff(accepts) > 1.5 * (angles[1] - angles[0])) + 1
            )
            return [
                [float(v[0]), float(v[-1])] for v in np.split(accepts, splits) if len(v)
            ]

        rows.append(
            dict(
                beam_radius_mm=radius,
                web_tangential_bias_mm=wb,
                hole_tangential_bias_mm=hb,
                shoulder_deg=ranges((web_hits == 0) & (hole_hits == 9)),
                accepted_deg=ranges((web_hits == 9) & (hole_hits == 0)),
                digital_deg=ranges((web_hits >= 5) & (hole_hits < 5)),
                possible_binary_deg=ranges((web_hits > 0) & (hole_hits < 9)),
            )
        )
    return rows


if __name__ == "__main__":
    earlier = sweep(HERE / "results/first-flag/mesh.npz", 142.0)
    revised = sweep(HERE / "cad/flag-mesh.npz", 164.0)

    def islands(rows):
        return sum(len(row["accepted_deg"]) > 1 for row in rows)

    assert islands(earlier) > 0
    assert all(
        len(row["accepted_deg"]) == 1
        and -1.3 < row["accepted_deg"][0][0] <= 0 <= row["accepted_deg"][0][1] < 1.3
        for row in revised
    )
    result = dict(
        angle_step_deg=0.05,
        angle_range_deg=[-95, 80],
        first_false_island_cases=islands(earlier),
        revised_false_island_cases=islands(revised),
        first=earlier,
        revised=revised,
    )
    (HERE / "results/beam-sweep.json").write_text(json.dumps(result, indent=2) + "\n")
