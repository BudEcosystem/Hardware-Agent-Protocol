"""Bound a reciprocal 2D guide compliance from projected slopes for each installation."""

from itertools import combinations

import numpy as np


def matrix(terms):
    yy, yz, zz = terms
    return np.array([[yy, yz], [yz, zz]])


def fit_installation(fits):
    # Opposite rays have the same quadratic form. Intersect them before
    # enumerating the vertices of the resulting bounded three-parameter set.
    bounds = {}
    for r in fits:
        interval = r["journal_to_arbor_mm_n"]
        if interval is None:
            return dict(resolved=False, reason="incompatible load branches")
        angle = r["azimuth_deg"] % 180
        lo, hi = bounds.get(angle, (0, np.inf))
        bounds[angle] = max(lo, interval[0]), min(hi, interval[1])
    if set(bounds) != {0, 45, 90, 135}:
        raise ValueError("four opposed ray pairs required")
    design, rhs = [], []
    for angle, (lo, hi) in sorted(bounds.items()):
        y, z = np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))
        row = np.array([y * y, 2 * y * z, z * z])
        design.extend([row, -row])
        rhs.extend([hi, -lo])
    design, rhs = np.array(design), np.array(rhs)
    vertices = []
    for indices in combinations(range(len(rhs)), 3):
        a = design[list(indices)]
        if abs(np.linalg.det(a)) < 1e-12:
            continue
        v = np.linalg.solve(a, rhs[list(indices)])
        if np.all(design @ v <= rhs + 1e-13) and not any(
            np.max(abs(v - w)) < 1e-13 for w in vertices
        ):
            vertices.append(v)
    if not vertices:
        return dict(
            resolved=False,
            reason="opposed rays or directions incompatible with one tensor",
        )
    eigenvalues = np.linalg.eigvalsh([matrix(v) for v in vertices])
    if eigenvalues.min() <= 0:
        return dict(
            resolved=False, reason="positive definiteness unresolved within uncertainty"
        )
    # Concavity of lambda_min and convexity of lambda_max enclose every
    # direction and every matrix in the feasible convex hull.
    limits = [float(1 / eigenvalues.max()), float(1 / eigenvalues.min())]
    return dict(
        resolved=True,
        stiffness_range_n_mm=limits,
        minimum_stiffness_meets_150=limits[0] >= 150,
        nominal_yz_mm_n=np.mean(vertices, axis=0).tolist(),
        vertices_yz_mm_n=[v.tolist() for v in vertices],
    )


def fit_tensors(readout):
    rows = readout["fits"]
    return {
        str(i): fit_installation([r for r in rows if r["installation"] == i])
        for i in sorted({r["installation"] for r in rows})
    }
